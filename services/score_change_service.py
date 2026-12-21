"""用已提交评分快照对照 90 分名单。查询不生成新快照。"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Optional

from services.market_calendar import is_trading_day, previous_trading_day
from services.research_store import DB_FILE, connect, initialize, rows
from services.score_snapshot_service import RULE_VERSION, current_snapshot
from tools.scoring_tools import score_rule_fields


THRESHOLD = 90
KIND_LABELS = {"entered": "新进入", "still": "仍在", "left": "离开"}
REASON_LABELS = {
    "missing_trade_date": "缺当天行情",
    "st": "名称含 ST，不具备评分资格",
    "ma_warmup": "均线预热不足",
    "missing_score_fields": "评分所需因子缺失",
}


def compare_score_lists(
    trade_date: Optional[str] = None,
    threshold: int = THRESHOLD,
    kind: Optional[str] = None,
    db_file: Path = DB_FILE,
) -> Dict[str, Any]:
    initialize(db_file)
    if threshold != THRESHOLD:
        raise ValueError("当前只对照 90 分名单，90 分以上指总分不低于 90")
    if kind is not None and kind not in KIND_LABELS:
        raise ValueError("kind 只能是 entered、still 或 left")

    current = current_snapshot(trade_date, db_file)
    if current is None:
        day = str(trade_date)[:10] if trade_date else None
        return {
            "status": "no_snapshot",
            "trade_date": day,
            "previous_trade_date": previous_trading_day(day) if day else None,
            "current_batch_id": None,
            "previous_batch_id": None,
            "comparable": False,
            "qualified_count": 0,
            "entered_count": None,
            "still_count": None,
            "left_count": None,
            "message": "这一天还没有已提交的评分快照。",
            "stocks": [],
            **score_rule_fields(),
        }

    day = current["trade_date"]
    if not is_trading_day(day):
        raise ValueError(f"{day} 不是交易日")
    previous_day = previous_trading_day(day)
    previous = current_snapshot(previous_day, db_file)
    current_rows = _batch_rows(current["batch_id"], db_file)
    qualified_now = _qualified(current_rows, threshold)
    base = {
        "trade_date": day,
        "previous_trade_date": previous_day,
        "current_batch_id": current["batch_id"],
        "previous_batch_id": previous["batch_id"] if previous else None,
        "rule_version": current["rule_version"],
        "threshold": threshold,
        "qualified_count": len(qualified_now),
        "kind": kind,
        "kind_label": KIND_LABELS.get(kind) if kind else None,
        **score_rule_fields(),
    }

    blocked = _incomparable_reason(current, previous, current_rows, previous_day, db_file)
    if blocked:
        payload = {
            **base,
            "status": "incomparable",
            "comparable": False,
            "entered_count": None,
            "still_count": None,
            "left_count": None,
            "entered_label": "无法对照",
            "still_label": "无法对照",
            "left_label": "无法对照",
            "message": f"当日 {len(qualified_now)} 只达标，{blocked}，无法对照。",
            "stocks": [],
            "qualified_stocks": [
                _qualified_without_previous(code, current_rows, day, db_file)
                for code in sorted(qualified_now, key=lambda item: (-int(current_rows[item]["score"]), item))
            ],
        }
        return payload

    previous_rows = _batch_rows(previous["batch_id"], db_file)
    qualified_prev = _qualified(previous_rows, threshold)
    entered_codes = [code for code in qualified_now if code not in qualified_prev]
    still_codes = [code for code in qualified_now if code in qualified_prev]
    left_codes = [code for code in qualified_prev if code not in qualified_now]
    entered = [_entered_row(code, current_rows, previous_rows, day, db_file) for code in entered_codes]
    still = [_still_row(code, current_rows, previous_rows, day, db_file) for code in still_codes]
    left = [_left_row(code, current_rows, previous_rows) for code in left_codes]
    entered.sort(key=lambda item: (-int(item["score"]), item["code"]))
    still.sort(key=lambda item: (-int(item["score"]), item["code"]))
    left.sort(key=lambda item: (-int(item["previous_score"]), item["code"]))
    groups = {"entered": entered, "still": still, "left": left}
    stocks = groups[kind] if kind else []
    return {
        **base,
        "status": "completed",
        "comparable": True,
        "previous_qualified_count": len(qualified_prev),
        "entered_count": len(entered),
        "still_count": len(still),
        "left_count": len(left),
        "entered_label": str(len(entered)),
        "still_label": str(len(still)),
        "left_label": str(len(left)),
        "message": (
            f"对照 {previous_day} 与 {day}。"
            f"新进入 {len(entered)} 只，仍在 {len(still)} 只，离开 {len(left)} 只。"
        ),
        "stocks": stocks if kind else [],
        "entered": entered if kind is None else None,
        "still": still if kind is None else None,
        "left": left if kind is None else None,
        "matched_count": len(stocks) if kind else len(qualified_now),
    }


def consecutive_high_days(
    code: str,
    trade_date: str,
    threshold: int = THRESHOLD,
    db_file: Path = DB_FILE,
) -> Dict[str, Any]:
    """从所选日期沿交易日向前计数。低于 90 分可确定天数，缺口只能写至少。"""
    code = str(code).zfill(6)
    day = str(trade_date)[:10]
    counted = 0
    current_rule = None
    current_pool = None
    while True:
        snapshot = current_snapshot(day, db_file)
        if snapshot is None:
            return _streak(counted, determined=False, reason="missing_snapshot")
        coverage = json.loads(snapshot.get("coverage_json") or "{}")
        pool = coverage.get("pool_count")
        if current_rule is None:
            current_rule = snapshot["rule_version"]
            current_pool = pool
        elif snapshot["rule_version"] != current_rule:
            return _streak(counted, determined=False, reason="rule_changed")
        elif pool != current_pool:
            return _streak(counted, determined=False, reason="pool_changed")
        row = _code_row(snapshot["batch_id"], code, db_file)
        if row is None or row.get("score") is None or not row.get("eligible"):
            return _streak(counted, determined=False, reason="no_score")
        if int(row["score"]) < threshold:
            return _streak(counted, determined=True, reason="below_threshold")
        counted += 1
        day = previous_trading_day(day)


def available_snapshot_dates(db_file: Path = DB_FILE) -> List[str]:
    initialize(db_file)
    connection = connect(db_file)
    try:
        found = rows(
            connection,
            """
            SELECT trade_date
            FROM snapshot_current
            WHERE rule_version = ?
            ORDER BY trade_date
            """,
            (RULE_VERSION,),
        )
    finally:
        connection.close()
    return [item["trade_date"] for item in found]


def _incomparable_reason(current, previous, current_rows, previous_day, db_file) -> Optional[str]:
    if previous is None:
        return "缺少上一交易日快照"
    if previous["trade_date"] == current["trade_date"]:
        return "上一交易日不能使用同日修订批次"
    if previous["rule_version"] != current["rule_version"]:
        return "规则版本不一致"
    current_pool = json.loads(current.get("coverage_json") or "{}").get("pool_count")
    previous_pool = json.loads(previous.get("coverage_json") or "{}").get("pool_count")
    if current_pool != previous_pool:
        return "股票池口径不一致"
    previous_rows = _batch_rows(previous["batch_id"], db_file)
    if set(current_rows) != set(previous_rows):
        return "股票池口径不一致"
    if previous["trade_date"] != previous_day:
        return "缺少上一交易日快照"
    return None


def _qualified(batch_rows: Dict[str, Dict[str, Any]], threshold: int) -> List[str]:
    codes = [
        code for code, row in batch_rows.items()
        if row.get("eligible") and row.get("score") is not None and int(row["score"]) >= threshold
    ]
    codes.sort()
    return codes


def _qualified_without_previous(code, current_rows, trade_date, db_file) -> Dict[str, Any]:
    item = _base_stock(current_rows[code])
    item.update(consecutive_high_days(code, trade_date, db_file=db_file))
    return item


def _entered_row(code, current_rows, previous_rows, trade_date, db_file) -> Dict[str, Any]:
    current = current_rows[code]
    previous = previous_rows.get(code) or {}
    item = _base_stock(current)
    item["previous_score"] = previous.get("score")
    item["previous_exclusion_reason"] = previous.get("exclusion_reason")
    if previous.get("score") is None:
        item["previous_score_note"] = _reason_text(previous, missing_previous=True)
        item["score_change"] = {"status": "no_previous_score"}
    else:
        item["score_change"] = _score_change(previous, current)
    streak = consecutive_high_days(code, trade_date, db_file=db_file)
    item.update(streak)
    return item


def _still_row(code, current_rows, previous_rows, trade_date, db_file) -> Dict[str, Any]:
    current = current_rows[code]
    previous = previous_rows[code]
    item = _base_stock(current)
    item["previous_score"] = previous.get("score")
    item["score_change"] = _score_change(previous, current)
    streak = consecutive_high_days(code, trade_date, db_file=db_file)
    item.update(streak)
    return item


def _left_row(code, current_rows, previous_rows) -> Dict[str, Any]:
    previous = previous_rows[code]
    current = current_rows.get(code) or {}
    item = {
        "code": code,
        "name": current.get("name") or previous.get("name"),
        "previous_score": previous.get("score"),
        "previous_score_breakdown": {
            "amount": previous.get("score_amount"),
            "turnover": previous.get("score_turnover"),
            "trend": previous.get("score_trend"),
        },
        "query": f"{(current.get('name') or previous.get('name') or '').strip()}个股评价",
    }
    if current.get("score") is None or not current.get("eligible"):
        item["score"] = None
        item["score_breakdown"] = {"amount": None, "turnover": None, "trend": None}
        item["exclusion_reason"] = current.get("exclusion_reason")
        item["quote_date"] = current.get("quote_date")
        item["score_change"] = {
            "status": "no_current_score",
            "reason": current.get("exclusion_reason"),
            "reason_text": _reason_text(current, missing_previous=False),
            "quote_date": current.get("quote_date"),
        }
        return item
    item["score"] = current.get("score")
    item["score_breakdown"] = {
        "amount": current.get("score_amount"),
        "turnover": current.get("score_turnover"),
        "trend": current.get("score_trend"),
    }
    item["score_change"] = _score_change(previous, current)
    return item


def _base_stock(row: Dict[str, Any]) -> Dict[str, Any]:
    name = str(row.get("name") or "").strip()
    return {
        "code": row.get("code"),
        "name": name,
        "score": row.get("score"),
        "score_breakdown": {
            "amount": row.get("score_amount"),
            "turnover": row.get("score_turnover"),
            "trend": row.get("score_trend"),
        },
        "query": f"{name}个股评价" if name else "",
    }


def _score_change(previous: Dict[str, Any], current: Dict[str, Any]) -> Dict[str, Any]:
    parts = (("amount", "score_amount"), ("turnover", "score_turnover"), ("trend", "score_trend"))
    if current.get("score") is None or any(current.get(field) is None for _, field in parts):
        return {"status": "no_current_score"}
    if previous.get("score") is None or any(previous.get(field) is None for _, field in parts):
        return {"status": "missing_previous_parts"}
    change = {
        "status": "compared",
        "total": int(current["score"]) - int(previous["score"]),
    }
    for label, field in parts:
        change[label] = int(current[field]) - int(previous[field])
    return change


def _reason_text(row: Dict[str, Any], missing_previous: bool) -> str:
    reason = row.get("exclusion_reason")
    label = REASON_LABELS.get(reason, "无评分")
    prefix = "上期无评分" if missing_previous else "本次无评分"
    text = f"{prefix}：{label}"
    if reason == "missing_trade_date" and row.get("quote_date"):
        text += f"，最近行情日 {row['quote_date']}"
    return text


def _streak(counted: int, determined: bool, reason: str) -> Dict[str, Any]:
    if counted <= 0:
        counted = 0
    if determined:
        label = f"{counted} 个交易日"
    else:
        label = f"至少 {counted} 个交易日"
    return {
        "consecutive_days": counted,
        "consecutive_determined": determined,
        "consecutive_label": label,
        "consecutive_reason": reason,
    }


def _batch_rows(batch_id: str, db_file: Path) -> Dict[str, Dict[str, Any]]:
    connection = connect(db_file)
    try:
        found = rows(
            connection,
            "SELECT * FROM score_snapshot WHERE batch_id = ?",
            (batch_id,),
        )
    finally:
        connection.close()
    return {item["code"]: item for item in found}


def _code_row(batch_id: str, code: str, db_file: Path) -> Optional[Dict[str, Any]]:
    connection = connect(db_file)
    try:
        found = rows(
            connection,
            "SELECT * FROM score_snapshot WHERE batch_id = ? AND code = ?",
            (batch_id, code),
        )
    finally:
        connection.close()
    return found[0] if found else None
