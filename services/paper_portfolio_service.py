"""本地模拟账户账本。正式参数确认前，真实数据运行保持关闭。"""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from services.research_store import DB_FILE, connect, initialize, rows


DEFAULT_PARAMS = {
    "initial_cash": 1_000_000,
    "position_pct": 0.1,
    "entry": "next_open",
    "exit": "hold_close",
    "hold_days": 5,
    "fee_rate": 0.0003,
    "slippage": 0.001,
    "unfilled": "skip",
    "benchmark": "cash",
}


def create_account(
    account_id: str = "paper-1",
    params: Optional[Dict[str, Any]] = None,
    confirmed: bool = False,
    db_file: Path = DB_FILE,
) -> Dict[str, Any]:
    parsed = {**DEFAULT_PARAMS, **(params or {})}
    initialize(db_file)
    now = datetime.now().isoformat(timespec="seconds")
    connection = connect(db_file)
    try:
        connection.execute(
            """
            INSERT INTO paper_account (account_id, cash, params_json, confirmed, updated_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(account_id) DO UPDATE SET
                params_json = excluded.params_json,
                confirmed = excluded.confirmed,
                updated_at = excluded.updated_at
            """,
            (account_id, float(parsed["initial_cash"]), json.dumps(parsed, ensure_ascii=False), 1 if confirmed else 0, now),
        )
        connection.commit()
    finally:
        connection.close()
    return load_account(account_id, db_file)


def load_account(account_id: str = "paper-1", db_file: Path = DB_FILE) -> Dict[str, Any]:
    initialize(db_file)
    connection = connect(db_file)
    try:
        found = rows(connection, "SELECT * FROM paper_account WHERE account_id = ?", (account_id,))
        fills = rows(connection, "SELECT * FROM paper_fill WHERE account_id = ? ORDER BY created_at, fill_id", (account_id,))
        values = rows(connection, "SELECT * FROM paper_valuation WHERE account_id = ? ORDER BY trade_date", (account_id,))
    finally:
        connection.close()
    if not found:
        return {"status": "no_account", "account_id": account_id, "message": "还没有模拟账户。"}
    item = found[0]
    return {
        "status": "completed",
        "account_id": account_id,
        "cash": item["cash"],
        "params": json.loads(item["params_json"]),
        "confirmed": bool(item["confirmed"]),
        "fills": fills,
        "valuations": [
            {**row, "positions": json.loads(row["positions_json"])}
            for row in values
        ],
        "real_data_blocked": not bool(item["confirmed"]),
        "message": None if item["confirmed"] else "正式参数尚未确认，真实数据运行保持关闭。",
    }


