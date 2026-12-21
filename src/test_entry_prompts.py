import sys
from pathlib import Path


BASE_DIR = Path(__file__).resolve().parents[1]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from crew_app.tools import (
    drop_skipped_stock_sections,
    drop_unasked_screen_sections,
    quant_tools_for,
    question_jobs,
)
from services.entry_prompts import (
    choice_for_query,
    compose_query,
    list_entry_choices,
    research_links,
)
from tools.screening_tools import score_floor_from_query


def main():
    labels = [item["label"] for item in list_entry_choices()]
    assert labels == ["短线候选", "90分以上", "新进入90分", "仍在90分", "离开90分", "个股评价"]

    candidates = compose_query("candidates")
    assert candidates == "今天有哪些短线候选？"
    assert question_jobs(candidates) == {"screen": True, "stock_report": False}
    assert score_floor_from_query(candidates) is None

    left90 = compose_query("left90")
    assert left90 == "离开90分的股票"
    assert question_jobs(left90) == {"screen": True, "stock_report": False}
    assert choice_for_query(left90) == "left90"
    assert compose_query("entered90") == "新进入90分的股票"
    assert compose_query("still90") == "仍在90分的股票"
    assert choice_for_query("新进入90分的股票") == "entered90"
    assert choice_for_query("仍在90分的股票") == "still90"
    score90 = compose_query("score90")
    assert score90 == "全市场90分以上的股票"
    assert question_jobs(score90) == {"screen": True, "stock_report": False}
    assert score_floor_from_query(score90) == 90
    for slice_query in ("离开90分的股票", "新进入90分的股票", "仍在90分以上的股票"):
        assert question_jobs(slice_query) == {"screen": True, "stock_report": False}
        assert [tool.name for tool in quant_tools_for(slice_query)] == ["screen_stocks"]

    stock = compose_query("stock", " 博敏电子 ")
    assert stock == "博敏电子个股评价"
    assert question_jobs(stock) == {"screen": False, "stock_report": True}
    assert choice_for_query(stock) == "stock"
    try:
        compose_query("stock", "  ")
    except ValueError as exc:
        assert "股票名称" in str(exc)
    else:
        raise AssertionError("空名称应该被拒绝")
    score_tools = [tool.name for tool in quant_tools_for(score90)]
    assert score_tools == ["screen_stocks"]
    stock_tools = [tool.name for tool in quant_tools_for(stock)]
    assert stock_tools == ["query_stock"]
    noisy = (
        "达到90分的全部股票：000592 平潭发展 100。\n\n"
        "### 关于一只股票的完整报告\n"
        "调用了 query_stock，这个问题是筛选，不做单只股票报告。\n"
    )
    quiet = drop_skipped_stock_sections(noisy, [{
        "tool": "query_stock",
        "result": {"status": "skipped"},
    }], candidates)
    assert "000592" in quiet
    assert "query_stock" not in quiet
    assert "不做单只股票报告" not in quiet
    explained = "000592 平潭发展 100。\n\n本次没有另做个股报告。\n"
    assert "个股报告" not in drop_skipped_stock_sections(explained, [], candidates)
    assert "个股报告" in drop_skipped_stock_sections(explained, [], stock)
    stock_text = (
        "# 博敏电子\n\n总分 30/100。\n\n"
        "## 七、关于 top_n=10 筛选\n\n"
        "本次未执行全市场筛选，因此无法给出 top_n=10 的名单。\n"
    )
    stock_quiet = drop_unasked_screen_sections(stock_text, stock)
    assert "30/100" in stock_quiet
    assert "未执行全市场筛选" not in stock_quiet
    assert "top_n" not in stock_quiet
    assert "未执行全市场筛选" in drop_unasked_screen_sections(stock_text, candidates)
    links = research_links([
        {"tool": "screen_stocks", "result": {"status": "skipped", "stocks": []}},
        {"tool": "screen_stocks", "result": {"status": "completed", "stocks": [
            {"code": "000592", "name": "平潭发展", "score": 100, "score_breakdown": {"amount": 40, "turnover": 30, "trend": 30}},
            {"code": "000592", "name": "平潭发展", "score": 100, "score_breakdown": {"amount": 40, "turnover": 30, "trend": 30}},
            {"code": "603936", "name": " 博敏电子 ", "score": 90, "score_breakdown": {"amount": 30, "turnover": 30, "trend": 30}},
            {"code": "", "name": "无名", "score": 90},
        ]}},
    ])
    assert [item["query"] for item in links] == ["平潭发展个股评价", "博敏电子个股评价"]
    assert links[0]["score_breakdown"] == {"amount": 40, "turnover": 30, "trend": 30}
    assert question_jobs(links[0]["query"]) == {"screen": False, "stock_report": True}
    assert research_links([{"tool": "query_stock", "result": {"status": "completed"}}]) == []
    print("通过：入口都收成原来的提问")
    print("通过：分数线提问只保留筛选工具")
    print("通过：个股评价去掉未做筛选的说明")


if __name__ == "__main__":
    main()
