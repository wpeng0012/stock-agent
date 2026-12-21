"""自选股和所选交易日的站内变化。同一快照批次只记一次。"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from services.market_calendar import previous_trading_day
from services.research_store import DB_FILE, connect, initialize, rows
from services.score_snapshot_service import RULE_VERSION, current_snapshot


def add_watch(code: str, name: Optional[str] = None, note: Optional[str] = None, db_file: Path = DB_FILE) -> Dict[str, Any]:
    cleaned = _code(code)
    initialize(db_file)
    now = _now()
    connection = connect(db_file)
    try:
        existing = rows(connection, "SELECT * FROM watch_item WHERE code = ?", (cleaned,))
        if existing:
            connection.execute(
                """
                UPDATE watch_item
                SET name = COALESCE(?, name), note = COALESCE(?, note), updated_at = ?
                WHERE code = ?
                """,
                (name, note, now, cleaned),
            )
        else:
            connection.execute(
                """
                INSERT INTO watch_item (code, name, note, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (cleaned, name, note, now, now),
            )
        connection.commit()
        item = rows(connection, "SELECT * FROM watch_item WHERE code = ?", (cleaned,))[0]
    finally:
        connection.close()
    return item


def remove_watch(code: str, db_file: Path = DB_FILE) -> Dict[str, Any]:
    cleaned = _code(code)
    initialize(db_file)
    connection = connect(db_file)
    try:
        connection.execute("DELETE FROM watch_item WHERE code = ?", (cleaned,))
        connection.commit()
    finally:
        connection.close()
    return {"code": cleaned, "removed": True}


def list_watch(db_file: Path = DB_FILE) -> List[Dict[str, Any]]:
    initialize(db_file)
    connection = connect(db_file)
    try:
        return rows(connection, "SELECT * FROM watch_item ORDER BY code")
    finally:
        connection.close()


def watch_kinds_for_day(trade_date: str, db_file: Path = DB_FILE) -> List[Dict[str, Any]]:
    """只计算自选在该交易日的变化，不写入提醒。"""
    day = str(trade_date)[:10]
    initialize(db_file)
    current = current_snapshot(day, db_file)
    if current is None:
        return []
    previous_day = previous_trading_day(day)
    previous = current_snapshot(previous_day, db_file)
    connection = connect(db_file)
    try:
        watches = rows(connection, "SELECT * FROM watch_item ORDER BY code")
        current_rows = _batch_map(connection, current["batch_id"])
        previous_rows = _batch_map(connection, previous["batch_id"]) if previous else {}
    finally:
        connection.close()
    found = []
    for item in watches:
        row = current_rows.get(item["code"])
        before = previous_rows.get(item["code"])
        found.append({
            "code": item["code"],
            "name": (row or {}).get("name") or item.get("name"),
            "kind": _kind(row, before),
            "score": None if row is None else row.get("score"),
            "previous_score": None if before is None else before.get("score"),
        })
    return found


