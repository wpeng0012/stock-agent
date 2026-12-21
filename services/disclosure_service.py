"""按股票、报告期和报告类型核对披露日期。数字版本对不上时不把现有财务值标成当时可见。"""
from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional

from services.financial_period_service import report_period_from_title
from services.market_calendar import is_trading_day, next_trading_day
from services.research_last_good import load_last_good
from services.research_store import DB_FILE, connect, initialize, rows


CORRECTION_WORDS = ("更正", "修订", "更新后")
SEARCHES = (
    ("年度报告", "2023-01-01"),
    ("半年度报告", "2023-01-01"),
    ("季度报告", "2023-01-01"),
)
UNVERIFIED = "没有读到该次披露的营业收入和归母净利润，不能把现有财务值标成当时可见"
CORRECTED_ONLY = "只有更正后的财务值，不能配上首次披露日期"
SAME_DAY = "当日披露，收盘时是否可见待确认"


def classify_filing(record: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """从公告标题得到报告期、类型和首次/更正。摘要、预告、快报不收。"""
    title = _clean_title(record.get("title"))
    if not title or any(word in title for word in ("延期", "问询", "回复", "提示性", "英文版", "监事会", "意见", "说明会", "更正公告")):
        return None
    period = report_period_from_title(title)
    if period is None and any(word in title for word in CORRECTION_WORDS):
        period = report_period_from_title(
            title.replace("更正", "").replace("修订", "").replace("更新后", "")
        )
    if period is None:
        return None
    if period.endswith("-12-31"):
        report_type = "annual"
    elif period.endswith("-06-30"):
        report_type = "semiannual"
    else:
        report_type = "quarterly"
    published = str(record.get("published_at") or "")[:10]
    if len(published) != 10:
        return None
    return {
        "code": str(record.get("stock_code") or record.get("code") or "").zfill(6),
        "report_period": period,
        "report_type": report_type,
        "version_kind": "correction" if any(word in title for word in CORRECTION_WORDS) else "first",
        "title": title,
        "published_at": published,
        "source_name": record.get("source_name") or "本地缓存",
        "source_url": record.get("source_url") or "",
        "revenue": _number(record.get("revenue")),
        "net_profit": _number(record.get("net_profit")),
        "origin": record.get("origin") or "cache",
    }


def adoption_day(published_at: str) -> str:
    """只有公告日期时，交易日当天收盘仍待确认，下一交易日起采用。休市日发布则从随后第一个交易日起采用。"""
    day = str(published_at)[:10]
    if is_trading_day(day):
        return next_trading_day(day)
    current = day
    while True:
        current = next_trading_day(current)
        if current > day:
            return current


def filing_adopted(filing: Dict[str, Any], as_of: str) -> str:
    published = str(filing.get("published_at") or "")[:10]
    if len(published) != 10 or published > as_of:
        return "future"
    if as_of < adoption_day(published):
        return "pending"
    return "adopted"


def visible_financial_period(
    period: str,
    filings: Iterable[Dict[str, Any]],
    as_of: str,
    revenue: Optional[float] = None,
    net_profit: Optional[float] = None,
) -> Dict[str, Any]:
    """按所选日期选择当时已采用、且数字能与原文对应的版本。"""
    matched = [
        item for item in filings
        if item.get("report_period") == period and item.get("source_url") and _usable_filing(item)
    ]
    title = f"{period}{'年报' if period.endswith('-12-31') else '最新'}"
    if not matched:
        return {
            "visible": False,
            "gap": f"{title}未找到对应公告。",
            "filings": [],
        }
    pending = [item for item in matched if filing_adopted(item, as_of) == "pending"]
    adopted = [item for item in matched if filing_adopted(item, as_of) == "adopted"]
    if not adopted:
        target = pending[-1] if pending else matched[0]
        if pending:
            gap = f"{title}{SAME_DAY}。{_link_text(target)}"
        else:
            gap = f"{title}在 {as_of} 尚未披露。"
        return {"visible": False, "gap": gap, "filings": matched, "pending": pending}
    first = sorted(
        (item for item in adopted if item.get("version_kind") == "first"),
        key=lambda item: item["published_at"],
    )
    corrections = sorted(
        (item for item in adopted if item.get("version_kind") == "correction"),
        key=lambda item: item["published_at"],
    )
    latest_correction = corrections[-1] if corrections else None
    earliest = first[0] if first else None
    chosen = None
    if latest_correction and _has_confirmed(latest_correction):
        chosen = latest_correction
    elif earliest and _has_confirmed(earliest) and not corrections:
        chosen = earliest
    elif earliest and _has_confirmed(earliest) and latest_correction and not _has_confirmed(latest_correction):
        chosen = None
    elif latest_correction and _matches(latest_correction, revenue, net_profit):
        chosen = latest_correction
    elif earliest and _matches(earliest, revenue, net_profit) and not corrections:
        chosen = earliest
    if chosen is not None:
        payload = {
            "visible": True,
            "filing": chosen,
            "filings": matched,
            "gap": None,
            "pending": pending,
        }
        if pending:
            payload["pending_note"] = f"{pending[-1].get('title')}（{pending[-1].get('published_at')}）{SAME_DAY}"
        return payload
    target = latest_correction or earliest or adopted[-1]
    if corrections and not _has_confirmed(earliest) and not _has_figures(earliest):
        gap = f"{title}{CORRECTED_ONLY}。{_link_text(target)}"
    else:
        gap = f"{title}已匹配公告，但{UNVERIFIED}。{_link_text(target)}"
    if pending:
        gap = f"{gap} {pending[-1].get('title')}（{pending[-1].get('published_at')}）{SAME_DAY}。"
    return {"visible": False, "gap": gap, "filings": matched, "pending": pending}


def check_disclosures(
    codes: Iterable[str],
    end_date: str = "2026-12-18",
    fetcher: Optional[Callable[..., Dict[str, Any]]] = None,
    db_file: Path = DB_FILE,
    cache_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """先读本地公告缓存，再按关键词向巨潮核对。只保存能对应到报告期的正式报告。"""
    fetch = fetcher or _cninfo
    initialize(db_file)
    saved = 0
    checked_periods = set()
    errors: List[str] = []
    for raw in codes:
        code = str(raw).zfill(6)
        records = _cached_records(code, cache_dir)
        for keyword, start in SEARCHES:
            try:
                payload = fetch(code, start, end_date, keyword)
            except Exception as exc:
                errors.append(f"{code} {keyword}：{type(exc).__name__}: {exc}")
                continue
            if payload.get("status") not in {None, "completed"}:
                errors.append(f"{code} {keyword}：{payload.get('error') or payload.get('status')}")
            for record in payload.get("records") or []:
                record["origin"] = "cninfo"
                records.append(record)
        for record in records:
            filing = classify_filing(record)
            if filing is None or not filing["source_url"]:
                continue
            filing["code"] = code
            _save_filing(filing, db_file)
            saved += 1
            checked_periods.add((code, filing["report_period"], filing["report_type"]))
    annuals = [item for item in checked_periods if item[2] == "annual"]
    return {
        "codes": [str(code).zfill(6) for code in codes],
        "saved_filings": saved,
        "checked_periods": len(checked_periods),
        "annual_filings": len(annuals),
        "number_versions_confirmed": _confirmed_count(db_file, codes),
        "errors": errors,
        "note": "现有财务摘要没有逐份对应到首次披露或更正公告中的数字版本时，只保留公告链接，不展示为当时可见。",
    }


def list_disclosures(code: str, db_file: Path = DB_FILE) -> List[Dict[str, Any]]:
    initialize(db_file)
    connection = connect(db_file)
    try:
        filings = rows(
            connection,
            """
            SELECT * FROM filing_disclosure
            WHERE code = ?
            ORDER BY report_period, published_at, source_url
            """,
            (str(code).zfill(6),),
        )
    finally:
        connection.close()
    from services.filing_extract_service import attach_figures

    return attach_figures(filings, db_file)


def disclosure_report(codes: Iterable[str], db_file: Path = DB_FILE) -> Dict[str, Any]:
    initialize(db_file)
    connection = connect(db_file)
    try:
        found = []
        for raw in codes:
            found.extend(rows(
                connection,
                "SELECT * FROM filing_disclosure WHERE code = ? ORDER BY report_period, published_at",
                (str(raw).zfill(6),),
            ))
    finally:
        connection.close()
    annuals = [item for item in found if item["report_type"] == "annual"]
    confirmed = [item for item in found if item.get("revenue") is not None and item.get("net_profit") is not None]
    return {
        "filings": found,
        "filing_count": len(found),
        "annual_count": len(annuals),
        "number_versions_confirmed": len(confirmed),
        "number_versions_missing": len(found) - len(confirmed),
    }


def _cached_records(code: str, cache_dir: Optional[Path]) -> List[Dict[str, Any]]:
    saved = load_last_good(code, cache_dir)
    records = []
    for record in (saved or {}).get("records") or []:
        item = dict(record)
        item["origin"] = "cache"
        item["stock_code"] = code
        records.append(item)
    return records


def _save_filing(filing: Dict[str, Any], db_file: Path) -> None:
    connection = connect(db_file)
    try:
        connection.execute(
            """
            INSERT INTO filing_disclosure (
                code, report_period, report_type, version_kind, title, published_at,
                source_name, source_url, revenue, net_profit, origin, checked_at, note
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(code, report_period, source_url) DO UPDATE SET
                report_type = excluded.report_type,
                version_kind = excluded.version_kind,
                title = excluded.title,
                published_at = excluded.published_at,
                source_name = excluded.source_name,
                revenue = COALESCE(excluded.revenue, filing_disclosure.revenue),
                net_profit = COALESCE(excluded.net_profit, filing_disclosure.net_profit),
                origin = excluded.origin,
                checked_at = excluded.checked_at
            """,
            (
                filing["code"], filing["report_period"], filing["report_type"], filing["version_kind"],
                filing["title"], filing["published_at"], filing.get("source_name"), filing["source_url"],
                filing.get("revenue"), filing.get("net_profit"), filing.get("origin") or "cninfo",
                datetime.now().isoformat(timespec="seconds"), filing.get("note"),
            ),
        )
        connection.commit()
    finally:
        connection.close()


def _confirmed_count(db_file: Path, codes: Iterable[str]) -> int:
    return disclosure_report(codes, db_file)["number_versions_confirmed"]


def _cninfo(code: str, start: str, end: str, keyword: str) -> Dict[str, Any]:
    from tools.announcement_tools import fetch_announcements

    return fetch_announcements(
        stock_code=code,
        start_date=start,
        end_date=end,
        keyword=keyword,
        max_items=80,
        timeout_seconds=25,
    )


def _matches(filing: Optional[Dict[str, Any]], revenue: Optional[float], net_profit: Optional[float]) -> bool:
    if filing is None or revenue is None or net_profit is None:
        return False
    return _close(filing.get("revenue"), revenue) and _close(filing.get("net_profit"), net_profit)


def _has_figures(filing: Optional[Dict[str, Any]]) -> bool:
    return bool(filing) and filing.get("revenue") is not None and filing.get("net_profit") is not None


def _has_confirmed(filing: Optional[Dict[str, Any]]) -> bool:
    if not filing:
        return False
    figures = filing.get("figures") or []
    if any(item.get("yuan_value") is not None for item in figures):
        return True
    return filing.get("revenue") is not None or filing.get("net_profit") is not None


def _usable_filing(filing: Dict[str, Any]) -> bool:
    title = str(filing.get("title") or "")
    return not any(word in title for word in ("监事会", "意见", "摘要", "英文版", "说明会", "更正公告"))


def _close(left: Any, right: Any) -> bool:
    if left is None or right is None:
        return False
    return abs(float(left) - float(right)) <= 1.0


def _link_text(filing: Dict[str, Any]) -> str:
    return f"{filing.get('title')}（{filing.get('published_at')}）{filing.get('source_url')}"


def _clean_title(value: Any) -> str:
    return re.sub(r"\s+", "", re.sub(r"<[^>]+>", "", str(value or "")))


def _number(value: Any) -> Optional[float]:
    if value is None or value == "":
        return None
    try:
        return float(str(value).replace(",", ""))
    except (TypeError, ValueError):
        return None
