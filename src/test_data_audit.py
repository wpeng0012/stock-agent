import json
import sys
import tempfile
from datetime import datetime
from pathlib import Path


BASE_DIR = Path(__file__).resolve().parents[1]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from services.data_audit_service import audit_market_data, write_audit_outputs
from services.session_status import describe_session


PRICE_HEADER = "code,date,open,close,high,low,volume,amount,turnover\n"
FACTOR_HEADER = (
    "code,date,name,open,close,high,low,volume,amount,turnover,"
    "prev_amount,amount_ratio_1d,amount_ma5_prev,amount_ratio_5d,"
    "MA5,MA10,MA20,turnover_ma5,turnover_ma30_prev,turnover_ratio_30d,"
    "ma_alignment,ma5_ma10_cross,ma20_slope_5d,distance_ma20,"
    "return_1d,return_5d,return_20d,macd_dif,macd_dea,macd_hist,macd_cross,"
    "rsi6,kdj_k,kdj_d,kdj_j,kdj_cross,atr14,atr14_pct,drawdown_20d,drawdown_60d,"
    "relative_strength_5d,relative_strength_20d\n"
)


def _factor_row(code, day, name, close=10):
    return (
        f"{code},{day},{name},{close},{close},{close},{close},1000,10000,0.04,"
        f"8000,1.25,9000,1.1,{close},{close},{close},0.04,0.03,1.2,"
        "mixed,none,0,0,0,0,0,0,0,0,none,50,50,50,50,none,0.1,0.01,0,0,0,0\n"
    )


def main():
    with tempfile.TemporaryDirectory() as temporary_dir:
        work = Path(temporary_dir)
        price = work / "price.csv"
        factor = work / "factor.csv"
        basic = work / "basic.csv"
        failed = work / "failed.csv"
        update = work / "update.json"
        price.write_text(
            PRICE_HEADER
            + "000001,2026-12-17,10,10,10,10,1000,10000,0.04\n"
            + "000001,2026-12-18,10,10.2,10.3,10,1200,12000,0.05\n"
            + "000002,2026-12-17,8,8,8.1,7.9,900,7200,0.03\n",
            encoding="utf-8",
        )
        factor.write_text(
            FACTOR_HEADER
            + _factor_row("000001", "2026-12-17", "平安银行")
            + _factor_row("000001", "2026-12-18", "平安银行", 10.2)
            + _factor_row("000002", "2026-12-17", "万科A", 8),
            encoding="utf-8",
        )
        basic.write_text("code,name\n000001,平安银行\n000002,万科A\n000003,缺行情\n", encoding="utf-8")
        failed.write_text("code\n000003\n", encoding="utf-8")
        update.write_text(json.dumps({
            "created_at": "2026-12-18T15:40:00",
            "requested": 2,
            "succeeded": 1,
            "failed": 1,
            "batch_latest": "2026-12-18",
            "stale_codes": ["000002"],
            "failed_codes": ["000002"],
            "publish_mode": "append",
        }), encoding="utf-8")

        report = audit_market_data(
            price_file=price,
            factor_file=factor,
            basic_file=basic,
            failed_file=failed,
            update_report_file=update,
            now=datetime(2026, 12, 21, 10, 30),
        )
        assert report["expected_session"] == "2026-12-18"
        assert report["price"]["latest_date"] == "2026-12-18"
        assert report["coverage"]["latest_price_count"] == 1
        assert report["coverage"]["price_codes"] == 2
        assert report["coverage"]["stale_price_count"] == 1
        assert report["coverage"]["complete_for_expected_session"] is False
        assert report["status"] in {"partial", "failed"}
        assert "不能证明历史股票池" in report["stock_pool"]["note"]
        paths = write_audit_outputs(
            report,
            report_file=work / "audit.json",
            coverage_file=work / "coverage.json",
        )
        coverage = json.loads(paths["coverage_file"].read_text(encoding="utf-8"))
        session = describe_session(
            datetime(2026, 12, 21, 10, 30),
            "2026-12-18",
            False,
            coverage,
        )
        assert session["state"] == "partial"
        assert "不能当成全部更新成功" in session["headline"]
        assert session["coverage_state"] == "partial"

        weekend = work / "weekend.csv"
        weekend.write_text(
            PRICE_HEADER + "000001,2026-12-19,10,10,10,10,1000,10000,0.04\n",
            encoding="utf-8",
        )
        bad = audit_market_data(
            price_file=weekend,
            factor_file=factor,
            basic_file=basic,
            failed_file=failed,
            update_report_file=update,
            now=datetime(2026, 12, 21, 10, 30),
        )
        assert bad["price"]["non_trading_date_count"] == 1
        assert bad["status"] == "failed"

    print("通过：覆盖不齐时不把最大日期当成全部更新成功")


if __name__ == "__main__":
    main()
