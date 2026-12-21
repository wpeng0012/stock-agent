import sys
from pathlib import Path


BASE_DIR = Path(__file__).resolve().parents[1]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from services.counterparty_excerpt_service import (
    STATUS_EMPTY,
    STATUS_FOUND,
    STATUS_MISSING,
    collect_counterparty_excerpts,
    excerpt_from_pages,
)
from services.financial_compare import asks_for_suppliers


def main():
    found = excerpt_from_pages(
        ["目录\n前五名客户", "序号 客户名称 销售额\n前五名客户销售额合计91,783.64万元，占年度销售总额32.10%。"],
        "2025年年度报告",
        "http://example/annual",
    )
    assert found["status"] == STATUS_FOUND
    assert found["quotes"][0]["page"] == 2
    assert found["quotes"][0]["report_name"] == "2025年年度报告"
    assert found["quotes"][0]["source_url"] == "http://example/annual"
    assert "91,783.64万元" in found["quotes"][0]["text"]
    empty = excerpt_from_pages(["公司主营业务为通信设备。"], "2025年年度报告", "http://example/empty")
    assert empty["status"] == STATUS_EMPTY
    missing = collect_counterparty_excerpts([])
    assert missing["status"] == STATUS_MISSING
    unread = collect_counterparty_excerpts([{"title": "2025年年度报告"}])
    assert unread["status"] == STATUS_MISSING
    assert asks_for_suppliers("海南海药供应商")
    assert not asks_for_suppliers("海南海药个股评价")
    assert not asks_for_suppliers("海南海药的客户是谁")
    assert not asks_for_suppliers("海南海药供货")
    print("通过：客户供应商摘录区分未取得、未找到和已找到，客户供货不触发检索")


if __name__ == "__main__":
    main()
