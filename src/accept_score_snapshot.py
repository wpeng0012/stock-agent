"""用 2026-12-18 已发布数据验收评分快照。不改正式行情 CSV。"""
import sys
from pathlib import Path


BASE_DIR = Path(__file__).resolve().parents[1]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from services.score_snapshot_service import (
    generate_score_snapshot,
    list_scores,
    score_history,
    snapshot_row_count,
    snapshot_summary,
)
from tools.screening_tools import screen_candidates


TRADE_DATE = "2026-12-18"


def _compare(label, left, right):
    if len(left) != len(right):
        raise AssertionError(f"{label} 数量不一致：快照 {len(left)}，筛选 {len(right)}")
    for index, (snap, screen) in enumerate(zip(left, right), start=1):
        if snap["code"] != screen["code"]:
            raise AssertionError(f"{label} 第{index}只代码不一致：{snap['code']} / {screen['code']}")
        if snap["score"] != screen["score"]:
            raise AssertionError(f"{label} {snap['code']} 总分不一致")
        if snap["score_breakdown"] != screen["score_breakdown"]:
            raise AssertionError(f"{label} {snap['code']} 分项不一致")


def main():
    first = generate_score_snapshot(TRADE_DATE)
    summary = snapshot_summary(TRADE_DATE)
    if summary["status"] != "completed":
        raise AssertionError("12月18日快照没有提交")
    if summary["pool_count"] != 5185:
        raise AssertionError(f"股票池不是 5185：{summary['pool_count']}")

    snap_top = list_scores(trade_date=TRADE_DATE, limit=10)["stocks"]
    screen_top = screen_candidates(as_of=TRADE_DATE, top_n=10)["stocks"]
    _compare("Top10", snap_top, screen_top)

    snap_high = list_scores(trade_date=TRADE_DATE, min_score=90, limit=6000)["stocks"]
    screen_high = screen_candidates(as_of=TRADE_DATE, min_score=90)["stocks"]
    _compare("90分以上", snap_high, screen_high)

    stale = list_scores(
        trade_date=TRADE_DATE,
        eligible_only=False,
        exclusion_reason="missing_trade_date",
        limit=6000,
    )
    if stale["matched_count"] != 88:
        raise AssertionError(f"落后股票不是 88 只：{stale['matched_count']}")
    for stock in stale["stocks"]:
        detail = score_history(stock["code"], start=TRADE_DATE, end=TRADE_DATE)
        item = detail["items"][0]
        if item["exclusion_reason"] != "missing_trade_date":
            raise AssertionError(f"{stock['code']} 缺少原因")
        if item["score"] is not None:
            raise AssertionError(f"{stock['code']} 缺当天行情但分数不是空")
        if not item["quote_date"] or item["quote_date"] >= TRADE_DATE:
            raise AssertionError(f"{stock['code']} 没有给出实际最近行情日")

    before = snapshot_row_count()
    second = generate_score_snapshot(TRADE_DATE)
    after = snapshot_row_count()
    if not second.get("reused"):
        raise AssertionError("同批次重复生成没有复用已提交快照")
    if before != after:
        raise AssertionError(f"重复生成后记录数变化：{before} -> {after}")
    if first["batch_id"] != second["batch_id"]:
        raise AssertionError("重复生成产生了新批次")

    print("通过：Top10 与 90分以上名单和现有筛选逐只一致")
    print("通过：88 只落后股票都能查到原因和实际最近行情日")
    print("通过：同批次重复生成记录数不变")
    print("股票池", summary["pool_count"], "当日有行情", summary["quoted_count"])
    print("可评分", summary["eligible_count"], "90分以上", summary["qualified_90_count"])
    print("批次", first["batch_id"], "记录", first["row_count"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
