import sys
import tempfile
from pathlib import Path

import pandas as pd


BASE_DIR = Path(__file__).resolve().parents[1]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from services.research_store import connect, initialize
from services.stock_detail_service import stock_signal_detail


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
            "INSERT INTO snapshot_current (trade_date, rule_version, batch_id) VALUES (?, 'v1', ?)",
            (trade_date, batch_id),
        )
        connection.executemany(
            """
            INSERT INTO score_snapshot (
                trade_date, code, rule_version, batch_id, name, eligible, exclusion_reason,
                score, score_amount, score_turnover, score_trend, close, amount_ratio_1d,
                turnover_ma5, ma10, ma20, quote_date, created_at
            ) VALUES (?, ?, 'v1', ?, ?, 1, NULL, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 't')
            """,
            [
                (
                    trade_date, item["code"], batch_id, item["name"], item["score"],
                    item["amount"], item["turnover"], item["trend"], item["close"],
                    item["amount_ratio_1d"], item["turnover_ma5"], item["ma10"], item["ma20"],
                    trade_date,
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
        factor_file = work / "factor.csv"
        price_file = work / "price.csv"
        previous = [{
            "code": "000070",
            "name": "特发信息",
            "score": 50,
            "amount": 20,
            "turnover": 0,
            "trend": 30,
            "close": 12.15,
            "amount_ratio_1d": 1.13,
            "turnover_ma5": 0.0298,
            "ma10": 12.17,
            "ma20": 11.73,
        }]
        current = [{
            "code": "000070",
            "name": "特发信息",
            "score": 100,
            "amount": 40,
            "turnover": 30,
            "trend": 30,
            "close": 12.63,
            "amount_ratio_1d": 3.09,
            "turnover_ma5": 0.0384,
            "ma10": 12.25,
            "ma20": 11.75,
        }]
        _seed(db_file, "2026-12-10", "b10", previous)
        _seed(db_file, "2026-12-11", "b11", current)
        bars = pd.DataFrame([
            {"code": "000070", "date": "2026-12-10", "open": 12.0, "close": 12.15, "amount": 100, "MA10": 12.17, "MA20": 11.73},
            {"code": "000070", "date": "2026-12-11", "open": 12.2, "close": 12.63, "amount": 300, "MA10": 12.25, "MA20": 11.75},
            {"code": "000070", "date": "2026-12-14", "open": 12.58, "close": 12.40, "amount": 200, "MA10": 12.30, "MA20": 11.80},
            {"code": "000070", "date": "2026-12-15", "open": 12.40, "close": 12.20, "amount": 180, "MA10": 12.28, "MA20": 11.82},
            {"code": "000070", "date": "2026-12-16", "open": 12.20, "close": 12.10, "amount": 160, "MA10": 12.26, "MA20": 11.84},
            {"code": "000070", "date": "2026-12-17", "open": 12.10, "close": 12.00, "amount": 150, "MA10": 12.22, "MA20": 11.86},
            {"code": "000070", "date": "2026-12-18", "open": 12.00, "close": 11.95, "amount": 140, "MA10": 12.18, "MA20": 11.88},
        ])
        bars.to_csv(factor_file, index=False)
        bars[["code", "date", "open", "close", "amount"]].to_csv(price_file, index=False)

        def loader(code):
            rows = [
                ("常用指标", "营业总收入", 100.0, 200.0, 300.0, 3927693904.65),
                ("常用指标", "归母净利润", 10.0, 20.0, 30.0, 126917402.26),
                ("盈利能力", "毛利率", 20.0, 21.0, 22.0, 23.98),
                ("盈利能力", "销售净利率", 3.0, 4.0, 5.0, 8.27),
                ("成长能力", "归属母公司净利润增长率", 1.0, 2.0, 3.0, 14.87),
                ("收益质量", "经营性现金净流量/营业总收入", 0.1, 0.2, 0.3, 0.2197),
                ("财务风险", "资产负债率", 70.0, 71.0, 72.0, 73.81),
                ("财务风险", "流动比率", 1.1, 1.2, 1.3, 1.21),
            ]
            return pd.DataFrame(
                [[section, name, *values] for section, name, *values in rows],
                columns=["选项", "指标", "20231231", "20241231", "20251231", "20260930"],
            )

        detail = stock_signal_detail(
            "000070",
            "2026-12-11",
            batch_id="b11",
            group_name="entered",
            horizon=5,
            db_file=db_file,
            factor_file=factor_file,
            price_file=price_file,
            financial_loader=loader,
            announcement_lookup=lambda code: {"20260930": "2026-10-30"},
        )
        assert detail["trade_date"] == "2026-12-11"
        assert detail["score"] == 100
        assert detail["previous"]["score"] == 50
        assert detail["chart_end"] == "2026-12-11"
        chart_dates = [item["date"] for item in detail["chart"]["points"]]
        assert chart_dates[-1] == "2026-12-11"
        assert "2026-12-14" not in chart_dates
        after_dates = [item["date"] for item in detail["after_signal"]["prices"]]
        assert after_dates == ["2026-12-14", "2026-12-15", "2026-12-16", "2026-12-17", "2026-12-18"]
        assert detail["after_signal"]["prices"][0]["open"] == 12.58
        assert detail["score_match"]["matched"] is True
        assert any("新进入" in item for item in detail["membership"]["reasons"])
        assert [item["title"] for item in detail["financials"]["periods"]] == ["2026-09-30最新"]
        assert any("无法确认当时是否已披露" in item for item in detail["financials"]["gaps"])
        assert "营业收入300.00元" not in "".join(item["text"] for item in detail["financials"]["periods"])

        missing_day = dict(detail["chart"]["points"][-1])
        assert missing_day["score"] == 100
        assert missing_day["close"] == 12.63

    print("通过：详情停在信号日，信号后价格单独列出，财务按截止日读取")


if __name__ == "__main__":
    main()
