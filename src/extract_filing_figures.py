"""读取三只样本已匹配正式报告，核对营业收入和归母净利润。"""
import argparse
import json
import sys
from pathlib import Path


BASE_DIR = Path(__file__).resolve().parents[1]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from services.filing_extract_service import extract_filing_figures


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--codes", default="000586,000601,000710,000716,000955,001299,001317")
    parser.add_argument("--period", default="")
    parser.add_argument("--source-url", default="")
    args = parser.parse_args()
    codes = [item.strip() for item in args.codes.split(",") if item.strip()]
    result = extract_filing_figures(
        codes,
        report_period=args.period or None,
        source_url=args.source_url or None,
    )
    print(json.dumps({
        "codes": result["codes"],
        "pdf_attempted": result["pdf_attempted"],
        "pdf_confirmed": result["pdf_confirmed"],
        "indicators_confirmed": result["indicators_confirmed"],
        "failures": result["failures"],
        "missing_reports": result["missing_reports"],
    }, ensure_ascii=False, indent=2))
    for item in result["attempts"]:
        print(
            f"{item['code']} {item['report_period']} {item.get('version_kind')} "
            f"{item['status']} confirmed={item.get('confirmed_count')} "
            f"{item.get('failure_reason') or ''} {item.get('title')}"
        )


if __name__ == "__main__":
    main()
