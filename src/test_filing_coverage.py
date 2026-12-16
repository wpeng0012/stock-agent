import sys
from pathlib import Path


BASE_DIR = Path(__file__).resolve().parents[1]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from services.filing_coverage import coverage_gap, is_annual_title, latest_basis_record
from tools.document_tools import counterparty_quotes_from_text, narrative_supply_from_text


def main():
    recent_only = coverage_gap([
        {"title": "博敏电子2026年第三季度报告"},
        {"title": "博敏电子2026年半<em>年度报告</em>摘要"},
        {"title": "首次公开发行股票招股说明书摘要"},
    ], "completed")
    assert "近90日公告已收" in recent_only
    assert "最近一份年度报告" in recent_only
    assert "最近一份半年度报告" in recent_only
    assert "招股说明书" in recent_only
    assert recent_only.endswith("未收到不是文件里没有。")

    present = coverage_gap([
        {"title": "博敏电子2025年年度报告"},
        {"title": "博敏电子2026年半年度报告"},
        {"title": "首次公开发行股票招股说明书"},
    ], "completed")
    assert present == ""

    failed = coverage_gap([], "timeout")
    assert failed.startswith("未收到近90日公告")
    assert "最近一份年度报告" in failed
    chosen = latest_basis_record([
        {"title": "博敏电子2024年年度报告", "published_at": "2025-04-26"},
        {"title": "博敏电子2025年<em>年度报告</em>", "published_at": "2026-04-28"},
        {"title": "博敏电子2025年年度报告摘要", "published_at": "2026-04-28"},
        {"title": "关于2025年年度报告的信息披露监管问询函的回复", "published_at": "2026-07-11"},
    ], is_annual_title)
    assert chosen["published_at"] == "2026-04-28"
    assert "摘要" not in chosen["title"]
    quote = counterparty_quotes_from_text(
        "目录 主要客户\n前五名客户销售额 12,000万元，其中华为技术有限公司。"
    )
    assert "华为技术有限公司" in quote
    assert counterparty_quotes_from_text("目录 主要客户") == ""
    narrative = narrative_supply_from_text(
        "在深圳博敏1994年建厂初期主要为中兴、华为提供通讯类产品样板。"
    )
    assert "中兴、华为提供" in narrative
    print("通过：未收到的年报、半年报和招股说明书与近90日公告分开")


if __name__ == "__main__":
    main()
