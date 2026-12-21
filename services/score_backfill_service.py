"""按交易日回填历史评分快照。只使用本地已发布行情，最近行情日不超过目标日。"""
from __future__ import annotations

import bisect
import json
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from services.market_calendar import beijing_stamp, last_complete_session, trading_days_between
from services.research_store import DB_FILE
from services.score_snapshot_service import (
    BASIC_FILE,
    FACTOR_FILE,
    PRICE_FILE,
    RULE_VERSION,
    _read_names,
    assemble_snapshot_records,
    current_snapshot,
    generate_score_snapshot,
    load_snapshot_frames,
    snapshot_row_count,
    snapshot_summary,
    source_fingerprint,
)


BASE_DIR = Path(__file__).resolve().parents[1]
REPORT_FILE = BASE_DIR / "output" / "score_backfill_report.json"
PROTECTED_BATCH = "2026-12-18-v1-3943678f6f0e332a"
DEFAULT_START = "2026-01-05"


def backfill_score_snapshots(
    start: Optional[str] = None,
    end: Optional[str] = None,
    preview: bool = False,
    resume: bool = True,
    price_file: Path = PRICE_FILE,
    factor_file: Path = FACTOR_FILE,
    basic_file: Path = BASIC_FILE,
    db_file: Path = DB_FILE,
    report_file: Path = REPORT_FILE,
    protected_batch: str = PROTECTED_BATCH,
) -> Dict[str, Any]:
    start = str(start or DEFAULT_START)[:10]
    end = str(end or last_complete_session())[:10]
    if start > end:
        raise ValueError("开始日期不能晚于结束日期")

    price, factor = load_snapshot_frames(price_file, factor_file)
    names = _read_names(basic_file)
    index = index_history(price, factor)
    available = set(index["quote_dates"])
    days = trading_days_between(start, end)
    fingerprint_cache = {
        day: source_fingerprint(price_file, factor_file, day)
        for day in days
    }

    succeeded: List[Dict[str, Any]] = []
    skipped: List[Dict[str, Any]] = []
    failed: List[Dict[str, Any]] = []
    preview_rows: List[Dict[str, Any]] = []

    for day in days:
        current = current_snapshot(day, db_file)
        if current and current.get("batch_id"):
            reason = "已有已提交快照，保留既有批次"
            if current["batch_id"] == protected_batch:
                reason = "正式批次保留为核对基线，本轮跳过"
            skipped.append({
                "trade_date": day,
                "batch_id": current["batch_id"],
                "reason": reason,
            })
            continue
        if day not in available:
            skipped.append({
                "trade_date": day,
                "batch_id": None,
                "reason": "本地行情没有这一交易日",
            })
            continue
        try:
            payload = snapshot_payload_as_of(day, index, names, backfill=True)
        except Exception as exc:
            failed.append({"trade_date": day, "reason": f"{type(exc).__name__}: {exc}"})
            continue
        coverage = payload["coverage"]
        preview_rows.append({
            "trade_date": day,
            "pool_count": coverage["pool_count"],
            "quoted_count": coverage["quoted_count"],
            "eligible_count": coverage["eligible_count"],
            "qualified_90_count": coverage["qualified_90_count"],
            "stale_count": coverage["stale_count"],
        })
        if preview:
            continue
        try:
            fingerprint = fingerprint_cache[day]
            batch_id = f"{day}-{RULE_VERSION}-{fingerprint[:16]}"
            result = generate_score_snapshot(
                day,
                price_file=price_file,
                factor_file=factor_file,
                basic_file=basic_file,
                db_file=db_file,
                backfill=True,
                skip_existing_date=True,
                payload=payload,
            )
            succeeded.append({
                "trade_date": day,
                "batch_id": result.get("batch_id") or batch_id,
                "row_count": result.get("row_count"),
                "qualified_90_count": coverage["qualified_90_count"],
                "reused": bool(result.get("reused")),
            })
        except Exception as exc:
            failed.append({"trade_date": day, "reason": f"{type(exc).__name__}: {exc}"})
            if not resume:
                break

    report = {
        "generated_at": beijing_stamp(),
        "preview": preview,
        "start": start,
        "end": end,
        "coverage_start": succeeded[0]["trade_date"] if succeeded else (skipped[0]["trade_date"] if skipped else None),
        "coverage_end": (succeeded[-1]["trade_date"] if succeeded else None) or (skipped[-1]["trade_date"] if skipped else None),
        "pool_label": "按当前研究股票池回填",
        "as_of_rule": "最近行情日只取该交易日及以前的最后行情",
        "protected_batch": protected_batch,
        "succeeded": succeeded,
        "skipped": skipped,
        "failed": failed,
        "preview_days": preview_rows if preview else [],
        "snapshot_row_count": None if preview else snapshot_row_count(db_file),
        "resume": resume,
    }
    if not preview:
        report_file.parent.mkdir(parents=True, exist_ok=True)
        report_file.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report


