import os
from typing import Any, Dict, List, Optional

from crewai import Agent, Crew, LLM, Process, Task
from dotenv import load_dotenv

from crew_app.context import (
    begin_log,
    begin_request,
    end_log,
    end_request,
    snapshot,
)
from crew_app.tools import (
    lookup_fundamentals,
    query_one_stock,
    research_events,
    review_current_results,
    screen_stocks,
)


BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
load_dotenv(os.path.join(BASE_DIR, ".env"))

TOOL_AGENTS = {
    "screen_stocks": "量化专家",
    "query_stock": "量化专家",
    "research_events": "研究专家",
    "lookup_fundamentals": "基本面专家",
    "review_current_results": "复核专家",
}


def build_deepseek_llm() -> LLM:
    api_key = os.getenv("DEEPSEEK_API_KEY")
    if not api_key:
        raise RuntimeError("DEEPSEEK_API_KEY is not configured")
    return LLM(
        model="deepseek/deepseek-chat",
        api_key=api_key,
        base_url="https://api.deepseek.com",
        temperature=0,
    )


def build_stock_crew(llm: Optional[LLM] = None) -> Crew:
    model = llm or build_deepseek_llm()
    quant = Agent(
        role="量化专家",
        goal="筛选用筛选工具。问一只股票时用个股报告，不口算指标。",
        backstory=(
            "个股报告里已有行情分数、公告新闻和财务。分数只来自行情。"
            "转述时照抄 score_rule：成交额满分40，换手满分30，趋势满分30，合计满分100。"
        ),
        tools=[screen_stocks, query_one_stock],
        llm=model,
        allow_delegation=False,
        max_iter=4,
        verbose=False,
    )
    research = Agent(
        role="研究专家",
        goal="只使用公告新闻工具，结论必须带证据编号。",
        backstory="你负责公告、新闻和事件。解禁不是减持，预案不是已经完成。",
        tools=[research_events],
        llm=model,
        allow_delegation=False,
        max_iter=4,
        verbose=False,
    )
    fundamental = Agent(
        role="基本面专家",
        goal="只转述基本面工具返回的财务和估值，没有数字就说明 no_data。",
        backstory="你不估算市盈率，也不补充工具里没有的公司业务。",
        tools=[lookup_fundamentals],
        llm=model,
        allow_delegation=False,
        max_iter=4,
        verbose=False,
    )
    review = Agent(
        role="复核专家",
        goal="只运行复核工具，指出分数、证据编号和缺数据状态是否成立。",
        backstory="你不重新计算指标，也不改写研究结论。",
        tools=[review_current_results],
        llm=model,
        allow_delegation=False,
        max_iter=3,
        verbose=False,
    )
    task = Task(
        description=(
            "用户问题：{query}\n"
            "as_of：{as_of}\n"
            "top_n：{top_n}\n"
            "你是经理。只把活派给完成这个问题所必需的专家，一个专家能答完就停止。\n"
            "筛选，以及一只股票的完整报告，只派给量化专家。\n"
            "用户只要公告或只要新闻时，才另派研究专家。\n"
            "用户只要财务或估值时，才另派基本面专家。\n"
            "需要核对分数或证据时才派给复核专家。\n"
            "不要自己编造分数、证据编号、财务数字或买卖建议。不要修改 top_n。\n"
            "转述分数时照抄工具里的 score_rule。成交额满分是40，换手满分是30，趋势满分是30，合计满分是100。"
        ),
        expected_output="用中文回答用户问题，并说明实际使用了哪些专家的工具结果。",
    )
    return Crew(
        agents=[quant, research, fundamental, review],
        tasks=[task],
        process=Process.hierarchical,
        manager_llm=model,
        verbose=False,
        memory=False,
        cache=False,
    )


def run_stock_crew(
    query: str = "筛选短线候选股票",
    as_of: Optional[str] = None,
    top_n: int = 10,
    llm: Optional[LLM] = None,
) -> Dict[str, Any]:
    log_token = begin_log()
    request_token = begin_request(query, as_of, top_n)
    try:
        output = build_stock_crew(llm=llm).kickoff(inputs={
            "query": query,
            "as_of": as_of or "",
            "top_n": str(top_n),
        })
        calls = snapshot()
    finally:
        end_log(log_token)
        end_request(request_token)

    summary = getattr(output, "raw", None) or str(output)
    agents = _agents_called(calls)
    return {
        "query": query,
        "as_of": as_of,
        "top_n": top_n,
        "status": _overall_status(calls),
        "summary": summary,
        "agents_called": agents,
        "tool_results": calls,
    }


def _agents_called(calls: List[Dict[str, Any]]) -> List[str]:
    names = []
    for item in calls:
        role = TOOL_AGENTS.get(item["tool"])
        if role and role not in names:
            names.append(role)
    return names


def _overall_status(calls: List[Dict[str, Any]]) -> str:
    statuses = [
        item["result"].get("status")
        for item in calls
        if isinstance(item.get("result"), dict) and item["result"].get("status")
    ]
    data_statuses = [
        status for status in statuses
        if status in {"completed", "partial", "no_data", "failed"}
    ]
    if not data_statuses:
        return "no_data"
    if all(status == "no_data" for status in data_statuses):
        return "no_data"
    if any(status in {"partial", "failed", "no_data"} for status in data_statuses):
        return "partial"
    return "completed"
