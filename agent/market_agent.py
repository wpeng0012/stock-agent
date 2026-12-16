from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Optional

import pandas as pd

from services.factor_median_service import relative_strength_for
from services.factor_service import build_factor_data
from services.sector_context_service import query_sector_context
from services.market_update_service import (
    check_overlap,
    fetch_history,
    merge_history,
    normalize_market_data,
)
from tools.explanation_tools import explain_stock_score
from tools.scoring_tools import calculate_scores, score_rule_fields
from tools.stock_query_tools import (
    REQUIRED_FIELDS,
    TECHNICAL_OUTPUT_FIELDS,
    _json_value,
    _macd_rsi_kdj,
)


BASE_DIR = Path(__file__).resolve().parents[1]
PRICE_FILE = BASE_DIR / "data" / "stock_daily_price.csv"
BASIC_FILE = BASE_DIR / "data" / "stock_basic.csv"
CLOSE_TIME = "15:05"


def run_market_agent(
    stock: str,
    as_of: Optional[str] = None,
    explain: bool = True,
) -> Dict[str, Any]:
    """单股行情。用本地日线增量补到最近一个完整交易日，再按 V1 规则评分。"""
    resolved = _resolve_stock(stock)
    if resolved["status"] != "matched":
        return resolved

    code = resolved["code"]
    name = resolved["name"]
    local = _load_local_prices(code)
    if local.empty:
        return {
            "status": "no_data",
            "code": code,
            "name": name,
            "message": "本地没有这只股票的日线历史",
        }

    refresh = _refresh_prices(local, code)
    prices = refresh.pop("prices")
    factor = build_factor_data(prices)
    if as_of:
        factor = factor.loc[factor["date"].astype(str) <= str(as_of)]
    if factor.empty:
        return {
            "status": "no_data",
            "code": code,
            "name": name,
            "requested_as_of": as_of,
            "refresh": refresh,
            "message": "指定日期之前没有完整日线",
        }
    latest_date = str(factor["date"].max())
    row = factor.loc[factor["date"] == latest_date].iloc[0]
    result = _score_row(row, code, name, latest_date)
    result["sector"] = query_sector_context(code, as_of=latest_date)
    result["requested_as_of"] = as_of
    result["refresh"] = refresh
    factors = result.get("factors") or {}
    if factors.get("relative_strength_matched"):
        relative_note = "相对强弱相对全市场中位数，不参与分数。"
    elif factors.get("return_5d") is not None:
        relative_note = f"相对强弱未计算，缺少 {latest_date} 的全市场中位数。"
    else:
        relative_note = "相对强弱未计算，区间收益率未取得。"
    result["limitations"] = [
        "使用最近一个完整交易日的日线，不使用盘中价。",
        relative_note,
        "板块涨跌、区间涨跌、回撤、MACD、RSI 和 KDJ 只作背景，不进分数。北向资金和龙虎榜未纳入。",
    ]
    if explain and result.get("status") == "completed":
        result["explanation"] = explain_stock_score(result)
    return result


def _resolve_stock(stock: str) -> Dict[str, Any]:
    text = (stock or "").strip()
    if not text:
        return {"status": "invalid", "message": "请提供股票代码或名称"}
    basic = pd.read_csv(BASIC_FILE, dtype={"code": str})
    basic["code"] = basic["code"].str.zfill(6)
    basic["name_key"] = basic["name"].fillna("").astype(str).str.replace(" ", "", regex=False)
    if text.isdigit() and len(text) <= 6:
        matches = basic.loc[basic["code"] == text.zfill(6)]
    else:
        key = text.replace(" ", "")
        exact = basic.loc[basic["name_key"] == key]
        matches = exact if not exact.empty else basic.loc[
            basic["name_key"].str.contains(key, regex=False, na=False)
        ]
    if matches.empty:
        return {"status": "not_found", "query": text, "matches": []}
    if len(matches) > 1:
        return {
            "status": "ambiguous",
            "query": text,
            "matches": matches[["code", "name"]].head(10).to_dict("records"),
        }
    row = matches.iloc[0]
    return {"status": "matched", "code": str(row["code"]).zfill(6), "name": row["name"]}


