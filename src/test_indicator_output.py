import sys
from pathlib import Path


BASE_DIR = Path(__file__).resolve().parents[1]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

import pandas as pd

from tools.explanation_tools import explain_stock_score
from tools.stock_query_tools import MACD_RSI_KDJ_FIELDS, query_stock


SAMPLE = BASE_DIR / "output" / "test_indicator_output.csv"


def main():
    with_indicators = pd.DataFrame([
        {
            "date": "2026-09-11",
            "code": "000001",
            "name": "平安银行",
            "close": 12.0,
            "amount_ratio_1d": 1.8,
            "turnover_ma5": 0.05,
            "MA10": 11.0,
            "MA20": 11.5,
            "macd_dif": 0.12,
            "macd_dea": 0.08,
            "macd_hist": 0.08,
            "macd_cross": "golden",
            "rsi6": 62.5,
            "kdj_k": 70.0,
            "kdj_d": 60.0,
            "kdj_j": 90.0,
            "kdj_cross": "none",
        }
    ])
    without_indicators = pd.DataFrame([
        {
            "date": "2026-09-11",
            "code": "000001",
            "name": "平安银行",
            "close": 12.0,
            "amount_ratio_1d": 1.8,
            "turnover_ma5": 0.05,
            "MA10": 11.0,
            "MA20": 11.5,
        }
    ])
    SAMPLE.parent.mkdir(parents=True, exist_ok=True)
    try:
        with_indicators.to_csv(SAMPLE, index=False)
        result = query_stock("000001", factor_file=SAMPLE)
        assert result["status"] == "completed", result
        assert result["score"] == 100, result
        assert set(result["score_breakdown"]) == {"amount", "turnover", "trend"}
        for field in MACD_RSI_KDJ_FIELDS:
            assert field in result["factors"], field
        assert result["factors"]["macd_cross"] == "golden"
        assert result["factors"]["rsi6"] == 62.5
        assert result["factors"]["kdj_j"] == 90.0

        explanation = explain_stock_score(result)
        assert explanation["total_score"] == 100
        assert len(explanation["reasons"]) == 3
        assert len(explanation["technical_notes"]) == 3
        assert all("不计入总分" in note for note in explanation["technical_notes"])

        without_indicators.to_csv(SAMPLE, index=False)
        missing = query_stock("000001", factor_file=SAMPLE)
        assert missing["score"] == 100, missing
        for field in MACD_RSI_KDJ_FIELDS:
            assert missing["factors"][field] is None, field
        missing_notes = explain_stock_score(missing)["technical_notes"]
        assert len(missing_notes) == 3
        assert all("无数据" in note for note in missing_notes)
    finally:
        SAMPLE.unlink(missing_ok=True)

    print("通过：个股查询固定返回 MACD、RSI、KDJ")
    print("通过：这些指标不进入总分和分项")
    print("通过：得分解释单独描述指标，并标明不计入总分")
    print("通过：因子文件没有这些列时返回空值")


if __name__ == "__main__":
    main()
