import sys
import tempfile
from pathlib import Path

import pandas as pd


BASE_DIR = Path(__file__).resolve().parents[1]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from services.research_store import connect
from services.score_snapshot_service import (
    generate_score_snapshot,
    list_scores,
    score_history,
    snapshot_row_count,
    snapshot_summary,
)
from tools.screening_tools import screen_candidates


def _price_row(code, day, close=10):
    return {
        "code": code,
        "date": day,
        "open": close,
        "close": close,
        "high": close,
        "low": close,
        "volume": 1000,
        "amount": 10000,
        "turnover": 0.04,
    }


def _factor_row(code, day, name, ratio, close, ma10=11, ma20=10, turnover=0.05):
    return {
        "code": code,
        "date": day,
        "name": name,
        "close": close,
        "amount_ratio_1d": ratio,
        "turnover_ma5": turnover,
        "MA10": ma10,
        "MA20": ma20,
    }


def _write_case(work: Path):
    price = pd.DataFrame([
        _price_row("000001", "2026-12-17", 10),
        _price_row("000001", "2026-12-18", 12),
        _price_row("000002", "2026-12-17", 8),
        _price_row("000002", "2026-12-18", 12),
        _price_row("000003", "2026-12-17", 9),
        _price_row("000004", "2026-12-18", 12),
        _price_row("000005", "2026-12-18", 12),
    ])
    factor = pd.DataFrame([
        _factor_row("000001", "2026-12-17", "平安银行", 1.1, 10),
        _factor_row("000001", "2026-12-18", "平安银行", 1.8, 12),
        _factor_row("000002", "2026-12-17", "万科A", 1.1, 8),
        _factor_row("000002", "2026-12-18", "万科A", 1.3, 12),
        _factor_row("000003", "2026-12-17", "落后股", 1.8, 12),
        _factor_row("000004", "2026-12-18", "ST示例", 1.8, 12),
        _factor_row("000005", "2026-12-18", "预热不足", 1.8, 12, ma10=None, ma20=None),
    ])
    price_file = work / "price.csv"
    factor_file = work / "factor.csv"
    basic_file = work / "basic.csv"
    price.to_csv(price_file, index=False)
    factor.to_csv(factor_file, index=False)
    basic_file.write_text(
        "code,name\n000001,平安银行\n000002,万科A\n000003,落后股\n000004,ST示例\n000005,预热不足\n",
        encoding="utf-8",
    )
    return price_file, factor_file, basic_file


def main():
    with tempfile.TemporaryDirectory() as directory:
        work = Path(directory)
        price_file, factor_file, basic_file = _write_case(work)
        db_file = work / "research.sqlite3"
        first = generate_score_snapshot(
            "2026-12-18",
            price_file=price_file,
            factor_file=factor_file,
            basic_file=basic_file,
            db_file=db_file,
        )
        assert first["row_count"] == 5
        assert first["reused"] is False
        summary = snapshot_summary("2026-12-18", db_file=db_file)
        assert summary["pool_count"] == 5
        assert summary["quoted_count"] == 4
        assert summary["eligible_count"] == 2
        assert summary["qualified_90_count"] == 2
        assert summary["stale_count"] == 1

        stale = list_scores(
            trade_date="2026-12-18",
            eligible_only=False,
            exclusion_reason="missing_trade_date",
            db_file=db_file,
            limit=10,
        )
        assert stale["matched_count"] == 1
        assert stale["stocks"][0]["code"] == "000003"
        assert stale["stocks"][0]["quote_date"] == "2026-12-17"
        assert stale["stocks"][0]["score"] is None
        history = score_history("000003", db_file=db_file)
        assert history["items"][0]["exclusion_reason"] == "missing_trade_date"

        warmed = score_history("000005", db_file=db_file)
        assert warmed["items"][0]["exclusion_reason"] == "ma_warmup"
        assert warmed["items"][0]["score"] is None
        stopped = score_history("000004", db_file=db_file)
        assert stopped["items"][0]["exclusion_reason"] == "st"

        top = list_scores(trade_date="2026-12-18", limit=10, db_file=db_file)
        screened = screen_candidates(
            as_of="2026-12-18",
            top_n=10,
            factor_file=factor_file,
            history_dir=work / "history",
        )
        assert [item["code"] for item in top["stocks"]] == [item["code"] for item in screened["stocks"]]
        assert [item["score"] for item in top["stocks"]] == [item["score"] for item in screened["stocks"]]
        high = list_scores(trade_date="2026-12-18", min_score=90, limit=100, db_file=db_file)
        screened_high = screen_candidates(
            as_of="2026-12-18",
            min_score=90,
            factor_file=factor_file,
            history_dir=work / "history90",
        )
        assert [item["code"] for item in high["stocks"]] == [item["code"] for item in screened_high["stocks"]]
        for left, right in zip(high["stocks"], screened_high["stocks"]):
            assert left["score"] == right["score"]
            assert left["score_breakdown"] == right["score_breakdown"]

        again = generate_score_snapshot(
            "2026-12-18",
            price_file=price_file,
            factor_file=factor_file,
            basic_file=basic_file,
            db_file=db_file,
        )
        assert again["reused"] is True
        assert again["batch_id"] == first["batch_id"]
        assert snapshot_row_count(db_file) == 5

        price_file.write_text(price_file.read_text(encoding="utf-8") + "\n", encoding="utf-8")

        def boom():
            raise RuntimeError("模拟写入中断")

        try:
            generate_score_snapshot(
                "2026-12-18",
                price_file=price_file,
                factor_file=factor_file,
                basic_file=basic_file,
                db_file=db_file,
                fail_before_commit=boom,
            )
            raise AssertionError("中断写入应当失败")
        except RuntimeError:
            pass
        current = snapshot_summary("2026-12-18", db_file=db_file)
        assert current["batch_id"] == first["batch_id"]
        assert snapshot_row_count(db_file, first["batch_id"]) == 5
        connection = connect(db_file)
        try:
            writing = connection.execute(
                "SELECT COUNT(*) FROM market_batch WHERE status = 'writing'"
            ).fetchone()[0]
        finally:
            connection.close()
        assert writing == 0

        missing = snapshot_summary("2026-12-17", db_file=db_file)
        assert missing["status"] == "no_snapshot"

    print("通过：快照名单与筛选一致，缺日可查，重复运行不增行，中断后仍读上一份")


if __name__ == "__main__":
    main()
