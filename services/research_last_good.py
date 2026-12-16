"""记住一只股票上次成功取到的公告和已提取数字。

6 小时缓存会过期，也会把超时结果挡住重试。这里单独保存，
只在本次公告源没有完成时拿出来用。
"""
import json
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional


BASE_DIR = Path(__file__).resolve().parents[1]
LAST_GOOD_DIR = BASE_DIR / "output" / "research_last_good"
RECORD_FIELDS = (
    "stock_code", "stock_name", "title", "published_at", "source_name",
    "source_level", "source_url", "category", "summary", "key_figures",
)


def _path(code: str, directory: Optional[Path] = None) -> Path:
    return (directory or LAST_GOOD_DIR) / f"{code}.json"


def load_last_good(code: str, directory: Optional[Path] = None) -> Optional[Dict[str, Any]]:
    path = _path(code, directory)
    if not path.exists():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if payload.get("schema") != 1 or not payload.get("records"):
        return None
    return payload


def remember_announcements(
    code: str,
    collected: Dict[str, Any],
    evidence: List[Dict[str, Any]],
    directory: Optional[Path] = None,
) -> None:
    """公告源本次成功时，连同正文里抽出的数字一起记下。"""
    announcements = (collected.get("sources") or {}).get("announcements") or {}
    if announcements.get("status") != "completed" or announcements.get("reused_from"):
        return
    figures = {
        item.get("source_url"): (item.get("facts") or {}).get("key_figures")
        for item in evidence
        if item.get("source_url") and (item.get("facts") or {}).get("key_figures")
    }
    records = []
    for record in announcements.get("records") or []:
        row = {
            key: record.get(key)
            for key in RECORD_FIELDS
            if record.get(key) is not None
        }
        figure = figures.get(record.get("source_url"))
        if figure:
            row["key_figures"] = figure
        if row.get("title") and row.get("source_url"):
            records.append(row)
    if not records:
        return
    payload = {
        "schema": 1,
        "code": code,
        "collected_at": datetime.now().isoformat(timespec="seconds"),
        "records": records,
    }
    directory = directory or LAST_GOOD_DIR
    directory.mkdir(parents=True, exist_ok=True)
    path = _path(code, directory)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    temporary.replace(path)


def restore_announcements(
    collected: Dict[str, Any],
    code: str,
    directory: Optional[Path] = None,
) -> bool:
    """本次公告没完成时放回上次成功的记录。已经放回过则不再访问网络补抓。"""
    announcements = collected.setdefault("sources", {}).setdefault("announcements", {})
    if announcements.get("status") == "completed" and announcements.get("records"):
        return False
    if announcements.get("reused_from") and announcements.get("records"):
        return True
    saved = load_last_good(code, directory)
    if not saved:
        return False
    records = []
    for record in saved["records"]:
        row = dict(record)
        row["reused"] = True
        records.append(row)
    collected_at = saved.get("collected_at")
    announcements["status"] = "partial"
    announcements["records"] = records
    announcements["reused_from"] = collected_at
    announcements["error"] = f"本次公告源没有完成，沿用 {collected_at} 的成功公告和已提取数字"
    collected["reused_announcements"] = collected_at
    return True
