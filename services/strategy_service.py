"""自定义筛选条件和策略版本。V1 只作比较基线，不改评分权重。"""
from __future__ import annotations

import csv
import hashlib
import io
import json
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from services.market_calendar import horizon_window
from services.research_store import DB_FILE, connect, initialize, rows
from services.score_snapshot_service import RULE_VERSION, current_snapshot
from services.signal_research_service import (
    HORIZONS,
    PRICE_FILE,
    load_corporate_actions,
    load_price_index,
)


V1_ID = "v1"
V1_RULE = {"min_score": 90}
FIELDS = {
    "score": "score",
    "score_amount": "score_amount",
    "score_turnover": "score_turnover",
    "score_trend": "score_trend",
    "amount_ratio_1d": "amount_ratio_1d",
    "turnover_ma5": "turnover_ma5",
}


def ensure_v1(db_file: Path = DB_FILE) -> Dict[str, Any]:
    initialize(db_file)
    connection = connect(db_file)
    try:
        found = rows(connection, "SELECT * FROM strategy_version WHERE version_id = ?", (V1_ID,))
        if not found:
            connection.execute(
                "INSERT INTO strategy_version (version_id, name, rule_json, created_at) VALUES (?, ?, ?, ?)",
                (V1_ID, "V1 基线", json.dumps(V1_RULE, ensure_ascii=False), datetime.now().isoformat(timespec="seconds")),
            )
            connection.commit()
            found = rows(connection, "SELECT * FROM strategy_version WHERE version_id = ?", (V1_ID,))
    finally:
        connection.close()
    return _public_version(found[0])


def save_strategy(name: str, rule: Dict[str, Any], db_file: Path = DB_FILE) -> Dict[str, Any]:
    cleaned = " ".join(str(name or "").split())
    if not cleaned:
        raise ValueError("策略名称不能为空")
    parsed = normalize_rule(rule)
    ensure_v1(db_file)
    version_id = "s-" + hashlib.sha256(f"{cleaned}|{json.dumps(parsed, sort_keys=True)}".encode("utf-8")).hexdigest()[:12]
    now = datetime.now().isoformat(timespec="seconds")
    connection = connect(db_file)
    try:
        connection.execute(
            """
            INSERT INTO strategy_version (version_id, name, rule_json, created_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(version_id) DO UPDATE SET name = excluded.name, rule_json = excluded.rule_json
            """,
            (version_id, cleaned, json.dumps(parsed, ensure_ascii=False), now),
        )
        connection.commit()
        found = rows(connection, "SELECT * FROM strategy_version WHERE version_id = ?", (version_id,))
    finally:
        connection.close()
    return _public_version(found[0])


def list_strategies(db_file: Path = DB_FILE) -> List[Dict[str, Any]]:
    ensure_v1(db_file)
    connection = connect(db_file)
    try:
        items = rows(connection, "SELECT * FROM strategy_version ORDER BY created_at, version_id")
    finally:
        connection.close()
    return [_public_version(item) for item in items]


def run_strategy(
    version_id: str,
    trade_date: str,
    db_file: Path = DB_FILE,
    reuse: bool = True,
) -> Dict[str, Any]:
    day = str(trade_date)[:10]
    version = _load_version(version_id, db_file)
    current = current_snapshot(day, db_file)
    if current is None:
        return {"status": "no_snapshot", "trade_date": day, "message": "这一天还没有已提交的评分快照。", "stocks": []}
    if reuse:
        cached = _load_run(version["version_id"], day, current["batch_id"], db_file)
        if cached is not None:
            cached["reused"] = True
            return cached
    stocks = _select(version["rule"], day, current["batch_id"], db_file)
    payload = {
        "status": "completed",
        "version_id": version["version_id"],
        "name": version["name"],
        "rule": version["rule"],
        "trade_date": day,
        "batch_id": current["batch_id"],
        "count": len(stocks),
        "codes": [item["code"] for item in stocks],
        "stocks": stocks,
        "reused": False,
    }
    _save_run(payload, db_file)
    return payload


