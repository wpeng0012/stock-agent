import sys
from pathlib import Path


BASE_DIR = Path(__file__).resolve().parents[1]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

import crew_app.direct_answer as direct
import crew_app.stock_crew as crew
from tools.score_history import apply_left_score_changes


FIGURE = "前五名客户销售额91,783.64万元"


def _screen(stocks):
    return {
        "status": "completed",
        "data_as_of": "2026-12-16",
        "min_score": 90,
        "stocks": stocks,
        "history": {"previous_as_of": "2026-12-11", "slice": "left", "slice_count": len(stocks)},
        "history_slice": "left",
        "slice_label": "离开",
    }


def main():
    steps = []
    models = []
    direct.set_progress = steps.append
    direct.execute_screen = lambda query, as_of, top_n: _screen([{
        "code": "000070",
        "name": "特发信息",
        "score": 80,
        "score_breakdown": {"amount": 20, "turnover": 30, "trend": 30},
        "score_change": {
            "status": "compared",
            "amount": -20,
            "turnover": 0,
            "trend": 0,
            "total": -20,
        },
    }])
    direct.run_stock_report = lambda **kwargs: models.append(kwargs) or {
        "status": "completed",
        "task_type": "stock_report",
        "score": 30,
        "data_as_of": "2026-12-11",
        "score_breakdown": {"amount": 0, "turnover": 30, "trend": 0},
        "alignment": {"lines": [
            "行情截止 2026-12-11，分数 30/100，只来自行情。成交额 0/40，换手 30/30，趋势 0/30。",
            "材料缺口：最近一份半年度报告本次未返回，沿用 2026-12-10T17:41:17 已提取的摘录。",
        ]},
            "events": {"evidence": [
                {"title": "2025年年度报告", "facts": {"key_figures": FIGURE}},
            ]},
            "show_counterparties": kwargs.get("include_counterparties", False),
            "fundamentals": {"comparison": {"status": "completed", "periods": [
                {"title": "2025-12-31年报", "text": "营业收入100.00元。归母净利润-1.00元"},
            ]}},
        }
    crew.build_stock_crew = lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("不应请求模型"))

    for query in ("今天有哪些短线候选？", "全市场90分以上的股票"):
        result = crew.run_stock_crew(query=query, top_n=10)
        assert result["model_called"] is False
        assert result["present_ms"] >= 0
        assert result["links"][0]["code"] == "000070"
        assert "000070" in result["summary"]
    direct.compare_score_lists = lambda trade_date=None, kind=None, **kwargs: {
        "status": "completed",
        "message": "对照完成",
        "stocks": [{
            "code": "000070",
            "name": "特发信息",
            "score": 80,
            "score_breakdown": {"amount": 20, "turnover": 30, "trend": 30},
        }],
    }
    left = crew.run_stock_crew(query="离开90分的股票", top_n=10)
    assert left["model_called"] is False
    assert left["links"][0]["code"] == "000070"
    assert "对照完成" in left["summary"]
    assert steps == ["筛选", "筛选", "对照名单"]
    assert "写回答" not in steps

    stock = crew.run_stock_crew(query="博敏电子个股评价")
    assert stock["model_called"] is False
    assert models[-1]["use_model"] is False
    assert models[-1]["include_counterparties"] is False
    assert models[-1]["stock"] == "博敏电子"
    assert stock["answer_sections"]["score"].startswith("行情截止 2026-12-11，分数 30/100")
    assert stock["answer_sections"]["filings"] == [
        {"title": "2025-12-31年报", "text": "营业收入100.00元。归母净利润-1.00元"},
    ]
    assert FIGURE not in stock["answer_sections"]["filings"][0]["text"]
    assert steps[-1] == "读财务"
    supplier = crew.run_stock_crew(query="博敏电子供应商个股评价")
    assert models[-1]["include_counterparties"] is True
    assert supplier["answer_sections"]["filings"] == [{"title": "2025年年度报告", "text": FIGURE}]
    assert "沿用 2026-12-10T17:41:17" in stock["answer_sections"]["gaps"][0]
    assert steps[-1] == "读公告"
    customer = crew.run_stock_crew(query="博敏电子客户个股评价")
    assert models[-1]["include_counterparties"] is False
    assert customer["answer_sections"]["filings"] == [
        {"title": "2025-12-31年报", "text": "营业收入100.00元。归母净利润-1.00元"},
    ]
    assert steps[-1] == "读财务"
    supply = crew.run_stock_crew(query="博敏电子供货个股评价")
    assert models[-1]["include_counterparties"] is False
    assert steps[-1] == "读财务"
    score_query = crew.run_stock_crew(query="博敏电子的分数")
    assert score_query["model_called"] is False
    assert models[-1]["stock"] == "博敏电子"
    finance_query = crew.run_stock_crew(query="博敏电子财务")
    assert finance_query["model_called"] is False
    assert models[-1]["include_counterparties"] is False
    supplier_query = crew.run_stock_crew(query="博敏电子供应商")
    assert supplier_query["model_called"] is False
    assert models[-1]["include_counterparties"] is True
    from crew_app.direct_answer import is_direct_query
    from crew_app.tools import question_jobs
    assert is_direct_query("全市场90分以上的股票里博敏电子怎么样") is False
    assert question_jobs("全市场90分以上的股票里博敏电子怎么样") == {"screen": True, "stock_report": True}
    assert is_direct_query("今天天气怎么样") is False
    assert "写回答" not in steps
    assert stock["links"] == []

    previous = {"score": 100, "amount": 40, "turnover": 30, "trend": 30}
    current = {"score": 94, "amount": 36, "turnover": 31, "trend": 27}
    rows = [
        {"code": "000001", "name": "可比", "score": 100, "score_breakdown": {
            "amount": 40, "turnover": 30, "trend": 30,
        }},
        {"code": "000002", "name": "无评分", "score": 90, "score_breakdown": {
            "amount": 30, "turnover": 30, "trend": 30,
        }},
        {"code": "000003", "name": "缺分项", "score": 90, "score_breakdown": {
            "amount": None, "turnover": 30, "trend": 30,
        }},
    ]
    apply_left_score_changes(rows, {
        "000001": current,
        "000003": {"score": 70, "amount": 20, "turnover": 20, "trend": 30},
    })
    assert rows[0]["score"] == 94
    assert rows[0]["score_change"] == {
        "status": "compared",
        "amount": 36 - previous["amount"],
        "turnover": 31 - previous["turnover"],
        "trend": 27 - previous["trend"],
        "total": 94 - previous["score"],
    }
    assert rows[0]["score_change"]["amount"] == -4
    assert rows[0]["score_change"]["turnover"] == 1
    assert rows[0]["score_change"]["trend"] == -3
    assert rows[0]["score_change"]["total"] == -6
    assert rows[1]["score"] is None
    assert rows[1]["score_change"]["status"] == "no_current_score"
    assert rows[2]["score"] == 70
    assert rows[2]["score_change"]["status"] == "missing_previous_parts"
    print("通过：四个快捷问题直接返回工具结果，离开名单能算出三项分差")


if __name__ == "__main__":
    main()
