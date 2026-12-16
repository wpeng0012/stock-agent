import csv
import json
import re
from pathlib import Path
from typing import Any, Dict, Optional

from crewai.tools import tool

from crew_app.context import current_request, record, snapshot
from tools.fundamental_tools import query_fundamentals
from tools.review_tools import review_results
from tools.score_history import history_slice_from_query, requested_min_score, take_history_slice
from tools.screening_tools import score_floor_from_query, screen_candidates
from services.screen_context_service import attach_screen_context
from agent.stock_report import run_stock_report


def _dump(tool_name: str, result: Dict[str, Any]) -> str:
    record(tool_name, result)
    return json.dumps(result, ensure_ascii=False)


_STOCK_NAMES: Optional[tuple] = None
_BASIC_FILE = Path(__file__).resolve().parents[1] / "data" / "stock_basic.csv"


def stock_names(basic_file: Path = _BASIC_FILE) -> tuple:
    """本地股票表里的名称，长名称在前，避免短名称先被命中。"""
    global _STOCK_NAMES
    if basic_file == _BASIC_FILE and _STOCK_NAMES is not None:
        return _STOCK_NAMES
    names = set()
    if basic_file.exists():
        with basic_file.open(encoding="utf-8-sig", newline="") as handle:
            for row in csv.DictReader(handle):
                name = re.sub(r"\s+", "", str(row.get("name") or ""))
                if len(name) >= 2:
                    names.add(name)
    ordered = tuple(sorted(names, key=len, reverse=True))
    if basic_file == _BASIC_FILE:
        _STOCK_NAMES = ordered
    return ordered


def named_stock_in_query(query: str, names: Optional[tuple] = None) -> str:
    """句子里出现本地股票表中的公司名时返回该名称。供货、订单、客户本身不指向某一只股票。"""
    text = re.sub(r"\s+", "", query or "")
    for name in names if names is not None else stock_names():
        if name in text:
            return name
    return ""


def question_jobs(query: str) -> Dict[str, bool]:
    """一次提问只做一件事。点名一只股票就不跑全市场筛选，只要名单就不做个股报告。"""
    text = query or ""
    named = bool(re.search(r"(?<!\d)\d{6}(?!\d)", text)) or any(
        word in text for word in ("评价", "个股")
    ) or bool(named_stock_in_query(text))
    listing = any(word in text for word in ("筛选", "候选", "有哪些", "全市场")) or (
        score_floor_from_query(text) is not None
    ) or history_slice_from_query(text) is not None
    if named and not listing:
        return {"screen": False, "stock_report": True}
    if listing and not named:
        return {"screen": True, "stock_report": False}
    return {"screen": True, "stock_report": True}


def quant_tools_for(query: str):
    """名单问题只给筛选工具，个股问题只给个股报告，避免同一句提问两件事都做。"""
    jobs = question_jobs(query)
    selected = []
    if jobs["screen"]:
        selected.append(screen_stocks)
    if jobs["stock_report"]:
        selected.append(query_one_stock)
    return selected or [screen_stocks, query_one_stock]


def drop_unasked_screen_sections(summary: str, query: str) -> str:
    """个股问题只留这一只的报告，去掉解释“没有做全市场筛选”的段落。"""
    jobs = question_jobs(query or "")
    if not jobs["stock_report"] or jobs["screen"] or not summary:
        return summary or ""
    markers = (
        "未执行全市场筛选",
        "未做全市场筛选",
        "没有做全市场筛选",
        "不做全市场筛选",
        "全市场筛选不应",
        "关于 top_n",
        "无法给出 top_n",
    )
    kept = []
    for part in re.split(r"(?=^#{1,3} )", summary, flags=re.M):
        blocks = [
            block for block in re.split(r"\n\s*\n", part)
            if not any(marker in block for marker in markers)
        ]
        if blocks:
            kept.append("\n\n".join(blocks))
    return "\n\n".join(kept).strip()


def drop_skipped_stock_sections(summary: str, calls, query: str = "") -> str:
    """名单问题只留筛选结果，去掉解释“未做个股报告”的段落。"""
    jobs = question_jobs(query or "")
    list_only = jobs["screen"] and not jobs["stock_report"]
    skipped = any(
        isinstance(call, dict)
        and call.get("tool") == "query_stock"
        and isinstance(call.get("result"), dict)
        and call["result"].get("status") == "skipped"
        for call in calls
    )
    if not summary or not (skipped or list_only):
        return summary or ""
    markers = ("不做单只股票报告", "没有可返回的个股完整报告", "query_stock", "个股报告")
    kept = []
    for part in re.split(r"(?=^#{1,3} )", summary, flags=re.M):
        blocks = [
            block for block in re.split(r"\n\s*\n", part)
            if not any(marker in block for marker in markers)
        ]
        if blocks:
            kept.append("\n\n".join(blocks))
    return "\n\n".join(kept).strip()


def _as_of(value: str) -> Any:
    request = current_request()
    if "as_of" in request:
        return request.get("as_of") or None
    text = (value or "").strip()
    return text or None


@tool("screen_stocks")
def screen_stocks(as_of: str = "", top_n: int = 10) -> str:
    """按成交额、换手和均线筛选。短线候选最多10只都附带财务摘要和公告要点，这些不改变分数。分数线名单不附这些材料。单只股票评价不要调用。"""
    request = current_request()
    if not question_jobs(str(request.get("query") or ""))["screen"]:
        result = {
            "status": "skipped",
            "stocks": [],
            "message": "这个问题是单只股票，不跑全市场筛选。",
        }
        return _dump("screen_stocks", result)
    query = str(request.get("query") or "")
    limit = request.get("top_n", top_n)
    floor = requested_min_score(query, score_floor_from_query)
    kind = history_slice_from_query(query)
    try:
        result = screen_candidates(
            as_of=_as_of(as_of),
            top_n=int(limit),
            min_score=floor,
        )
        if result.get("status") == "completed" and kind:
            result = take_history_slice(result, kind)
        elif result.get("status") == "completed" and floor is None:
            attach_screen_context(result, as_of=_as_of(as_of))
        elif floor is not None:
            result["context_note"] = "按分数线返回全部达标股票。公告和财务不参与分数，也不附在这份名单上。"
    except Exception as exc:
        result = {"status": "no_data", "stocks": [], "message": f"{type(exc).__name__}: {exc}"}
    return _dump("screen_stocks", result)


@tool("query_stock")
def query_one_stock(stock: str, as_of: str = "") -> str:
    """查询一只股票的完整报告。含行情分数、公告新闻和财务，分数只来自行情。全市场筛选不要调用。"""
    request = current_request()
    if not question_jobs(str(request.get("query") or ""))["stock_report"]:
        result = {
            "status": "skipped",
            "message": "这个问题是筛选，不做单只股票报告。",
        }
        return _dump("query_stock", result)
    try:
        result = run_stock_report(stock=stock, as_of=_as_of(as_of), explain=False)
    except Exception as exc:
        result = {"status": "no_data", "message": f"{type(exc).__name__}: {exc}"}
    return _dump("query_stock", result)


@tool("research_events")
def research_events(stock: str, start_date: str = "", end_date: str = "") -> str:
    """研究一只股票的公告和新闻。不写日期时默认取截止日前89天。只返回带来源编号的结果。"""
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
