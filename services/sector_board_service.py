"""按采集日保存板块成分。没有该日快照时明确提示缺口，不回填历史成分。"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from services.research_store import DB_FILE, connect, initialize, rows
from services.score_snapshot_service import RULE_VERSION, current_snapshot


SOURCE = "sina_industry"
HIGH_SCORE = 90


def save_sector_snapshot(
    trade_date: str,
    sectors: List[Dict[str, Any]],
    source: str = SOURCE,
    collected_at: Optional[str] = None,
    db_file: Path = DB_FILE,
) -> Dict[str, Any]:
    day = str(trade_date)[:10]
    stamp = collected_at or datetime.now().isoformat(timespec="seconds")
    initialize(db_file)
    connection = connect(db_file)
    try:
        connection.execute(
            "DELETE FROM sector_member WHERE trade_date = ? AND source = ?",
            (day, source),
        )
        connection.execute(
            "DELETE FROM sector_snapshot WHERE trade_date = ? AND source = ?",
            (day, source),
        )
        scores = _score_map(connection, day)
        saved = []
        for sector in sectors:
            name = str(sector.get("sector_name") or "").strip()
            members = sector.get("members") or []
            if not name:
                continue
            high = 0
            for member in members:
                code = str(member.get("code") or "").zfill(6)
                if not code.isdigit():
                    continue
                connection.execute(
                    """
                    INSERT INTO sector_member (
                        trade_date, sector_name, source, code, name, collected_at
                    ) VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (day, name, source, code, member.get("name"), stamp),
                )
                score = scores.get(code)
                if score is not None and int(score) >= HIGH_SCORE:
                    high += 1
            connection.execute(
                """
                INSERT INTO sector_snapshot (
                    trade_date, sector_name, source, collected_at, change_pct,
                    sample_count, high_score_count, note
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    day, name, source, stamp, sector.get("change_pct"),
                    len(members), high, sector.get("note"),
                ),
            )
            saved.append(name)
        connection.commit()
    finally:
        connection.close()
    return {"status": "completed", "trade_date": day, "source": source, "collected_at": stamp, "sector_count": len(saved)}


def list_sectors(trade_date: str, source: str = SOURCE, db_file: Path = DB_FILE) -> Dict[str, Any]:
    day = str(trade_date)[:10]
    initialize(db_file)
    connection = connect(db_file)
    try:
        items = rows(
            connection,
            """
            SELECT * FROM sector_snapshot
            WHERE trade_date = ? AND source = ?
            ORDER BY change_pct IS NULL, change_pct DESC, sector_name
            """,
            (day, source),
        )
        first = connection.execute(
            "SELECT MIN(trade_date), MIN(collected_at) FROM sector_snapshot WHERE source = ?",
            (source,),
        ).fetchone()
    finally:
        connection.close()
    if not items:
        first_day = first[0] if first else None
        return {
            "status": "no_history",
            "trade_date": day,
            "source": source,
            "sectors": [],
            "first_snapshot_date": first_day,
            "message": (
                f"{day} 没有已保存的板块成分。"
                + (f" 最早一份可靠快照是 {first_day}。" if first_day else " 还没有采集过板块成分。")
            ),
        }
    return {
        "status": "completed",
        "trade_date": day,
        "source": source,
        "collected_at": items[0]["collected_at"],
        "sectors": items,
        "message": None,
    }


def sector_members(
    trade_date: str,
    sector_name: str,
    source: str = SOURCE,
    db_file: Path = DB_FILE,
) -> Dict[str, Any]:
    day = str(trade_date)[:10]
    board = list_sectors(day, source, db_file)
    if board["status"] != "completed":
        return {**board, "sector_name": sector_name, "members": [], "high_score_count": 0}
    initialize(db_file)
    connection = connect(db_file)
    try:
        members = rows(
            connection,
            """
            SELECT * FROM sector_member
            WHERE trade_date = ? AND sector_name = ? AND source = ?
            ORDER BY code
            """,
            (day, sector_name, source),
        )
        scores = _score_map(connection, day)
        snapshot = rows(
            connection,
            """
            SELECT * FROM sector_snapshot
            WHERE trade_date = ? AND sector_name = ? AND source = ?
            """,
            (day, sector_name, source),
        )
    finally:
        connection.close()
    if not snapshot:
        return {
            "status": "no_history",
            "trade_date": day,
            "sector_name": sector_name,
            "members": [],
            "high_score_count": 0,
            "message": f"{day} 没有板块 {sector_name} 的成分。",
        }
    listed = []
    high = []
    for item in members:
        score = scores.get(item["code"])
        row = {**item, "score": score, "batch_id": None}
        listed.append(row)
        if score is not None and int(score) >= HIGH_SCORE:
            high.append(row)
    current = current_snapshot(day, db_file)
    batch_id = current["batch_id"] if current else None
    for row in listed:
        row["batch_id"] = batch_id
    return {
        "status": "completed",
        "trade_date": day,
        "sector_name": sector_name,
        "source": source,
        "collected_at": snapshot[0]["collected_at"],
        "sample_count": snapshot[0]["sample_count"],
        "high_score_count": snapshot[0]["high_score_count"],
        "listed_high_score_count": len(high),
        "counts_match": snapshot[0]["high_score_count"] == len(high),
        "members": listed,
        "high_score_members": high,
        "batch_id": batch_id,
    }


def collect_sectors(
    trade_date: str,
    collector: Optional[Callable[[], List[Dict[str, Any]]]] = None,
    db_file: Path = DB_FILE,
) -> Dict[str, Any]:
    try:
        sectors = (collector or _collect_sina)()
    except Exception as exc:
        return {
            "status": "failed",
            "trade_date": str(trade_date)[:10],
            "message": f"板块采集失败：{type(exc).__name__}: {exc}",
            "sectors": [],
        }
    if not sectors:
        return {
            "status": "no_data",
            "trade_date": str(trade_date)[:10],
            "message": "没有取到带日期的板块成分。",
            "sectors": [],
        }
    return save_sector_snapshot(trade_date, sectors, db_file=db_file)


def _score_map(connection, trade_date: str) -> Dict[str, Optional[int]]:
    current = connection.execute(
        "SELECT batch_id FROM snapshot_current WHERE trade_date = ? AND rule_version = ?",
        (trade_date, RULE_VERSION),
    ).fetchone()
    if not current:
        return {}
    found = rows(
        connection,
        "SELECT code, score FROM score_snapshot WHERE batch_id = ?",
        (current[0],),
    )
    return {item["code"]: item["score"] for item in found}


def _collect_sina() -> List[Dict[str, Any]]:
    import akshare as ak

    spot = ak.stock_sector_spot()
    sectors = []
    for item in spot.to_dict("records"):
        sector_name = str(item.get("板块") or "").strip()
        label = str(item.get("label") or "").strip()
        if not sector_name or not label:
            continue
        try:
            cons = ak.stock_sector_detail(sector=label)
        except Exception:
            continue
        members = []
        for row in cons.to_dict("records"):
            code = str(row.get("code") or "").zfill(6)
            if code.isdigit() and len(code) == 6:
                members.append({"code": code, "name": row.get("name")})
        change = item.get("涨跌幅")
        try:
            change_pct = None if change is None else float(change)
        except (TypeError, ValueError):
            change_pct = None
        sectors.append({
            "sector_name": sector_name,
            "change_pct": change_pct,
            "members": members,
            "note": "新浪行业成分，按采集日保存。查询更早日期若无快照，只提示缺口，不回填历史成分。",
        })
    return sectors
