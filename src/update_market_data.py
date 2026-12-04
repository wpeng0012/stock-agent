import argparse
import json
import sys
from pathlib import Path

import pandas as pd


BASE_DIR = Path(__file__).resolve().parents[1]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from services.factor_service import FACTOR_COLUMNS, build_factor_data
from services.market_update_service import update_market_preview


SOURCE_FILE = BASE_DIR / "data" / "stock_daily_price.csv"
PREVIEW_FILE = BASE_DIR / "output" / "market_update_preview.csv"
REPORT_FILE = BASE_DIR / "output" / "market_update_report.json"
FACTOR_PREVIEW_FILE = BASE_DIR / "output" / "factor_update_preview.csv"
FACTOR_REPLACE_FILE = BASE_DIR / "output" / "factor_replace_preview.csv"
PARTS_DIR = BASE_DIR / "output" / "market_update_parts"

REQUIRED_LATEST_FACTORS = [
    "amount_ratio_1d",
    "turnover_ma5",
    "MA10",
    "MA20",
]
WARMUP_ROWS = 250


def parse_args():
    parser = argparse.ArgumentParser(description="生成行情增量更新预览")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--codes", nargs="+", help="指定股票代码")
    group.add_argument("--limit", type=int, help="按本地顺序取前N只股票")
    group.add_argument("--all", action="store_true", help="更新本地全部股票")
    parser.add_argument(
        "--resume",
        action="store_true",
        help="从上一次报告继续，只重试失败或未完成的股票",
    )
    parser.add_argument(
        "--workers",
        type=int,
        default=5,
        help="并发数量，范围1到10，默认5",
    )
    return parser.parse_args()


def select_codes(args):
    source = pd.read_csv(SOURCE_FILE, usecols=["code"], dtype={"code": str})
    available = source["code"].str.zfill(6).drop_duplicates().tolist()
    if args.codes:
        return [str(code).zfill(6) for code in args.codes]
    if args.all:
        return available
    limit = args.limit if args.limit is not None else 3
    if limit < 1:
        raise ValueError("limit必须大于0")
    return available[:limit]


def build_factor_preview(report):
    """只为新增交易日计算因子。历史因子保留，失败股票不进入本批。"""
    try:
        parts_dir = Path(report["parts_dir"])
        appended = []
        replaced = []
        dropped = []
        for item in report["details"]:
            if item.get("status") != "success":
                continue
            if int(item.get("added_rows") or 0) <= 0 and not item.get("volume_scaled"):
                continue
            price = pd.read_csv(parts_dir / f"{item['code']}.csv", dtype={"code": str})
            if item.get("volume_scaled"):
                factor = build_factor_data(price)
                replaced.append(factor)
                continue
            factor = build_factor_data(prices_for_factor(price, volume_scaled=False))
            added = factor.loc[factor["date"].astype(str) > str(item["old_latest"])]
            if added.empty:
                continue
            if added[REQUIRED_LATEST_FACTORS].isna().any().any():
                dropped.append(str(item["code"]).zfill(6))
                continue
            appended.append(added)
        append_factor = _combine_factors(appended)
        replace_factor = _combine_factors(replaced)
        _write_factor(append_factor, FACTOR_PREVIEW_FILE)
        _write_factor(replace_factor, FACTOR_REPLACE_FILE)
        report["factor_replace_file"] = str(FACTOR_REPLACE_FILE)
        report["factor_dropped"] = dropped
        latest_date = None
        if not append_factor.empty:
            latest_date = str(append_factor["date"].max())
        elif not replace_factor.empty:
            latest_date = str(replace_factor["date"].max())
        report["factor_build"] = {
            "status": "success",
            "rows": len(append_factor) + len(replace_factor),
            "stocks": int(pd.concat(
                [frame for frame in (append_factor, replace_factor) if not frame.empty],
                ignore_index=True,
            )["code"].nunique()) if (len(append_factor) or len(replace_factor)) else 0,
            "data_as_of": latest_date,
            "dropped_codes": dropped,
            "warmup_rows": WARMUP_ROWS,
        }
    except Exception as exc:
        report["factor_build"] = {
            "status": "failed",
            "error_type": type(exc).__name__,
            "error": str(exc),
        }

    REPORT_FILE.write_text(
        json.dumps(report, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return report["factor_build"]["status"] == "success"


def prices_for_factor(
    price: pd.DataFrame,
    volume_scaled: bool,
    warmup_rows: int = WARMUP_ROWS,
) -> pd.DataFrame:
    """成交量单位被整段校正时保留全历史。其余只留最近一段给新增日期预热。"""
    ordered = price.sort_values("date")
    if volume_scaled or len(ordered) <= warmup_rows:
        return ordered
    return ordered.iloc[-warmup_rows:].copy()


def _combine_factors(frames):
    if not frames:
        return pd.DataFrame(columns=FACTOR_COLUMNS)
    factor = pd.concat(frames, ignore_index=True)
    for window in (5, 20):
        median = factor.groupby("date")[f"return_{window}d"].transform("median")
        factor[f"relative_strength_{window}d"] = factor[f"return_{window}d"] - median
    return factor[FACTOR_COLUMNS]


def _write_factor(factor, path: Path):
    temporary = path.with_suffix(".tmp")
    factor.to_csv(temporary, index=False, encoding="utf-8-sig")
    temporary.replace(path)


def main():
    args = parse_args()
    if args.workers < 1 or args.workers > 10:
        raise SystemExit("参数错误：workers必须在1到10之间")
    previous_details = None
    if args.resume:
        if not REPORT_FILE.exists():
            raise SystemExit("无法续跑：找不到上一次更新报告")
        previous_report = json.loads(REPORT_FILE.read_text(encoding="utf-8"))
        previous_details = previous_report.get("details", [])
        codes = previous_report.get("requested_codes", [])
        if not codes:
            codes = [item["code"] for item in previous_details]
        if not codes:
            raise SystemExit("无法续跑：上一次报告没有股票记录")
    else:
        try:
            codes = select_codes(args)
        except ValueError as exc:
            raise SystemExit(f"参数错误：{exc}") from None
    print(f"本轮计划更新 {len(codes)} 只股票")
    report = update_market_preview(
        source_file=SOURCE_FILE,
        preview_file=PREVIEW_FILE,
        report_file=REPORT_FILE,
        codes=codes,
        parts_dir=PARTS_DIR,
        previous_details=previous_details,
        max_workers=args.workers,
    )
    print(f"完成：成功 {report['succeeded']} 只，失败 {report['failed']} 只")
    print("更新报告：", REPORT_FILE)
    if report["preview_published"]:
        print("新增行情：", PREVIEW_FILE)
        factor_ok = build_factor_preview(report)
        if factor_ok:
            print("新增因子：", FACTOR_PREVIEW_FILE)
        else:
            print("因子构建失败，详情见更新报告")
            raise SystemExit(1)
        if report["failed"]:
            print("失败股票保留原记录：", "、".join(report["failed_codes"]))
    else:
        print("没有成功的股票，正式文件保持不变")
        raise SystemExit(1)


if __name__ == "__main__":
    main()
