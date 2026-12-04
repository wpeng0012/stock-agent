import sys
import types
from pathlib import Path


BASE_DIR = Path(__file__).resolve().parents[1]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))


class _APIRouter:
    def __init__(self, *args, **kwargs):
        return None

    def post(self, *args, **kwargs):
        return lambda func: func

    def get(self, *args, **kwargs):
        return lambda func: func


class _HTTPException(Exception):
    def __init__(self, status_code=None, detail=None):
        self.status_code = status_code
        self.detail = detail


fastapi = types.ModuleType("fastapi")
fastapi.APIRouter = _APIRouter
fastapi.HTTPException = _HTTPException
sys.modules.setdefault("fastapi", fastapi)

import api.stock_api as api


def main():
    saved = {}

    def fake_report(stock, as_of=None, explain=False):
        assert stock == "603936"
        assert as_of is None
        assert explain is True
        return {
            "status": "partial",
            "task_type": "stock_report",
            "code": "603936",
            "score": 60,
            "score_source": "market",
            "score_breakdown": {"amount": 0, "turnover": 30, "trend": 30},
            "events": {"status": "partial"},
            "fundamentals": {"report_date": "2026-09-30"},
        }

    original_report = api.run_stock_report
    original_run_id = api.create_run_id
    original_save = api.save_run
    api.run_stock_report = fake_report
    api.create_run_id = lambda: "run-test"
    api.save_run = lambda **kwargs: saved.update(kwargs)
    try:
        request = api.StockQueryRequest(stock="603936", explain=True)
        queried = api.query_single_stock(request)
        reported = api.report_single_stock(request)
    finally:
        api.run_stock_report = original_report
        api.create_run_id = original_run_id
        api.save_run = original_save

    assert queried["task_type"] == "stock_report"
    assert queried["score_source"] == "market"
    assert queried["score"] == 60
    assert queried["fundamentals"]["report_date"] == "2026-09-30"
    assert queried["run_id"] == "run-test"
    assert reported["task_type"] == queried["task_type"]
    assert reported["score_source"] == queried["score_source"]
    assert reported["score_breakdown"] == queried["score_breakdown"]
    assert saved["run_id"] == "run-test"
    print("通过：查询接口和报告接口返回同一份单股报告")


if __name__ == "__main__":
    main()
