import sys
from pathlib import Path


BASE_DIR = Path(__file__).resolve().parents[1]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from tools.filing_figures import extract_figures_from_pages


ANNUAL = """
六、主要会计数据和财务指标
2025 年 2024 年 本年比上年增减 2023 年
营业收入（元） 831,182,097.08 990,701,458.53 -16.10% 1,478,580,692.25
归属于上市公司股东
的净利润（元） -429,990,843.42 -1,525,200,923.81 不适用 -106,488,625.88
经营活动产生的现金
流量净额（元） 79,804,333.83 -17,552,031.29 不适用 103,548,849.10
项目 2025 年 2024 年 备注
营业收入（元） 831,182,097.08 990,701,458.53 无
营业收入扣除金额（元） 11,658,360.75 28,029,220.23
"""

QUARTER = """
主要会计数据
本报告期 本报告期比上年同期增减 年初至报告期末 年初至报告期末比上年同期增减
营业收入（元） 160,072,199.94 -15.49% 481,333,431.04 -24.75%
归属于上市公司股东 的净利润（元） -133,173,072.34 -58.54% -345,256,699.78 -42.49%
"""

SPLIT = """
六、主要会计数据和财务指标
2023 年 2022 年 本年比上年增减 2021 年
营业收入 （元） 1,478,580,69 2.25 1,779,052,19 3.18 1,779,052,19 3.18 -16.89% 2,059,062,76 1.85
归属于上市公 司股东的净利 润（元） - 106,488,625. 88 10,515,675.2 9 10,506,772.6 0 不适用
"""

Q1 = """
主要会计数据和财务指标
本报告期 上年同期 本报告期比上年同期增减
营业收入（元） 168,179,556.43 206,597,801.19 -18.60%
归属于上市公司股东的净利 润（元） -76,452,135.09 -68,365,454.56 不适用
"""

CROSS_LEFT = """
六、主要会计数据和财务指标
2023 年 2022 年 本年比上年增减 2021 年
营业收入（元） 1,478,580,692.25 1,779,052,193.18 -16.89% 2,059,062,761.85
归属于上市公司股东的净利 -106,488,625. 10,515,675.29 10,506,772.60 不适用 -1,555,415,45 -1,555,415,45
"""

CROSS_RIGHT = """
海南海药股份有限公司 2023 年年度报告全文
8
润（元） 88 1.91 1.91
归属于上市公司股东的扣除非经常性损益的净利润（元） -410,186,284.63
"""

CROSS_BAD = """
其他章节
润（元） 88 1.91 1.91
"""

CORRECTION = """
六、主要会计数据和财务指标
2022 年 2021 年 本年比上年增减 2020 年
营业收入（元） 306,511,188.76 939,943,076.83 -67.39% 1,614,569,000.28
归属于上市公司股东
的净利润（元） -1,035,231,515.96 -689,774,420.35 -50.08% -698,270,068.22
"""


