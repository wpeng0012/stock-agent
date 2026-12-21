import sys
import tempfile
from pathlib import Path


BASE_DIR = Path(__file__).resolve().parents[1]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from services.research_store import connect, initialize
from services.announcement_timeline_service import ingest_announcements
from services.watchlist_service import add_watch, list_watch, sync_watch_alerts


def _seed(db_file: Path, trade_date: str, batch_id: str, stocks):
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
            (batch_id, trade_date, len(stocks), len(stocks), len(stocks), len(stocks), 1, batch_id),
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
                    1 if item["eligible"] else 0, item.get("reason"), item.get("score"), trade_date,
                )
                for item in stocks
            ],
        )
        connection.commit()
    finally:
        connection.close()


def main():
    with tempfile.TemporaryDirectory() as directory:
        db_file = Path(directory) / "research.sqlite3"
        previous = [
            {"code": "000001", "name": "入选股", "eligible": True, "score": 80},
            {"code": "000002", "name": "离开股", "eligible": True, "score": 100},
            {"code": "000003", "name": "缺行情", "eligible": True, "score": 90},
        ]
        current = [
            {"code": "000001", "name": "入选股", "eligible": True, "score": 95},
            {"code": "000002", "name": "离开股", "eligible": True, "score": 70},
            {"code": "000003", "name": "缺行情", "eligible": False, "score": None, "reason": "missing_trade_date"},
        ]
        _seed(db_file, "2026-12-17", "b17", previous)
        _seed(db_file, "2026-12-18", "b18", current)
        add_watch("000001", "入选股", "看进入", db_file)
        add_watch("000002", "离开股", db_file=db_file)
        add_watch("000003", "缺行情", db_file=db_file)
        first = sync_watch_alerts("2026-12-18", db_file)
        kinds = {item["code"]: item["kind"] for item in first["alerts"] if item["batch_id"] == "b18"}
        assert kinds == {"000001": "entered", "000002": "left", "000003": "no_score"}
        created = {item["code"]: item["created_at"] for item in first["alerts"]}
        second = sync_watch_alerts("2026-12-18", db_file)
        assert second["alert_count"] == first["alert_count"]
        assert {item["code"]: item["created_at"] for item in second["alerts"]} == created

        revised = [
            {"code": "000001", "name": "入选股", "eligible": True, "score": 96},
            {"code": "000002", "name": "离开股", "eligible": True, "score": 71},
            {"code": "000003", "name": "缺行情", "eligible": False, "score": None, "reason": "missing_trade_date"},
        ]
        _seed(db_file, "2026-12-18", "b18b", revised)
        third = sync_watch_alerts("2026-12-18", db_file)
        batches = sorted({item["batch_id"] for item in third["alerts"]})
        assert batches == ["b18", "b18b"]
        assert third["alert_count"] == 6

        ingest_announcements("000001", [{
            "title": "关于股东减持计划的公告",
            "published_at": "2026-12-18",
            "source_url": "http://example/reduce",
        }], db_file)
        noticed = sync_watch_alerts("2026-12-18", db_file)
        assert len(noticed["notices"]) == 1
        again_notice = sync_watch_alerts("2026-12-18", db_file)
        assert len(again_notice["notices"]) == 1
        add_watch("000001", note="重启后仍在", db_file=db_file)
        kept = {item["code"]: item for item in list_watch(db_file)}
        assert kept["000001"]["note"] == "重启后仍在"
        assert kept["000002"]["name"] == "离开股"
    print("通过：自选覆盖进入、离开和缺行情，同一批次不重复提醒，修订可追溯，备注保留")


if __name__ == "__main__":
    main()
