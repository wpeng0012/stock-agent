import sys
import tempfile
from pathlib import Path

import pandas as pd


BASE_DIR = Path(__file__).resolve().parents[1]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from agent.stock_report import _range_line
from services.factor_median_service import relative_strength_for, update_return_medians


def main():
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "medians.csv"
        factor = pd.DataFrame({
            "date": ["2026-12-07", "2026-12-07"],
            "return_5d": [0.01, 0.03],
            "return_20d": [-0.02, 0.00],
        })
        update_return_medians(factor, path)
        matched = relative_strength_for("2026-12-07", -0.0945, -0.03, path)
        assert matched["matched"] is True
        assert abs(matched["relative_strength_5d"] - (-0.0945 - 0.02)) < 1e-9
        assert abs(matched["relative_strength_20d"] - (-0.03 - -0.01)) < 1e-9
        missing = relative_strength_for("2026-12-08", -0.01, -0.01, path)
        assert missing["matched"] is False
        assert missing["relative_strength_5d"] is None

    present = _range_line({
        "data_as_of": "2026-12-07",
        "factors": {
            "return_5d": -0.0945,
            "relative_strength_matched": True,
            "relative_strength_5d": 0.006,
            "relative_strength_20d": -0.02,
        },
        "sector": {},
    })
    assert "相对全市场中位数，因子日 2026-12-07" in present
    assert present.endswith("不参与分数。")
    absent = _range_line({
        "data_as_of": "2026-12-08",
        "factors": {
            "return_5d": -0.01,
            "relative_strength_matched": False,
        },
        "sector": {},
    })
    assert "缺少 2026-12-08 的全市场中位数" in absent
    print("通过：相对强弱用当天全市场中位数，没有这一天就标明未计算")


if __name__ == "__main__":
    main()
