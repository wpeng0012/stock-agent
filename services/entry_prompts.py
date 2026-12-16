"""提问入口的三个固定选项。点选只是写好问句，回答仍走原来的提问。"""
from typing import Any, Dict, List, Optional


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
            links.append({
                "code": code,
                "name": name,
                "score": stock.get("score"),
                "query": f"{name}个股评价",
            })
    return links


def choice_for_query(query: str) -> Optional[str]:
    text = (query or "").strip()
    for item in ENTRY_CHOICES:
        if not item["needs_name"] and text == item["template"]:
            return item["id"]
    if text.endswith("个股评价") and text != "个股评价":
        return "stock"
    return None
