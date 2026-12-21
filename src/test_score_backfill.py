import sys
import tempfile
from pathlib import Path

import pandas as pd


BASE_DIR = Path(__file__).resolve().parents[1]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from services.score_backfill_service import backfill_score_snapshots, verify_day_pair
from services.score_change_service import compare_score_lists
from services.score_snapshot_service import generate_score_snapshot, list_scores, snapshot_row_count, snapshot_summary


def _price(code, day, close):
    return {
        "code": code, "date": day, "open": close, "close": close, "high": close, "low": close,
        "volume": 1000, "amount": 10000, "turnover": 0.04,
    }


def _factor(code, day, name, ratio, close, ma10=11, ma20=10):
    return {
        "code": code, "date": day, "name": name, "close": close,
        "amount_ratio_1d": ratio, "turnover_ma5": 0.05, "MA10": ma10, "MA20": ma20,
    }


def main():
    with tempfile.TemporaryDirectory() as directory:
        work = Path(directory)
        price = pd.DataFrame([
            _price("000001", "2026-12-16", 10),
            _price("000001", "2026-12-17", 11),
            _price("000001", "2026-12-18", 12),
            _price("000002", "2026-12-16", 8),
            _price("000002", "2026-12-18", 12),
            _price("000003", "2026-12-17", 9),
            _price("000003", "2026-12-18", 9),
        ])
        factor = pd.DataFrame([
            _factor("000001", "2026-12-16", "平安银行", 1.1, 10),
            _factor("000001", "2026-12-17", "平安银行", 1.8, 11),
            _factor("000001", "2026-12-18", "平安银行", 1.8, 12),
            _factor("000002", "2026-12-16", "万科A", 1.1, 8),
            _factor("000002", "2026-12-18", "万科A", 1.3, 12),
            _factor("000003", "2026-12-17", "*ST示例", 1.8, 9),
            _factor("000003", "2026-12-18", "*ST示例", 1.8, 9),
        ])
        price_file = work / "price.csv"
        factor_file = work / "factor.csv"
        basic_file = work / "basic.csv"
        db_file = work / "research.sqlite3"
        report_file = work / "report.json"
        price.to_csv(price_file, index=False)
        factor.to_csv(factor_file, index=False)
        basic_file.write_text("code,name\n000001,平安银行\n000002,万科A\n000003,*ST示例\n", encoding="utf-8")

        official = generate_score_snapshot(
            "2026-12-18",
            price_file=price_file,
            factor_file=factor_file,
            basic_file=basic_file,
            db_file=db_file,
        )
        preview = backfill_score_snapshots(
            start="2026-12-17",
            end="2026-12-18",
            preview=True,
            price_file=price_file,
            factor_file=factor_file,
            basic_file=basic_file,
            db_file=db_file,
            report_file=report_file,
            protected_batch=official["batch_id"],
        )
        assert preview["preview"] is True
        assert snapshot_summary("2026-12-17", db_file=db_file)["status"] == "no_snapshot"
        assert any(item["trade_date"] == "2026-12-18" for item in preview["skipped"])

        first = backfill_score_snapshots(
            start="2026-12-16",
            end="2026-12-18",
            price_file=price_file,
            factor_file=factor_file,
            basic_file=basic_file,
            db_file=db_file,
            report_file=report_file,
            protected_batch=official["batch_id"],
        )
        assert {item["trade_date"] for item in first["succeeded"]} == {"2026-12-16", "2026-12-17"}
        skipped = {item["trade_date"]: item for item in first["skipped"]}
        assert skipped["2026-12-18"]["batch_id"] == official["batch_id"]
        stale = list_scores(
            trade_date="2026-12-17",
            eligible_only=False,
            exclusion_reason="missing_trade_date",
            db_file=db_file,
            limit=10,
        )
        missing = {item["code"]: item for item in stale["stocks"]}
        assert missing["000002"]["quote_date"] == "2026-12-16"
        summary = snapshot_summary("2026-12-17", db_file=db_file)
        assert summary["pool_label"] == "按当前研究股票池回填"
        checked = verify_day_pair("2026-12-18", db_file=db_file)
        assert checked["current_equation_ok"] is True
        assert checked["previous_equation_ok"] is True
        compared = compare_score_lists("2026-12-18", db_file=db_file)
        assert compared["comparable"] is True

        rows_before = snapshot_row_count(db_file)
        second = backfill_score_snapshots(
            start="2026-12-16",
            end="2026-12-18",
            price_file=price_file,
            factor_file=factor_file,
            basic_file=basic_file,
            db_file=db_file,
            report_file=report_file,
            protected_batch=official["batch_id"],
        )
        assert second["succeeded"] == []
        assert snapshot_row_count(db_file) == rows_before
        assert snapshot_summary("2026-12-18", db_file=db_file)["batch_id"] == official["batch_id"]
        dates = {item["trade_date"]: item["batch_id"] for item in first["succeeded"]}
        assert snapshot_summary("2026-12-16", db_file=db_file)["batch_id"] == dates["2026-12-16"]
        assert snapshot_summary("2026-12-17", db_file=db_file)["batch_id"] == dates["2026-12-17"]

    print("通过：回填按历史时点取最近行情，已有批次跳过，重复执行记录数不变")


if __name__ == "__main__":
    main()