def _load_local_prices(code: str) -> pd.DataFrame:
    frame = pd.read_csv(PRICE_FILE, dtype={"code": str})
    frame["code"] = frame["code"].str.zfill(6)
    local = frame.loc[frame["code"] == code]
    if local.empty:
        return local
    return normalize_market_data(local)


def _refresh_prices(local: pd.DataFrame, code: str) -> Dict[str, Any]:
    old_latest = str(local["date"].max())
    try:
        start = (
            pd.Timestamp(old_latest) - pd.Timedelta(days=14)
        ).strftime("%Y%m%d")
        remote = fetch_history(code, start)
        remote = _drop_incomplete_session(remote)
        overlap_rows = check_overlap(local, remote)
        merged = merge_history(local, remote)
        merged = _drop_incomplete_session(merged)
    except Exception as exc:
        return {
            "status": "failed",
            "error_type": type(exc).__name__,
            "error": str(exc),
            "old_latest": old_latest,
            "new_latest": old_latest,
            "added_rows": 0,
            "prices": local,
        }
    return {
        "status": "completed",
        "old_latest": old_latest,
        "new_latest": str(merged["date"].max()),
        "added_rows": int(len(merged) - len(local)),
        "overlap_rows": int(overlap_rows),
        "prices": merged,
    }


def _drop_incomplete_session(frame: pd.DataFrame) -> pd.DataFrame:
    now = datetime.now()
    if now.strftime("%H:%M") >= CLOSE_TIME:
        return frame
    today = now.strftime("%Y-%m-%d")
    return frame.loc[frame["date"] < today].reset_index(drop=True)


def _score_row(
    row: pd.Series,
    code: str,
    name: str,
    data_as_of: str,
) -> Dict[str, Any]:
    latest = pd.DataFrame([row])
    missing = [field for field in REQUIRED_FIELDS if field not in latest.columns or pd.isna(latest.iloc[0][field])]
    if missing:
        return {
            "status": "invalid_data",
            "code": code,
            "name": name,
            "data_as_of": data_as_of,
            "missing_fields": missing,
        }
    scored = calculate_scores(latest).iloc[0]
    normalized_name = str(name).upper().replace(" ", "")
    is_st = "ST" in normalized_name
    factors = {
        "close": float(scored["close"]),
        "amount_ratio_1d": float(scored["amount_ratio_1d"]),
        "turnover_ma5": float(scored["turnover_ma5"]),
        "MA10": None if pd.isna(scored["MA10"]) else float(scored["MA10"]),
        "MA20": None if pd.isna(scored["MA20"]) else float(scored["MA20"]),
    }
    for field in TECHNICAL_OUTPUT_FIELDS:
        if field in ("MA10", "MA20"):
            continue
        if field.startswith("relative_strength_"):
            continue
        if field in scored.index:
            factors[field] = _json_value(scored[field])
    strength = relative_strength_for(
        data_as_of,
        factors.get("return_5d"),
        factors.get("return_20d"),
    )
    factors["relative_strength_5d"] = strength["relative_strength_5d"]
    factors["relative_strength_20d"] = strength["relative_strength_20d"]
    factors["relative_strength_matched"] = strength["matched"]
    factors.update(_macd_rsi_kdj(scored))
    return {
        "status": "completed",
        "task_type": "market",
        "code": code,
        "name": name,
        "data_as_of": data_as_of,
        "screen_eligible": not is_st,
        "exclusion_reasons": ["ST股票"] if is_st else [],
        "score": int(scored["score"]),
        "score_breakdown": {
            "amount": int(scored["score_amount"]),
            "turnover": int(scored["score_turnover"]),
            "trend": int(scored["score_trend"]),
        },
        **score_rule_fields(),
        "price": float(scored["close"]),
        "factors": factors,
    }
