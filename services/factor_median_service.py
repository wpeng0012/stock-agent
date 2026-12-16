"""按交易日保存全市场收益率中位数，用来计算单只股票的相对强弱。

相对强弱 = 这只股票的区间收益率 − 当天全市场中位数。
中位数表只有每个交易日一行，查询时不用扫描整份因子文件。
"""
from pathlib import Path
from typing import Any, Dict, Optional

import pandas as pd


BASE_DIR = Path(__file__).resolve().parents[1]
MEDIAN_FILE = BASE_DIR / "data" / "factor_return_medians.csv"
_CACHE: Dict[str, pd.DataFrame] = {}


def _empty() -> Dict[str, Any]:
    return {
        "matched": False,
        "relative_strength_5d": None,
        "relative_strength_20d": None,
    }


def load_return_medians(path: Path = MEDIAN_FILE) -> pd.DataFrame:
    key = str(path)
    cached = _CACHE.get(key)
    if cached is not None:
        return cached
    if not path.exists():
        frame = pd.DataFrame(columns=["date", "median_return_5d", "median_return_20d"])
    else:
        frame = pd.read_csv(path, dtype={"date": str})
        frame["date"] = frame["date"].astype(str).str[:10]
    _CACHE[key] = frame
    return frame


def update_return_medians(factor: pd.DataFrame, path: Path = MEDIAN_FILE) -> None:
    """用这批因子里每个交易日的截面中位数，替换中位数表里的同一天。"""
    if factor is None or factor.empty:
        return
    if not {"date", "return_5d", "return_20d"}.issubset(factor.columns):
        return
    frame = factor.copy()
    frame["date"] = frame["date"].astype(str).str[:10]
    fresh = (
        frame.groupby("date", as_index=False)[["return_5d", "return_20d"]]
        .median()
        .rename(columns={
            "return_5d": "median_return_5d",
            "return_20d": "median_return_20d",
        })
    )
    if path.exists():
        old = pd.read_csv(path, dtype={"date": str})
        old["date"] = old["date"].astype(str).str[:10]
        old = old[~old["date"].isin(set(fresh["date"]))]
        fresh = pd.concat([old, fresh], ignore_index=True)
    fresh = fresh.sort_values("date")
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    fresh.to_csv(temporary, index=False, encoding="utf-8-sig")
    temporary.replace(path)
    _CACHE.pop(str(path), None)


def relative_strength_for(
    as_of: str,
    return_5d: Optional[float],
    return_20d: Optional[float],
    path: Path = MEDIAN_FILE,
) -> Dict[str, Any]:
    """正式因子已经有这一天时，用当天中位数计算；否则明确返回未匹配。"""
    medians = load_return_medians(path)
    if medians.empty:
        return _empty()
    day = str(as_of)[:10]
    rows = medians[medians["date"] == day]
    if rows.empty:
        return _empty()
    row = rows.iloc[-1]

    def difference(value: Optional[float], column: str) -> Optional[float]:
        median = row.get(column)
        if value is None or pd.isna(value) or pd.isna(median):
            return None
        return float(value) - float(median)

    return {
        "matched": True,
        "relative_strength_5d": difference(return_5d, "median_return_5d"),
        "relative_strength_20d": difference(return_20d, "median_return_20d"),
    }
