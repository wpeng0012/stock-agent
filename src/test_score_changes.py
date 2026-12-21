import json
import sys
import tempfile
from pathlib import Path


BASE_DIR = Path(__file__).resolve().parents[1]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from services.research_store import connect, initialize
from services.score_change_service import compare_score_lists, consecutive_high_days
from services.score_snapshot_service import snapshot_row_count


def _row(code, name, score, amount, turnover, trend, eligible=True, reason=None, quote_date=None):
    return {
        "code": code,
        "name": name,
        "eligible": eligible,
        "exclusion_reason": reason,
        "score": score,
        "score_amount": amount,
        "score_turnover": turnover,
        "score_trend": trend,
        "quote_date": quote_date,
    }


def _seed(db_file: Path, trade_date: str, batch_id: str, stocks, pool_count=None):
    initialize(db_file)
    connection = connect(db_file)
    try:
        coverage = {
            "pool_count": pool_count if pool_count is not None else len(stocks),
            "pool_label": "当前研究股票池",
        }
        connection.execute(
            """
            INSERT INTO market_batch (
                batch_id, trade_date, rule_version, status, expected_count, received_count,
                eligible_count, scored_count, qualified_90_count, stale_count,
                price_source, factor_source, source_fingerprint, coverage_json,
                created_at, published_at, validation_summary
            ) VALUES (?, ?, 'v1', 'committed', ?, ?, ?, ?, ?, 0, 'test', 'test', ?, ?, 't', 't', 'test')
            """,
            (
                batch_id, trade_date, len(stocks), len(stocks),
                sum(1 for item in stocks if item["eligible"]),
                sum(1 for item in stocks if item["eligible"]),
                sum(1 for item in stocks if item["eligible"] and (item["score"] or 0) >= 90),
                batch_id, json.dumps(coverage, ensure_ascii=False),
            ),
        )
        connection.executemany(
            """
            INSERT INTO score_snapshot (
                trade_date, code, rule_version, batch_id, name, eligible, exclusion_reason,
                score, score_amount, score_turnover, score_trend, close, amount_ratio_1d,
                turnover_ma5, ma10, ma20, quote_date, created_at
            ) VALUES (?, ?, 'v1', ?, ?, ?, ?, ?, ?, ?, ?, 10, 1.2, 0.05, 10, 10, ?, 't')
            """,
            [
                (
                    trade_date, item["code"], batch_id, item["name"],
                    1 if item["eligible"] else 0, item["exclusion_reason"],
                    item["score"], item["score_amount"], item["score_turnover"], item["score_trend"],
                    item["quote_date"] or trade_date,
                )
                for item in stocks
            ],
        )
        connection.execute(
            """
            INSERT INTO snapshot_current (trade_date, rule_version, batch_id)
            VALUES (?, 'v1', ?)
            ON CONFLICT(trade_date, rule_version) DO UPDATE SET batch_id = excluded.batch_id
            """,
            (trade_date, batch_id),
        )
        connection.commit()
    finally:
        connection.close()


DAY1 = [
    _row("000001", "甲", 80, 20, 30, 30),
    _row("000002", "乙", 90, 30, 30, 30),
    _row("000003", "丙", 100, 40, 30, 30),
    _row("000004", "丁", None, None, None, None, eligible=False, reason="missing_trade_date", quote_date="2026-12-15"),
    _row("000005", "戊", 90, 30, 30, 30),
]
DAY2 = [
    _row("000001", "甲", 90, 30, 30, 30),
    _row("000002", "乙", 90, 30, 30, 30),
    _row("000003", "丙", 80, 20, 30, 30),
    _row("000004", "丁", 90, 30, 30, 30),
    _row("000005", "戊", None, None, None, None, eligible=False, reason="missing_trade_date", quote_date="2026-12-16"),
]