def compare_strategies(
    left_id: str,
    right_id: str,
    trade_date: Optional[str] = None,
    horizon: int = 5,
    db_file: Path = DB_FILE,
    price_file: Path = PRICE_FILE,
) -> Dict[str, Any]:
    if int(horizon) not in HORIZONS:
        raise ValueError("期限只能是 1、3、5、10、20")
    left = _load_version(left_id, db_file)
    right = _load_version(right_id, db_file)
    days = [str(trade_date)[:10]] if trade_date else _snapshot_days(db_file)
    prices, last_price_date = load_price_index(price_file)
    actions = load_corporate_actions()
    windows = {}
    samples = []
    for day in days:
        left_run = run_strategy(left["version_id"], day, db_file)
        right_run = run_strategy(right["version_id"], day, db_file)
        if left_run.get("status") != "completed" or right_run.get("status") != "completed":
            continue
        for side, run in (("left", left_run), ("right", right_run)):
            for stock in run["stocks"]:
                row = _sample_row(stock, day, run["batch_id"], int(horizon), prices, last_price_date, actions)
                row["side"] = side
                row["version_id"] = run["version_id"]
                samples.append(row)
    for item_horizon in HORIZONS:
        windows[str(item_horizon)] = _window_summary(left, right, days, item_horizon, db_file, prices, last_price_date, actions)
    current = windows[str(horizon)]
    return {
        "status": "completed",
        "left": left,
        "right": right,
        "trade_date": str(trade_date)[:10] if trade_date else None,
        "horizon": int(horizon),
        "windows": windows,
        "signal_count": current["left_signal_count"],
        "valid_count": current["left_valid_count"],
        "exclusion_reasons": current["exclusion_reasons"],
        "same_day_equal_weight_diff": current["same_day_equal_weight_diff"],
        "samples": [item for item in samples if item["horizon"] == int(horizon)],
        "metric_name": "信号后区间涨跌幅",
        "note": "比较沿用未复权价格。观察期未结束的样本留空。",
    }


def export_compare_csv(payload: Dict[str, Any]) -> str:
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(["side", "version_id", "trade_date", "code", "name", "score", "horizon", "interval_return", "status", "exclusion_reason"])
    for item in payload.get("samples") or []:
        writer.writerow([
            item.get("side"), item.get("version_id"), item.get("trade_date"), item.get("code"),
            item.get("name"), item.get("score"), item.get("horizon"), item.get("interval_return"),
            item.get("status"), item.get("exclusion_reason"),
        ])
    return buffer.getvalue()


def normalize_rule(rule: Dict[str, Any]) -> Dict[str, Any]:
    parsed = {}
    mapping = {
        "min_score": "min_score",
        "score": "min_score",
        "score_amount": "score_amount",
        "score_turnover": "score_turnover",
        "score_trend": "score_trend",
        "min_amount_ratio": "min_amount_ratio",
        "min_turnover": "min_turnover",
        "max_turnover": "max_turnover",
        "trend": "trend",
    }
    for key, target in mapping.items():
        if key in rule and rule[key] not in (None, ""):
            parsed[target] = rule[key]
    if "min_score" in parsed:
        parsed["min_score"] = int(parsed["min_score"])
    for key in ("score_amount", "score_turnover", "score_trend"):
        if key in parsed:
            parsed[key] = int(parsed[key])
    for key in ("min_amount_ratio", "min_turnover", "max_turnover"):
        if key in parsed:
            parsed[key] = float(parsed[key])
    if parsed.get("trend") not in (None, "above_ma20", "above_ma10"):
        raise ValueError("趋势条件只能是 above_ma20 或 above_ma10")
    if not parsed:
        raise ValueError("至少保存一个筛选条件")
    return parsed


def _select(rule: Dict[str, Any], trade_date: str, batch_id: str, db_file: Path) -> List[Dict[str, Any]]:
    connection = connect(db_file)
    try:
        items = rows(
            connection,
            """
            SELECT * FROM score_snapshot
            WHERE trade_date = ? AND batch_id = ? AND eligible = 1 AND score IS NOT NULL
            ORDER BY score DESC, code ASC
            """,
            (trade_date, batch_id),
        )
    finally:
        connection.close()
    picked = [item for item in items if _matches(item, rule)]
    return [
        {
            "code": item["code"],
            "name": item["name"],
            "score": item["score"],
            "score_amount": item["score_amount"],
            "score_turnover": item["score_turnover"],
            "score_trend": item["score_trend"],
            "amount_ratio_1d": item["amount_ratio_1d"],
            "turnover_ma5": item["turnover_ma5"],
            "close": item["close"],
            "ma10": item["ma10"],
            "ma20": item["ma20"],
        }
        for item in picked
    ]


def _matches(item: Dict[str, Any], rule: Dict[str, Any]) -> bool:
    if "min_score" in rule and int(item["score"]) < int(rule["min_score"]):
        return False
    if "score_amount" in rule and item.get("score_amount") != rule["score_amount"]:
        return False
    if "score_turnover" in rule and item.get("score_turnover") != rule["score_turnover"]:
        return False
    if "score_trend" in rule and item.get("score_trend") != rule["score_trend"]:
        return False
    if "min_amount_ratio" in rule and (item.get("amount_ratio_1d") is None or float(item["amount_ratio_1d"]) < float(rule["min_amount_ratio"])):
        return False
    if "min_turnover" in rule and (item.get("turnover_ma5") is None or float(item["turnover_ma5"]) < float(rule["min_turnover"])):
        return False
    if "max_turnover" in rule and (item.get("turnover_ma5") is None or float(item["turnover_ma5"]) > float(rule["max_turnover"])):
        return False
    if rule.get("trend") == "above_ma20":
        if item.get("close") is None or item.get("ma20") is None or not float(item["close"]) > float(item["ma20"]):
            return False
    if rule.get("trend") == "above_ma10":
        if item.get("close") is None or item.get("ma10") is None or not float(item["close"]) > float(item["ma10"]):
            return False
    return True


