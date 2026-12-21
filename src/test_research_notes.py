import sys
import tempfile
from pathlib import Path

import pandas as pd


BASE_DIR = Path(__file__).resolve().parents[1]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from services.research_note_service import add_note, export_notes, list_notes
from services.research_store import connect, initialize


def main():
    with tempfile.TemporaryDirectory() as directory:
        work = Path(directory)
        db_file = work / "research.sqlite3"
        price_file = work / "price.csv"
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
                ) VALUES ('b11', '2026-12-11', 'v1', 'committed', 1, 1, 1, 1, 1, 0, 'test', 'test', 'b11', '{}', 't', 't', 'test')
                """
            )
            connection.execute(
                "INSERT INTO snapshot_current (trade_date, rule_version, batch_id) VALUES ('2026-12-11', 'v1', 'b11')"
            )
            connection.commit()
        finally:
            connection.close()
        rows = []
        prices = {
            "2026-12-11": 10.0,
            "2026-12-14": 10.0,
            "2026-12-15": 10.2,
            "2026-12-16": 10.1,
            "2026-12-17": 9.8,
            "2026-12-18": 9.5,
        }
        for day, close in prices.items():
            rows.append({"code": "000070", "date": day, "open": close, "close": close})
        pd.DataFrame(rows).to_csv(price_file, index=False)
        note = add_note("000070", "2026-12-11", "观察进入", "波动大", "2026-12-18", db_file=db_file)
        assert note["batch_id"] == "b11"
        found = list_notes(code="000070", trade_date="2026-12-11", strategy_version="v1", db_file=db_file, price_file=price_file)
        assert found[0]["reason"] == "观察进入"
        assert found[0]["followup"]["1"] == 0
        assert found[0]["followup"]["5"] == 9.5 / 10.0 - 1
        assert found[0]["followup"]["20"] is None
        csv_text = export_notes(found, "csv")
        md_text = export_notes(found, "markdown")
        assert "观察进入" in csv_text
        assert "观察进入" in md_text
    print("通过：研究记录绑定批次，观察期未结束留空，可按条件检索并导出")


if __name__ == "__main__":
    main()
