from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, Optional

import akshare as ak
import pandas as pd


BASE_DIR = Path(__file__).resolve().parents[1]
SNAPSHOT_FILE = BASE_DIR / "data" / "financial_snapshot.csv"
CLOSE_TIME = "15:05"
SCORE_IMPACT = "板块涨跌不参与量化总分"


def query_sector_context(code: str, as_of: Optional[str] = None) -> Dict[str, Any]:
    """所属板块近 5 日和近 20 日涨跌。只作背景，不进入分数。"""
    industry = _industry_name(code, as_of)
    base = {
        "industry": industry,
        "source": "ths_industry_index",
        "score_impact": SCORE_IMPACT,
    }
    if not industry:
        return {**base, "status": "no_industry"}
    end = as_of or datetime.now().strftime("%Y-%m-%d")
    start = (pd.Timestamp(end) - pd.Timedelta(days=70)).strftime("%Y%m%d")
    try:
        frame = ak.stock_board_industry_index_ths(
            symbol=industry,
            start_date=start,
            end_date=end.replace("-", ""),
        )
    except Exception as exc:
        status = "unmatched" if isinstance(exc, KeyError) else "failed"
        return {
            **base,
            "status": status,
            "error_type": type(exc).__name__,
            "error": str(exc),
        }
    bars = _completed_bars(frame, end)
    window_5 = _window_return(bars, 5)
    if window_5 is None:
        return {**base, "status": "no_data", "as_of": end}
    result = {
        **base,
        "status": "completed",
        "as_of": window_5["end_date"],
        "base_date": window_5["base_date"],
        "base_close": window_5["base_close"],
        "close": window_5["end_close"],
        "return_5d": window_5["return"],
    }
    window_20 = _window_return(bars, 20)
    if window_20 is not None:
        result.update({
            "base_date_20d": window_20["base_date"],
            "base_close_20d": window_20["base_close"],
            "return_20d": window_20["return"],
        })
    return result


def _industry_name(code: str, as_of: Optional[str]) -> Optional[str]:
    if not SNAPSHOT_FILE.exists():
        return None
    frame = pd.read_csv(
        SNAPSHOT_FILE,
        dtype={"code": str},
        usecols=["code", "industry", "report_period"],
    )
    rows = frame.loc[frame["code"].str.zfill(6) == str(code).zfill(6)].copy()
    if as_of:
        rows = rows.loc[rows["report_period"].astype(str) <= as_of]
    rows = rows.dropna(subset=["industry"])
    if rows.empty:
        return None
    industry = str(rows.sort_values("report_period").iloc[-1]["industry"]).strip()
    return industry or None


def _window_return(bars: pd.DataFrame, window: int) -> Optional[Dict[str, Any]]:
    needed = window + 1
    if len(bars) < needed:
        return None
    first = bars.iloc[-needed]
    last = bars.iloc[-1]
    start_close = float(first["收盘价"])
    end_close = float(last["收盘价"])
    if start_close <= 0 or end_close <= 0:
        return None
    return {
        "base_date": first["日期"].isoformat(),
        "base_close": start_close,
        "end_date": last["日期"].isoformat(),
        "end_close": end_close,
        "return": end_close / start_close - 1,
    }


def _completed_bars(frame: pd.DataFrame, end: str) -> pd.DataFrame:
    if frame is None or frame.empty or "收盘价" not in frame.columns:
        return pd.DataFrame()
    bars = frame.dropna(subset=["日期", "收盘价"]).copy()
    bars["日期"] = pd.to_datetime(bars["日期"], errors="coerce").dt.date
    bars = bars.dropna(subset=["日期"])
    bars = bars.loc[bars["日期"].astype(str) <= end]
    now = datetime.now()
    if now.strftime("%H:%M") < CLOSE_TIME:
        bars = bars.loc[bars["日期"] < now.date()]
    return bars.sort_values("日期").tail(21).reset_index(drop=True)