def main():
    with tempfile.TemporaryDirectory() as directory:
        db_file = Path(directory) / "research.sqlite3"
        _seed(db_file, "2026-12-16", "b16", DAY1)
        compared = compare_score_lists("2026-12-17", db_file=db_file)
        assert compared["status"] == "no_snapshot"

        only_first = compare_score_lists("2026-12-16", kind="entered", db_file=db_file)
        assert only_first["status"] == "incomparable"
        assert only_first["entered_count"] is None
        assert only_first["still_count"] is None
        assert only_first["left_count"] is None
        assert only_first["entered_label"] == "无法对照"
        assert "无法对照" in only_first["message"]
        assert only_first["stocks"] == []
        assert all(item["consecutive_label"].startswith("至少 ") for item in only_first["qualified_stocks"])

        _seed(db_file, "2026-12-17", "b17", DAY2)
        entered = compare_score_lists("2026-12-17", kind="entered", db_file=db_file)
        still = compare_score_lists("2026-12-17", kind="still", db_file=db_file)
        left = compare_score_lists("2026-12-17", kind="left", db_file=db_file)
        summary = compare_score_lists("2026-12-17", db_file=db_file)
        assert summary["comparable"] is True
        assert summary["trade_date"] == "2026-12-17"
        assert summary["previous_trade_date"] == "2026-12-16"
        assert summary["current_batch_id"] == "b17"
        assert summary["previous_batch_id"] == "b16"
        assert summary["qualified_count"] == entered["matched_count"] + still["matched_count"]
        assert summary["previous_qualified_count"] == left["matched_count"] + still["matched_count"]
        assert [item["code"] for item in entered["stocks"]] == ["000001", "000004"]
        assert entered["stocks"][0]["score"] == 90
        assert entered["stocks"][0]["score_breakdown"] == {"amount": 30, "turnover": 30, "trend": 30}
        assert entered["stocks"][0]["score_change"]["status"] == "compared"
        assert entered["stocks"][0]["score_change"]["total"] == 10
        assert entered["stocks"][1]["score_change"]["status"] == "no_previous_score"
        assert "上期无评分" in entered["stocks"][1]["previous_score_note"]
        assert "缺当天行情" in entered["stocks"][1]["previous_score_note"]
        assert [item["code"] for item in still["stocks"]] == ["000002"]
        assert still["stocks"][0]["previous_score"] == 90
        assert still["stocks"][0]["score"] == 90
        assert still["stocks"][0]["consecutive_days"] == 2
        assert still["stocks"][0]["consecutive_determined"] is False
        assert still["stocks"][0]["consecutive_label"] == "至少 2 个交易日"
        assert [item["code"] for item in left["stocks"]] == ["000003", "000005"]
        assert left["stocks"][0]["score_change"]["status"] == "compared"
        assert left["stocks"][0]["score_change"]["total"] == -20
        assert left["stocks"][0]["score_change"]["amount"] == -20
        assert left["stocks"][1]["score_change"]["status"] == "no_current_score"
        assert "本次无评分" in left["stocks"][1]["score_change"]["reason_text"]
        assert "2026-12-16" in left["stocks"][1]["score_change"]["reason_text"]
        entered_again = compare_score_lists("2026-12-17", kind="entered", db_file=db_file)
        assert [item["code"] for item in entered_again["stocks"]] == [item["code"] for item in entered["stocks"]]

        before = snapshot_row_count(db_file)
        compare_score_lists("2026-12-17", kind="still", db_file=db_file)
        assert snapshot_row_count(db_file) == before

        gap_db = Path(directory) / "gap.sqlite3"
        _seed(gap_db, "2026-12-16", "g16", DAY1)
        _seed(gap_db, "2026-12-18", "g18", DAY2)
        gap = compare_score_lists("2026-12-18", db_file=gap_db)
        assert gap["status"] == "incomparable"
        assert gap["previous_trade_date"] == "2026-12-17"
        assert gap["previous_batch_id"] is None
        assert "缺少上一交易日快照" in gap["message"]
        streak = consecutive_high_days("000002", "2026-12-18", db_file=gap_db)
        assert streak["consecutive_label"] == "至少 1 个交易日"

        determined_db = Path(directory) / "determined.sqlite3"
        _seed(determined_db, "2026-12-16", "d16", [
            _row("000002", "乙", 80, 20, 30, 30),
        ])
        _seed(determined_db, "2026-12-17", "d17", [
            _row("000002", "乙", 90, 30, 30, 30),
        ])
        _seed(determined_db, "2026-12-18", "d18", [
            _row("000002", "乙", 100, 40, 30, 30),
        ])
        determined = consecutive_high_days("000002", "2026-12-18", db_file=determined_db)
        assert determined["consecutive_days"] == 2
        assert determined["consecutive_determined"] is True
        assert determined["consecutive_label"] == "2 个交易日"

        revision_db = Path(directory) / "revision.sqlite3"
        _seed(revision_db, "2026-12-17", "r17", DAY1)
        _seed(revision_db, "2026-12-18", "r18a", DAY2)
        _seed(revision_db, "2026-12-18", "r18b", DAY2)
        revision = compare_score_lists("2026-12-18", db_file=revision_db)
        assert revision["current_batch_id"] == "r18b"
        assert revision["previous_batch_id"] == "r17"
        assert revision["previous_trade_date"] == "2026-12-17"

    print("通过：相邻交易日可对照，缺上期或中间缺日都不能对照")
    print("通过：新进入、仍在、离开的归属、分差和连续天数正确")


if __name__ == "__main__":
    main()
