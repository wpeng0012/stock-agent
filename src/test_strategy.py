import sys
import tempfile
from pathlib import Path


BASE_DIR = Path(__file__).resolve().parents[1]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from services.research_store import connect, initialize
from services.strategy_service import compare_strategies, run_strategy, save_strategy


def _seed(db_file: Path):
    initialize(db_file)
    connection = connect(db_file)
    try:
        connection.execute(
            """
            INSERT INTO market_batch (
                batch_id, trade_date, rule_version, status, expected_count, received_count,
                eligible_count, scored_count, qualified_90_count, stale_count,
                price_source, factor_source, source_fingerprint, coverage_json,
                created_at, published_at, validation_summary
            ) VALUES ('b18', '2026-12-18', 'v1', 'committed', 3, 3, 3, 3, 2, 0, 'test', 'test', 'b18', '{}', 't', 't', 'test')
            """
        )
        connection.execute(
            "INSERT INTO snapshot_current (trade_date, rule_version, batch_id) VALUES ('2026-12-18', 'v1', 'b18')"
        )
        rows = [
            ("000001", "甲", 100, 40, 30, 30),
            ("000002", "乙", 90, 30, 30, 30),
            ("000003", "丙", 80, 20, 30, 30),
        ]
        connection.executemany(
            """
            INSERT INTO score_snapshot (
                trade_date, code, rule_version, batch_id, name, eligible, exclusion_reason,
                score, score_amount, score_turnover, score_trend, close, amount_ratio_1d,
                turnover_ma5, ma10, ma20, quote_date, created_at
            ) VALUES ('2026-12-18', ?, 'v1', 'b18', ?, 1, NULL, ?, ?, ?, ?, 10, 1.6, 0.05, 11, 10, '2026-12-18', 't')
            """,
            rows,
        )
        connection.commit()
    finally:
        connection.close()


def main():
    with tempfile.TemporaryDirectory() as directory:
        work = Path(directory)
        db_file = work / "research.sqlite3"
        price_file = work / "price.csv"
        price_file.write_text("code,date,open,close\n", encoding="utf-8")
        _seed(db_file)
        first = save_strategy("高分且成交额满分", {"min_score": 90, "score_amount": 40}, db_file)
        second = save_strategy("同样条件另一名称", {"min_score": 90, "score_amount": 40}, db_file)
        run1 = run_strategy(first["version_id"], "2026-12-18", db_file)
        run2 = run_strategy(first["version_id"], "2026-12-18", db_file)
        assert run1["codes"] == ["000001"]
        assert run2["codes"] == run1["codes"]
        assert run2["count"] == run1["count"]
        assert run2["reused"] is True
        compared = compare_strategies(
            first["version_id"], second["version_id"], "2026-12-18", 5, db_file, price_file,
        )
        for horizon, window in compared["windows"].items():
            assert window["same_day_equal_weight_diff"] in (None, 0, 0.0)
            assert window["left_signal_count"] == window["right_signal_count"]
        v1 = compare_strategies(first["version_id"], "v1", "2026-12-18", 5, db_file, price_file)
        assert v1["windows"]["5"]["left_signal_count"] == 1
        assert v1["windows"]["5"]["right_signal_count"] == 2
    print("通过：策略版本可保存重跑，相同条件不同名称的比较差值为空或零")


if __name__ == "__main__":
    main()
