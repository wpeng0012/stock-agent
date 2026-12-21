"""提问入口的固定选项。点选只是写好问句，回答仍走原来的提问。"""
from typing import Any, Dict, List, Optional

from tools.scoring_tools import SCORE_MAX, SCORE_TOTAL_MAX


ENTRY_CHOICES: List[Dict[str, Any]] = [
    {
        "id": "candidates",
        "label": "短线候选",
        "hint": "取前10名",
        "template": "今天有哪些短线候选？",
        "needs_name": False,
    },
    {
        "id": "score90",
        "label": "90分以上",
        "hint": "三项相加，全部返回",
        "template": "全市场90分以上的股票",
        "needs_name": False,
    },
    {
        "id": "entered90",
        "label": "新进入90分",
        "hint": "对照上一交易日",
        "template": "新进入90分的股票",
        "needs_name": False,
        "direct_api": True,
        "kind": "entered",
    },
    {
        "id": "still90",
        "label": "仍在90分",
        "hint": "两期都达标",
        "template": "仍在90分的股票",
        "needs_name": False,
        "direct_api": True,
        "kind": "still",
    },
    {
        "id": "left90",
        "label": "离开90分",
        "hint": "对照上一交易日",
        "template": "离开90分的股票",
        "needs_name": False,
        "direct_api": True,
        "kind": "left",
    },
    {
        "id": "stock",
        "label": "个股评价",
        "hint": "先写股票名称",
        "template": "{name}个股评价",
        "needs_name": True,
    },
]


def list_entry_choices() -> List[Dict[str, Any]]:
    return [dict(item) for item in ENTRY_CHOICES]


def compose_query(choice_id: str, name: str = "") -> str:
    """把选项和用户补上的名称收成一句提问。自由提问不经过这里。"""
    choice = next((item for item in ENTRY_CHOICES if item["id"] == choice_id), None)
    if choice is None:
        raise ValueError("没有这个入口选项")
    if not choice["needs_name"]:
        return choice["template"]
    cleaned = " ".join((name or "").split())
    if not cleaned:
        raise ValueError("请先填写股票名称")
    return choice["template"].format(name=cleaned)


def research_links(tool_results: Optional[List[Dict[str, Any]]]) -> List[Dict[str, Any]]:
    """从已完成的筛选结果取出可点开的股票。点开后仍是「名称个股评价」。"""
    links: List[Dict[str, Any]] = []
    seen = set()
    for call in tool_results or []:
        if call.get("tool") != "screen_stocks":
            continue
        result = call.get("result") if isinstance(call.get("result"), dict) else {}
        if result.get("status") != "completed":
            continue
        for stock in result.get("stocks") or []:
            code = str(stock.get("code") or "").strip()
            name = str(stock.get("name") or "").strip()
            if not code or not name or code in seen:
                continue
            seen.add(code)
            breakdown = stock.get("score_breakdown")
            parts = breakdown if isinstance(breakdown, dict) else {}
            link = {
                "code": code,
                "name": name,
                "score": stock.get("score"),
                "score_breakdown": {
                    "amount": parts.get("amount"),
                    "turnover": parts.get("turnover"),
                    "trend": parts.get("trend"),
                },
                "query": f"{name}个股评价",
            }
            if isinstance(stock.get("score_change"), dict):
                link["score_change"] = stock["score_change"]
            links.append(link)
    return links


