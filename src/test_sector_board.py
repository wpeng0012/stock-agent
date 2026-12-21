import sys
import tempfile
from pathlib import Path


BASE_DIR = Path(__file__).resolve().parents[1]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from services.research_store import connect, initialize
from services.sector_board_service import list_sectors, save_sector_snapshot, sector_members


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
            ) VALUES ('b18', '2026-12-18', 'v1', 'committed', 2, 2, 2, 2, 1, 0, 'test', 'test', 'b18', '{}', 't', 't', 'test')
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
            ) VALUES ('2026-12-18', ?, 'v1', 'b18', ?, 1, NULL, ?, 40, 30, 30, 10, 1.6, 0.05, 11, 10, '2026-12-18', 't')
            """,
            [("000001", "高分", 100), ("000002", "低分", 70)],
        )
        connection.commit()
    finally:
        connection.close()


def main():
    with tempfile.TemporaryDirectory() as directory:
        db_file = Path(directory) / "research.sqlite3"
        _seed(db_file)
        missing = list_sectors("2026-12-11", db_file=db_file)
        assert missing["status"] == "no_history"
        save_sector_snapshot(
            "2026-12-18",
            [{
                "sector_name": "化学制药",
                "change_pct": 1.2,
                "members": [{"code": "000001", "name": "高分"}, {"code": "000002", "name": "低分"}],
            }],
            collected_at="2026-12-21T16:00:00",
            db_file=db_file,
            source="sina_industry",
        )
        board = list_sectors("2026-12-18", db_file=db_file)
        assert board["status"] == "completed"
        assert board["sectors"][0]["high_score_count"] == 1
        members = sector_members("2026-12-18", "化学制药", db_file=db_file)
        assert members["counts_match"] is True
        assert members["listed_high_score_count"] == 1
        assert members["high_score_members"][0]["code"] == "000001"
        gap = list_sectors("2026-12-17", db_file=db_file)
        assert gap["status"] == "no_history"
        assert "2026-12-18" in gap["message"]
    print("通过：板块快照可点进高分名单，无历史成分的日期提示缺口")


if __name__ == "__main__":
    main()
