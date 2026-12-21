import sys
from pathlib import Path

import pandas as pd


BASE_DIR = Path(__file__).resolve().parents[1]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from services.financial_compare import asks_for_suppliers, recent_financials


def _frame():
    rows = [
        ("常用指标", "营业总收入", 300_000_000.0, 400_000_000.0, 500_000_000.0, 206_250_263.82),
        ("常用指标", "归母净利润", 10_000_000.0, -5_000_000.0, -8_000_000.0, -7_658_717.61),
        ("盈利能力", "毛利率", 30.0, 25.0, 21.37, 21.37),
        ("盈利能力", "销售净利率", 3.0, -1.0, -1.6, -3.13),
        ("成长能力", "归属母公司净利润增长率", 5.0, -150.0, -60.0, -153.11),
        ("收益质量", "经营性现金净流量/营业总收入", 0.2, 0.1, -0.05, -0.155),
        ("财务风险", "资产负债率", 40.0, 35.0, 27.17, 27.17),
        ("财务风险", "流动比率", 1.5, 2.0, 3.16, 3.16),
    ]
    columns = ["选项", "指标", "20231231", "20241231", "20251231", "20260930"]
    return pd.DataFrame(
        [[section, name, *values] for section, name, *values in rows],
        columns=columns,
    )


def main():
    result = recent_financials("301167", loader=lambda code: _frame())
    titles = [item["title"] for item in result["periods"]]
    assert titles == [
        "2023-12-31年报",
        "2024-12-31年报",
        "2025-12-31年报",
        "2026-09-30最新",
    ]
    latest_annual = result["periods"][2]["text"]
    assert "营业收入500,000,000.00元" in latest_annual
    assert "归母净利润-8,000,000.00元" in latest_annual
    assert "毛利率21.37%" in latest_annual
    assert "万元" not in latest_annual
    newest = result["periods"][3]["text"]
    assert "归母净利润-7,658,717.61元" in newest
    assert asks_for_suppliers("建研设计的供应商是谁")
    assert not asks_for_suppliers("建研设计个股评价")
    assert not asks_for_suppliers("建研设计的客户是谁")

    def announcements(code):
        return {
            "20231231": "2024-03-30",
            "20241231": "2025-03-28",
            "20251231": "2026-03-27",
            "20260930": "2026-10-30",
        }

    visible = recent_financials(
        "301167",
        loader=lambda code: _frame(),
        as_of="2026-12-11",
        announcement_lookup=announcements,
    )
    assert [item["title"] for item in visible["periods"]] == [
        "2023-12-31年报",
        "2024-12-31年报",
        "2025-12-31年报",
        "2026-09-30最新",
    ]
    hidden = recent_financials(
        "301167",
        loader=lambda code: _frame(),
        as_of="2026-04-01",
        announcement_lookup=announcements,
    )
    assert [item["title"] for item in hidden["periods"]] == [
        "2023-12-31年报",
        "2024-12-31年报",
        "2025-12-31年报",
    ]
    missing = recent_financials(
        "301167",
        loader=lambda code: _frame(),
        as_of="2026-12-11",
        announcement_lookup=lambda code: {"20260930": "2026-10-30"},
    )
    assert [item["title"] for item in missing["periods"]] == ["2026-09-30最新"]
    assert any("无法确认当时是否已披露" in item for item in missing["gaps"])
    assert "营业收入500,000,000.00元" not in "".join(item["text"] for item in missing["periods"])
    print("通过：近3年财务按年报对比，未问供应商不检索")


if __name__ == "__main__":
    main()
