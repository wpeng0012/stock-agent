"""按披露日期整理个股公告时间轴。金额、数量和日期只保留标题或原文里已经出现的字段。"""
from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional

from services.event_classification_service import classify_event
from services.research_store import DB_FILE, connect, initialize, rows


PLAN_WORDS = ("计划", "预案", "提议", "拟", "方案")
IMPLEMENT_WORDS = ("实施", "进展", "首次", "完成过半", "回购进展")
RESULT_WORDS = ("结果", "完毕", "完成", "届满", "实施结果", "实施完成")
AMOUNT_RE = re.compile(r"\d+(?:,\d{3})*(?:\.\d+)?(?:万元|亿元|元)")
QTY_RE = re.compile(r"\d+(?:,\d{3})*(?:\.\d+)?(?:万股|股)")
DATE_RE = re.compile(r"20\d{2}[-年./]\d{1,2}[-月./]\d{1,2}日?")


def ingest_announcements(
    code: str,
    records: Iterable[Dict[str, Any]],
    db_file: Path = DB_FILE,
) -> List[Dict[str, Any]]:
    cleaned = str(code).zfill(6)
    initialize(db_file)
    saved = []
    connection = connect(db_file)
    now = datetime.now().isoformat(timespec="seconds")
    try:
        seen = set()
        for record in records:
            url = str(record.get("source_url") or "").strip()
            title = str(record.get("title") or "").strip()
            published = str(record.get("published_at") or "")[:10]
            if not url or not title or len(published) != 10:
                continue
            identity = (cleaned, url)
            if identity in seen:
                continue
            seen.add(identity)
            item = _event_from_record(cleaned, record, now)
            connection.execute(
                """
                INSERT INTO announcement_event (
                    code, source_url, title, published_at, event_type, stage,
                    amount_text, quantity_text, event_date, source_name, collected_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(code, source_url) DO UPDATE SET
                    title = excluded.title,
                    published_at = excluded.published_at,
                    event_type = excluded.event_type,
                    stage = excluded.stage,
                    amount_text = excluded.amount_text,
                    quantity_text = excluded.quantity_text,
                    event_date = excluded.event_date,
                    source_name = excluded.source_name,
                    collected_at = excluded.collected_at
                """,
                (
                    item["code"], item["source_url"], item["title"], item["published_at"],
                    item["event_type"], item["stage"], item.get("amount_text"),
                    item.get("quantity_text"), item.get("event_date"), item.get("source_name"),
                    item["collected_at"],
                ),
            )
            saved.append(item)
        connection.commit()
    finally:
        connection.close()
    return saved


def seed_from_saved_filings(code: str, db_file: Path = DB_FILE) -> None:
    from services.disclosure_service import list_disclosures

    records = []
    for item in list_disclosures(code, db_file):
        records.append({
            "title": item.get("title"),
            "published_at": item.get("published_at"),
            "source_url": item.get("source_url"),
            "source_name": item.get("source_name") or "巨潮资讯",
        })
    if records:
        ingest_announcements(code, records, db_file)


def list_timeline(
    code: str,
    as_of: Optional[str] = None,
    db_file: Path = DB_FILE,
) -> Dict[str, Any]:
    cleaned = str(code).zfill(6)
    initialize(db_file)
    connection = connect(db_file)
    try:
        events = rows(
            connection,
            """
            SELECT * FROM announcement_event
            WHERE code = ?
            ORDER BY published_at, source_url
            """,
            (cleaned,),
        )
    finally:
        connection.close()
    cutoff = str(as_of)[:10] if as_of else None
    visible = [item for item in events if not cutoff or item["published_at"] <= cutoff]
    grouped: Dict[str, List[Dict[str, Any]]] = {}
    for item in visible:
        grouped.setdefault(item["event_type"], []).append(item)
    return {
        "status": "completed" if visible else "no_data",
        "code": cleaned,
        "as_of": cutoff,
        "events": visible,
        "groups": grouped,
        "message": None if visible else "这一截止日之前没有已保存的公告事件。",
    }


def collect_timeline(
    code: str,
    as_of: Optional[str] = None,
    fetcher: Optional[Callable[..., Dict[str, Any]]] = None,
    db_file: Path = DB_FILE,
) -> Dict[str, Any]:
    cleaned = str(code).zfill(6)
    end = str(as_of or datetime.now().date().isoformat())[:10]
    start = f"{int(end[:4]) - 1}{end[4:]}"
    fetch = fetcher or _fetch
    try:
        payload = fetch(cleaned, start, end)
        records = payload.get("records") or []
        ingest_announcements(cleaned, records, db_file)
    except Exception as exc:
        current = list_timeline(cleaned, as_of, db_file)
        current["status"] = "partial" if current["events"] else "failed"
        current["message"] = f"公告采集失败：{type(exc).__name__}: {exc}"
        return current
    return list_timeline(cleaned, as_of, db_file)


def _event_from_record(code: str, record: Dict[str, Any], collected_at: str) -> Dict[str, Any]:
    title = str(record.get("title") or "")
    classified = classify_event(title)
    return {
        "code": code,
        "source_url": record.get("source_url"),
        "title": title,
        "published_at": str(record.get("published_at") or "")[:10],
        "event_type": classified["event_type"],
        "stage": _stage(title),
        "amount_text": _first(AMOUNT_RE, title),
        "quantity_text": _first(QTY_RE, title),
        "event_date": _first(DATE_RE, title),
        "source_name": record.get("source_name") or "巨潮资讯",
        "collected_at": collected_at,
    }


def _stage(title: str) -> str:
    text = re.sub(r"\s+", "", title or "")
    if any(word in text for word in RESULT_WORDS):
        return "result"
    if any(word in text for word in IMPLEMENT_WORDS):
        return "implement"
    if any(word in text for word in PLAN_WORDS):
        return "plan"
    return "disclose"


def _first(pattern: re.Pattern, text: str) -> Optional[str]:
    found = pattern.search(text or "")
    return found.group(0) if found else None


def _fetch(code: str, start: str, end: str) -> Dict[str, Any]:
    from tools.announcement_tools import fetch_announcements

    return fetch_announcements(code, start, end, max_items=80)
