import sys
from pathlib import Path


BASE_DIR = Path(__file__).resolve().parents[1]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

import crew_app.tools as crew_tools
from crew_app.context import begin_log, end_log


def main():
    sentinel = {
        "status": "partial",
        "task_type": "stock_report",
        "code": "603936",
        "score": 60,
        "score_source": "market",
        "score_breakdown": {"amount": 0, "turnover": 30, "trend": 30},
        "events": {"status": "partial", "evidence": [{"evidence_id": "E006"}]},
        "fundamentals": {"pe_ttm": -289.41, "pb": 2.02},
    }

    def fake_report(stock, as_of=None, explain=False):
        assert stock == "博敏电子"
        assert as_of is None
        assert explain is False
        return sentinel

    original = crew_tools.run_stock_report
    crew_tools.run_stock_report = fake_report
    token = begin_log()
    try:
        payload = crew_tools.query_one_stock.run(stock="博敏电子", as_of="")
        recorded = crew_tools.snapshot()
    finally:
        end_log(token)
        crew_tools.run_stock_report = original

    assert '"task_type": "stock_report"' in payload
    assert '"score_source": "market"' in payload
    assert '"evidence_id": "E006"' in payload
    assert recorded[-1]["tool"] == "query_stock"
    assert recorded[-1]["result"]["fundamentals"]["pb"] == 2.02
    print("通过：个股工具返回完整单股报告")


if __name__ == "__main__":
    main()
