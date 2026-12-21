import sys
from pathlib import Path


BASE_DIR = Path(__file__).resolve().parents[1]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from services.screen_context_service import attach_screen_context
from tools.screening_tools import append_shortlist_context


FIGURES = "徐缓通过大宗交易减持13,025,800股，占总股本2.02%，金额213,879,512元"


def _screen():
    return {
        "status": "completed",
        "data_as_of": "2026-12-01",
        "stocks": [
            {"code": "603936", "name": "博敏电子", "score": 60, "score_breakdown": {"amount": 0, "turnover": 30, "trend": 30}},
            {"code": "000001", "name": "平安银行", "score": 80, "score_breakdown": {"amount": 40, "turnover": 30, "trend": 10}},
            {"code": "600519", "name": "贵州茅台", "score": 70, "score_breakdown": {"amount": 20, "turnover": 20, "trend": 30}},
            {"code": "300750", "name": "宁德时代", "score": 50, "score_breakdown": {"amount": 0, "turnover": 20, "trend": 30}},
        ] + [
            {
                "code": f"{index:06d}",
                "name": f"补充{index}",
                "score": 40,
                "score_breakdown": {"amount": 0, "turnover": 20, "trend": 20},
            }
            for index in range(4, 11)
        ],
    }


def _fundamentals(code, as_of):
    assert as_of == "2026-12-01"
    return {
        "status": "completed",
        "roe": 0.0008,
        "revenue": 3177878586.93,
        "net_profit": 3282992.74,
        "snapshot": {
            "report_period": "2026-09-30",
            "announcement_date": "2026-10-24",
            "gross_margin": 0.17663278,
            "absolute_health_score": 8.5,
            "industry_health_percentile": 0.2,
        },
    }


def _compare(code, as_of=None):
    assert as_of == "2026-12-01"
    return {
        "status": "completed",
        "periods": [{
            "title": "2026-09-30最新",
            "text": "营业收入3,177,878,586.93元。归母净利润3,282,992.74元",
            "report_period": "2026-09-30",
            "announcement_date": "2026-10-24",
        }],
        "gaps": [],
    }


def _announcements(code, start, end, keyword):
    if keyword == "减持":
        return {"status": "completed", "records": [{
            "title": "<em>减持股份结果</em>公告",
            "published_at": "2026-10-10",
            "source_url": "http://example/reduce",
        }]}
    if keyword == "发行预案":
        return {"status": "completed", "records": [{
            "title": "向特定对象发行股票预案",
            "published_at": "2026-07-07",
            "source_url": "http://example/place",
        }]}
    return {"status": "completed", "records": [
        {"title": "日常经营公告", "published_at": "2026-11-01", "source_url": "http://example/other"},
        {"title": "2026年第三季度报告", "published_at": "2026-10-24", "source_url": "http://example/q3"},
    ]}


def _figures(event_type, url):
    if url.endswith("/reduce"):
        assert event_type == "holder_change"
        return FIGURES
    return None


def main():
    result = attach_screen_context(
        _screen(),
        as_of="2026-12-01",
        fundamental_query=_fundamentals,
        financial_compare=_compare,
        announcement_fetcher=_announcements,
        figure_reader=_figures,
    )
    scores = [stock["score"] for stock in result["stocks"]]
    assert scores == [60, 80, 70, 50] + [40] * 7, scores
    assert result["context_limit"] == 10
    assert "financial_summary" in result["stocks"][9]
    assert "filing_highlights" in result["stocks"][9]
    assert "financial_summary" not in result["stocks"][10]
    assert "filing_highlights" not in result["stocks"][10]
    summary = result["stocks"][0]["financial_summary"]
    assert summary["report_period"] == "2026-09-30"
    assert summary["periods"][0]["text"].startswith("营业收入3,177,878,586.93元")
    assert "元" in summary["periods"][0]["text"]
    assert "万元" not in summary["periods"][0]["text"]
    assert summary["score_impact"] == "财务数字不参与量化总分"
    assert "absolute_health_score" not in summary
    assert "industry_health_percentile" not in summary
    highlights = result["stocks"][0]["filing_highlights"]
    titles = [item["title"] for item in highlights["items"]]
    assert titles[0] == "减持股份结果公告", titles
    assert "日常经营公告" not in titles
    assert highlights["items"][0]["key_figures"] == FIGURES
    assert result["context_note"].endswith("不改变分数。")

    failed = _screen()

    def broken(code, start, end, keyword):
        raise TimeoutError("announcement timeout")

    attach_screen_context(
        failed,
        as_of="2026-12-01",
        fundamental_query=_fundamentals,
        financial_compare=_compare,
        announcement_fetcher=broken,
        figure_reader=_figures,
    )
    assert failed["status"] == "completed"
    assert [stock["score"] for stock in failed["stocks"]] == [60, 80, 70, 50] + [40] * 7
    assert failed["stocks"][0]["filing_highlights"]["status"] == "failed"

    financial_only = attach_screen_context(
        _screen(),
        as_of="2026-12-01",
        include_filings=False,
        fundamental_query=_fundamentals,
        financial_compare=_compare,
    )
    assert "filing_highlights" not in financial_only["stocks"][0]
    assert financial_only["stocks"][0]["financial_summary"]["announcement_date"] == "2026-10-24"
    quiet = append_shortlist_context("只写了前三名。", [{
        "tool": "screen_stocks",
        "result": result,
    }])
    assert "3,177,878,586.93元" in quiet
    assert "213,879,512元" in quiet
    assert "000009 补充9" in quiet
    assert "000010" not in quiet
    again = append_shortlist_context(quiet, [{
        "tool": "screen_stocks",
        "result": result,
    }])
    assert again == quiet
    floor = append_shortlist_context("90分名单。", [{
        "tool": "screen_stocks",
        "result": {"min_score": 90, "stocks": result["stocks"]},
    }])
    assert floor == "90分名单。"
    print("通过：短线候选前十名带财务和公告，分数不变")


if __name__ == "__main__":
    main()
