"""按已保存公告和原文核对结果，汇总 Top 10 覆盖。"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List

from services.disclosure_service import list_disclosures
from services.filing_extract_service import _missing_annuals, _usable, list_figures, list_read_attempts
from services.research_store import DB_FILE, connect, initialize, rows
from services.score_snapshot_service import RULE_VERSION


def filing_coverage(trade_date: str = "2026-12-18", db_file: Path = DB_FILE) -> Dict[str, Any]:
    day = str(trade_date)[:10]
    initialize(db_file)
    connection = connect(db_file)
    try:
        events = rows(
            connection,
            """
            SELECT code, name, score FROM signal_event
            WHERE trade_date = ? AND group_name = 'top10' AND rule_version = ?
            ORDER BY score DESC, code
            """,
            (day, RULE_VERSION),
        )
    finally:
        connection.close()
    stocks = [_stock_coverage(item, db_file) for item in events]
    return {
        "status": "completed" if stocks else "no_data",
        "trade_date": day,
        "stock_count": len(stocks),
        "stocks": stocks,
        "message": None if stocks else "这一天还没有 Top 10 名单。",
    }


def _stock_coverage(event: Dict[str, Any], db_file: Path) -> Dict[str, Any]:
    code = str(event["code"]).zfill(6)
    filings = [item for item in list_disclosures(code, db_file) if _usable(item)]
    attempts = {
        (item["report_period"], item["source_url"]): item
        for item in list_read_attempts([code], db_file)
    }
    figures = list_figures(code, db_file)
    grouped: Dict[str, List[Dict[str, Any]]] = {}
    for item in figures:
        grouped.setdefault(item["source_url"], []).append(item)
    missing = _missing_annuals(code, filings)
    versions = []
    both = 0
    one = 0
    failed = 0
    unread = 0
    reasons = []
    for filing in filings:
        key = (filing["report_period"], filing["source_url"])
        attempt = attempts.get(key)
        items = grouped.get(filing["source_url"], [])
        metrics = sorted({item["metric"] for item in items if item.get("yuan_value") is not None})
        status = "unread"
        reason = None
        if attempt:
            status = attempt.get("status") or "failed"
            reason = attempt.get("failure_reason")
        if len(metrics) == 2:
            both += 1
            status = "both"
        elif len(metrics) == 1:
            one += 1
            status = "one"
            reason = reason or ("仅确认营业收入" if metrics == ["revenue"] else "仅确认归母净利润")
        elif attempt and attempt.get("status") == "failed":
            failed += 1
            status = "failed"
        elif not attempt:
            unread += 1
        if reason:
            reasons.append(f"{filing['report_period']} {filing.get('title')}：{reason}")
        versions.append({
            "report_period": filing["report_period"],
            "title": filing.get("title"),
            "published_at": filing.get("published_at"),
            "version_kind": filing.get("version_kind"),
            "source_url": filing.get("source_url"),
            "status": status,
            "metrics": metrics,
            "failure_reason": reason,
            "figures": items,
        })
    for item in missing:
        reasons.append(f"{item['report_period']}：{item['reason']}")
    periods = sorted({item["report_period"] for item in filings} | {item["report_period"] for item in missing})
    return {
        "code": code,
        "name": event.get("name"),
        "score": event.get("score"),
        "expected_periods": periods,
        "period_count": len(periods),
        "pdf_version_count": len(filings),
        "both_confirmed": both,
        "one_confirmed": one,
        "missing_announcements": missing,
        "failed_versions": failed,
        "unread_versions": unread,
        "failure_reasons": reasons,
        "versions": versions,
        "original_confirmations": len({
            (item["report_period"], item["source_url"], item["metric"])
            for item in figures
            if item.get("yuan_value") is not None
        }),
    }
