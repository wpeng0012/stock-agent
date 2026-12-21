"""核对一小批股票的定期报告披露日期。先本地缓存，再巨潮。"""
import argparse
import json
import sys
from pathlib import Path


BASE_DIR = Path(__file__).resolve().parents[1]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from services.disclosure_service import check_disclosures, disclosure_report
from services.research_store import connect, rows


def _top10(trade_date: str):
    connection = connect()
    try:
        found = rows(
            connection,
            """
            SELECT code FROM signal_event
            WHERE trade_date = ? AND group_name = 'top10' AND rule_version = 'v1'
            ORDER BY score DESC, code
            """,
            (trade_date,),
        )
    finally:
        connection.close()
    return [item["code"] for item in found]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--codes", default="")
    parser.add_argument("--top10-date", default="")
    args = parser.parse_args()
    codes = [item.strip() for item in args.codes.split(",") if item.strip()]
    if args.top10_date:
        codes.extend(_top10(args.top10_date))
    if not codes:
        codes = ["000070"]
    result = check_disclosures(codes)
    result["report"] = disclosure_report(codes)
    print(json.dumps({
        "codes": result["codes"],
        "saved_filings": result["saved_filings"],
        "checked_periods": result["checked_periods"],
        "annual_filings": result["annual_filings"],
        "number_versions_confirmed": result["number_versions_confirmed"],
        "errors": result["errors"],
        "filing_count": result["report"]["filing_count"],
        "annual_count": result["report"]["annual_count"],
        "number_versions_missing": result["report"]["number_versions_missing"],
        "note": result["note"],
    }, ensure_ascii=False, indent=2))
    for item in result["report"]["filings"]:
        if item["report_type"] == "annual":
            print(
                f"{item['code']} {item['report_period']} {item['version_kind']} "
                f"{item['published_at']} {item['title']} {item['source_url']}"
            )


if __name__ == "__main__":
    main()
