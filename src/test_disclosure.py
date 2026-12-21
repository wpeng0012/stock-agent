import sys
import tempfile
from pathlib import Path

import pandas as pd


BASE_DIR = Path(__file__).resolve().parents[1]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from services.disclosure_service import check_disclosures, classify_filing, list_disclosures, visible_financial_period
from services.financial_compare import financial_highlights


def _frame():
    rows = [
        ("常用指标", "营业总收入", 100.0, 200.0, 300.0, 400.0),
        ("常用指标", "归母净利润", 10.0, 20.0, 30.0, 40.0),
        ("盈利能力", "毛利率", 20.0, 21.0, 22.0, 23.0),
        ("盈利能力", "销售净利率", 3.0, 4.0, 5.0, 6.0),
        ("成长能力", "归属母公司净利润增长率", 1.0, 2.0, 3.0, 4.0),
        ("收益质量", "经营性现金净流量/营业总收入", 0.1, 0.2, 0.3, 0.4),
        ("财务风险", "资产负债率", 70.0, 71.0, 72.0, 73.0),
        ("财务风险", "流动比率", 1.1, 1.2, 1.3, 1.4),
    ]
    return pd.DataFrame(
        [[section, name, *values] for section, name, *values in rows],
        columns=["选项", "指标", "20231231", "20241231", "20251231", "20260930"],
    )


def main():
    first = classify_filing({
        "stock_code": "000070",
        "title": "2025年年度报告",
        "published_at": "2026-04-25",
        "source_url": "http://example/annual",
    })
    assert first["report_period"] == "2025-12-31"
    assert first["version_kind"] == "first"
    correction = classify_filing({
        "stock_code": "000070",
        "title": "2025年年度报告（更正后）",
        "published_at": "2026-05-10",
        "source_url": "http://example/fix",
    })
    assert correction["version_kind"] == "correction"
    assert classify_filing({"title": "2025年年度报告摘要", "published_at": "2026-04-25", "source_url": "x"}) is None
    assert classify_filing({"title": "关于2023年年度报告延期披露的公告", "published_at": "2024-04-27", "source_url": "x"}) is None
    assert classify_filing({"title": "关于变更2023年第三季度报告披露日期的提示性公告", "published_at": "2023-10-28", "source_url": "x"}) is None

    matched = visible_financial_period(
        "2025-12-31",
        [{**first, "revenue": 300.0, "net_profit": 30.0}],
        "2026-12-11",
        300.0,
        30.0,
    )
    assert matched["visible"] is True
    unverified = visible_financial_period(
        "2025-12-31",
        [first],
        "2026-12-11",
        300.0,
        30.0,
    )
    assert unverified["visible"] is False
    assert "不能把现有财务值标成当时可见" in unverified["gap"]
    corrected = visible_financial_period(
        "2025-12-31",
        [first, {**correction, "revenue": 310.0, "net_profit": 31.0}],
        "2026-12-11",
        310.0,
        31.0,
    )
    assert corrected["visible"] is True
    assert corrected["filing"]["version_kind"] == "correction"
    only_corrected = visible_financial_period(
        "2025-12-31",
        [first, correction],
        "2026-12-11",
        310.0,
        31.0,
    )
    assert only_corrected["visible"] is False
    assert "不能配上首次披露日期" in only_corrected["gap"]

    first_figures = {
        **first,
        "published_at": "2026-04-10",
        "figures": [
            {"metric": "revenue", "yuan_value": 300.0, "raw_value": "300.00", "column_name": "2025年", "unit": "元", "pdf_page": 7, "indicator_name": "营业收入（元）"},
            {"metric": "net_profit", "yuan_value": 30.0, "raw_value": "30.00", "column_name": "2025年", "unit": "元", "pdf_page": 7, "indicator_name": "归属于上市公司股东的净利润（元）"},
        ],
        "revenue": 300.0,
        "net_profit": 30.0,
    }
    correction_figures = {
        **correction,
        "published_at": "2026-04-24",
        "figures": [
            {"metric": "revenue", "yuan_value": 280.0, "raw_value": "280.00", "column_name": "2025年", "unit": "元", "pdf_page": 10, "indicator_name": "营业收入（元）"},
            {"metric": "net_profit", "yuan_value": 28.0, "raw_value": "28.00", "column_name": "2025年", "unit": "元", "pdf_page": 10, "indicator_name": "归属于上市公司股东的净利润（元）"},
        ],
        "revenue": 280.0,
        "net_profit": 28.0,
    }
    before = visible_financial_period("2025-12-31", [first_figures, correction_figures], "2026-04-23")
    assert before["visible"] is True
    assert before["filing"]["revenue"] == 300.0
    same_day = visible_financial_period("2025-12-31", [first_figures, correction_figures], "2026-04-24")
    assert same_day["visible"] is True
    assert same_day["filing"]["revenue"] == 300.0
    assert "当日披露，收盘时是否可见待确认" in (same_day.get("pending_note") or "")
    after = visible_financial_period("2025-12-31", [first_figures, correction_figures], "2026-04-27")
    assert after["visible"] is True
    assert after["filing"]["revenue"] == 280.0
    assert after["filing"]["version_kind"] == "correction"

    with tempfile.TemporaryDirectory() as directory:
        db_file = Path(directory) / "research.sqlite3"

        def fetch(code, start, end, keyword):
            if keyword != "年度报告":
                return {"status": "completed", "records": []}
            return {"status": "completed", "records": [{
                "stock_code": code,
                "title": "2025年年度报告",
                "published_at": "2026-04-25",
                "source_url": f"http://example/{code}",
                "source_name": "巨潮资讯",
            }]}

        result = check_disclosures(["000070"], fetcher=fetch, db_file=db_file, cache_dir=Path(directory))
        assert result["saved_filings"] == 1
        again = check_disclosures(["000070"], fetcher=fetch, db_file=db_file, cache_dir=Path(directory))
        assert len(list_disclosures("000070", db_file)) == 1
        assert again["saved_filings"] == 1
        highlights = financial_highlights(
            "000070",
            as_of="2026-12-11",
            loader=lambda code: _frame(),
            disclosure_lookup=lambda code: list_disclosures(code, db_file),
        )
        assert highlights["periods"] == []
        assert any("未找到对应公告" in item or "不能把现有财务值标成当时可见" in item for item in highlights["gaps"])
        confirmed = financial_highlights(
            "000070",
            as_of="2026-12-11",
            loader=lambda code: _frame(),
            disclosure_lookup=lambda code: [{
                **first,
                "code": "000070",
                "figures": [
                    {"metric": "revenue", "yuan_value": 300.0, "raw_value": "300.00", "column_name": "2025年", "unit": "元", "pdf_page": 7, "indicator_name": "营业收入（元）"},
                ],
            }],
        )
        assert confirmed["periods"]
        assert "营业收入（2025年）300.00元" in confirmed["periods"][0]["text"]
        assert "毛利率" not in confirmed["periods"][0]["text"]
        assert any("尚未从原文核对" in item for item in confirmed["gaps"])
    print("通过：披露日期和数字版本对不上时不展示当时财务")


if __name__ == "__main__":
    main()
