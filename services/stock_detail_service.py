"""按信号日读取个股评分依据、走势和当时可见财务。只使用本地快照和日线。"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional

import pandas as pd

from services.announcement_timeline_service import list_timeline, seed_from_saved_filings
from services.disclosure_service import list_disclosures
from services.financial_compare import financial_highlights
from services.market_calendar import horizon_window, previous_trading_day
from services.research_store import DB_FILE, connect, initialize, rows
from services.score_snapshot_service import (
    FACTOR_FILE,
    PRICE_FILE,
    RULE_VERSION,
    current_snapshot,
    score_history,
)
from services.signal_research_service import GROUP_LABELS, GROUPS, METRIC_NAME
from tools.scoring_tools import SCORE_MAX, SCORE_RULE, SCORE_TOTAL_MAX, score_rule_fields


BASE_DIR = Path(__file__).resolve().parents[1]
CHART_BARS = 60
REASON_LABELS = {
    "missing_trade_date": "缺当天行情",
    "st": "名称含 ST，不具备评分资格",
    "ma_warmup": "均线预热不足",
    "missing_score_fields": "评分所需因子缺失",
}
_BAR_CACHE: Dict[str, pd.DataFrame] = {}


def stock_signal_detail(
    code: str,
    trade_date: str,
    batch_id: Optional[str] = None,
    group_name: Optional[str] = None,
    horizon: int = 5,
    db_file: Path = DB_FILE,
    factor_file: Path = FACTOR_FILE,
    price_file: Path = PRICE_FILE,
    financial_loader=None,
    announcement_lookup=None,
) -> Dict[str, Any]:
    """返回信号日当天的评分、上期对照、走势和信号后表现。走势默认截止到信号日。"""
    cleaned = str(code).strip().zfill(6)
    day = str(trade_date)[:10]
    if not cleaned.isdigit() or len(cleaned) != 6:
        raise ValueError("股票代码格式不正确")
    if group_name and group_name not in GROUPS:
        raise ValueError("分组不在当前验证范围内")
    if int(horizon) not in (1, 3, 5, 10, 20):
        raise ValueError("期限只能是 1、3、5、10、20")

    initialize(db_file)
    current = _snapshot_row(cleaned, day, batch_id, db_file)
    if current is None:
        return {
            "status": "no_snapshot",
            "code": cleaned,
            "trade_date": day,
            "batch_id": batch_id,
            "message": "这一天没有该股票的已提交评分快照。",
            **score_rule_fields(),
        }

    previous_day = previous_trading_day(day)
    previous = _snapshot_row(cleaned, previous_day, None, db_file)
    membership = _membership(cleaned, day, current, previous, group_name, db_file)
    bars = load_stock_bars(cleaned, factor_file=factor_file, price_file=price_file)
    chart = _chart_series(cleaned, day, bars, db_file, current)
    after = _after_signal(day, int(horizon), bars)
    sample = _sample_return(cleaned, day, current["batch_id"], group_name, int(horizon), db_file)
    financials = financial_highlights(
        cleaned,
        as_of=day,
        loader=financial_loader,
        announcement_lookup=announcement_lookup,
        disclosure_lookup=None if announcement_lookup is not None else (lambda item: list_disclosures(item, db_file)),
    )
    filings = [] if announcement_lookup is not None else list_disclosures(cleaned, db_file)
    list_score = current.get("score")
    chart_score = _score_on(chart["scores"], day)
    return {
        "status": "completed",
        "code": cleaned,
        "name": current.get("name"),
        "trade_date": day,
        "previous_trade_date": previous_day,
        "batch_id": current.get("batch_id"),
        "rule_version": current.get("rule_version") or RULE_VERSION,
        "group_name": group_name,
        "group_label": GROUP_LABELS.get(group_name) if group_name else None,
        "horizon": int(horizon),
        "score": list_score,
        "score_breakdown": {
            "amount": current.get("score_amount"),
            "turnover": current.get("score_turnover"),
            "trend": current.get("score_trend"),
        },
        "eligible": bool(current.get("eligible")),
        "exclusion_reason": current.get("exclusion_reason"),
        "factors": _factors(current),
        "previous": _previous_payload(previous, previous_day),
        "membership": membership,
        "chart": chart,
        "chart_end": day,
        "score_match": {
            "detail": list_score,
            "chart": chart_score,
            "matched": list_score == chart_score,
        },
        "after_signal": after,
        "sample_return": sample,
        "financials": financials,
        "disclosures": filings,
        "timeline": _timeline(cleaned, day, db_file, announcement_lookup),
        "metric_name": METRIC_NAME,
        "score_rule": SCORE_RULE,
        "score_max": dict(SCORE_MAX),
        "score_total_max": SCORE_TOTAL_MAX,
        **score_rule_fields(),
    }


def _timeline(code: str, day: str, db_file: Path, announcement_lookup) -> dict:
    if announcement_lookup is None:
        seed_from_saved_filings(code, db_file)
    return list_timeline(code, as_of=day, db_file=db_file)


def load_stock_bars(
    code: str,
    factor_file: Path = FACTOR_FILE,
    price_file: Path = PRICE_FILE,
) -> pd.DataFrame:
    cleaned = str(code).zfill(6)
    cache_key = f"{factor_file}|{price_file}|{cleaned}|{factor_file.stat().st_mtime if factor_file.exists() else 0}"
    cached = _BAR_CACHE.get(cache_key)
    if cached is not None:
        return cached.copy()
    frame = _read_code_rows(factor_file, cleaned, ["code", "date", "open", "close", "amount", "MA10", "MA20"])
    if frame.empty:
        frame = _read_code_rows(price_file, cleaned, ["code", "date", "open", "close", "amount"])
        if not frame.empty:
            frame["MA10"] = pd.NA
            frame["MA20"] = pd.NA
    if frame.empty:
        empty = pd.DataFrame(columns=["date", "open", "close", "amount", "MA10", "MA20"])
        _BAR_CACHE[cache_key] = empty
        return empty.copy()
    frame["date"] = frame["date"].astype(str).str[:10]
    frame = frame.sort_values("date").drop_duplicates("date", keep="last")
    _BAR_CACHE[cache_key] = frame
    return frame.copy()


def _read_code_rows(path: Path, code: str, columns: List[str]) -> pd.DataFrame:
    if not path.exists():
        return pd.DataFrame(columns=columns)
    frames = []
    for chunk in pd.read_csv(path, usecols=lambda name: name in columns, dtype={"code": str}, chunksize=250_000):
        chunk["code"] = chunk["code"].astype(str).str.zfill(6)
        part = chunk.loc[chunk["code"] == code]
        if not part.empty:
            frames.append(part)
    if not frames:
        return pd.DataFrame(columns=columns)
    return pd.concat(frames, ignore_index=True)


def _snapshot_row(
    code: str,
    trade_date: str,
    batch_id: Optional[str],
    db_file: Path,
) -> Optional[Dict[str, Any]]:
    connection = connect(db_file)
    try:
        if batch_id:
            found = rows(
                connection,
                """
                SELECT * FROM score_snapshot
                WHERE code = ? AND trade_date = ? AND batch_id = ? AND rule_version = ?
                """,
                (code, trade_date, batch_id, RULE_VERSION),
            )
        else:
            current = current_snapshot(trade_date, db_file)
            if current is None:
                return None
            found = rows(
                connection,
                """
                SELECT * FROM score_snapshot
                WHERE code = ? AND trade_date = ? AND batch_id = ? AND rule_version = ?
                """,
                (code, trade_date, current["batch_id"], RULE_VERSION),
            )
    finally:
        connection.close()
    return found[0] if found else None


def _membership(
    code: str,
    trade_date: str,
    current: Dict[str, Any],
    previous: Optional[Dict[str, Any]],
    group_name: Optional[str],
    db_file: Path,
) -> Dict[str, Any]:
    now_ok = _qualified(current)
    prev_ok = _qualified(previous) if previous else False
    reasons = []
    if group_name == "entered" or (group_name is None and now_ok and not prev_ok):
        reasons.append(_entered_reason(current, previous))
    if group_name == "still" or (group_name is None and now_ok and prev_ok):
        reasons.append("上一交易日和信号日总分都不低于 90，属于仍在 90 分。")
    if group_name == "left" or (group_name is None and prev_ok and not now_ok):
        reasons.append(_left_reason(current, previous))
    if group_name == "score90":
        reasons.append(
            "当日总分恰好 90。" if current.get("score") == 90 else f"当日总分是 {current.get('score')}，不是恰好 90 分。"
        )
    if group_name == "score100":
        reasons.append(
            "当日总分恰好 100。" if current.get("score") == 100 else f"当日总分是 {current.get('score')}，不是 100 分。"
        )
    rank = _rank_on_day(code, trade_date, current.get("batch_id"), db_file)
    if group_name == "top10":
        if rank is not None and rank <= 10:
            reasons.append(f"当日可评分名单按总分降序、代码升序排第 {rank}，进入 Top 10。")
        elif rank is None:
            reasons.append("当日不可评分，未进入 Top 10。")
        else:
            reasons.append(f"当日排名第 {rank}，未进入 Top 10。")
    if not reasons:
        if now_ok:
            reasons.append("当日总分不低于 90。")
        elif current.get("eligible"):
            reasons.append("当日可评分，但总分低于 90。")
        else:
            reasons.append(REASON_LABELS.get(current.get("exclusion_reason"), "当日没有评分。"))
    reasons.extend(_factor_reasons(current, previous))
    return {
        "group_name": group_name,
        "qualified_now": now_ok,
        "qualified_previous": prev_ok,
        "rank": rank,
        "reasons": reasons,
    }


def _entered_reason(current: Dict[str, Any], previous: Optional[Dict[str, Any]]) -> str:
    if previous is None:
        return "上一交易日没有该股票快照，当日总分达到 90，记为新进入。"
    if not previous.get("eligible") or previous.get("score") is None:
        label = REASON_LABELS.get(previous.get("exclusion_reason"), "无评分")
        return f"上一交易日{label}，当日总分 {current.get('score')}，记为新进入 90 分。"
    return (
        f"上一交易日总分 {previous.get('score')}，低于 90；"
        f"信号日总分 {current.get('score')}，达到 90，记为新进入。"
    )


def _left_reason(current: Dict[str, Any], previous: Optional[Dict[str, Any]]) -> str:
    previous_score = previous.get("score") if previous else None
    if not current.get("eligible") or current.get("score") is None:
        label = REASON_LABELS.get(current.get("exclusion_reason"), "无评分")
        return f"上一交易日总分 {previous_score}，信号日{label}，离开 90 分名单。"
    return (
        f"上一交易日总分 {previous_score}，信号日总分 {current.get('score')}，"
        "低于 90，离开 90 分名单。"
    )


def _factor_reasons(current: Dict[str, Any], previous: Optional[Dict[str, Any]]) -> List[str]:
    lines = [
        _amount_reason(current.get("amount_ratio_1d"), current.get("score_amount"), "信号日"),
        _turnover_reason(current.get("turnover_ma5"), current.get("score_turnover"), "信号日"),
        _trend_reason(current.get("close"), current.get("ma10"), current.get("ma20"), current.get("score_trend"), "信号日"),
    ]
    if previous:
        lines.extend([
            _amount_reason(previous.get("amount_ratio_1d"), previous.get("score_amount"), "上一交易日"),
            _turnover_reason(previous.get("turnover_ma5"), previous.get("score_turnover"), "上一交易日"),
            _trend_reason(
                previous.get("close"), previous.get("ma10"), previous.get("ma20"), previous.get("score_trend"), "上一交易日"
            ),
        ])
    return [line for line in lines if line]


def _amount_reason(ratio, score, label: str) -> str:
    if ratio is None:
        return f"{label}成交额倍数缺失，成交额分为空。"
    return f"{label}成交额倍数 {float(ratio):.4f}，成交额 {score}/40。"


def _turnover_reason(value, score, label: str) -> str:
    if value is None:
        return f"{label}5 日平均换手缺失，换手分为空。"
    return f"{label}5 日平均换手 {float(value):.4f}，换手 {score}/30。"


def _trend_reason(close, ma10, ma20, score, label: str) -> str:
    if close is None or ma10 is None or ma20 is None:
        return f"{label}收盘价或均线缺失，趋势分为空。"
    return (
        f"{label}收盘 {float(close):.4f}，MA10 {float(ma10):.4f}，MA20 {float(ma20):.4f}，"
        f"趋势 {score}/30。"
    )


def _rank_on_day(code: str, trade_date: str, batch_id: Optional[str], db_file: Path) -> Optional[int]:
    if not batch_id:
        current = current_snapshot(trade_date, db_file)
        batch_id = current["batch_id"] if current else None
    if not batch_id:
        return None
    connection = connect(db_file)
    try:
        ranked = rows(
            connection,
            """
            SELECT code FROM score_snapshot
            WHERE batch_id = ? AND eligible = 1 AND score IS NOT NULL
            ORDER BY score DESC, code ASC
            """,
            (batch_id,),
        )
    finally:
        connection.close()
    for index, item in enumerate(ranked, start=1):
        if item["code"] == code:
            return index
    return None


def _chart_series(
    code: str,
    end: str,
    bars: pd.DataFrame,
    db_file: Path,
    current: Dict[str, Any],
) -> Dict[str, Any]:
    history = score_history(code, end=end, db_file=db_file)
    scores = {item["trade_date"]: item for item in history.get("items") or []}
    if current.get("trade_date") == end:
        scores[end] = {
            "trade_date": end,
            "score": current.get("score"),
            "score_breakdown": {
                "amount": current.get("score_amount"),
                "turnover": current.get("score_turnover"),
                "trend": current.get("score_trend"),
            },
        }
    visible = bars.loc[bars["date"] <= end].tail(CHART_BARS) if not bars.empty else bars
    dates = list(visible["date"]) if not visible.empty else []
    for day in scores:
        if day <= end and day not in dates:
            dates.append(day)
    dates = sorted(set(dates))[-CHART_BARS:]
    bar_map = {item["date"]: item for item in visible.to_dict("records")} if not visible.empty else {}
    points = []
    for day in dates:
        bar = bar_map.get(day) or {}
        score = scores.get(day) or {}
        breakdown = score.get("score_breakdown") or {}
        points.append({
            "date": day,
            "close": _number(bar.get("close")),
            "ma10": _number(bar.get("MA10")),
            "ma20": _number(bar.get("MA20")),
            "amount": _number(bar.get("amount")),
            "score": score.get("score"),
            "score_amount": breakdown.get("amount"),
            "score_turnover": breakdown.get("turnover"),
            "score_trend": breakdown.get("trend"),
            "missing_quote": _number(bar.get("close")) is None,
            "missing_score": score.get("score") is None,
        })
    return {
        "end": end,
        "points": points,
        "scores": [
            {"date": item["date"], "score": item["score"]}
            for item in points
        ],
    }


def _after_signal(signal_date: str, horizon: int, bars: pd.DataFrame) -> Dict[str, Any]:
    start, end = horizon_window(signal_date, horizon)
    window = []
    if not bars.empty:
        chosen = bars.loc[(bars["date"] >= start) & (bars["date"] <= end)]
        for item in chosen.to_dict("records"):
            window.append({
                "date": item["date"],
                "open": _number(item.get("open")),
                "close": _number(item.get("close")),
                "amount": _number(item.get("amount")),
            })
    return {
        "start_date": start,
        "end_date": end,
        "horizon": horizon,
        "prices": window,
        "note": "这里只列信号日之后的价格，不改信号日评分和走势截止日。",
    }


def _sample_return(
    code: str,
    trade_date: str,
    batch_id: str,
    group_name: Optional[str],
    horizon: int,
    db_file: Path,
) -> Optional[Dict[str, Any]]:
    if not group_name:
        return None
    connection = connect(db_file)
    try:
        found = rows(
            connection,
            """
            SELECT * FROM signal_return
            WHERE trade_date = ? AND code = ? AND group_name = ? AND horizon = ?
              AND rule_version = ? AND batch_id = ?
            """,
            (trade_date, code, group_name, horizon, RULE_VERSION, batch_id),
        )
    finally:
        connection.close()
    if not found:
        return None
    item = found[0]
    return {
        "start_date": item.get("start_date"),
        "end_date": item.get("end_date"),
        "start_open": item.get("start_open"),
        "end_close": item.get("end_close"),
        "interval_return": item.get("interval_return"),
        "status": item.get("status"),
        "exclusion_reason": item.get("exclusion_reason"),
        "metric_name": METRIC_NAME,
    }


def _previous_payload(previous: Optional[Dict[str, Any]], previous_day: str) -> Dict[str, Any]:
    if previous is None:
        return {
            "trade_date": previous_day,
            "score": None,
            "score_breakdown": {"amount": None, "turnover": None, "trend": None},
            "factors": None,
            "message": "上一交易日没有该股票快照。",
        }
    return {
        "trade_date": previous.get("trade_date") or previous_day,
        "batch_id": previous.get("batch_id"),
        "score": previous.get("score"),
        "score_breakdown": {
            "amount": previous.get("score_amount"),
            "turnover": previous.get("score_turnover"),
            "trend": previous.get("score_trend"),
        },
        "eligible": bool(previous.get("eligible")),
        "exclusion_reason": previous.get("exclusion_reason"),
        "factors": _factors(previous),
    }


def _factors(row: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "close": row.get("close"),
        "amount_ratio_1d": row.get("amount_ratio_1d"),
        "turnover_ma5": row.get("turnover_ma5"),
        "ma10": row.get("ma10"),
        "ma20": row.get("ma20"),
        "quote_date": row.get("quote_date"),
    }


def _qualified(row: Optional[Dict[str, Any]]) -> bool:
    return bool(row) and bool(row.get("eligible")) and row.get("score") is not None and int(row["score"]) >= 90


def _score_on(items: List[Dict[str, Any]], day: str) -> Optional[int]:
    for item in items:
        if item.get("date") == day:
            return item.get("score")
    return None


def _number(value: Any) -> Optional[float]:
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return None
    try:
        if pd.isna(value):
            return None
    except TypeError:
        pass
    return float(value)
