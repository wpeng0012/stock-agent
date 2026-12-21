"""含义确定的名单、名单变化、单股评分、财务和供应商问句直接返回，不再请模型写最终回答。"""
import re
import time
from typing import Any, Dict, Optional

from agent.stock_report import run_stock_report
from services.financial_compare import asks_for_suppliers
from crew_app.context import (
    begin_log,
    begin_request,
    end_log,
    end_request,
    record,
    set_progress,
    snapshot,
)
from crew_app.tools import execute_screen, named_stock_in_query, question_jobs
from services.entry_prompts import answer_sections, choice_for_query, research_links
from services.score_change_service import compare_score_lists
from tools.score_history import append_score_history
from tools.screening_tools import append_score_roster, append_shortlist_context


DIRECT_CHOICES = {"candidates", "score90", "entered90", "still90", "left90", "stock"}
CHANGE_KINDS = {"entered90": "entered", "still90": "still", "left90": "left"}
SCORE_WORDS = ("分数", "评分", "多少分")
FINANCE_WORDS = ("财务", "近三年", "近3年", "营业收入", "归母净利润")


def determined_kind(query: str) -> Optional[str]:
    choice = choice_for_query(query)
    if choice in DIRECT_CHOICES:
        return choice
    jobs = question_jobs(query)
    if jobs["screen"] and jobs["stock_report"]:
        return None
    text = re.sub(r"\s+", "", query or "")
    named = named_stock_in_query(query) or bool(re.search(r"(?<!\d)\d{6}(?!\d)", text))
    if not named or jobs["screen"]:
        return None
    if asks_for_suppliers(query):
        return "stock"
    if any(word in text for word in SCORE_WORDS + FINANCE_WORDS):
        return "stock"
    return None


def is_direct_query(query: str) -> bool:
    return determined_kind(query) is not None


def run_direct_answer(
    query: str,
    as_of: Optional[str] = None,
    top_n: int = 10,
    progress_id: str = "",
) -> Dict[str, Any]:
    choice = determined_kind(query) or choice_for_query(query)
    log_token = begin_log()
    request_token = begin_request(query, as_of, top_n, progress_id)
    try:
        if choice == "stock":
            set_progress("读公告" if asks_for_suppliers(query) else "读财务")
            result = _stock_result(query, as_of)
            record("query_stock", result)
        elif choice in CHANGE_KINDS:
            set_progress("对照名单")
            result = compare_score_lists(trade_date=as_of, kind=CHANGE_KINDS[choice])
            record("score_changes", result)
        else:
            set_progress("筛选")
            result = _screen_result(query, as_of, top_n)
            record("screen_stocks", result)
        calls = snapshot()
        finished = time.perf_counter()
    finally:
        end_log(log_token)
        end_request(request_token)

    sections = answer_sections(calls) if choice == "stock" else None
    if choice == "stock":
        summary = "" if sections else (result.get("message") or "没有书面结果。")
    elif choice in CHANGE_KINDS:
        summary = result.get("message") or "没有书面结果。"
    else:
        summary = append_score_roster("", calls)
        summary = append_shortlist_context(summary, calls)
        summary = append_score_history(summary, calls)
    return {
        "query": query,
        "as_of": as_of,
        "top_n": top_n,
        "status": result.get("status") or "no_data",
        "summary": summary,
        "agents_called": [],
        "tool_results": calls,
        "links": result.get("stocks") if choice in CHANGE_KINDS else research_links(calls),
        "answer_sections": sections,
        "model_called": False,
        "present_ms": int((time.perf_counter() - finished) * 1000),
    }


def _screen_result(query: str, as_of: Optional[str], top_n: int) -> Dict[str, Any]:
    try:
        return execute_screen(query, as_of, top_n)
    except Exception as exc:
        return {
            "status": "no_data",
            "stocks": [],
            "message": f"{type(exc).__name__}: {exc}",
        }


def _stock_name(query: str) -> str:
    text = query.strip()
    if text.endswith("个股评价"):
        return text[: -len("个股评价")].strip()
    named = named_stock_in_query(query)
    if named:
        return named
    found = re.search(r"(?<!\d)\d{6}(?!\d)", text)
    return found.group(0) if found else text


def _stock_result(query: str, as_of: Optional[str]) -> Dict[str, Any]:
    name = _stock_name(query)
    try:
        return run_stock_report(
            stock=name,
            as_of=as_of,
            explain=False,
            use_model=False,
            include_counterparties=asks_for_suppliers(query),
        )
    except Exception as exc:
        return {"status": "no_data", "message": f"{type(exc).__name__}: {exc}"}
