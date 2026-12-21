"""从已提交快照提取历史信号，并计算信号后区间涨跌幅。只读本地 SQLite 和日线。"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import statistics
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

import pandas as pd

from services.market_calendar import beijing_stamp, horizon_window, previous_trading_day
from services.research_store import DB_FILE, connect, initialize, rows
from services.score_snapshot_service import RULE_VERSION


BASE_DIR = Path(__file__).resolve().parents[1]
PRICE_FILE = BASE_DIR / "data" / "stock_daily_price.csv"
CORPORATE_ACTION_FILE = BASE_DIR / "data" / "corporate_actions.csv"
HORIZONS = (1, 3, 5, 10, 20)
GROUPS = ("top10", "score90", "score100", "entered", "still", "left")
GROUP_LABELS = {
    "top10": "每日 Top 10",
    "score90": "恰好 90 分",
    "score100": "100 分",
    "entered": "新进入 90 分",
    "still": "仍在 90 分",
    "left": "离开 90 分",
}
REASON_LABELS = {
    "observation_incomplete": "观察期未结束",
    "missing_open": "T+1缺开盘价",
    "missing_close": "目标日缺收盘价",
    "corporate_action": "观察区间跨已知除权除息",
}
POOL_NOTE = (
    "当前研究股票池回填口径。历史 ST 和退市状态无法还原。"
    "信号后区间涨跌幅使用未复权价格，计算式为期末收盘价 / 起始开盘价 − 1。"
)
CORPORATE_ACTION_NOTE = (
    "本地没有完整的除权除息和送转资料，无法识别全部公司行为。"
    "未复权区间涨跌幅可能包含除权除息影响。已知跨除权除息的样本单列，不进入有效样本。"
)
METRIC_NAME = "信号后区间涨跌幅"


def ensure_signal_research(
    db_file: Path = DB_FILE,
    price_file: Path = PRICE_FILE,
    corporate_action_file: Path = CORPORATE_ACTION_FILE,
    force: bool = False,
) -> Dict[str, Any]:
    initialize(db_file)
    fingerprint = research_fingerprint(db_file, price_file, corporate_action_file)
    current = current_build(db_file)
    if not force and current and current.get("source_fingerprint") == fingerprint and current.get("status") == "committed":
        current["reused"] = True
        return current
    return build_signal_research(db_file, price_file, corporate_action_file, fingerprint)


def build_signal_research(
    db_file: Path = DB_FILE,
    price_file: Path = PRICE_FILE,
    corporate_action_file: Path = CORPORATE_ACTION_FILE,
    fingerprint: Optional[str] = None,
) -> Dict[str, Any]:
    initialize(db_file)
    fingerprint = fingerprint or research_fingerprint(db_file, price_file, corporate_action_file)
    prices, last_price_date = load_price_index(price_file)
    actions = load_corporate_actions(corporate_action_file)
    days = committed_days(db_file)
    created_at = beijing_stamp()
    build_id = f"{RULE_VERSION}-{fingerprint[:16]}"
    connection = connect(db_file)
    try:
        connection.isolation_level = None
        connection.execute("BEGIN IMMEDIATE")
        connection.execute("DELETE FROM signal_return")
        connection.execute("DELETE FROM signal_event")
        connection.execute("DELETE FROM signal_day")
        connection.execute("DELETE FROM signal_build")
        by_date = {item["trade_date"]: item for item in days}
        for day in days:
            _write_day_signals(connection, day, by_date)
        events = rows(connection, "SELECT * FROM signal_event")
        returns = []
        for event in events:
            for horizon in HORIZONS:
                returns.append(_return_row(event, horizon, prices, last_price_date, actions))
        connection.executemany(
            """
            INSERT INTO signal_return (
                trade_date, code, group_name, horizon, rule_version, batch_id,
                start_date, end_date, start_open, end_close, interval_return,
                status, exclusion_reason, corporate_action
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            returns,
        )
        connection.execute(
            """
            INSERT INTO signal_build (
                build_id, rule_version, source_fingerprint, price_fingerprint,
                status, created_at, note
            ) VALUES (?, ?, ?, ?, 'committed', ?, ?)
            """,
            (
                build_id, RULE_VERSION, fingerprint, _file_fingerprint(price_file),
                created_at, CORPORATE_ACTION_NOTE,
            ),
        )
        connection.execute("COMMIT")
    except Exception:
        try:
            connection.execute("ROLLBACK")
        except Exception:
            pass
        raise
    finally:
        connection.close()
    result = current_build(db_file) or {}
    result["reused"] = False
    return result


