import sys
import tempfile
from pathlib import Path

import pandas as pd


BASE_DIR = Path(__file__).resolve().parents[1]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from services.market_calendar import horizon_window
from services.research_store import connect, initialize
from services.signal_research_service import (
    GROUPS,
    HORIZONS,
    compare_entered_still,
    ensure_signal_research,
    export_signal_samples_csv,
    list_signal_samples,
    signal_day_summary,
    signal_return_summary,
)


def _seed(db_file: Path, trade_date: str, batch_id: str, stocks, pool_count=None):
    initialize(db_file)
    connection = connect(db_file)
    try:
        coverage = {
            "pool_count": pool_count if pool_count is not None else len(stocks),
            "pool_label": "当前研究股票池",
        }
        eligible = sum(1 for item in stocks if item["eligible"])
        qualified = sum(1 for item in stocks if item["eligible"] and item["score"] is not None and item["score"] >= 90)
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
                eligible, eligible, qualified, batch_id, str(coverage).replace("'", '"'),
            ),
        )
        connection.execute(
            "INSERT INTO snapshot_current (trade_date, rule_version, batch_id) VALUES (?, 'v1', ?)",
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
                    1 if item["eligible"] else 0, item.get("exclusion_reason"),
                    item.get("score"), trade_date,
                )
                for item in stocks
            ],
        )
        connection.commit()
    finally:
        connection.close()


def _stock(code, name, score, eligible=True, reason=None):
    return {
        "code": code,
        "name": name,
        "score": score,
        "eligible": eligible,
        "exclusion_reason": reason,
    }


