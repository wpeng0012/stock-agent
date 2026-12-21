import sys
import tempfile
from pathlib import Path

import pandas as pd


BASE_DIR = Path(__file__).resolve().parents[1]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from services.close_report_service import generate_close_report, load_close_report
from services.research_store import connect, initialize
from services.watchlist_service import add_watch, sync_watch_alerts


def _seed_day(db_file: Path, trade_date: str, batch_id: str, stocks):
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
            ) VALUES (?, ?, 'v1', 'committed', ?, ?, ?, ?, ?, 0, 'test', 'test', ?, '{}', 't', 't', 'test')
            """,
            (
                batch_id, trade_date, len(stocks), len(stocks),
                sum(1 for item in stocks if item.get("eligible", True)),
                sum(1 for item in stocks if item.get("score") is not None),
                sum(1 for item in stocks if item.get("score") is not None and item["score"] >= 90),
                batch_id,
            ),
        )
        connection.execute(
            "INSERT OR REPLACE INTO snapshot_current (trade_date, rule_version, batch_id) VALUES (?, 'v1', ?)",
            (trade_date, batch_id),
        )
        connection.executemany(
            """
            INSERT INTO score_snapshot (
                trade_date, code, rule_version, batch_id, name, eligible, exclusion_reason,
                score, score_amount, score_turnover, score_trend, close, amount_ratio_1d,
                turnover_ma5, ma10, ma20, quote_date, created_at
            ) VALUES (?, ?, 'v1', ?, ?, ?, ?, ?, 40, 30, 30, 10, 1.6, 0.05, 11, 10, ?, 't')
            """,
            [
                (
                    trade_date, item["code"], batch_id, item["name"],
                    1 if item.get("eligible", True) else 0, item.get("reason"), item.get("score"), trade_date,
                )
                for item in stocks
            ],
        )
        connection.commit()
    finally:
        connection.close()


def main():
    with tempfile.TemporaryDirectory() as directory:
        work = Path(directory)
        db_file = work / "research.sqlite3"
        price_file = work / "price.csv"
        previous = [
            {"code": "000001", "name": "仍在股", "score": 95},
            {"code": "000002", "name": "离开股", "score": 92},
            {"code": "000003", "name": "新进股", "score": 80},
        ]
        current = [
            {"code": "000001", "name": "仍在股", "score": 96},
            {"code": "000002", "name": "离开股", "score": 70},
            {"code": "000003", "name": "新进股", "score": 91},
        ]
        _seed_day(db_file, "2026-12-17", "b17", previous)
        _seed_day(db_file, "2026-12-18", "b18", current)
        rows = []
        for day, close in (("2026-12-17", 10.0), ("2026-12-18", 10.5)):
            for code in ("000001", "000002", "000003"):
                rows.append({"code": code, "date": day, "open": close, "close": close, "amount": 1000})
        pd.DataFrame(rows).to_csv(price_file, index=False)
        add_watch("000003", "新进股", "先看进入", db_file)
        first = generate_close_report(
            "2026-12-18", db_file=db_file, price_file=price_file, include_financials=False,
        )
        assert first["status"] == "completed"
        assert first["batch_id"] == "b18"
        assert first["overview"]["qualified_90_count"] == 2
        assert first["overview"]["entered_count"] == 1
        assert first["overview"]["still_count"] == 1
        assert first["overview"]["left_count"] == 1
        assert "2 / 3" in first["markdown"]
        assert first["watch"]["items"][0]["note"] == "先看进入"
        generated_at = first["generated_at"]
        add_watch("000003", note="后来改的备注", db_file=db_file)
        alerts_before = sync_watch_alerts("2026-12-18", db_file)["alert_count"]
        second = generate_close_report(
            "2026-12-18", db_file=db_file, price_file=price_file, include_financials=False,
        )
        assert second["reused"] is True
        assert second["generated_at"] == generated_at
        assert second["watch"]["items"][0]["note"] == "先看进入"
        assert "先看进入" in second["markdown"]
        assert "后来改的备注" not in second["markdown"]
        loaded = load_close_report("2026-12-18", db_file=db_file)
        assert loaded["markdown"] == first["markdown"]
        alerts_after = sync_watch_alerts("2026-12-18", db_file)["alert_count"]
        assert alerts_after == alerts_before
        connection = connect(db_file)
        try:
            count = connection.execute("SELECT COUNT(*) FROM close_report").fetchone()[0]
        finally:
            connection.close()
        assert count == 1
    print("通过：收盘日报绑定批次，重复生成不新增报告，自选备注按生成时冻结")


if __name__ == "__main__":
    main()
