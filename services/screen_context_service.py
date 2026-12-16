import re
from datetime import datetime, timedelta
from typing import Any, Callable, Dict, List, Optional

from services.event_classification_service import classify_event
from services.financial_period_service import (
    periodic_reports_from_records,
    refresh_newer_financials,
    report_period_from_title,
)
from tools.fundamental_tools import query_fundamentals


CONTEXT_LIMIT = 10
SUMMARY_FIELDS = ("roe", "revenue", "net_profit", "pe_ttm", "pb")
SNAPSHOT_FIELDS = (
    "industry",
    "report_period",
    "announcement_date",
    "gross_margin",
    "net_margin",
    "net_profit_growth",
    "liability_to_asset",
    "current_ratio",
    "cfo_to_revenue",
)
KEY_TITLE_MARKERS = ("减持股份结果", "发行股票预案")
MAX_FIGURE_DOCUMENTS = 6


def attach_screen_context(
    result: Dict[str, Any],
    as_of: Optional[str] = None,
    limit: int = CONTEXT_LIMIT,
    include_filings: bool = True,
    fundamental_query: Optional[Callable[..., Dict[str, Any]]] = None,
    announcement_fetcher: Optional[Callable[..., Dict[str, Any]]] = None,
    figure_reader: Optional[Callable[[str, str], Optional[str]]] = None,
    financial_refresher: Optional[Callable[..., Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """给筛选前几名补财务摘要和公告要点。不改分数，也不改名单。"""
    if result.get("status") != "completed":
        return result
    stocks = result.get("stocks") or []
    end = as_of or result.get("data_as_of")
    query = fundamental_query or _local_fundamentals
    fetch = announcement_fetcher or _fetch_announcements
    read_figures = figure_reader or _read_key_figures
    refresh = financial_refresher or refresh_newer_financials
    for stock in stocks[:limit]:
        before = stock.get("score")
        filings = None
        if include_filings:
            filings = _filing_highlights(
                str(stock.get("code") or ""),
                end,
                fetch,
                read_figures,
            )
            stock["filing_highlights"] = filings
        summary = _financial_summary(stock, end, query)
        documents = (filings or {}).get("periodic_reports") or []
        refreshed = refresh(str(stock.get("code") or ""), summary.get("report_period"), documents)
        if refreshed.get("status") == "updated":
            summary = _financial_summary(stock, end, query)
        summary["refresh_status"] = refreshed.get("status")
        if refreshed.get("message"):
            summary["refresh_message"] = refreshed.get("message")
        stock["financial_summary"] = summary
        if stock.get("score") != before:
            stock["score"] = before
    result["context_limit"] = min(limit, len(stocks))
    result["context_note"] = (
        f"这份名单最多{limit}只附带财务摘要和公告要点，不改变分数。"
        if include_filings
        else f"这份名单最多{limit}只附带财务摘要，不改变分数。"
    )
    return result


def reload_financial_summary(stock: Dict[str, Any], as_of: Optional[str]) -> Dict[str, Any]:
    """财务文件已经写入新报告期后，重新读取摘要。"""
    return _financial_summary(stock, as_of, _local_fundamentals)


def _local_fundamentals(stock: str, as_of: Optional[str]) -> Dict[str, Any]:
    return query_fundamentals(
        stock=stock,
        as_of=as_of,
        valuation_fetcher=lambda code, as_of=None: {"status": "no_data"},
    )


def _financial_summary(
    stock: Dict[str, Any],
    as_of: Optional[str],
    query: Callable[..., Dict[str, Any]],
) -> Dict[str, Any]:
    code = str(stock.get("code") or "")
    try:
        raw = query(code, as_of)
    except Exception as exc:
        raw = {"status": "no_data", "message": f"{type(exc).__name__}: {exc}"}
    if not isinstance(raw, dict):
        raw = {"status": "no_data", "message": "财务来源没有返回结构化结果"}
    snapshot = raw.get("snapshot") if isinstance(raw.get("snapshot"), dict) else {}
    summary: Dict[str, Any] = {
        "status": raw.get("status") or "no_data",
        "report_period": snapshot.get("report_period") or raw.get("report_date"),
        "announcement_date": snapshot.get("announcement_date"),
        "score_impact": "财务数字不参与量化总分",
    }
    for field in SUMMARY_FIELDS:
        summary[field] = raw.get(field)
    for field in SNAPSHOT_FIELDS:
        if field in ("report_period", "announcement_date"):
            continue
        summary[field] = snapshot.get(field)
    if summary["status"] == "no_data":
        summary["message"] = raw.get("message") or "本地没有该股票的财务摘要"
    return summary


def _filing_highlights(
    code: str,
    end: Optional[str],
    fetch: Callable[..., Dict[str, Any]],
    read_figures: Callable[[str, str], Optional[str]],
) -> Dict[str, Any]:
    payload: Dict[str, Any] = {
        "status": "no_data",
        "items": [],
        "score_impact": "公告要点不参与量化总分",
    }
    if not code or not end:
        payload["message"] = "没有股票代码或行情日期，未查公告"
        return payload
    try:
        end_day = datetime.strptime(str(end)[:10], "%Y-%m-%d").date()
    except ValueError:
        payload["message"] = "行情日期无法解析，未查公告"
        return payload
    start = (end_day - timedelta(days=89)).isoformat()
    end_text = end_day.isoformat()
    payload["start_date"] = start
    payload["end_date"] = end_text
    records: List[Dict[str, Any]] = []
    errors: List[str] = []
    records.extend(_safe_records(fetch, code, start, end_text, "", errors))
    long_start = (end_day - timedelta(days=180)).isoformat()
    for keyword, required in (("减持", "减持股份结果"), ("发行预案", "发行股票预案")):
        for record in _safe_records(fetch, code, long_start, end_text, keyword, errors):
            title = _clean_title(record.get("title"))
            if required in title:
                record["title"] = title
                records.append(record)
    payload["periodic_reports"] = periodic_reports_from_records(records)
    items = _select_highlights(records)
    figures_read = 0
    for item in items:
        title = item["title"]
        if figures_read >= MAX_FIGURE_DOCUMENTS or not _needs_body_figures(title, item.get("event_type")):
            continue
        url = item.get("source_url")
        if not url:
            continue
        try:
            figures = read_figures(item["event_type"], url)
        except Exception as exc:
            item["document_error"] = f"{type(exc).__name__}: {exc}"
            figures = None
        figures_read += 1
        if figures:
            item["key_figures"] = figures
    if items and errors:
        payload["status"] = "partial"
    elif items:
        payload["status"] = "completed" if not any(item.get("document_error") for item in items) else "partial"
    elif errors:
        payload["status"] = "failed"
        payload["message"] = "；".join(errors)
    else:
        payload["status"] = "no_data"
        payload["message"] = "这个窗口没有需要单列的公告"
    payload["items"] = items
    return payload


def _safe_records(fetch, code, start, end, keyword, errors) -> List[Dict[str, Any]]:
    try:
        fetched = fetch(code, start, end, keyword)
    except Exception as exc:
        errors.append(f"{type(exc).__name__}: {exc}")
        return []
    if not isinstance(fetched, dict):
        return []
    if fetched.get("status") not in (None, "completed"):
        errors.append(str(fetched.get("message") or fetched.get("status")))
    return [row for row in fetched.get("records") or [] if isinstance(row, dict)]


def _select_highlights(records: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    ranked = []
    seen = set()
    for record in records:
        title = _clean_title(record.get("title"))
        if not title:
            continue
        classified = classify_event(title)
        rank = _title_rank(title, classified["importance"])
        if rank >= 9:
            continue
        url = record.get("source_url")
        identity = url or (title, str(record.get("published_at") or "")[:10])
        if identity in seen:
            continue
        seen.add(identity)
        ranked.append((rank, str(record.get("published_at") or ""), {
            "title": title,
            "published_at": record.get("published_at"),
            "source_url": url,
            "event_type": classified["event_type"],
        }))
    ranked.sort(key=lambda item: item[1], reverse=True)
    ranked.sort(key=lambda item: item[0])
    return [item for _, _, item in ranked[:5]]


def _needs_body_figures(title: str, event_type: Optional[str]) -> bool:
    if any(word in title for word in ("法律意见", "财务顾问", "通知债权人", "提示性公告")):
        return False
    if any(marker in title for marker in KEY_TITLE_MARKERS):
        return True
    if "质押延期购回" in title or "获得政府补助" in title:
        return True
    if event_type == "repurchase" and "回购" in title:
        return True
    return report_period_from_title(title) is not None


def _title_rank(title: str, importance: str) -> int:
    if any(word in title for word in ("法律意见", "财务顾问", "通知债权人", "提示性公告")):
        return 9
    if "减持股份结果" in title:
        return 0
    if "发行股票预案" in title and "提示性公告" not in title:
        return 1
    if "回购注销" in title and "限制性股票" in title:
        return 2
    if "质押延期购回" in title:
        return 2
    if importance == "high":
        return 2
    if importance == "medium":
        return 3
    return 9


def _clean_title(value: Any) -> str:
    return re.sub(r"<[^>]+>", "", str(value or "")).strip()


def _fetch_announcements(code: str, start: str, end: str, keyword: str) -> Dict[str, Any]:
    from tools.announcement_tools import fetch_announcements

    return fetch_announcements(
        code,
        start,
        end,
        keyword=keyword,
        max_items=20,
    )


def _read_key_figures(event_type: str, url: str) -> Optional[str]:
    from tools.announcement_facts import extract_key_figures
    from tools.document_tools import extract_pdf_text, resolve_cninfo_pdf, temporary_pdf

    pdf_url = resolve_cninfo_pdf(url)
    with temporary_pdf(pdf_url, max_bytes=20 * 1024 * 1024) as path:
        text = extract_pdf_text(path)
    if not text:
        return None
    return extract_key_figures(event_type, text)
