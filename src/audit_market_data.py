"""只读核查本地行情、因子和覆盖率。不改正式 CSV。"""
import sys
from pathlib import Path


BASE_DIR = Path(__file__).resolve().parents[1]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from services.data_audit_service import (
    COVERAGE_FILE,
    REPORT_FILE,
    audit_market_data,
    write_audit_outputs,
)


def main():
    report = audit_market_data()
    paths = write_audit_outputs(report)
    coverage = report["coverage"]
    print("核查状态：", report["status"])
    print("最近完整交易日：", report["expected_session"])
    print("行情日期：", coverage.get("data_as_of"), "至", report["price"].get("first_date"))
    print(
        "最新日覆盖：",
        f"{coverage.get('latest_price_count')}/{coverage.get('price_codes')}",
        f"比例 {coverage.get('coverage_ratio')}",
    )
    print("落后股票：", coverage.get("stale_price_count"))
    print("可评分股票：", coverage.get("eligible_latest"))
    print("复权口径：", report["price_adjust"])
    for item in report["issues"]:
        print(f"[{item['level']}] {item['message']}")
    print("核查报告：", paths["report_file"])
    print("覆盖快照：", paths["coverage_file"])
    print("本次没有修改正式行情文件。")
    return 0 if report["status"] != "failed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
