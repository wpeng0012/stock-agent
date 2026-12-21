"""为指定交易日生成全市场评分快照。默认使用最近完整交易日。"""
import argparse
import sys
from pathlib import Path


BASE_DIR = Path(__file__).resolve().parents[1]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from services.market_calendar import last_complete_session
from services.score_snapshot_service import generate_score_snapshot, list_scores, snapshot_summary


def parse_args():
    parser = argparse.ArgumentParser(description="生成已发布行情的评分快照")
    parser.add_argument("--date", help="交易日，格式 YYYY-MM-DD。默认最近完整交易日")
    return parser.parse_args()


def main():
    args = parse_args()
    trade_date = args.date or last_complete_session()
    result = generate_score_snapshot(trade_date)
    summary = snapshot_summary(trade_date)
    stale = list_scores(
        trade_date=trade_date,
        eligible_only=False,
        exclusion_reason="missing_trade_date",
        limit=6000,
    )
    print("快照状态：", result.get("status"))
    print("交易日：", trade_date)
    print("批次：", result.get("batch_id"))
    print("重复使用已提交批次：" , "是" if result.get("reused") else "否")
    print("记录数：", result.get("row_count"))
    print("当前研究股票池：", summary.get("pool_count"))
    print("当日有行情：", summary.get("quoted_count"))
    print("可评分：", summary.get("eligible_count"))
    print("90分以上：", summary.get("qualified_90_count"))
    print("缺当天行情：", stale.get("matched_count"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
