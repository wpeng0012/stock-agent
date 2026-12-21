import sys
from pathlib import Path


BASE_DIR = Path(__file__).resolve().parents[1]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from services.financial_period_service import (
    newer_periodic_report,
    refresh_newer_financials,
    report_period_from_title,
)
from services.screen_context_service import attach_screen_context


def main():
    assert report_period_from_title("2026年第三季度报告") == "2026-09-30"
    assert report_period_from_title("2026年三季度报告") == "2026-09-30"
    assert report_period_from_title("2026年半年度报告") == "2026-06-30"
    assert report_period_from_title("2025年年度报告") == "2025-12-31"
    assert report_period_from_title("2026年前三季度业绩预告") is None
    assert report_period_from_title("2026年第三季度报告摘要") is None

    stale = newer_periodic_report("2026-06-30", [
        {"title": "2026年前三季度业绩预告", "published_at": "2026-10-15"},
        {"title": "2026年第三季度报告", "published_at": "2026-10-30"},
    ])
    assert stale == {"report_period": "2026-09-30", "announcement_date": "2026-10-30"}
    assert newer_periodic_report("2026-09-30", [
        {"title": "2026年第三季度报告", "published_at": "2026-10-30"},
    ]) is None

    calls = []

    def updater(code, period, announcement_date):
        calls.append((code, period, announcement_date))
        return {"status": "completed", "report_date": "2026-09-30"}

    updated = refresh_newer_financials("000026", "2026-06-30", [
        {"title": "2026年第三季度报告", "published_at": "2026-10-30"},
    ], updater=updater)
    assert updated["status"] == "updated"
    assert calls == [("000026", "20260930", "2026-10-30")]

    def broken(code, period, announcement_date):
        raise ValueError("财务摘要没有报告期")

    failed = refresh_newer_financials(
        "000026", "2026-06-30",
        [{"title": "2026年第三季度报告", "published_at": "2026-10-30"}],
        updater=broken,
    )
    assert failed["status"] == "failed"
    assert failed["report_period"] == "2026-06-30"

    seen = {"count": 0}

    def query(code, as_of):
        seen["count"] += 1
        period = "2026-09-30" if seen["count"] > 1 else "2026-06-30"
        return {
            "status": "completed",
            "roe": 0.01,
            "revenue": 10,
            "net_profit": 1,
            "snapshot": {"report_period": period, "announcement_date": "2026-10-30"},
        }

    def fetch(code, start, end, keyword):
        if keyword:
            return {"status": "completed", "records": []}
        return {"status": "completed", "records": [{
            "title": "2026年第三季度报告",
            "published_at": "2026-10-30",
            "source_url": "http://example/q3",
        }]}

    result = attach_screen_context(
        {"status": "completed", "data_as_of": "2026-12-04", "stocks": [
            {"code": "000026", "name": "飞亚达", "score": 100, "score_breakdown": {"amount": 40, "turnover": 30, "trend": 30}},
        ]},
        fundamental_query=query,
        financial_compare=lambda code, as_of=None: {
            "status": "completed",
            "periods": [{
                "title": "2026-09-30最新",
                "text": "营业收入10.00元",
                "report_period": "2026-09-30" if seen["count"] > 1 else "2026-06-30",
                "announcement_date": "2026-10-30",
            }],
            "gaps": [],
        },
        announcement_fetcher=fetch,
        figure_reader=lambda event_type, url: None,
        financial_refresher=lambda code, period, documents: refresh_newer_financials(
            code, period, documents, updater=updater,
        ),
    )
    summary = result["stocks"][0]["financial_summary"]
    assert summary["report_period"] == "2026-09-30"
    assert summary["refresh_status"] == "updated"
    assert result["stocks"][0]["score"] == 100
    print("通过：正式季报新于本地时补财务，分数不变")


if __name__ == "__main__":
    main()
