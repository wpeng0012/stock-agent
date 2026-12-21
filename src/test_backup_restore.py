import sys
import tempfile
from pathlib import Path


BASE_DIR = Path(__file__).resolve().parents[1]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from services.backup_service import backup_database, restore_to_temp
from services.research_store import connect, initialize
from services.strategy_service import save_strategy
from services.watchlist_service import add_watch


def main():
    with tempfile.TemporaryDirectory() as directory:
        work = Path(directory)
        db_file = work / "research.sqlite3"
        initialize(db_file)
        add_watch("000566", "海南海药", "冻结备注", db_file)
        save_strategy("高分且成交额满分", {"min_score": 90, "score_amount": 40}, db_file)
        connection = connect(db_file)
        try:
            connection.execute(
                """
                INSERT INTO snapshot_current (trade_date, rule_version, batch_id)
                VALUES ('2026-12-18', 'v1', 'b18')
                """
            )
            connection.execute(
                """
                INSERT INTO close_report (
                    trade_date, batch_id, rule_version, generated_at, payload_json, markdown
                ) VALUES ('2026-12-18', 'b18', 'v1', '2026-12-21T13:41:24', '{}', 'archived')
                """
            )
            connection.commit()
        finally:
            connection.close()
        backup = backup_database(db_file, work / "backup.sqlite3")
        restored = restore_to_temp(backup, work / "restored")
        assert restored["status"] == "completed"
        assert restored["checks"]["matched"] is True
        assert restored["checks"]["right"]["watch_item"] == 1
        assert restored["checks"]["right"]["close_report"] == 1
        assert restored["checks"]["right"]["strategy_version"] >= 1
        assert restored["checks"]["right"]["snapshot_current"] == 1
    print("通过：SQLite backup API 能恢复到临时目录并核对快照、自选、策略和归档")


if __name__ == "__main__":
    main()
