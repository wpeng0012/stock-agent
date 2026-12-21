import sys
from pathlib import Path


BASE_DIR = Path(__file__).resolve().parents[1]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

import agent.stock_report as report


def _market():
    return {
        "status": "completed",
        "code": "301167",
        "name": "建研设计",
        "score": 30,
        "score_breakdown": {"amount": 0, "turnover": 0, "trend": 30},
        "data_as_of": "2026-12-16",
        "factors": {},
        "sector": {},
    }


def main():
    calls = {"events": 0, "financials": 0}
    original = {
        "market": report.run_market_agent,
        "events": report.run_event_research,
        "fundamentals": report.query_fundamentals,
        "refresh": report.refresh_newer_financials,
        "compare": report.financial_highlights,
    }
    report.run_market_agent = lambda **kwargs: _market()

    def events(**kwargs):
        calls["events"] += 1
        calls["flag"] = kwargs.get("include_counterparties")
        return {"status": "completed", "evidence": [], "report": {"data_gaps": []}}

    report.run_event_research = events
    report.query_fundamentals = lambda **kwargs: {"status": "completed", "snapshot": {}}
    report.refresh_newer_financials = lambda *args, **kwargs: {"status": "updated"}

    def compare(code, as_of=None):
        calls["financials"] += 1
        calls["as_of"] = as_of
        return {"status": "completed", "periods": [{"title": "2025-12-31年报", "text": "营业收入1.00元"}]}

    report.financial_highlights = compare
    try:
        financial = report.run_stock_report("301167", include_counterparties=False)
        assert calls["events"] == 0
        assert calls["financials"] == 1
        assert financial["events"]["status"] == "skipped"
        assert financial["show_counterparties"] is False
        assert financial["fundamentals"]["comparison"]["periods"][0]["title"] == "2025-12-31年报"
        supplier = report.run_stock_report("301167", include_counterparties=True)
        assert calls["events"] == 1
        assert calls["flag"] is True
        assert calls["financials"] == 1
        assert supplier["show_counterparties"] is True
        assert "comparison" not in supplier["fundamentals"]
    finally:
        report.run_market_agent = original["market"]
        report.run_event_research = original["events"]
        report.query_fundamentals = original["fundamentals"]
        report.refresh_newer_financials = original["refresh"]
        report.financial_highlights = original["compare"]
    print("通过：财务分析和供应商检索分开，默认不读公告")


if __name__ == "__main__":
    main()
