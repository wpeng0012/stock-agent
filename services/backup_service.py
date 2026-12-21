"""用 SQLite backup API 把研究库恢复到临时目录，并核对关键表。"""
from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any, Dict, Iterable

from services.research_store import DB_FILE, connect, initialize


CHECK_TABLES = (
    "snapshot_current",
    "score_snapshot",
    "watch_item",
    "close_report",
    "strategy_version",
    "filing_disclosure",
)


def backup_database(source: Path = DB_FILE, target: Path | None = None) -> Path:
    initialize(source)
    if target is None:
        raise ValueError("备份目标不能为空")
    target.parent.mkdir(parents=True, exist_ok=True)
    source_conn = connect(source)
    target_conn = sqlite3.connect(str(target))
    try:
        source_conn.backup(target_conn)
        target_conn.commit()
    finally:
        target_conn.close()
        source_conn.close()
    return target


def restore_to_temp(backup_file: Path, temp_dir: Path) -> Dict[str, Any]:
    temp_dir.mkdir(parents=True, exist_ok=True)
    restored = temp_dir / "research.sqlite3"
    source_conn = sqlite3.connect(str(backup_file))
    target_conn = sqlite3.connect(str(restored))
    try:
        source_conn.backup(target_conn)
        target_conn.commit()
    finally:
        target_conn.close()
        source_conn.close()
    checks = verify_database(backup_file, restored)
    return {
        "status": "completed" if checks["matched"] else "mismatch",
        "restored": str(restored),
        "checks": checks,
        "command": f"python src/restore_research.py --backup {backup_file} --target {temp_dir}",
        "verify": "核对 snapshot_current、watch_item、close_report、strategy_version、filing_disclosure 行数。",
    }


def verify_database(left: Path, right: Path, tables: Iterable[str] = CHECK_TABLES) -> Dict[str, Any]:
    left_counts = _counts(left, tables)
    right_counts = _counts(right, tables)
    matched = left_counts == right_counts
    return {"matched": matched, "left": left_counts, "right": right_counts}


def _counts(db_file: Path, tables: Iterable[str]) -> Dict[str, int]:
    connection = sqlite3.connect(str(db_file))
    try:
        found = {}
        existing = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        for table in tables:
            if table not in existing:
                found[table] = 0
            else:
                found[table] = connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
        return found
    finally:
        connection.close()
