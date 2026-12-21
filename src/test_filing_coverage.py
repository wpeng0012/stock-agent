import sys
import tempfile
from pathlib import Path

import pandas as pd


BASE_DIR = Path(__file__).resolve().parents[1]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from services.disclosure_service import classify_filing
from services.filing_coverage_service import filing_coverage
from services.filing_extract_service import extract_filing_figures, list_figures
from services.financial_compare import financial_highlights
from services.research_store import connect, initialize


def main():
    skipped = classify_filing({
        "stock_code": "000601",
        "title": "关于举办2026年半年度报告网上业绩说明会的公告",
        "published_at": "2026-08-24",
        "source_url": "http://example/talk",
    })
    assert skipped is None
    notice = classify_filing({
        "stock_code": "001299",
        "title": "关于2026年半年度报告的更正公告",
        "published_at": "2026-08-28",
        "source_url": "http://example/notice",
    })
    assert notice is None
    kept = classify_filing({
        "stock_code": "001299",
        "title": "2026年半年度报告（更正后）",
        "published_at": "2026-08-28",
        "source_url": "http://example/corrected",
    })
    assert kept["version_kind"] == "correction"

    with tempfile.TemporaryDirectory() as directory:
        db_file = Path(directory) / "research.sqlite3"
        initialize(db_file)
        connection = connect(db_file)
        try:
            connection.execute(
                """
                INSERT INTO signal_event (
                    trade_date, code, group_name, rule_version, batch_id, name, score
                ) VALUES ('2026-12-18', '000001', 'top10', 'v1', 'b18', '样本', 100)
                """
            )
            connection.execute(
                """
                INSERT INTO filing_disclosure (
                    code, report_period, report_type, version_kind, title, published_at,
                    source_name, source_url, origin
                ) VALUES
                ('000001', '2025-12-31', 'annual', 'first', '2025年年度报告', '2026-04-10', '巨潮资讯', 'http://example/annual', 'cache'),
                ('000001', '2026-03-31', 'quarterly', 'first', '2026年一季度报告', '2026-04-28', '巨潮资讯', 'http://example/q1', 'cache')
                """
            )
            connection.commit()
        finally:
            connection.close()

        pages = {
            "http://example/annual": {
                "texts": [
                    "六、主要会计数据和财务指标\n2025 年 2024 年\n营业收入（元） 831,182,097.08 990,701,458.53\n归属于上市公司股东的净利润（元） -429,990,843.42 -1,525,200,923.81\n"
                ],
                "pages": 1,
                "bytes": 10,
            },
            "http://example/q1": {
                "texts": [
                    "主要会计数据和财务指标\n本报告期 上年同期\n营业收入（元） 168,179,556.43 206,597,801.19\n归属于上市公司股东的净利润（元） -76,452,135.09 -68,365,454.56\n"
                ],
                "pages": 1,
                "bytes": 10,
            },
        }

        def reader(url):
            return pages[url]

        first = extract_filing_figures(["000001"], db_file=db_file, resolver=lambda url: url, reader=reader)
        count = len(list_figures("000001", db_file))
        second = extract_filing_figures(["000001"], db_file=db_file, resolver=lambda url: url, reader=reader)
        assert first["pdf_attempted"] == 2
        assert second["pdf_attempted"] == 2
        assert len(list_figures("000001", db_file)) == count
        q1_figures = [item for item in list_figures("000001", db_file) if item["report_period"] == "2026-03-31"]
        assert len(q1_figures) == 2
        assert {item["column_name"] for item in q1_figures} == {"本报告期"}

        coverage = filing_coverage("2026-12-18", db_file)
        stock = coverage["stocks"][0]
        assert stock["period_count"] == 4
        assert stock["pdf_version_count"] == 2
        assert stock["both_confirmed"] == 2
        assert {item["report_period"] for item in stock["missing_announcements"]} == {"2023-12-31", "2024-12-31"}

        frame = pd.DataFrame(
            [["常用指标", "营业总收入", 1.0, 2.0, 3.0, 4.0]],
            columns=["选项", "指标", "20231231", "20241231", "20251231", "20260331"],
        )
        highlights = financial_highlights(
            "000001",
            as_of="2026-12-18",
            loader=lambda code: frame,
            disclosure_lookup=lambda code: __import__("services.disclosure_service", fromlist=["list_disclosures"]).list_disclosures(code, db_file),
        )
        q1_text = next(item["text"] for item in highlights["periods"] if item["report_period"] == "2026-03-31")
        assert "本报告期" in q1_text
        assert "年初至报告期末" in q1_text
    print("通过：覆盖表区分报告期和版本，重复读取不增加指标记录")


if __name__ == "__main__":
    main()