def sync_watch_alerts(trade_date: str, db_file: Path = DB_FILE) -> Dict[str, Any]:
    """按当前已提交批次写入变化。同一批次再跑不会新增行，修订批次另记一行。"""
    day = str(trade_date)[:10]
    initialize(db_file)
    current = current_snapshot(day, db_file)
    if current is None:
        return {
            "status": "no_snapshot",
            "trade_date": day,
            "message": "这一天还没有已提交的评分快照。",
            "alerts": [],
        }
    previous_day = previous_trading_day(day)
    previous = current_snapshot(previous_day, db_file)
    connection = connect(db_file)
    try:
        watches = rows(connection, "SELECT * FROM watch_item ORDER BY code")
        current_rows = _batch_map(connection, current["batch_id"])
        previous_rows = _batch_map(connection, previous["batch_id"]) if previous else {}
        now = _now()
        for item in watches:
            code = item["code"]
            row = current_rows.get(code)
            before = previous_rows.get(code)
            kind = _kind(row, before)
            connection.execute(
                """
                INSERT OR IGNORE INTO watch_alert (
                    trade_date, code, batch_id, rule_version, kind, name, score,
                    previous_score, exclusion_reason, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    day, code, current["batch_id"], RULE_VERSION, kind,
                    (row or {}).get("name") or item.get("name"),
                    None if row is None else row.get("score"),
                    None if before is None else before.get("score"),
                    None if row is None else row.get("exclusion_reason"),
                    now,
                ),
            )
        connection.commit()
        alerts = rows(
            connection,
            """
            SELECT a.*, w.note
            FROM watch_alert a
            LEFT JOIN watch_item w ON w.code = a.code
            WHERE a.trade_date = ?
            ORDER BY a.batch_id, a.code
            """,
            (day,),
        )
    finally:
        connection.close()
    return {
        "status": "completed",
        "trade_date": day,
        "batch_id": current["batch_id"],
        "rule_version": RULE_VERSION,
        "alert_count": len(alerts),
        "alerts": alerts,
        "notices": sync_watch_notices(day, db_file),
    }


RISK_TYPES = {
    "holder_change", "repurchase", "private_placement", "earnings",
    "legal_risk", "risk_notice", "share_unlock", "merger",
}


def sync_watch_notices(trade_date: str, db_file: Path = DB_FILE) -> List[Dict[str, Any]]:
    """自选股在该交易日的重要公告、财报披露和风险事项。同一事件只提醒一次。"""
    day = str(trade_date)[:10]
    initialize(db_file)
    connection = connect(db_file)
    now = _now()
    try:
        watches = {item["code"] for item in rows(connection, "SELECT code FROM watch_item")}
        connection.close()
        from services.announcement_timeline_service import seed_from_saved_filings
        for code in watches:
            seed_from_saved_filings(code, db_file)
        connection = connect(db_file)
        events = rows(
            connection,
            "SELECT * FROM announcement_event WHERE published_at = ? ORDER BY code, source_url",
            (day,),
        )
        filings = rows(
            connection,
            "SELECT * FROM filing_disclosure WHERE published_at = ? ORDER BY code, source_url",
            (day,),
        )
        for item in events:
            if item["code"] not in watches:
                continue
            kind = "risk" if item["event_type"] in RISK_TYPES else "announcement"
            notice_id = f"{item['code']}|{item['source_url']}"
            connection.execute(
                """
                INSERT OR IGNORE INTO watch_notice (
                    notice_id, trade_date, code, kind, title, source_url, snapshot_date, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (notice_id, day, item["code"], kind, item["title"], item["source_url"], day, now),
            )
        for item in filings:
            if item["code"] not in watches:
                continue
            notice_id = f"{item['code']}|filing|{item['source_url']}"
            connection.execute(
                """
                INSERT OR IGNORE INTO watch_notice (
                    notice_id, trade_date, code, kind, title, source_url, snapshot_date, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (notice_id, day, item["code"], "filing", item["title"], item["source_url"], day, now),
            )
        connection.commit()
        notices = rows(
            connection,
            "SELECT * FROM watch_notice WHERE trade_date = ? ORDER BY code, notice_id",
            (day,),
        )
    finally:
        connection.close()
    return notices


def _batch_map(connection, batch_id: str) -> Dict[str, Dict[str, Any]]:
    found = rows(connection, "SELECT * FROM score_snapshot WHERE batch_id = ?", (batch_id,))
    return {item["code"]: item for item in found}


def _kind(current: Optional[Dict[str, Any]], previous: Optional[Dict[str, Any]]) -> str:
    if current is None or not current.get("eligible") or current.get("score") is None:
        return "no_score"
    now_ok = int(current["score"]) >= 90
    prev_ok = bool(previous) and previous.get("eligible") and previous.get("score") is not None and int(previous["score"]) >= 90
    if now_ok and not prev_ok:
        return "entered"
    if now_ok and prev_ok:
        return "still"
    if prev_ok and not now_ok:
        return "left"
    return "below"


def _code(value: str) -> str:
    text = str(value or "").strip()
    if not text.isdigit() or len(text) > 6:
        raise ValueError("股票代码格式不正确")
    return text.zfill(6)


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")