def main():
    annual = extract_figures_from_pages(["封面", ANNUAL], "annual", "2025-12-31")
    assert annual["status"] == "confirmed"
    revenue = [item for item in annual["figures"] if item["metric"] == "revenue"][0]
    profit = [item for item in annual["figures"] if item["metric"] == "net_profit"][0]
    assert revenue["raw_value"] == "831,182,097.08"
    assert revenue["yuan_value"] == 831182097.08
    assert revenue["column_name"] == "2025年"
    assert revenue["pdf_page"] == 2
    assert profit["raw_value"] == "-429,990,843.42"
    assert "11,658,360.75" not in {item["raw_value"] for item in annual["figures"]}

    quarter = extract_figures_from_pages([QUARTER], "quarterly", "2026-09-30")
    columns = {(item["metric"], item["column_name"]): item["raw_value"] for item in quarter["figures"]}
    assert columns[("revenue", "本报告期")] == "160,072,199.94"
    assert columns[("revenue", "年初至报告期末")] == "481,333,431.04"
    assert columns[("net_profit", "本报告期")] == "-133,173,072.34"
    assert columns[("net_profit", "年初至报告期末")] == "-345,256,699.78"

    correction = extract_figures_from_pages([CORRECTION], "annual", "2022-12-31")
    assert correction["figures"][0]["raw_value"] == "306,511,188.76"

    split = extract_figures_from_pages([SPLIT], "annual", "2023-12-31")
    split_values = {item["metric"]: item["raw_value"] for item in split["figures"]}
    assert split_values["revenue"] == "1,478,580,692.25"
    assert split_values["net_profit"] == "-106,488,625.88"

    q1 = extract_figures_from_pages([Q1], "quarterly", "2026-03-31")
    q1_columns = {(item["metric"], item["column_name"]): item["raw_value"] for item in q1["figures"]}
    assert q1_columns[("revenue", "本报告期")] == "168,179,556.43"
    assert ("revenue", "年初至报告期末") not in q1_columns
    assert q1_columns[("net_profit", "本报告期")] == "-76,452,135.09"
    assert q1["confirmed_count"] == 2
    assert len(q1["figures"]) == 2

    cross = extract_figures_from_pages(["封面", CROSS_LEFT, CROSS_RIGHT], "annual", "2023-12-31")
    cross_values = {item["metric"]: item for item in cross["figures"]}
    assert cross["status"] == "confirmed"
    assert cross_values["revenue"]["raw_value"] == "1,478,580,692.25"
    assert cross_values["net_profit"]["raw_value"] == "-106,488,625.88"
    assert cross_values["net_profit"]["evidence_pages"] == "2,3"

    blocked = extract_figures_from_pages(["封面", CROSS_LEFT, CROSS_BAD], "annual", "2023-12-31")
    blocked_metrics = {item["metric"] for item in blocked["figures"]}
    assert "revenue" in blocked_metrics
    assert "net_profit" not in blocked_metrics

    split_table = extract_figures_from_pages(
        [
            "六、主要会计数据和财务指标\n公司是否需追溯调整",
            "项目 2022年 2021年\n营业收入（元） 3,848,624,905.46 3,980,432,746.14\n归属于上市公司股东的净利润（元） -74,259,194.99 26,824,857.11",
            "营业收入扣除金额（元） 62,863,033.23\n八、分季度主要财务数据和指标\n营业收入 887,640,219.03",
        ],
        "annual",
        "2022-12-31",
    )
    split_values = {item["metric"]: item["raw_value"] for item in split_table["figures"]}
    assert split_values["revenue"] == "3,848,624,905.46"
    assert split_values["net_profit"] == "-74,259,194.99"
    assert "62,863,033.23" not in split_values.values()

    q3_split = extract_figures_from_pages(
        [
            "主要会计数据和财务指标\n项目 本报告期 本报告期比上年同期增减（%） 年初至报告期 末 年初至报告期末比上年同期增减（%）\n营业收入（元） 1,348,406,171.15 3.03 3,864,258,935.78 6.06\n归属于上市公司股东的净利润（元） 118,707,680.92 54.89 287,152,880.84 66.43"
        ],
        "quarterly",
        "2026-09-30",
    )
    q3_columns = {(item["metric"], item["column_name"]): item["raw_value"] for item in q3_split["figures"]}
    assert q3_columns[("revenue", "本报告期")] == "1,348,406,171.15"
    assert q3_columns[("revenue", "年初至报告期末")] == "3,864,258,935.78"
    assert q3_columns[("net_profit", "本报告期")] == "118,707,680.92"
    assert q3_columns[("net_profit", "年初至报告期末")] == "287,152,880.84"

    toc_then_table = extract_figures_from_pages(
        [
            "目录 第一节 重要提示、目录和释义 ................................................................................................................................................. 2 第二节 公司简介和主要财务指标 ............................................................................................................................................. 8 六、主要会计数据和财务指标 ................................................................................................................................................. 9",
            "六、主要会计数据和财务指标\n2023 年 2022 年 本年比上年增减 2021 年\n营业收入（元） 591,117,705.50 837,502,494.04 -29.42% 1,016,691,476.64\n归属于上市公司股东的净利润（元） -28,428,383.30 -120,440,704.30 76.40% 9,879,550.48",
        ],
        "annual",
        "2023-12-31",
    )
    toc_values = {item["metric"]: item["raw_value"] for item in toc_then_table["figures"]}
    assert toc_values["revenue"] == "591,117,705.50"
    assert toc_values["net_profit"] == "-28,428,383.30"
    assert toc_then_table["figures"][0]["pdf_page"] == 2

    scanned = extract_figures_from_pages(["", ""], "annual", "2025-12-31")
    assert scanned["status"] == "failed"
    assert "扫描件" in scanned["failure_reason"]
    print("通过：主要会计数据能区分年报本期、季报本季度和年初至报告期末")


if __name__ == "__main__":
    main()
