import sys
from pathlib import Path

import numpy as np
import pandas as pd

BASE_DIR = Path(__file__).resolve().parents[1]
SRC_DIR = Path(__file__).resolve().parent
for path in (BASE_DIR, SRC_DIR):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

from services.factor_service import build_factor_data
from update_market_data import WARMUP_ROWS, prices_for_factor
from tools.scoring_tools import calculate_scores


EXACT_FIELDS = (
    "amount_ratio_1d",
    "turnover_ma5",
    "MA10",
    "MA20",
    "return_5d",
    "return_20d",
    "drawdown_60d",
)
TECHNICAL_FIELDS = ("macd_dif", "macd_dea", "macd_hist", "rsi6", "kdj_k", "kdj_d", "atr14")


def _prices(rows: int) -> pd.DataFrame:
    rng = np.random.default_rng(7)
    shock = np.zeros(rows)
    shock[0] = 70
    close = 12 + shock + np.cumsum(rng.normal(0, 0.15, rows))
    close = np.maximum(close, 1.5)
    high = close * 1.01
    low = close * 0.99
    return pd.DataFrame({
        "code": "000001",
        "date": pd.bdate_range("2024-01-02", periods=rows).strftime("%Y-%m-%d"),
        "open": close,
        "close": close,
        "high": high,
        "low": low,
        "volume": rng.integers(100_000, 200_000, rows),
        "amount": close * rng.integers(100_000, 200_000, rows),
        "turnover": rng.uniform(0.02, 0.12, rows),
    })


def _last(frame: pd.DataFrame) -> pd.Series:
    return calculate_scores(frame).sort_values("date").iloc[-1]


def main():
    history = _prices(400)
    warmed = prices_for_factor(history, volume_scaled=False)
    assert len(warmed) == WARMUP_ROWS
    assert prices_for_factor(history, volume_scaled=True).shape[0] == 400
    short = _prices(80)
    assert len(prices_for_factor(short, volume_scaled=False)) == 80

    full = _last(build_factor_data(history))
    recent = _last(build_factor_data(warmed))
    assert int(full["score"]) == int(recent["score"])
    assert int(full["score_amount"]) == int(recent["score_amount"])
    assert int(full["score_turnover"]) == int(recent["score_turnover"])
    assert int(full["score_trend"]) == int(recent["score_trend"])
    for field in EXACT_FIELDS:
        assert np.isclose(full[field], recent[field], rtol=0, atol=1e-10), field
    assert full["macd_cross"] == recent["macd_cross"]
    assert full["kdj_cross"] == recent["kdj_cross"]
    gaps = {
        field: abs(float(full[field]) - float(recent[field]))
        for field in TECHNICAL_FIELDS
    }
    assert max(gaps.values()) < 1e-4, gaps
    print("通过：250日预热后分数相同，技术指标尾差", max(gaps.values()))
    for field, gap in gaps.items():
        print(f"  {field} 全历史 {float(full[field]):.8f} 预热 {float(recent[field]):.8f} 差 {gap:.3e}")


if __name__ == "__main__":
    main()
