import sys
import tempfile
from pathlib import Path

import pandas as pd


BASE_DIR = Path(__file__).resolve().parents[1]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from services.market_overview_service import market_overview
from services.research_store import connect, initialize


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
            ) VALUES ('b18', '2026-12-18', 'v1', 'committed', 4, 4, 3, 3, 2, 1, 'test', 'test', 'b18', '{}', 't', 't', 'test')
            """
        )
        connection.execute(
            "INSERT INTO snapshot_current (trade_date, rule_version, batch_id) VALUES ('2026-12-18', 'v1', 'b18')"
        )
        connection.executemany(
            """
            INSERT INTO score_snapshot (
                trade_date, code, rule_version, batch_id, name, eligible, exclusion_reason,
                score, score_amount, score_turnover, score_trend, close, amount_ratio_1d,
                turnover_ma5, ma10, ma20, quote_date, created_at
            ) VALUES ('2026-12-18', ?, 'v1', 'b18', ?, ?, ?, ?, 40, 30, 30, 10, 1.6, 0.05, 11, 10, '2026-12-18', 't')
            """,
            [
                ("000001", "上涨", 1, None, 90),
                ("000002", "下跌", 1, None, 80),
                ("000003", "平盘", 1, None, 100),
                ("000004", "缺行情", 0, "missing_trade_date", None),
            ],
        )
        connection.execute(
            """
            INSERT INTO signal_event (trade_date, code, group_name, rule_version, batch_id, name, score)
            VALUES ('2026-12-18', '000001', 'entered', 'v1', 'b18', '上涨', 90)
            """
        )
        connection.commit()
    finally:
        connection.close()


def main():
    with tempfile.TemporaryDirectory() as directory:
        work = Path(directory)
        db_file = work / "research.sqlite3"
        price_file = work / "price.csv"
        _seed(db_file)
        pd.DataFrame([
            {"code": "000001", "date": "2026-12-17", "close": 10, "amount": 100},
            {"code": "000001", "date": "2026-12-18", "close": 11, "amount": 200},
            {"code": "000002", "date": "2026-12-17", "close": 10, "amount": 100},
            {"code": "000002", "date": "2026-12-18", "close": 9, "amount": 150},
            {"code": "000003", "date": "2026-12-17", "close": 10, "amount": 100},
            {"code": "000003", "date": "2026-12-18", "close": 10, "amount": 80},
        ]).to_csv(price_file, index=False)
        result = market_overview("2026-12-18", db_file, price_file)
        assert result["up_count"] + result["down_count"] + result["flat_count"] == result["comparable_count"]
        assert result["comparable_count"] == 3
        assert result["missing_count"] == 1
        assert result["missing"][0]["code"] == "000004"
        assert result["amount"] == 430
        assert result["eligible_count"] == 3
        assert result["qualified_90_count"] == 2
        assert abs(result["qualified_ratio"] - 2 / 3) < 1e-12
        assert result["entered_count"] == 1
    print("通过：涨跌平之和等于可比股票数，缺行情单列，高分占比以可评分为分母")


if __name__ == "__main__":
    main()
