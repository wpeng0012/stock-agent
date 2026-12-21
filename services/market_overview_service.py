"""用本地日线和已提交快照生成一个交易日的市场概况。"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional

import pandas as pd

from services.market_calendar import previous_trading_day
from services.research_store import DB_FILE, connect, initialize, rows
from services.score_snapshot_service import PRICE_FILE, RULE_VERSION, current_snapshot


_PRICE_CACHE: Dict[str, pd.DataFrame] = {}


def market_overview(
    trade_date: str,
    db_file: Path = DB_FILE,
    price_file: Path = PRICE_FILE,
) -> Dict[str, Any]:
    day = str(trade_date)[:10]
    initialize(db_file)
    current = current_snapshot(day, db_file)
    if current is None:
        return {
            "status": "no_snapshot",
            "trade_date": day,
            "message": "这一天还没有已提交的评分快照。",
        }
    previous = previous_trading_day(day)
    connection = connect(db_file)
    try:
        pool = rows(
            connection,
            """
            SELECT code, name, eligible, exclusion_reason, score
            FROM score_snapshot
            WHERE batch_id = ? AND rule_version = ?
            """,
            (current["batch_id"], RULE_VERSION),
        )
        groups = {
            item["group_name"]: int(item["n"])
            for item in rows(
                connection,
                """
                SELECT group_name, COUNT(*) AS n
                FROM signal_event
                WHERE trade_date = ? AND rule_version = ? AND batch_id = ?
                GROUP BY group_name
                """,
                (day, RULE_VERSION, current["batch_id"]),
            )
        }
    finally:
        connection.close()
    prices = _prices_for(price_file, {day, previous})
    up = down = flat = 0
    missing: List[Dict[str, str]] = []
    amount = 0.0
    quoted_amount_count = 0
    for item in pool:
        code = str(item["code"]).zfill(6)
        today = prices.get((code, day))
        before = prices.get((code, previous))
        if today and today.get("amount") is not None:
            amount += float(today["amount"])
            quoted_amount_count += 1
        if today is None or today.get("close") is None or before is None or before.get("close") is None:
            if today is None or today.get("close") is None:
                reason = "缺当日行情"
            else:
                reason = "缺前收盘"
            missing.append({"code": code, "name": item.get("name"), "reason": reason})
            continue
        change = round(float(today["close"]) - float(before["close"]), 4)
        if change > 0:
            up += 1
        elif change < 0:
            down += 1
        else:
            flat += 1
    eligible = sum(1 for item in pool if item.get("eligible") and item.get("score") is not None)
    qualified = sum(
        1 for item in pool
        if item.get("eligible") and item.get("score") is not None and int(item["score"]) >= 90
    )
    ratio = (qualified / eligible) if eligible else None
    return {
        "status": "completed",
        "trade_date": day,
        "previous_trade_date": previous,
        "batch_id": current["batch_id"],
        "rule_version": RULE_VERSION,
        "pool_label": "当前研究股票池",
        "pool_count": len(pool),
        "eligible_count": eligible,
        "qualified_90_count": qualified,
        "qualified_ratio": ratio,
        "qualified_ratio_note": "90分以上占比以可评分股票数为分母。",
        "up_count": up,
        "down_count": down,
        "flat_count": flat,
        "comparable_count": up + down + flat,
        "amount": amount,
        "quoted_amount_count": quoted_amount_count,
        "missing_count": len(missing),
        "missing": missing,
        "entered_count": groups.get("entered", 0),
        "still_count": groups.get("still", 0),
        "left_count": groups.get("left", 0),
        "sector_note": "历史板块统计等有对应日期的成分数据再接。",
    }


def _prices_for(price_file: Path, dates: set) -> Dict[tuple, Dict[str, Any]]:
    key = f"{price_file}|{price_file.stat().st_mtime if price_file.exists() else 0}"
    frame = _PRICE_CACHE.get(key)
    if frame is None:
        if not price_file.exists():
            frame = pd.DataFrame(columns=["code", "date", "close", "amount"])
        else:
            parts = []
            for chunk in pd.read_csv(
                price_file,
                usecols=["code", "date", "close", "amount"],
                dtype={"code": str},
                chunksize=250_000,
            ):
                chunk["code"] = chunk["code"].astype(str).str.zfill(6)
                chunk["date"] = chunk["date"].astype(str).str[:10]
                parts.append(chunk)
            frame = pd.concat(parts, ignore_index=True) if parts else pd.DataFrame(
                columns=["code", "date", "close", "amount"]
            )
        _PRICE_CACHE[key] = frame
    chosen = frame.loc[frame["date"].isin(dates)] if not frame.empty else frame
    found: Dict[tuple, Dict[str, Any]] = {}
    for item in chosen.to_dict("records"):
        found[(item["code"], item["date"])] = {
            "close": None if pd.isna(item.get("close")) else float(item["close"]),
            "amount": None if pd.isna(item.get("amount")) else float(item["amount"]),
        }
    return found
