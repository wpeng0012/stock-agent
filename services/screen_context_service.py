import re
from datetime import datetime, timedelta
from typing import Any, Callable, Dict, List, Optional

from services.event_classification_service import classify_event
from services.financial_compare import financial_highlights
from services.financial_period_service import (
    periodic_reports_from_records,
    refresh_newer_financials,
    report_period_from_title,
)
from tools.fundamental_tools import query_fundamentals


CONTEXT_LIMIT = 10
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
    financial_compare: Optional[Callable[..., Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """给筛选前几名补财务摘要和公告要点。不改分数，也不改名单。"""
    if result.get("status") != "completed":
        return result
    stocks = result.get("stocks") or []
    end = as_of or result.get("data_as_of")
    query = fundamental_query or _local_fundamentals
    compare = financial_compare or financial_highlights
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
        local = _local_period(stock, end, query)
        summary = _financial_summary(stock, end, compare, local)
        documents = (filings or {}).get("periodic_reports") or []
        refreshed = refresh(str(stock.get("code") or ""), local.get("report_period"), documents)
        if refreshed.get("status") == "updated":
            local = _local_period(stock, end, query)
            summary = _financial_summary(stock, end, compare, local)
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
    local = _local_period(stock, as_of, _local_fundamentals)
    return _financial_summary(stock, as_of, financial_highlights, local)


def _local_fundamentals(stock: str, as_of: Optional[str]) -> Dict[str, Any]:
    return query_fundamentals(
        stock=stock,
        as_of=as_of,
        valuation_fetcher=lambda code, as_of=None: {"status": "no_data"},
    )


def _local_period(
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
    return {
        "report_period": snapshot.get("report_period") or raw.get("report_date"),
        "announcement_date": snapshot.get("announcement_date"),
    }


def _financial_summary(
    stock: Dict[str, Any],
    as_of: Optional[str],
    compare: Callable[..., Dict[str, Any]],
    local: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    code = str(stock.get("code") or "")
    try:
        comparison = compare(code, as_of=as_of)
    except TypeError:
        comparison = compare(code)
    except Exception as exc:
        comparison = {
            "status": "failed",
            "message": f"{type(exc).__name__}: {exc}",
            "periods": [],
            "gaps": [],
        }
    if not isinstance(comparison, dict):
        comparison = {"status": "no_data", "message": "财务来源没有返回结构化结果", "periods": [], "gaps": []}
    periods = list(comparison.get("periods") or [])
    latest = periods[-1] if periods else {}
    local = local or {}
    summary: Dict[str, Any] = {
        "status": comparison.get("status") or "no_data",
        "report_period": latest.get("report_period") or local.get("report_period"),
        "announcement_date": latest.get("announcement_date") or local.get("announcement_date"),
        "periods": periods,
        "gaps": list(comparison.get("gaps") or []),
        "comparison": comparison,
        "score_impact": "财务数字不参与量化总分",
    }
    if summary["status"] in {"no_data", "failed"}:
        summary["message"] = comparison.get("message") or "近3年财务没有取到。"
    elif comparison.get("message"):
        summary["message"] = comparison.get("message")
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