def research_fingerprint(
    db_file: Path = DB_FILE,
    price_file: Path = PRICE_FILE,
    corporate_action_file: Path = CORPORATE_ACTION_FILE,
) -> str:
    initialize(db_file)
    connection = connect(db_file)
    try:
        batches = rows(
            connection,
            """
            SELECT trade_date, batch_id
            FROM snapshot_current
            WHERE rule_version = ?
            ORDER BY trade_date
            """,
            (RULE_VERSION,),
        )
    finally:
        connection.close()
    payload = {
        "rule_version": RULE_VERSION,
        "horizons": list(HORIZONS),
        "groups": list(GROUPS),
        "batches": batches,
        "price": _file_fingerprint(price_file),
        "corporate_actions": _file_fingerprint(corporate_action_file) if corporate_action_file.exists() else None,
        "metric": METRIC_NAME,
    }
    return hashlib.sha256(json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()


def current_build(db_file: Path = DB_FILE) -> Optional[Dict[str, Any]]:
    initialize(db_file)
    connection = connect(db_file)
    try:
        found = rows(
            connection,
            "SELECT * FROM signal_build WHERE status = 'committed' ORDER BY created_at DESC LIMIT 1",
        )
    finally:
        connection.close()
    return found[0] if found else None


def signal_day_summary(
    trade_date: str,
    db_file: Path = DB_FILE,
    price_file: Path = PRICE_FILE,
    corporate_action_file: Path = CORPORATE_ACTION_FILE,
) -> Dict[str, Any]:
    ensure_signal_research(db_file, price_file, corporate_action_file)
    initialize(db_file)
    connection = connect(db_file)
    try:
        found = rows(
            connection,
            "SELECT * FROM signal_day WHERE trade_date = ? AND rule_version = ?",
            (str(trade_date)[:10], RULE_VERSION),
        )
        counts = rows(
            connection,
            """
            SELECT group_name, COUNT(*) AS n
            FROM signal_event
            WHERE trade_date = ? AND rule_version = ?
            GROUP BY group_name
            """,
            (str(trade_date)[:10], RULE_VERSION),
        )
    finally:
        connection.close()
    if not found:
        return {"status": "no_snapshot", "trade_date": str(trade_date)[:10], "message": "这一天还没有已提交的评分快照。"}
    day = found[0]
    group_counts = {name: 0 for name in GROUPS}
    for item in counts:
        group_counts[item["group_name"]] = int(item["n"])
    eligible = int(day["eligible_count"] or 0)
    qualified = int(day["qualified_90_count"] or 0)
    if eligible == 0:
        warmup = "当日无人可评分"
    elif qualified == 0:
        warmup = "有人可评分但无人达标"
    else:
        warmup = None
    return {
        "status": "completed",
        "trade_date": day["trade_date"],
        "batch_id": day["batch_id"],
        "rule_version": day["rule_version"],
        "pool_count": day["pool_count"],
        "eligible_count": eligible,
        "qualified_90_count": qualified,
        "scored_count": day["scored_count"],
        "comparable": bool(day["comparable"]),
        "previous_batch_id": day["previous_batch_id"],
        "group_counts": group_counts,
        "warmup_note": warmup,
        "pool_note": POOL_NOTE,
        "corporate_action_note": CORPORATE_ACTION_NOTE,
        "metric_name": METRIC_NAME,
    }


def signal_return_summary(
    group_name: str,
    horizon: int = 5,
    trade_date: Optional[str] = None,
    db_file: Path = DB_FILE,
    price_file: Path = PRICE_FILE,
    corporate_action_file: Path = CORPORATE_ACTION_FILE,
) -> Dict[str, Any]:
    if group_name not in GROUPS:
        raise ValueError("分组只能是 top10、score90、score100、entered、still 或 left")
    if int(horizon) not in HORIZONS:
        raise ValueError("期限只能是 1、3、5、10 或 20 个交易日")
    ensure_signal_research(db_file, price_file, corporate_action_file)
    samples = list_signal_samples(
        group_name, horizon, trade_date, db_file, include_excluded=True, price_file=price_file,
    )
    stats = _sample_stats(samples)
    day_info = signal_day_summary(trade_date, db_file, price_file, corporate_action_file) if trade_date else None
    return {
        "status": "completed",
        "metric_name": METRIC_NAME,
        "group_name": group_name,
        "group_label": GROUP_LABELS[group_name],
        "horizon": int(horizon),
        "trade_date": str(trade_date)[:10] if trade_date else None,
        "pool_note": POOL_NOTE,
        "corporate_action_note": CORPORATE_ACTION_NOTE,
        "day": day_info,
        **stats,
    }


def compare_entered_still(
    horizon: int = 5,
    trade_date: Optional[str] = None,
    db_file: Path = DB_FILE,
    price_file: Path = PRICE_FILE,
    corporate_action_file: Path = CORPORATE_ACTION_FILE,
) -> Dict[str, Any]:
    entered = signal_return_summary("entered", horizon, trade_date, db_file, price_file, corporate_action_file)
    still = signal_return_summary("still", horizon, trade_date, db_file, price_file, corporate_action_file)
    same_day = same_day_comparison(horizon, trade_date, db_file, price_file)
    return {
        "status": "completed",
        "metric_name": METRIC_NAME,
        "horizon": int(horizon),
        "trade_date": str(trade_date)[:10] if trade_date else None,
        "pool_note": POOL_NOTE,
        "corporate_action_note": CORPORATE_ACTION_NOTE,
        "entered": entered,
        "still": still,
        "same_day": same_day,
        "question": "V1 历史上新进入 90 分名单的股票，随后若干交易日表现如何？与同期仍在名单的股票相比，样本有多少，差异有多大？",
    }


def same_day_comparison(
    horizon: int = 5,
    trade_date: Optional[str] = None,
    db_file: Path = DB_FILE,
    price_file: Path = PRICE_FILE,
) -> Dict[str, Any]:
    entered = [item for item in list_signal_samples("entered", horizon, trade_date, db_file, price_file=price_file) if item["status"] == "valid"]
    still = [item for item in list_signal_samples("still", horizon, trade_date, db_file, price_file=price_file) if item["status"] == "valid"]
    entered_by_day = _mean_by_day(entered)
    still_by_day = _mean_by_day(still)
    common = sorted(set(entered_by_day) & set(still_by_day))
    entered_means = [entered_by_day[day] for day in common]
    still_means = [still_by_day[day] for day in common]
    diffs = [entered_by_day[day] - still_by_day[day] for day in common]
    return {
        "common_date_count": len(common),
        "common_dates": common,
        "entered_equal_weight_mean": _mean(entered_means),
        "still_equal_weight_mean": _mean(still_means),
        "entered_minus_still": _mean(diffs),
        "note": "只取两组当日均有有效样本的信号日，先算各组当天平均收益，再按日期等权汇总两者之差。",
    }


def list_signal_samples(
    group_name: str,
    horizon: int = 5,
    trade_date: Optional[str] = None,
    db_file: Path = DB_FILE,
    include_excluded: bool = True,
    price_file: Path = PRICE_FILE,
    corporate_action_file: Path = CORPORATE_ACTION_FILE,
) -> List[Dict[str, Any]]:
    ensure_signal_research(db_file, price_file, corporate_action_file)
    initialize(db_file)
    where = ["r.group_name = ?", "r.horizon = ?", "r.rule_version = ?"]
    params: List[Any] = [group_name, int(horizon), RULE_VERSION]
    if trade_date:
        where.append("r.trade_date = ?")
        params.append(str(trade_date)[:10])
    if not include_excluded:
        where.append("r.status = 'valid'")
    connection = connect(db_file)
    try:
        found = rows(
            connection,
            f"""
            SELECT r.*, e.name, e.score
            FROM signal_return r
            JOIN signal_event e
              ON e.trade_date = r.trade_date
             AND e.code = r.code
             AND e.group_name = r.group_name
             AND e.rule_version = r.rule_version
             AND e.batch_id = r.batch_id
            WHERE {' AND '.join(where)}
            ORDER BY r.trade_date, r.code
            """,
            params,
        )
    finally:
        connection.close()
    return [_public_sample(item) for item in found]


def export_signal_samples_csv(
    group_name: str,
    horizon: int = 5,
    trade_date: Optional[str] = None,
    db_file: Path = DB_FILE,
    price_file: Path = PRICE_FILE,
) -> str:
    ensure_signal_research(db_file, price_file)
    samples = list_signal_samples(group_name, horizon, trade_date, db_file, include_excluded=True, price_file=price_file)
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow([
        "信号日", "代码", "名称", "分组", "规则版本", "快照批次", "期限",
        "观察起始日", "观察结束日", "起始开盘价", "期末收盘价",
        METRIC_NAME, "状态", "排除原因", "公司行为",
    ])
    writer.writerow(["口径", POOL_NOTE, CORPORATE_ACTION_NOTE])
    for item in samples:
        writer.writerow([
            item["trade_date"], item["code"], item["name"], item["group_label"],
            item["rule_version"], item["batch_id"], item["horizon"],
            item["start_date"], item["end_date"], item["start_open"], item["end_close"],
            item["interval_return"], item["status"], item["exclusion_label"] or "",
            "是" if item["corporate_action"] else "否",
        ])
    return buffer.getvalue()


def list_signal_events(
    trade_date: str,
    group_name: Optional[str] = None,
    db_file: Path = DB_FILE,
    price_file: Path = PRICE_FILE,
) -> Dict[str, Any]:
    ensure_signal_research(db_file, price_file)
    summary = signal_day_summary(trade_date, db_file, price_file)
    if summary.get("status") != "completed":
        return summary
    initialize(db_file)
    where = ["trade_date = ?", "rule_version = ?"]
    params: List[Any] = [str(trade_date)[:10], RULE_VERSION]
    if group_name:
        if group_name not in GROUPS:
            raise ValueError("分组只能是 top10、score90、score100、entered、still 或 left")
        where.append("group_name = ?")
        params.append(group_name)
    connection = connect(db_file)
    try:
        found = rows(
            connection,
            f"""
            SELECT * FROM signal_event
            WHERE {' AND '.join(where)}
            ORDER BY group_name, score DESC, code
            """,
            params,
        )
    finally:
        connection.close()
    summary["events"] = found
    summary["event_count"] = len(found)
    return summary


def committed_days(db_file: Path = DB_FILE) -> List[Dict[str, Any]]:
    initialize(db_file)
    connection = connect(db_file)
    try:
        return rows(
            connection,
            """
            SELECT c.trade_date, c.batch_id, b.coverage_json, b.eligible_count,
                   b.qualified_90_count, b.scored_count, b.rule_version
            FROM snapshot_current c
            JOIN market_batch b ON b.batch_id = c.batch_id
            WHERE c.rule_version = ? AND b.status = 'committed'
            ORDER BY c.trade_date
            """,
            (RULE_VERSION,),
        )
    finally:
        connection.close()


def load_price_index(price_file: Path = PRICE_FILE) -> Tuple[Dict[Tuple[str, str], Tuple[Optional[float], Optional[float]]], Optional[str]]:
    prices: Dict[Tuple[str, str], Tuple[Optional[float], Optional[float]]] = {}
    last_date = None
    if not price_file.exists():
        return prices, last_date
    for chunk in pd.read_csv(
        price_file,
        usecols=["code", "date", "open", "close"],
        dtype={"code": str},
        chunksize=200_000,
    ):
        chunk["code"] = chunk["code"].astype(str).str.zfill(6)
        chunk["date"] = chunk["date"].astype(str).str[:10]
        for item in chunk.to_dict("records"):
            day = item["date"]
            prices[(item["code"], day)] = (_number(item.get("open")), _number(item.get("close")))
            if last_date is None or day > last_date:
                last_date = day
    return prices, last_date


def load_corporate_actions(path: Path = CORPORATE_ACTION_FILE) -> Dict[str, List[str]]:
    actions: Dict[str, List[str]] = {}
    if not path.exists():
        return actions
    frame = pd.read_csv(path, dtype={"code": str})
    if "code" not in frame.columns:
        return actions
    date_col = "ex_date" if "ex_date" in frame.columns else ("date" if "date" in frame.columns else None)
    if not date_col:
        return actions
    frame["code"] = frame["code"].astype(str).str.zfill(6)
    frame[date_col] = frame[date_col].astype(str).str[:10]
    for item in frame.to_dict("records"):
        actions.setdefault(item["code"], []).append(item[date_col])
    return actions


def _write_day_signals(connection, day: Dict[str, Any], by_date: Dict[str, Dict[str, Any]]) -> None:
    trade_date = day["trade_date"]
    batch_id = day["batch_id"]
    coverage = json.loads(day.get("coverage_json") or "{}")
    current_rows = _batch_rows(connection, batch_id)
    scored = [
        row for row in current_rows.values()
        if row.get("eligible") and row.get("score") is not None
    ]
    scored.sort(key=lambda item: (-int(item["score"]), item["code"]))
    events = []
    for row in scored[:10]:
        events.append(_event(trade_date, row, "top10", batch_id))
    for row in scored:
        if int(row["score"]) == 90:
            events.append(_event(trade_date, row, "score90", batch_id))
        if int(row["score"]) == 100:
            events.append(_event(trade_date, row, "score100", batch_id))
    previous_day = previous_trading_day(trade_date)
    previous = by_date.get(previous_day)
    comparable = 0
    previous_batch_id = None
    if previous and previous.get("rule_version") == RULE_VERSION:
        previous_coverage = json.loads(previous.get("coverage_json") or "{}")
        previous_rows = _batch_rows(connection, previous["batch_id"])
        if (
            previous.get("trade_date") == previous_day
            and coverage.get("pool_count") == previous_coverage.get("pool_count")
            and set(current_rows) == set(previous_rows)
        ):
            comparable = 1
            previous_batch_id = previous["batch_id"]
            now = {code for code, row in current_rows.items() if _qualified(row)}
            before = {code for code, row in previous_rows.items() if _qualified(row)}
            for code in sorted(now - before):
                events.append(_event(trade_date, current_rows[code], "entered", batch_id))
            for code in sorted(now & before):
                events.append(_event(trade_date, current_rows[code], "still", batch_id))
            for code in sorted(before - now):
                events.append(_event(trade_date, previous_rows[code], "left", batch_id))
    connection.execute(
        """
        INSERT INTO signal_day (
            trade_date, rule_version, batch_id, pool_count, eligible_count,
            qualified_90_count, scored_count, previous_batch_id, comparable
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            trade_date, RULE_VERSION, batch_id, coverage.get("pool_count"),
            day.get("eligible_count"), day.get("qualified_90_count"), day.get("scored_count"),
            previous_batch_id, comparable,
        ),
    )
    connection.executemany(
        """
        INSERT INTO signal_event (
            trade_date, code, group_name, rule_version, batch_id, name, score
        ) VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        events,
    )


def _return_row(event, horizon, prices, last_price_date, actions):
    start_date, end_date = horizon_window(event["trade_date"], horizon)
    start_open = None
    end_close = None
    interval_return = None
    status = "excluded"
    reason = None
    corporate = 0
    if last_price_date is None or start_date > last_price_date or end_date > last_price_date:
        reason = "observation_incomplete"
    else:
        start_bar = prices.get((event["code"], start_date))
        end_bar = prices.get((event["code"], end_date))
        start_open = None if not start_bar else start_bar[0]
        end_close = None if not end_bar else end_bar[1]
        if start_open is None or start_open <= 0:
            reason = "missing_open"
        elif end_close is None or end_close <= 0:
            reason = "missing_close"
        elif _spans_corporate_action(event["code"], start_date, end_date, actions):
            reason = "corporate_action"
            corporate = 1
        else:
            interval_return = end_close / start_open - 1
            status = "valid"
    return (
        event["trade_date"], event["code"], event["group_name"], horizon,
        event["rule_version"], event["batch_id"], start_date, end_date,
        start_open, end_close, interval_return, status, reason, corporate,
    )


def _spans_corporate_action(code: str, start_date: str, end_date: str, actions: Dict[str, List[str]]) -> bool:
    for day in actions.get(code) or []:
        if start_date <= day <= end_date:
            return True
    return False


def _sample_stats(samples: List[Dict[str, Any]]) -> Dict[str, Any]:
    valid = [item for item in samples if item["status"] == "valid"]
    excluded = [item for item in samples if item["status"] != "valid"]
    reasons: Dict[str, int] = {}
    for item in excluded:
        key = item.get("exclusion_reason") or "unknown"
        reasons[key] = reasons.get(key, 0) + 1
    values = [item["interval_return"] for item in valid]
    return {
        "signal_count": len(samples),
        "valid_count": len(valid),
        "excluded_count": len(excluded),
        "mean_return": _mean(values),
        "median_return": _median(values),
        "up_ratio": (sum(1 for value in values if value > 0) / len(values)) if values else None,
        "missing_reasons": [
            {"reason": key, "label": REASON_LABELS.get(key, key), "count": count}
            for key, count in sorted(reasons.items())
        ],
        "corporate_action_count": sum(1 for item in samples if item.get("corporate_action")),
    }


def _public_sample(item: Dict[str, Any]) -> Dict[str, Any]:
    reason = item.get("exclusion_reason")
    return {
        "trade_date": item["trade_date"],
        "code": item["code"],
        "name": item.get("name"),
        "score": item.get("score"),
        "group_name": item["group_name"],
        "group_label": GROUP_LABELS.get(item["group_name"], item["group_name"]),
        "rule_version": item["rule_version"],
        "batch_id": item["batch_id"],
        "horizon": item["horizon"],
        "start_date": item.get("start_date"),
        "end_date": item.get("end_date"),
        "start_open": item.get("start_open"),
        "end_close": item.get("end_close"),
        "interval_return": item.get("interval_return"),
        "status": item["status"],
        "exclusion_reason": reason,
        "exclusion_label": REASON_LABELS.get(reason) if reason else None,
        "corporate_action": bool(item.get("corporate_action")),
        "metric_name": METRIC_NAME,
    }


def _batch_rows(connection, batch_id: str) -> Dict[str, Dict[str, Any]]:
    found = rows(connection, "SELECT * FROM score_snapshot WHERE batch_id = ?", (batch_id,))
    return {item["code"]: item for item in found}


def _qualified(row: Dict[str, Any]) -> bool:
    return bool(row.get("eligible")) and row.get("score") is not None and int(row["score"]) >= 90


def _event(trade_date: str, row: Dict[str, Any], group_name: str, batch_id: str):
    return (
        trade_date, row["code"], group_name, RULE_VERSION, batch_id,
        row.get("name"), row.get("score"),
    )


def _mean_by_day(samples: Iterable[Dict[str, Any]]) -> Dict[str, float]:
    grouped: Dict[str, List[float]] = {}
    for item in samples:
        grouped.setdefault(item["trade_date"], []).append(item["interval_return"])
    return {day: statistics.mean(values) for day, values in grouped.items()}


def _mean(values: List[float]) -> Optional[float]:
    return statistics.mean(values) if values else None


def _median(values: List[float]) -> Optional[float]:
    return statistics.median(values) if values else None


def _file_fingerprint(path: Path) -> Optional[str]:
    if not path.exists():
        return None
    stat = path.stat()
    return f"{path.resolve()}|{stat.st_size}|{int(stat.st_mtime)}"


def _number(value: Any) -> Optional[float]:
    if value is None:
        return None
    try:
        if pd.isna(value):
            return None
    except TypeError:
        return None
    return float(value)
