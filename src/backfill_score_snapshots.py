"""按日期范围回填历史评分快照。支持预览和断点续跑。"""
import argparse
import sys
from pathlib import Path


BASE_DIR = Path(__file__).resolve().parents[1]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from services.market_calendar import last_complete_session
from services.score_backfill_service import (
    DEFAULT_START,
    backfill_score_snapshots,
    verify_day_pair,
)


def parse_args():
    parser = argparse.ArgumentParser(description="用本地行情回填历史评分快照")
    parser.add_argument("--start", default=DEFAULT_START, help="开始交易日，默认 2026-01-05")
    parser.add_argument("--end", default=None, help="结束交易日，默认最近完整交易日")
    parser.add_argument("--preview", action="store_true", help="只计算，不写入快照")
    parser.add_argument("--resume", action="store_true", default=True, help="跳过已有快照，默认开启")
    parser.add_argument("--no-resume", action="store_true", help="遇到失败立即停止")
    parser.add_argument("--check-date", help="回填后核对该日与上一交易日的 90 分名单")
    return parser.parse_args()


def main():
    args = parse_args()
    end = args.end or last_complete_session()
    report = backfill_score_snapshots(
        start=args.start,
        end=end,
        preview=args.preview,
        resume=not args.no_resume,
    )
    print("预览：" , "是" if report["preview"] else "否")
    print("范围：", report["start"], "至", report["end"])
    print("成功：", len(report["succeeded"]))
    print("跳过：", len(report["skipped"]))
    print("失败：", len(report["failed"]))
    for item in report["skipped"]:
        print("跳过", item["trade_date"], item["reason"], item.get("batch_id") or "")
    for item in report["failed"]:
        print("失败", item["trade_date"], item["reason"])
    for item in report["succeeded"]:
        print("成功", item["trade_date"], item["batch_id"], "达标", item["qualified_90_count"])
    if args.preview:
        for item in report["preview_days"]:
            print(
                "预览",
                item["trade_date"],
                "行情",
                item["quoted_count"],
                "可评分",
                item["eligible_count"],
                "90分以上",
                item["qualified_90_count"],
            )
    check_date = args.check_date
    if check_date and not args.preview:
        checked = verify_day_pair(check_date)
        print("核对日：", checked["current_date"], "上一交易日：", checked["previous_date"])
        print("本期达标：", checked["current_qualified"])
        print("上期达标：", checked["previous_qualified"])
        print("新进入：", checked["entered_count"])
        print("仍在：", checked["still_count"])
        print("离开：", checked["left_count"])
        print("本期等式：", "通过" if checked["current_equation_ok"] else "未通过")
        print("上期等式：", "通过" if checked["previous_equation_ok"] else "未通过")
        print("本期批次：", checked["current_batch_id"])
        print("上期批次：", checked["previous_batch_id"])
        if not (checked["current_equation_ok"] and checked["previous_equation_ok"]):
            return 1
    return 1 if report["failed"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
