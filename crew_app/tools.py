import json
from typing import Any, Dict

from crewai.tools import tool

from crew_app.context import current_request, record, snapshot
from tools.fundamental_tools import query_fundamentals
from tools.review_tools import review_results
from tools.screening_tools import screen_candidates
from services.screen_context_service import attach_screen_context
from agent.stock_report import run_stock_report


def _dump(tool_name: str, result: Dict[str, Any]) -> str:
    record(tool_name, result)
    return json.dumps(result, ensure_ascii=False)


def _as_of(value: str) -> Any:
    request = current_request()
    if "as_of" in request:
        return request.get("as_of") or None
    text = (value or "").strip()
    return text or None


@tool("screen_stocks")
def screen_stocks(as_of: str = "", top_n: int = 10) -> str:
    """按成交额、换手和均线筛选。前3名附带财务摘要和公告要点，这些不改变分数。"""
    request = current_request()
    limit = request.get("top_n", top_n)
    try:
        result = screen_candidates(as_of=_as_of(as_of), top_n=int(limit))
        if result.get("status") == "completed":
            attach_screen_context(result, as_of=_as_of(as_of))
    except Exception as exc:
        result = {"status": "no_data", "stocks": [], "message": f"{type(exc).__name__}: {exc}"}
    return _dump("screen_stocks", result)


@tool("query_stock")
def query_one_stock(stock: str, as_of: str = "") -> str:
    """查询一只股票的完整报告。含行情分数、公告新闻和财务，分数只来自行情。"""
    try:
        result = run_stock_report(stock=stock, as_of=_as_of(as_of), explain=False)
    except Exception as exc:
        result = {"status": "no_data", "message": f"{type(exc).__name__}: {exc}"}
    return _dump("query_stock", result)


@tool("research_events")
def research_events(stock: str, start_date: str = "", end_date: str = "") -> str:
    """研究一只股票的公告和新闻。只返回带来源编号的结果。"""
    try:
        from services.event_research_service import run_event_research

        result = run_event_research(
            stock_code=stock,
            start_date=start_date.strip() or None,
            end_date=end_date.strip() or None,
        )
    except Exception as exc:
        result = {
            "status": "no_data",
            "stock_code": stock,
            "evidence": [],
            "message": f"{type(exc).__name__}: {exc}",
        }
    return _dump("research_events", result)


@tool("lookup_fundamentals")
def lookup_fundamentals(stock: str, as_of: str = "") -> str:
    """查询财务和估值。没有数字时返回 no_data，禁止编造。"""
    try:
        result = query_fundamentals(stock=stock, as_of=_as_of(as_of))
    except Exception as exc:
        result = {"status": "no_data", "message": f"{type(exc).__name__}: {exc}"}
    return _dump("lookup_fundamentals", result)


@tool("review_current_results")
def review_current_results() -> str:
    """复核本次已经拿到的筛选和研究 JSON，不重新计算。"""
    calls = snapshot()
    screening = _latest(calls, {"screen_stocks", "query_stock"})
    research_calls = [
        item["result"] for item in calls if item["tool"] == "research_events"
    ]
    research: Any = None
    if len(research_calls) == 1:
        research = research_calls[0]
    elif research_calls:
        research = research_calls
    elif isinstance(screening, dict) and isinstance(screening.get("events"), dict):
        research = screening["events"]
    result = review_results(screening=screening, research=research)
    return _dump("review_current_results", result)


def _latest(calls, names):
    for item in reversed(calls):
        if item["tool"] in names:
            return item["result"]
    return None