def index_history(price, factor) -> Dict[str, Any]:
    codes = sorted(price["code"].unique()) if not price.empty else []
    quote_dates = sorted(price["date"].unique()) if not price.empty else []
    price_dates: Dict[str, Tuple[str, ...]] = {}
    if not price.empty:
        for code, group in price.groupby("code", sort=False):
            price_dates[str(code)] = tuple(sorted(set(group["date"].astype(str))))
    factor_rows: Dict[str, List[Dict[str, Any]]] = {}
    factor_dates: Dict[str, Tuple[str, ...]] = {}
    if not factor.empty:
        ordered = factor.sort_values(["code", "date"])
        for code, group in ordered.groupby("code", sort=False):
            records = group.to_dict("records")
            factor_rows[str(code)] = records
            factor_dates[str(code)] = tuple(str(item["date"]) for item in records)
    return {
        "codes": codes,
        "quote_dates": quote_dates,
        "price_dates": price_dates,
        "factor_rows": factor_rows,
        "factor_dates": factor_dates,
    }


def snapshot_payload_as_of(
    trade_date: str,
    index: Dict[str, Any],
    names: Dict[str, str],
    backfill: bool = True,
) -> Dict[str, Any]:
    pool = list(index["codes"])
    quoted = set()
    latest_price: Dict[str, str] = {}
    day_factor: Dict[str, Dict[str, Any]] = {}
    latest_factor: Dict[str, Dict[str, Any]] = {}
    for code in pool:
        dates = index["price_dates"].get(code) or ()
        position = bisect.bisect_right(dates, trade_date) - 1
        if position >= 0:
            latest_price[code] = dates[position]
            if dates[position] == trade_date:
                quoted.add(code)
        factor_dates = index["factor_dates"].get(code) or ()
        factor_rows = index["factor_rows"].get(code) or []
        factor_pos = bisect.bisect_right(factor_dates, trade_date) - 1
        if factor_pos >= 0:
            latest_factor[code] = factor_rows[factor_pos]
            if factor_dates[factor_pos] == trade_date:
                day_factor[code] = factor_rows[factor_pos]
    return assemble_snapshot_records(
        trade_date, pool, quoted, latest_price, day_factor, latest_factor, names, backfill,
    )


def verify_day_pair(current_date: str, db_file: Path = DB_FILE) -> Dict[str, Any]:
    from services.market_calendar import previous_trading_day
    from services.score_change_service import compare_score_lists

    previous_date = previous_trading_day(current_date)
    compared = compare_score_lists(current_date, db_file=db_file)
    current = snapshot_summary(current_date, db_file=db_file)
    previous = snapshot_summary(previous_date, db_file=db_file)
    entered = compared.get("entered_count")
    still = compared.get("still_count")
    left = compared.get("left_count")
    current_ok = (
        compared.get("comparable")
        and current.get("qualified_90_count") == (entered or 0) + (still or 0)
    )
    previous_ok = (
        compared.get("comparable")
        and previous.get("qualified_90_count") == (left or 0) + (still or 0)
    )
    return {
        "current_date": current_date,
        "previous_date": previous_date,
        "comparable": compared.get("comparable"),
        "current_qualified": current.get("qualified_90_count"),
        "previous_qualified": previous.get("qualified_90_count"),
        "entered_count": entered,
        "still_count": still,
        "left_count": left,
        "current_batch_id": compared.get("current_batch_id"),
        "previous_batch_id": compared.get("previous_batch_id"),
        "current_equation_ok": current_ok,
        "previous_equation_ok": previous_ok,
        "message": compared.get("message"),
    }