def _sample_row(stock, day, batch_id, horizon, prices, last_price_date, actions) -> Dict[str, Any]:
    start_date, end_date = horizon_window(day, horizon)
    start_bar = prices.get((stock["code"], start_date))
    end_bar = prices.get((stock["code"], end_date))
    start_open = None if not start_bar else start_bar[0]
    end_close = None if not end_bar else end_bar[1]
    status = "excluded"
    reason = None
    interval = None
    if last_price_date is None or start_date > last_price_date or end_date > last_price_date:
        reason = "observation_incomplete"
    elif start_open is None or start_open <= 0:
        reason = "missing_open"
    elif end_close is None or end_close <= 0:
        reason = "missing_close"
    elif any(start_date <= item <= end_date for item in actions.get(stock["code"], [])):
        reason = "corporate_action"
    else:
        interval = end_close / start_open - 1
        status = "valid"
    return {
        "trade_date": day,
        "batch_id": batch_id,
        "code": stock["code"],
        "name": stock.get("name"),
        "score": stock.get("score"),
        "horizon": horizon,
        "start_date": start_date,
        "end_date": end_date,
        "interval_return": interval,
        "status": status,
        "exclusion_reason": reason,
    }


def _window_summary(left, right, days, horizon, db_file, prices, last_price_date, actions) -> Dict[str, Any]:
    left_rows = []
    right_rows = []
    diffs = []
    reasons: Dict[str, int] = {}
    for day in days:
        left_run = run_strategy(left["version_id"], day, db_file)
        right_run = run_strategy(right["version_id"], day, db_file)
        if left_run.get("status") != "completed" or right_run.get("status") != "completed":
            continue
        left_day = [_sample_row(item, day, left_run["batch_id"], horizon, prices, last_price_date, actions) for item in left_run["stocks"]]
        right_day = [_sample_row(item, day, right_run["batch_id"], horizon, prices, last_price_date, actions) for item in right_run["stocks"]]
        left_rows.extend(left_day)
        right_rows.extend(right_day)
        left_valid = [item["interval_return"] for item in left_day if item["status"] == "valid"]
        right_valid = [item["interval_return"] for item in right_day if item["status"] == "valid"]
        if left_valid and right_valid:
            diffs.append(sum(left_valid) / len(left_valid) - sum(right_valid) / len(right_valid))
        for item in left_day + right_day:
            if item["exclusion_reason"]:
                reasons[item["exclusion_reason"]] = reasons.get(item["exclusion_reason"], 0) + 1
    return {
        "horizon": horizon,
        "left_signal_count": len(left_rows),
        "right_signal_count": len(right_rows),
        "left_valid_count": sum(1 for item in left_rows if item["status"] == "valid"),
        "right_valid_count": sum(1 for item in right_rows if item["status"] == "valid"),
        "exclusion_reasons": reasons,
        "same_day_equal_weight_diff": (
            0.0 if not diffs and [item["code"] for item in left_rows] == [item["code"] for item in right_rows]
            else (None if not diffs else sum(diffs) / len(diffs))
        ),
        "left_codes": [item["code"] for item in left_rows],
        "right_codes": [item["code"] for item in right_rows],
    }


def _load_version(version_id: str, db_file: Path) -> Dict[str, Any]:
    ensure_v1(db_file)
    connection = connect(db_file)
    try:
        found = rows(connection, "SELECT * FROM strategy_version WHERE version_id = ?", (version_id,))
    finally:
        connection.close()
    if not found:
        raise ValueError("没有这个策略版本")
    return _public_version(found[0])


def _public_version(item: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "version_id": item["version_id"],
        "name": item["name"],
        "rule": json.loads(item["rule_json"]),
        "created_at": item["created_at"],
    }


def _load_run(version_id: str, trade_date: str, batch_id: str, db_file: Path) -> Optional[Dict[str, Any]]:
    connection = connect(db_file)
    try:
        found = rows(
            connection,
            "SELECT result_json FROM strategy_run WHERE version_id = ? AND trade_date = ? AND batch_id = ?",
            (version_id, trade_date, batch_id),
        )
    finally:
        connection.close()
    if not found:
        return None
    return json.loads(found[0]["result_json"])


def _save_run(payload: Dict[str, Any], db_file: Path) -> None:
    connection = connect(db_file)
    try:
        connection.execute(
            """
            INSERT OR REPLACE INTO strategy_run (version_id, trade_date, batch_id, result_json, created_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                payload["version_id"], payload["trade_date"], payload["batch_id"],
                json.dumps(payload, ensure_ascii=False), datetime.now().isoformat(timespec="seconds"),
            ),
        )
        connection.commit()
    finally:
        connection.close()


def _snapshot_days(db_file: Path) -> List[str]:
    connection = connect(db_file)
    try:
        found = rows(connection, "SELECT trade_date FROM snapshot_current WHERE rule_version = ? ORDER BY trade_date", (RULE_VERSION,))
    finally:
        connection.close()
    return [item["trade_date"] for item in found]