def answer_sections(tool_results: Optional[List[Dict[str, Any]]]) -> Optional[Dict[str, Any]]:
    """个股回答只留分数、基本财务和材料缺口。问供应商时才放客户供应商原文。"""
    report = None
    for call in tool_results or []:
        if not isinstance(call, dict):
            continue
        result = call.get("result") if isinstance(call.get("result"), dict) else {}
        if call.get("tool") == "screen_stocks" and result.get("status") == "completed":
            return None
        if call.get("tool") == "query_stock" and result.get("task_type") == "stock_report":
            report = result
    if report is None:
        return None
    gaps = _gap_lines(report)
    comparison = ((report.get("fundamentals") or {}).get("comparison")) or {}
    if report.get("show_counterparties"):
        filings = _filing_quotes(report)
    else:
        filings = list(comparison.get("periods") or [])
        message = comparison.get("message")
        if comparison.get("status") not in {None, "completed"} and message and message not in gaps:
            gaps.append(message)
        for item in comparison.get("gaps") or []:
            if item and item not in gaps:
                gaps.append(item)
        if comparison.get("status") in {"completed", "partial"} and not filings and "近3年财务没有取到。" not in gaps:
            gaps.append("近3年财务没有取到。")
        if comparison.get("status") in {None, "no_data"} and not filings and "近3年财务没有取到。" not in gaps:
            if comparison.get("status") == "no_data":
                gaps.append("近3年财务没有取到。")
    return {
        "score": _score_text(report),
        "filings": filings,
        "gaps": gaps,
    }


def _score_text(report: Dict[str, Any]) -> str:
    for line in (report.get("alignment") or {}).get("lines") or []:
        if isinstance(line, str) and line.startswith("行情截止") and "分数" in line:
            return line
    score = report.get("score")
    if score is None:
        return "没有"
    breakdown = report.get("score_breakdown") or {}
    return (
        f"行情截止 {report.get('data_as_of')}，分数 {score}/{SCORE_TOTAL_MAX}，"
        f"只来自行情。成交额 {breakdown.get('amount')}/{SCORE_MAX['amount']}，"
        f"换手 {breakdown.get('turnover')}/{SCORE_MAX['turnover']}，"
        f"趋势 {breakdown.get('trend')}/{SCORE_MAX['trend']}。"
    )


def _filing_quotes(report: Dict[str, Any]) -> List[Dict[str, str]]:
    found: List[Dict[str, str]] = []
    seen = set()
    evidence = ((report.get("events") or {}).get("evidence")) or []
    for item in evidence:
        if not isinstance(item, dict):
            continue
        facts = item.get("facts") or {}
        structured = facts.get("quotes") or []
        if structured:
            title = str(item.get("title") or facts.get("report_name") or "").strip()
            url = item.get("source_url") or facts.get("source_url")
            for quote in structured:
                text = str(quote.get("text") or "").strip()
                if not text or text in seen:
                    continue
                seen.add(text)
                extra = []
                if quote.get("page"):
                    extra.append(f"第{quote.get('page')}页")
                if url:
                    extra.append(str(url))
                if extra:
                    text = f"{text}（{'，'.join(extra)}）"
                found.append({"title": "" if title == text else title, "text": text})
            continue
        text = str(facts.get("key_figures") or "").strip()
        status = str(facts.get("excerpt_status") or "").strip()
        if not text and status:
            text = status
        if not text or text in seen:
            continue
        seen.add(text)
        title = str(item.get("title") or facts.get("report_name") or "").strip()
        page = facts.get("page")
        url = item.get("source_url") or facts.get("source_url")
        extra = []
        if page:
            extra.append(f"第{page}页")
        if url:
            extra.append(str(url))
        if extra:
            text = f"{text}（{'，'.join(extra)}）"
        found.append({"title": "" if title == text else title, "text": text})
    return found


def _gap_lines(report: Dict[str, Any]) -> List[str]:
    lines = []
    for line in (report.get("alignment") or {}).get("lines") or []:
        if isinstance(line, str) and line.startswith("材料缺口："):
            text = line.removeprefix("材料缺口：").strip()
            if text and text not in lines:
                lines.append(text)
    return lines


def choice_for_query(query: str) -> Optional[str]:
    text = (query or "").strip()
    for item in ENTRY_CHOICES:
        if not item["needs_name"] and text == item["template"]:
            return item["id"]
    if text.endswith("个股评价") and text != "个股评价":
        return "stock"
    return None