def main():
    assert horizon_window("2026-12-11", 1) == ("2026-12-14", "2026-12-14")
    assert horizon_window("2026-12-11", 5) == ("2026-12-14", "2026-12-18")

    with tempfile.TemporaryDirectory() as directory:
        work = Path(directory)
        db_file = work / "research.sqlite3"
        price_file = work / "price.csv"
        action_file = work / "missing_actions.csv"
        previous = [
            _stock("000001", "仍在股", 90),
            _stock("000002", "离开股", 100),
            _stock("000003", "预热股", None, eligible=False, reason="missing_score_fields"),
            _stock("000004", "新进股", 80),
            _stock("000005", "缺开盘", 70),
            _stock("000006", "期末停牌", 60),
        ]
        current = [
            _stock("000001", "仍在股", 100),
            _stock("000002", "离开股", 80),
            _stock("000004", "新进股", 90),
            _stock("000005", "缺开盘", 90),
            _stock("000006", "期末停牌", 90),
            _stock("000003", "预热股", None, eligible=False, reason="missing_score_fields"),
        ]
        _seed(db_file, "2026-12-10", "b10", previous)
        _seed(db_file, "2026-12-11", "b11", current)
        _seed(
            db_file,
            "2026-01-05",
            "b0105",
            [_stock("000001", "仍在股", None, eligible=False, reason="missing_score_fields")],
        )
        _seed(
            db_file,
            "2026-01-30",
            "b0130",
            [_stock("000001", "仍在股", 80)],
        )
        prices = pd.DataFrame([
            {"code": "000001", "date": "2026-12-11", "open": 10, "close": 10},
            {"code": "000001", "date": "2026-12-14", "open": 10, "close": 11},
            {"code": "000001", "date": "2026-12-15", "open": 11, "close": 12},
            {"code": "000001", "date": "2026-12-16", "open": 12, "close": 12},
            {"code": "000001", "date": "2026-12-17", "open": 12, "close": 13},
            {"code": "000001", "date": "2026-12-18", "open": 13, "close": 13},
            {"code": "000002", "date": "2026-12-14", "open": 20, "close": 19},
            {"code": "000004", "date": "2026-12-14", "open": 8, "close": 8.8},
            {"code": "000005", "date": "2026-12-14", "open": None, "close": 9},
            {"code": "000006", "date": "2026-12-14", "open": 7, "close": 7},
        ])
        prices.to_csv(price_file, index=False)

        first = ensure_signal_research(db_file, price_file, action_file)
        assert first["reused"] is False
        day = signal_day_summary("2026-12-11", db_file, price_file, action_file)
        assert day["group_counts"]["entered"] == 3
        assert day["group_counts"]["still"] == 1
        assert day["group_counts"]["left"] == 1
        assert day["eligible_count"] == 5
        assert day["qualified_90_count"] == 4

        warmup = signal_day_summary("2026-01-05", db_file, price_file, action_file)
        assert warmup["eligible_count"] == 0
        assert warmup["qualified_90_count"] == 0
        assert warmup["warmup_note"] == "当日无人可评分"
        scored_none = signal_day_summary("2026-01-30", db_file, price_file, action_file)
        assert scored_none["eligible_count"] == 1
        assert scored_none["qualified_90_count"] == 0
        assert scored_none["warmup_note"] == "有人可评分但无人达标"

        one_day = signal_return_summary("entered", 1, "2026-12-11", db_file, price_file, action_file)
        samples = {item["code"]: item for item in list_signal_samples("entered", 1, "2026-12-11", db_file, price_file=price_file)}
        assert samples["000004"]["start_date"] == "2026-12-14"
        assert samples["000004"]["end_date"] == "2026-12-14"
        assert abs(samples["000004"]["interval_return"] - (8.8 / 8 - 1)) < 1e-12
        assert samples["000005"]["exclusion_reason"] == "missing_open"
        assert samples["000005"]["interval_return"] is None
        five = {item["code"]: item for item in list_signal_samples("still", 5, "2026-12-11", db_file, price_file=price_file)}
        assert five["000001"]["end_date"] == "2026-12-18"
        assert abs(five["000001"]["interval_return"] - (13 / 10 - 1)) < 1e-12
        halted = {item["code"]: item for item in list_signal_samples("entered", 5, "2026-12-11", db_file, price_file=price_file)}
        assert halted["000006"]["exclusion_reason"] == "missing_close"
        assert halted["000006"]["interval_return"] is None

        late = signal_return_summary("still", 5, "2026-12-11", db_file, price_file, action_file)
        # 本地行情截止 12-18，12-11 的 5 日窗口刚好结束，不应记观察期未结束。
        assert all(item["reason"] != "observation_incomplete" for item in late["missing_reasons"])

        prices_short = prices[prices["date"] <= "2026-12-16"]
        short_file = work / "price_short.csv"
        prices_short.to_csv(short_file, index=False)
        ensure_signal_research(db_file, short_file, action_file, force=True)
        incomplete = list_signal_samples("still", 5, "2026-12-11", db_file, price_file=short_file)
        assert incomplete[0]["exclusion_reason"] == "observation_incomplete"
        assert incomplete[0]["interval_return"] is None

        ensure_signal_research(db_file, price_file, action_file, force=True)
        compared = compare_entered_still(1, "2026-12-11", db_file, price_file, action_file)
        assert compared["same_day"]["common_date_count"] == 1
        entered_valid = compared["entered"]["valid_count"]
        still_valid = compared["still"]["valid_count"]
        samples_entered = list_signal_samples("entered", 1, "2026-12-11", db_file, price_file=price_file)
        assert sum(1 for item in samples_entered if item["status"] == "valid") == entered_valid
        exported = export_signal_samples_csv("entered", 1, "2026-12-11", db_file, price_file)
        assert "信号后区间涨跌幅" in exported
        assert "本地没有完整的除权除息" in exported
        assert exported.count("\n") >= entered_valid + 2
        assert compared["corporate_action_note"]
        assert still_valid == 1
        assert one_day["metric_name"] == "信号后区间涨跌幅"

        for group_name in GROUPS:
            for horizon in HORIZONS:
                summary = signal_return_summary(group_name, horizon, "2026-12-11", db_file, price_file, action_file)
                samples = list_signal_samples(
                    group_name, horizon, "2026-12-11", db_file,
                    price_file=price_file, corporate_action_file=action_file,
                )
                excluded = sum(item["count"] for item in summary["missing_reasons"])
                assert summary["valid_count"] + excluded == summary["signal_count"]
                assert sum(1 for item in samples if item["status"] == "valid") == summary["valid_count"]
                assert len(samples) == summary["signal_count"]
                for item in samples:
                    if item["exclusion_reason"] == "observation_incomplete":
                        assert item["interval_return"] is None

        again = ensure_signal_research(db_file, price_file, action_file)
        assert again["reused"] is True
        repeat = signal_return_summary("entered", 1, "2026-12-11", db_file, price_file, action_file)
        assert repeat["valid_count"] == entered_valid
        assert repeat["mean_return"] == compared["entered"]["mean_return"]

        action_file.write_text("code,ex_date\n000004,2026-12-14\n", encoding="utf-8")
        ensure_signal_research(db_file, price_file, action_file, force=True)
        marked = {
            item["code"]: item
            for item in list_signal_samples(
                "entered", 1, "2026-12-11", db_file,
                price_file=price_file, corporate_action_file=action_file,
            )
        }
        assert marked["000004"]["exclusion_reason"] == "corporate_action"
        assert marked["000004"]["corporate_action"] is True

    print("通过：跨周末窗口、缺开盘、期末停牌、观察期未结束和公司行为缺失都能按口径计算")


if __name__ == "__main__":
    main()