def apply_fill(
    account_id: str,
    fill_id: str,
    trade_date: str,
    code: str,
    side: str,
    shares: int,
    price: Optional[float],
    db_file: Path = DB_FILE,
) -> Dict[str, Any]:
    account = load_account(account_id, db_file)
    if account.get("status") != "completed":
        raise ValueError("还没有模拟账户")
    params = account["params"]
    connection = connect(db_file)
    try:
        existing = rows(connection, "SELECT * FROM paper_fill WHERE fill_id = ?", (fill_id,))
        if existing:
            return {"status": "reused", "fill": existing[0], "account": load_account(account_id, db_file)}
        reason = None
        status = "filled"
        fee = 0.0
        fill_price = price
        if price is None or price <= 0 or shares <= 0:
            status = "unfilled"
            reason = "不可成交"
            fill_price = 0.0
        else:
            slip = float(params["slippage"])
            fill_price = price * (1 + slip) if side == "buy" else price * (1 - slip)
            fee = abs(fill_price * shares) * float(params["fee_rate"])
            cash = float(account["cash"])
            positions = _positions_from_fills(account["fills"])
            held = positions.get(code, 0)
            if side == "buy" and cash < fill_price * shares + fee:
                status = "unfilled"
                reason = "现金不足"
            elif side == "sell" and held < shares:
                status = "unfilled"
                reason = "持仓不足"
            else:
                cash = cash - fill_price * shares - fee if side == "buy" else cash + fill_price * shares - fee
                connection.execute(
                    "UPDATE paper_account SET cash = ?, updated_at = ? WHERE account_id = ?",
                    (cash, datetime.now().isoformat(timespec="seconds"), account_id),
                )
        connection.execute(
            """
            INSERT INTO paper_fill (
                fill_id, account_id, trade_date, code, side, shares, price, fee, status, reason, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                fill_id, account_id, str(trade_date)[:10], str(code).zfill(6), side, int(shares),
                float(fill_price or 0), float(fee), status, reason, datetime.now().isoformat(timespec="seconds"),
            ),
        )
        connection.commit()
    finally:
        connection.close()
    return {"status": status, "reason": reason, "account": load_account(account_id, db_file)}


def value_account(
    account_id: str,
    trade_date: str,
    prices: Dict[str, float],
    db_file: Path = DB_FILE,
) -> Dict[str, Any]:
    account = load_account(account_id, db_file)
    positions = _positions_from_fills([item for item in account["fills"] if item["status"] == "filled" and item["trade_date"] <= str(trade_date)[:10]])
    market_value = 0.0
    marked = []
    for code, shares in positions.items():
        price = prices.get(code)
        value = 0.0 if price is None else float(price) * shares
        market_value += value
        marked.append({"code": code, "shares": shares, "price": price, "value": value})
    cash = float(account["cash"])
    equity = cash + market_value
    previous = [item["equity"] for item in account["valuations"] if item["trade_date"] < str(trade_date)[:10]]
    peak = max(previous + [equity]) if previous else equity
    drawdown = 0.0 if peak <= 0 else (peak - equity) / peak
    connection = connect(db_file)
    try:
        connection.execute(
            """
            INSERT OR REPLACE INTO paper_valuation (
                account_id, trade_date, cash, market_value, equity, drawdown, positions_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (account_id, str(trade_date)[:10], cash, market_value, equity, drawdown, json.dumps(marked, ensure_ascii=False)),
        )
        connection.commit()
    finally:
        connection.close()
    return load_account(account_id, db_file)


def reconcile(account_id: str, db_file: Path = DB_FILE) -> Dict[str, Any]:
    account = load_account(account_id, db_file)
    params = account["params"]
    cash = float(params["initial_cash"])
    positions: Dict[str, int] = {}
    for fill in account["fills"]:
        if fill["status"] != "filled":
            continue
        if fill["side"] == "buy":
            cash -= fill["price"] * fill["shares"] + fill["fee"]
            positions[fill["code"]] = positions.get(fill["code"], 0) + fill["shares"]
        else:
            cash += fill["price"] * fill["shares"] - fill["fee"]
            positions[fill["code"]] = positions.get(fill["code"], 0) - fill["shares"]
    positions = {code: shares for code, shares in positions.items() if shares}
    return {
        "cash_matches": abs(cash - float(account["cash"])) < 1e-6,
        "replayed_cash": cash,
        "account_cash": account["cash"],
        "positions": positions,
    }


def run_real_data(account_id: str, db_file: Path = DB_FILE) -> Dict[str, Any]:
    account = load_account(account_id, db_file)
    if not account.get("confirmed"):
        return {
            "status": "pending_confirmation",
            "message": "正式参数尚未确认，真实数据运行保持关闭。",
            "params": account.get("params") or DEFAULT_PARAMS,
        }
    return {"status": "ready", "message": "参数已确认，可以按显式参数运行。", "params": account["params"]}


def _positions_from_fills(fills: List[Dict[str, Any]]) -> Dict[str, int]:
    positions: Dict[str, int] = {}
    for fill in fills:
        if fill.get("status") != "filled":
            continue
        code = fill["code"]
        if fill["side"] == "buy":
            positions[code] = positions.get(code, 0) + int(fill["shares"])
        else:
            positions[code] = positions.get(code, 0) - int(fill["shares"])
    return {code: shares for code, shares in positions.items() if shares}
