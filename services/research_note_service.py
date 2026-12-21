"""研究观察记录。回看时并列原判断和后续区间表现，观察期未结束则留空。"""
from __future__ import annotations

import csv
import io
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from services.market_calendar import horizon_window
from services.research_store import DB_FILE, connect, initialize, rows
from services.score_snapshot_service import current_snapshot
from services.signal_research_service import HORIZONS, PRICE_FILE, load_price_index


def add_note(
    code: str,
    trade_date: str,
    reason: str = "",
    risk: str = "",
    review_date: Optional[str] = None,
    batch_id: Optional[str] = None,
    strategy_version: Optional[str] = None,
    db_file: Path = DB_FILE,
) -> Dict[str, Any]:
    cleaned = str(code).zfill(6)
    day = str(trade_date)[:10]
    current = current_snapshot(day, db_file)
    note = {
        "note_id": uuid.uuid4().hex[:16],
        "code": cleaned,
        "trade_date": day,
        "batch_id": batch_id or (current["batch_id"] if current else None),
        "strategy_version": strategy_version or "v1",
        "reason": reason,
        "risk": risk,
        "review_date": None if not review_date else str(review_date)[:10],
        "created_at": datetime.now().isoformat(timespec="seconds"),
    }
    initialize(db_file)
    connection = connect(db_file)
    try:
        connection.execute(
            """
            INSERT INTO research_note (
                note_id, code, trade_date, batch_id, strategy_version, reason, risk, review_date, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                note["note_id"], note["code"], note["trade_date"], note["batch_id"],
                note["strategy_version"], note["reason"], note["risk"], note["review_date"], note["created_at"],
            ),
        )
        connection.commit()
    finally:
        connection.close()
    return note


def list_notes(
    code: Optional[str] = None,
    trade_date: Optional[str] = None,
    strategy_version: Optional[str] = None,
    db_file: Path = DB_FILE,
    price_file: Path = PRICE_FILE,
) -> List[Dict[str, Any]]:
    initialize(db_file)
    where = ["1 = 1"]
    params: List[Any] = []
    if code:
        where.append("code = ?")
        params.append(str(code).zfill(6))
    if trade_date:
        where.append("trade_date = ?")
        params.append(str(trade_date)[:10])
    if strategy_version:
        where.append("strategy_version = ?")
        params.append(strategy_version)
    connection = connect(db_file)
    try:
        items = rows(
            connection,
            f"SELECT * FROM research_note WHERE {' AND '.join(where)} ORDER BY created_at, note_id",
            params,
        )
    finally:
        connection.close()
    prices, last_price_date = load_price_index(price_file)
    return [_with_followup(item, prices, last_price_date) for item in items]


def export_notes(items: List[Dict[str, Any]], fmt: str = "csv") -> str:
    if fmt == "markdown":
        lines = ["# 研究记录", ""]
        for item in items:
            lines.append(f"## {item['code']} {item['trade_date']}")
            lines.append(f"- 批次：{item.get('batch_id') or '—'}")
            lines.append(f"- 策略：{item.get('strategy_version') or '—'}")
            lines.append(f"- 观察理由：{item.get('reason') or '—'}")
            lines.append(f"- 风险：{item.get('risk') or '—'}")
            lines.append(f"- 计划回看：{item.get('review_date') or '—'}")
            for horizon, value in (item.get("followup") or {}).items():
                shown = "—" if value is None else f"{value * 100:.2f}%"
                lines.append(f"- {horizon} 日表现：{shown}")
            lines.append("")
        return "\n".join(lines)
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(["note_id", "code", "trade_date", "batch_id", "strategy_version", "reason", "risk", "review_date", "r1", "r3", "r5", "r10", "r20"])
    for item in items:
        follow = item.get("followup") or {}
        writer.writerow([
            item["note_id"], item["code"], item["trade_date"], item.get("batch_id"), item.get("strategy_version"),
            item.get("reason"), item.get("risk"), item.get("review_date"),
            follow.get("1"), follow.get("3"), follow.get("5"), follow.get("10"), follow.get("20"),
        ])
    return buffer.getvalue()


def _with_followup(item: Dict[str, Any], prices, last_price_date) -> Dict[str, Any]:
    follow = {}
    for horizon in HORIZONS:
        start_date, end_date = horizon_window(item["trade_date"], horizon)
        start_bar = prices.get((item["code"], start_date))
        end_bar = prices.get((item["code"], end_date))
        start_open = None if not start_bar else start_bar[0]
        end_close = None if not end_bar else end_bar[1]
        if last_price_date is None or end_date > last_price_date or not start_open or not end_close:
            follow[str(horizon)] = None
        else:
            follow[str(horizon)] = end_close / start_open - 1
    return {**item, "followup": follow}
