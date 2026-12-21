import sys
from pathlib import Path


BASE_DIR = Path(__file__).resolve().parents[1]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from crew_app.context import begin_request, end_request, read_progress, set_progress
from services.entry_prompts import answer_sections


FIGURE = "前五名客户销售额91,783.64万元"


def _report():
    return {
        "tool": "query_stock",
        "result": {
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
                {"title": "2026年半年度报告", "facts": {"key_figures": FIGURE}},
            ]},
            "fundamentals": {"comparison": {"status": "completed", "periods": [
                {"title": "2025-12-31年报", "text": "营业收入206,250,263.82元。归母净利润-7,658,717.61元"},
            ]}},
        },
    }


def main():
    sections = answer_sections([_report()])
    assert sections["score"].startswith("行情截止 2026-12-11，分数 30/100")
    assert sections["filings"] == [
        {"title": "2025-12-31年报", "text": "营业收入206,250,263.82元。归母净利润-7,658,717.61元"},
    ]
    assert "91,783.64万元" not in sections["filings"][0]["text"]
    quoted = _report()
    quoted["result"]["show_counterparties"] = True
    supplier = answer_sections([quoted])
    assert supplier["filings"] == [{"title": "2026年半年度报告", "text": FIGURE}]
    assert sections["gaps"] == ["最近一份半年度报告本次未返回，沿用 2026-12-10T17:41:17 已提取的摘录。"]
    listed = answer_sections([
        {"tool": "screen_stocks", "result": {"status": "completed", "stocks": []}},
        _report(),
    ])
    assert listed is None
    assert answer_sections([{"tool": "query_stock", "result": {"status": "skipped"}}]) is None
    built = answer_sections([{
        "tool": "query_stock",
        "result": {
            "task_type": "stock_report",
            "score": 30,
            "data_as_of": "2026-12-11",
            "score_breakdown": {"amount": 0, "turnover": 30, "trend": 0},
            "events": {"evidence": []},
        },
    }])
    assert "分数 30/100" in built["score"]
    assert built["filings"] == []
    assert built["gaps"] == []

    token = begin_request("离开90分的股票", None, 10, progress_id="desk-progress-1")
    assert read_progress("desk-progress-1") == ""
    set_progress("筛选")
    assert read_progress("desk-progress-1") == "筛选"
    set_progress("读公告")
    assert read_progress("desk-progress-1") == "读公告"
    set_progress("别的步骤")
    assert read_progress("desk-progress-1") == "读公告"
    set_progress("写回答")
    assert read_progress("desk-progress-1") == "写回答"
    end_request(token)
    assert read_progress("desk-progress-1") == ""
    assert read_progress("../secret") == ""
    print("通过：个股默认显示基本财务，问供应商才放原文")


if __name__ == "__main__":
    main()
