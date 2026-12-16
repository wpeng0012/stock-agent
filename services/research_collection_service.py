import json
from datetime import date, datetime, timedelta
from typing import Any, Dict, Iterable, Optional

from services.research_cache_service import load_cache, save_cache
from tools.announcement_tools import fetch_announcements
from tools.event_tools import fetch_unlock_events
from tools.investor_qa_tools import fetch_investor_qa
from tools.news_tools import fetch_stock_news, search_news_tavily
from tools.research_common import normalize_date, normalize_stock_code


ALLOWED_SCOPES = {"announcements", "events", "investor_qa", "news"}
# 截止日当天不算在这 89 天里，跨度不超过采集上限 90 天。
RESEARCH_LOOKBACK_DAYS = 89


def default_research_start(end_date: str) -> str:
    """没写开始日时，从截止日往前 89 天。个股报告和研究工具用同一个窗口。"""
    end = datetime.strptime(end_date, "%Y-%m-%d").date()
    return (end - timedelta(days=RESEARCH_LOOKBACK_DAYS)).isoformat()


def _overall_source_status(sources: Dict[str, Any]) -> str:
    """约定不调用的来源不把整次采集标成 partial。其余来源仍要全部完成。"""
    statuses = [
        item.get("status")
        for item in sources.values()
        if isinstance(item, dict) and item.get("status") != "unavailable"
    ]
    if not statuses:
        return "no_data"
    completed = sum(status == "completed" for status in statuses)
    if completed == len(statuses):
        return "completed"
    if completed:
        return "partial"
    return "failed"


def _fetch_with_retry(fetcher, *args):
    """公告、解禁和个股新闻超时后再试一次。上证e互动不在这里重试。"""
    result = fetcher(*args)
    if result.get("status") != "timeout":
        return result
    result = dict(fetcher(*args))
    result["retried"] = True
    return result


def collect_research_sources(
    stock_code: str,
    stock_name: Optional[str] = None,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    scopes: Iterable[str] = ALLOWED_SCOPES,
    use_cache: bool = True,
    cache_ttl_seconds: int = 6 * 60 * 60,
) -> Dict[str, Any]:
    code = normalize_stock_code(stock_code)
    end = normalize_date(end_date, "end_date") or date.today().isoformat()
    start = normalize_date(start_date, "start_date") or default_research_start(end)
    if start > end:
        raise ValueError("start_date不能晚于end_date")
    if (datetime.strptime(end, "%Y-%m-%d") - datetime.strptime(start, "%Y-%m-%d")).days > 90:
        raise ValueError("单次研究时间范围不能超过90天")
    selected = list(dict.fromkeys(scopes))
    unknown = sorted(set(selected) - ALLOWED_SCOPES)
    if unknown:
        raise ValueError(f"不支持的研究范围：{unknown}")

    cache_key = json.dumps(
        {"schema": 4, "code": code, "name": stock_name, "start": start, "end": end, "scopes": selected},
        ensure_ascii=False,
        sort_keys=True,
    )
    if use_cache:
        cached = load_cache(cache_key, cache_ttl_seconds)
        if cached:
            cached["cache_hit"] = True
            if isinstance(cached.get("sources"), dict):
                cached["status"] = _overall_source_status(cached["sources"])
            return cached

    sources: Dict[str, Any] = {}
    if "announcements" in selected:
        sources["announcements"] = _fetch_with_retry(fetch_announcements, code, start, end)
    if "events" in selected:
        sources["events"] = _fetch_with_retry(fetch_unlock_events, code, start, end)
    if "investor_qa" in selected:
        sources["investor_qa"] = fetch_investor_qa(code)
    if "news" in selected:
        sources["stock_news"] = _fetch_with_retry(fetch_stock_news, code, start, end)
        query_name = f"{stock_name} {code}" if stock_name else code
        sources["web_news"] = search_news_tavily(
            f"{query_name} 公司新闻 公告 行业政策 {start} 至 {end}"
        )

    status = _overall_source_status(sources)
    result = {
        "status": status,
        "stock_code": code,
        "stock_name": stock_name,
        "start_date": start,
        "end_date": end,
        "collected_at": datetime.now().isoformat(timespec="seconds"),
        "cache_hit": False,
        "cache_key": cache_key,
        "sources": sources,
    }
    announcements_timed_out = sources.get("announcements", {}).get("status") == "timeout"
    if use_cache and not announcements_timed_out:
        save_cache(cache_key, result)
    return result
