"""按交易日保存全市场评分快照。只使用已发布行情，精确匹配当日。"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

import pandas as pd

from services.market_calendar import beijing_stamp, is_trading_day
from services.research_store import DB_FILE, connect, initialize, rows
from tools.scoring_tools import calculate_scores, score_rule_fields


BASE_DIR = Path(__file__).resolve().parents[1]
PRICE_FILE = BASE_DIR / "data" / "stock_daily_price.csv"
FACTOR_FILE = BASE_DIR / "data" / "stock_factor_daily.csv"
BASIC_FILE = BASE_DIR / "data" / "stock_basic.csv"
RULE_VERSION = "v1"
SCORE_FIELDS = ["close", "amount_ratio_1d", "turnover_ma5", "MA10", "MA20"]
FACTOR_COLUMNS = ["code", "date", "name"] + SCORE_FIELDS
PRICE_COLUMNS = ["code", "date"]
FACTOR_CHUNK = 250_000
POOL_NOTE = (
    "当前研究股票池。北交所、主表缺失的股票，以及无法还原的历史退市和历史 ST 状态，"
    "不在本快照的还原范围内。"
)
BACKFILL_NOTE = (
    "按当前研究股票池回填。最近行情日只取该日及以前的最后行情。"
    "历史 ST 和退市状态无法还原，北交所和主表缺失股票不在回填范围内。"
)


def generate_score_snapshot(
    trade_date: str,
    price_file: Path = PRICE_FILE,
    factor_file: Path = FACTOR_FILE,
    basic_file: Path = BASIC_FILE,
    db_file: Path = DB_FILE,
    fail_before_commit: Optional[Callable[[], None]] = None,
    backfill: bool = False,
    skip_existing_date: bool = False,
    payload: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    trade_date = str(trade_date)[:10]
    if not is_trading_day(trade_date):
        raise ValueError(f"{trade_date} 不是交易日，不能生成正式快照")
    initialize(db_file)
    if skip_existing_date:
        current = current_snapshot(trade_date, db_file)
        if current and current.get("batch_id"):
            reused = committed_batch(current["batch_id"], db_file) or current
            reused["reused"] = True
            reused["skipped"] = True
            reused["status"] = "completed"
            return reused
    fingerprint = source_fingerprint(price_file, factor_file, trade_date)
    batch_id = f"{trade_date}-{RULE_VERSION}-{fingerprint[:16]}"
    existing = committed_batch(batch_id, db_file)
    if existing:
        existing["reused"] = True
        return existing

    if payload is None:
        payload = build_snapshot_rows(
            trade_date, price_file, factor_file, basic_file, backfill=backfill,
        )
    return commit_snapshot_payload(
        trade_date,
        payload,
        fingerprint,
        batch_id,
        price_file,
        factor_file,
        db_file,
        fail_before_commit,
    )


def commit_snapshot_payload(
    trade_date: str,
    payload: Dict[str, Any],
    fingerprint: str,
    batch_id: str,
    price_file: Path,
    factor_file: Path,
    db_file: Path = DB_FILE,
    fail_before_commit: Optional[Callable[[], None]] = None,
) -> Dict[str, Any]:
    created_at = beijing_stamp()
    coverage = payload["coverage"]
    connection = connect(db_file)
    try:
        connection.isolation_level = None
        connection.execute("BEGIN IMMEDIATE")
        connection.execute(
            """
            INSERT INTO market_batch (
                batch_id, trade_date, rule_version, status, expected_count, received_count,
                eligible_count, scored_count, qualified_90_count, stale_count,
                price_source, factor_source, source_fingerprint, coverage_json,
                created_at, published_at, validation_summary
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                batch_id, trade_date, RULE_VERSION, "writing",
                coverage["pool_count"], coverage["quoted_count"], coverage["eligible_count"],
                coverage["eligible_count"], coverage["qualified_90_count"], coverage["stale_count"],
                str(price_file), str(factor_file), fingerprint,
                json.dumps(coverage, ensure_ascii=False),
                created_at, None, coverage["note"],
            ),
        )
        connection.executemany(
            """
            INSERT INTO score_snapshot (
                trade_date, code, rule_version, batch_id, name, eligible, exclusion_reason,
                score, score_amount, score_turnover, score_trend, close, amount_ratio_1d,
                turnover_ma5, ma10, ma20, quote_date, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                (
                    trade_date, row["code"], RULE_VERSION, batch_id, row["name"],
                    1 if row["eligible"] else 0, row["exclusion_reason"],
                    row["score"], row["score_amount"], row["score_turnover"], row["score_trend"],
                    row["close"], row["amount_ratio_1d"], row["turnover_ma5"],
                    row["ma10"], row["ma20"], row["quote_date"], created_at,
                )
                for row in payload["rows"]
            ],
        )
        if fail_before_commit is not None:
            fail_before_commit()
        connection.execute(
            """
            UPDATE market_batch
            SET status = 'committed', published_at = ?
            WHERE batch_id = ?
            """,
            (created_at, batch_id),
        )
        connection.execute(
            """
            INSERT INTO snapshot_current (trade_date, rule_version, batch_id)
            VALUES (?, ?, ?)
            ON CONFLICT(trade_date, rule_version) DO UPDATE SET batch_id = excluded.batch_id
            """,
            (trade_date, RULE_VERSION, batch_id),
        )
        connection.execute("COMMIT")
    except Exception:
        connection.execute("ROLLBACK")
        raise
    finally:
        connection.close()
    result = committed_batch(batch_id, db_file) or {}
    result["reused"] = False
    return result


def build_snapshot_rows(
    trade_date: str,
    price_file: Path = PRICE_FILE,
    factor_file: Path = FACTOR_FILE,
    basic_file: Path = BASIC_FILE,
    backfill: bool = False,
) -> Dict[str, Any]:
    price, factor = load_snapshot_frames(price_file, factor_file)
    names = _read_names(basic_file)
    return build_snapshot_rows_from_frames(trade_date, price, factor, names, backfill=backfill)


def load_snapshot_frames(price_file: Path = PRICE_FILE, factor_file: Path = FACTOR_FILE):
    price_parts = []
    for chunk in pd.read_csv(
        price_file,
        usecols=PRICE_COLUMNS,
        dtype={"code": str},
        chunksize=200_000,
    ):
        chunk["code"] = chunk["code"].astype(str).str.zfill(6)
        chunk["date"] = chunk["date"].astype(str).str[:10]
        price_parts.append(chunk)
    price = pd.concat(price_parts, ignore_index=True) if price_parts else pd.DataFrame(columns=PRICE_COLUMNS)

    factor_parts = []
    for chunk in pd.read_csv(
        factor_file,
        usecols=lambda name: name in FACTOR_COLUMNS,
        dtype={"code": str},
        chunksize=FACTOR_CHUNK,
    ):
        chunk["code"] = chunk["code"].astype(str).str.zfill(6)
        chunk["date"] = chunk["date"].astype(str).str[:10]
        factor_parts.append(chunk)
    factor = pd.concat(factor_parts, ignore_index=True) if factor_parts else pd.DataFrame(columns=FACTOR_COLUMNS)
    return price, factor


def build_snapshot_rows_from_frames(
    trade_date: str,
    price: pd.DataFrame,
    factor: pd.DataFrame,
    names: Dict[str, str],
    backfill: bool = False,
) -> Dict[str, Any]:
    pool = sorted(price["code"].unique()) if not price.empty else []
    as_of_price = price.loc[price["date"] <= trade_date] if not price.empty else price
    latest_price = as_of_price.groupby("code")["date"].max().to_dict() if not as_of_price.empty else {}
    quoted = set(as_of_price.loc[as_of_price["date"] == trade_date, "code"]) if not as_of_price.empty else set()

    as_of_factor = factor.loc[factor["date"] <= trade_date] if not factor.empty else factor
    day_factor: Dict[str, Dict[str, Any]] = {}
    latest_factor: Dict[str, Dict[str, Any]] = {}
    if not as_of_factor.empty:
        ordered = as_of_factor.sort_values(["code", "date"])
        latest_rows = ordered.groupby("code", sort=False).tail(1)
        latest_factor = {item["code"]: item for item in latest_rows.to_dict("records")}
        day_rows = ordered.loc[ordered["date"] == trade_date]
        day_factor = {item["code"]: item for item in day_rows.to_dict("records")}
    return assemble_snapshot_records(
        trade_date, pool, quoted, latest_price, day_factor, latest_factor, names, backfill,
    )


def assemble_snapshot_records(
    trade_date: str,
    pool: List[str],
    quoted: set,
    latest_price: Dict[str, str],
    day_factor: Dict[str, Dict[str, Any]],
    latest_factor: Dict[str, Dict[str, Any]],
    names: Dict[str, str],
    backfill: bool = False,
) -> Dict[str, Any]:
    records = []
    eligible_rows = []
    for code in pool:
        factor_row = day_factor.get(code)
        latest_row = latest_factor.get(code) or {}
        name = (
            (factor_row or {}).get("name")
            or latest_row.get("name")
            or names.get(code)
        )
        quote_date = trade_date if code in quoted else latest_price.get(code)
        record = {
            "code": code,
            "name": name,
            "eligible": False,
            "exclusion_reason": None,
            "score": None,
            "score_amount": None,
            "score_turnover": None,
            "score_trend": None,
            "close": None,
            "amount_ratio_1d": None,
            "turnover_ma5": None,
            "ma10": None,
            "ma20": None,
            "quote_date": quote_date,
        }
        if code not in quoted or factor_row is None:
            record["exclusion_reason"] = "missing_trade_date"
            if latest_row:
                record["close"] = _number(latest_row.get("close"))
            records.append(record)
            continue
        record["close"] = _number(factor_row.get("close"))
        record["amount_ratio_1d"] = _number(factor_row.get("amount_ratio_1d"))
        record["turnover_ma5"] = _number(factor_row.get("turnover_ma5"))
        record["ma10"] = _number(factor_row.get("MA10"))
        record["ma20"] = _number(factor_row.get("MA20"))
        reason = _exclusion_reason(name, factor_row)
        if reason:
            record["exclusion_reason"] = reason
            records.append(record)
            continue
        record["eligible"] = True
        eligible_rows.append(record)
        records.append(record)

    if eligible_rows:
        scored = calculate_scores(pd.DataFrame([
            {
                "code": row["code"],
                "close": row["close"],
                "amount_ratio_1d": row["amount_ratio_1d"],
                "turnover_ma5": row["turnover_ma5"],
                "MA10": row["ma10"],
                "MA20": row["ma20"],
            }
            for row in eligible_rows
        ]))
        scored_map = {
            str(item["code"]).zfill(6): item
            for item in scored.to_dict("records")
        }
        for row in records:
            item = scored_map.get(row["code"])
            if not item:
                continue
            row["score"] = int(item["score"])
            row["score_amount"] = int(item["score_amount"])
            row["score_turnover"] = int(item["score_turnover"])
            row["score_trend"] = int(item["score_trend"])

    eligible_count = sum(1 for row in records if row["eligible"])
    qualified_90 = sum(1 for row in records if row["eligible"] and (row["score"] or 0) >= 90)
    coverage = {
        "pool_label": "按当前研究股票池回填" if backfill else "当前研究股票池",
        "pool_count": len(pool),
        "quoted_count": len(quoted),
        "eligible_count": eligible_count,
        "qualified_90_count": qualified_90,
        "stale_count": len(pool) - len(quoted),
        "trade_date": trade_date,
        "rule_version": RULE_VERSION,
        "note": BACKFILL_NOTE if backfill else POOL_NOTE,
        "backfill": bool(backfill),
        "as_of_rule": "最近行情日只取该交易日及以前的最后行情",
        "complete": len(quoted) == len(pool),
    }
    return {"rows": records, "coverage": coverage}


def list_scores(
    trade_date: Optional[str] = None,
    min_score: Optional[int] = None,
    limit: int = 100,
    offset: int = 0,
    eligible_only: bool = True,
    exclusion_reason: Optional[str] = None,
    db_file: Path = DB_FILE,
) -> Dict[str, Any]:
    initialize(db_file)
    current = current_snapshot(trade_date, db_file)
    if current is None:
        return _missing_snapshot(trade_date)
    if min_score is not None and not 0 <= int(min_score) <= 100:
        raise ValueError("min_score 必须在 0 到 100 之间")
    if limit < 1 or limit > 6000:
        raise ValueError("limit 必须在 1 到 6000 之间")
    if offset < 0:
        raise ValueError("offset 不能为负数")

    where = ["trade_date = ?", "rule_version = ?", "batch_id = ?"]
    params: List[Any] = [current["trade_date"], RULE_VERSION, current["batch_id"]]
    if exclusion_reason:
        where.append("exclusion_reason = ?")
        params.append(exclusion_reason)
    elif eligible_only:
        where.append("eligible = 1")
        where.append("score IS NOT NULL")
    if min_score is not None:
        where.append("score >= ?")
        params.append(int(min_score))
    clause = " AND ".join(where)
    ranked = (eligible_only and not exclusion_reason) or min_score is not None
    order = "score DESC, code ASC" if ranked else "code ASC"
    connection = connect(db_file)
    try:
        total = connection.execute(
            f"SELECT COUNT(*) FROM score_snapshot WHERE {clause}",
            params,
        ).fetchone()[0]
        items = rows(
            connection,
            f"""
            SELECT * FROM score_snapshot
            WHERE {clause}
            ORDER BY {order}
            LIMIT ? OFFSET ?
            """,
            [*params, int(limit), int(offset)],
        )
    finally:
        connection.close()
    coverage = json.loads(current["coverage_json"] or "{}")
    return {
        "status": "completed",
        "data_as_of": current["trade_date"],
        "rule_version": RULE_VERSION,
        "batch_id": current["batch_id"],
        "coverage": coverage,
        "min_score": min_score,
        "matched_count": int(total),
        "limit": int(limit),
        "offset": int(offset),
        "stocks": [_public_row(item) for item in items],
        **score_rule_fields(),
    }


def score_history(
    code: str,
    start: Optional[str] = None,
    end: Optional[str] = None,
    db_file: Path = DB_FILE,
) -> Dict[str, Any]:
    initialize(db_file)
    code = str(code).zfill(6)
    connection = connect(db_file)
    try:
        known = connection.execute(
            "SELECT 1 FROM score_snapshot WHERE code = ? LIMIT 1",
            (code,),
        ).fetchone()
        if not known:
            return {"status": "no_data", "code": code, "items": [], "message": "当前研究股票池没有这只股票的快照。"}
        where = [
            "s.code = ?",
            "s.rule_version = ?",
            "s.batch_id = c.batch_id",
        ]
        params: List[Any] = [code, RULE_VERSION]
        if start:
            where.append("s.trade_date >= ?")
            params.append(str(start)[:10])
        if end:
            where.append("s.trade_date <= ?")
            params.append(str(end)[:10])
        items = rows(
            connection,
            f"""
            SELECT s.*
            FROM score_snapshot s
            JOIN snapshot_current c
              ON s.trade_date = c.trade_date
             AND s.rule_version = c.rule_version
            WHERE {' AND '.join(where)}
            ORDER BY s.trade_date
            """,
            params,
        )
    finally:
        connection.close()
    return {
        "status": "completed" if items else "no_data",
        "code": code,
        "rule_version": RULE_VERSION,
        "items": [_public_row(item) for item in items],
    }


def snapshot_summary(
    trade_date: Optional[str] = None,
    db_file: Path = DB_FILE,
) -> Dict[str, Any]:
    initialize(db_file)
    current = current_snapshot(trade_date, db_file)
    if current is None:
        return _missing_snapshot(trade_date)
    coverage = json.loads(current["coverage_json"] or "{}")
    return {
        "status": "completed",
        "data_as_of": current["trade_date"],
        "rule_version": current["rule_version"],
        "batch_id": current["batch_id"],
        "published_at": current["published_at"],
        "coverage": coverage,
        "pool_label": coverage.get("pool_label") or "当前研究股票池",
        "pool_count": coverage.get("pool_count"),
        "quoted_count": coverage.get("quoted_count"),
        "eligible_count": coverage.get("eligible_count"),
        "qualified_90_count": coverage.get("qualified_90_count"),
        "stale_count": coverage.get("stale_count"),
        "note": coverage.get("note") or POOL_NOTE,
        **score_rule_fields(),
    }


def current_snapshot(
    trade_date: Optional[str] = None,
    db_file: Path = DB_FILE,
) -> Optional[Dict[str, Any]]:
    initialize(db_file)
    connection = connect(db_file)
    try:
        if trade_date:
            found = rows(
                connection,
                """
                SELECT b.*
                FROM snapshot_current c
                JOIN market_batch b ON b.batch_id = c.batch_id
                WHERE c.trade_date = ? AND c.rule_version = ? AND b.status = 'committed'
                """,
                (str(trade_date)[:10], RULE_VERSION),
            )
        else:
            found = rows(
                connection,
                """
                SELECT b.*
                FROM snapshot_current c
                JOIN market_batch b ON b.batch_id = c.batch_id
                WHERE c.rule_version = ? AND b.status = 'committed'
                ORDER BY c.trade_date DESC
                LIMIT 1
                """,
                (RULE_VERSION,),
            )
    finally:
        connection.close()
    return found[0] if found else None


def committed_batch(batch_id: str, db_file: Path = DB_FILE) -> Optional[Dict[str, Any]]:
    initialize(db_file)
    connection = connect(db_file)
    try:
        found = rows(
            connection,
            "SELECT * FROM market_batch WHERE batch_id = ? AND status = 'committed'",
            (batch_id,),
        )
        if not found:
            return None
        count = connection.execute(
            "SELECT COUNT(*) FROM score_snapshot WHERE batch_id = ?",
            (batch_id,),
        ).fetchone()[0]
    finally:
        connection.close()
    payload = found[0]
    payload["coverage"] = json.loads(payload.get("coverage_json") or "{}")
    payload["row_count"] = int(count)
    payload["status"] = "completed"
    return payload


def snapshot_row_count(db_file: Path = DB_FILE, batch_id: Optional[str] = None) -> int:
    initialize(db_file)
    connection = connect(db_file)
    try:
        if batch_id:
            return int(connection.execute(
                "SELECT COUNT(*) FROM score_snapshot WHERE batch_id = ?",
                (batch_id,),
            ).fetchone()[0])
        return int(connection.execute("SELECT COUNT(*) FROM score_snapshot").fetchone()[0])
    finally:
        connection.close()


def source_fingerprint(price_file: Path, factor_file: Path, trade_date: str) -> str:
    parts = [
        str(trade_date)[:10],
        RULE_VERSION,
        str(price_file.resolve()),
        str(price_file.stat().st_size),
        str(int(price_file.stat().st_mtime)),
        str(factor_file.resolve()),
        str(factor_file.stat().st_size),
        str(int(factor_file.stat().st_mtime)),
    ]
    return hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()


def _read_factor_slice(factor_file: Path, trade_date: str):
    day_factor: Dict[str, Dict[str, Any]] = {}
    latest_factor: Dict[str, Dict[str, Any]] = {}
    for chunk in pd.read_csv(
        factor_file,
        usecols=lambda name: name in FACTOR_COLUMNS,
        dtype={"code": str},
        chunksize=FACTOR_CHUNK,
    ):
        chunk["code"] = chunk["code"].astype(str).str.zfill(6)
        chunk["date"] = chunk["date"].astype(str).str[:10]
        chunk = chunk.loc[chunk["date"] <= trade_date]
        for item in chunk.to_dict("records"):
            code = item["code"]
            previous = latest_factor.get(code)
            if previous is None or str(item["date"]) >= str(previous["date"]):
                latest_factor[code] = item
            if item["date"] == trade_date:
                day_factor[code] = item
    return day_factor, latest_factor


def _read_names(basic_file: Path) -> Dict[str, str]:
    if not basic_file.exists():
        return {}
    basic = pd.read_csv(basic_file, dtype={"code": str})
    if "code" not in basic.columns or "name" not in basic.columns:
        return {}
    basic["code"] = basic["code"].astype(str).str.zfill(6)
    return {
        str(row["code"]): row["name"]
        for row in basic.to_dict("records")
    }


def _exclusion_reason(name: Any, factor_row: Dict[str, Any]) -> Optional[str]:
    text = str(name or "").upper().replace(" ", "")
    if "ST" in text:
        return "st"
    ma_missing = _missing(factor_row.get("MA10")) or _missing(factor_row.get("MA20"))
    other_missing = any(_missing(factor_row.get(field)) for field in ("close", "amount_ratio_1d", "turnover_ma5"))
    if ma_missing and not other_missing:
        return "ma_warmup"
    if ma_missing or other_missing:
        return "missing_score_fields"
    return None


def _missing(value: Any) -> bool:
    if value is None:
        return True
    try:
        return bool(pd.isna(value))
    except TypeError:
        return False


def _number(value: Any) -> Optional[float]:
    if _missing(value):
        return None
    return float(value)


def _public_row(item: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "code": item.get("code"),
        "name": item.get("name"),
        "trade_date": item.get("trade_date"),
        "quote_date": item.get("quote_date"),
        "eligible": bool(item.get("eligible")),
        "exclusion_reason": item.get("exclusion_reason"),
        "score": item.get("score"),
        "score_breakdown": {
            "amount": item.get("score_amount"),
            "turnover": item.get("score_turnover"),
            "trend": item.get("score_trend"),
        },
        "close": item.get("close"),
        "amount_ratio_1d": item.get("amount_ratio_1d"),
        "turnover_ma5": item.get("turnover_ma5"),
        "ma10": item.get("ma10"),
        "ma20": item.get("ma20"),
        "rule_version": item.get("rule_version"),
        "batch_id": item.get("batch_id"),
    }


def _missing_snapshot(trade_date: Optional[str]) -> Dict[str, Any]:
    day = str(trade_date)[:10] if trade_date else None
    return {
        "status": "no_snapshot",
        "data_as_of": day,
        "rule_version": RULE_VERSION,
        "batch_id": None,
        "stocks": [],
        "matched_count": 0,
        "message": "这一天还没有已提交的评分快照。" if day else "还没有已提交的评分快照。",
        "coverage": None,
    }
