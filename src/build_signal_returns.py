"""从已提交快照生成历史信号和信号后区间涨跌幅。"""
import argparse
import sys
from pathlib import Path


BASE_DIR = Path(__file__).resolve().parents[1]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from services.signal_research_service import (
    compare_entered_still,
    ensure_signal_research,
    signal_day_summary,
)


def parse_args():
    parser = argparse.ArgumentParser(description="生成历史信号和信号后区间涨跌幅")
    parser.add_argument("--force", action="store_true", help="即使来源未变也重新计算")
    parser.add_argument("--date", default="2026-12-18", help="核对用的信号日")
    parser.add_argument("--horizon", type=int, default=5, help="对照期限，默认 5")
    return parser.parse_args()


def main():
    args = parse_args()
    built = ensure_signal_research(force=args.force)
    print("构建：", built.get("build_id"), "重复使用" if built.get("reused") else "新计算")
    day = signal_day_summary(args.date)
    print("信号日：", day.get("trade_date"))
    print("可评分：", day.get("eligible_count"), "达标：", day.get("qualified_90_count"))
    print("分组：", day.get("group_counts"))
    if day.get("warmup_note"):
        print("预热：", day["warmup_note"])
    compared = compare_entered_still(args.horizon)
    entered = compared["entered"]
    still = compared["still"]
    same = compared["same_day"]
    print("期限：", args.horizon)
    print("新进入 信号", entered["signal_count"], "有效", entered["valid_count"], "平均", entered["mean_return"], "中位", entered["median_return"], "上涨比例", entered["up_ratio"])
    print("仍在 信号", still["signal_count"], "有效", still["valid_count"], "平均", still["mean_return"], "中位", still["median_return"], "上涨比例", still["up_ratio"])
    print("共同日期", same["common_date_count"], "等权差", same["entered_minus_still"])
    latest = signal_day_summary("2026-12-18")
    print("12月18日分组：", latest.get("group_counts"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
