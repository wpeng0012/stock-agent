"""记录行情拉取、数据发布和快照生成的阶段状态，失败后从可恢复的一步继续。"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, Optional

from services.market_calendar import beijing_stamp


BASE_DIR = Path(__file__).resolve().parents[1]
STAGE_FILE = BASE_DIR / "output" / "update_stage.json"
LAST_PUBLISH_FILE = BASE_DIR / "output" / "last_publish.json"
STAGE_LABELS = {
    "pull": "行情拉取",
    "publish": "数据发布",
    "snapshot": "快照生成",
}


def empty_stage() -> Dict[str, Any]:
    return {
        "run_id": None,
        "trade_date": None,
        "batch_id": None,
        "updated_at": None,
        "failed_stage": None,
        "error": None,
        "next_action": "pull",
        "stages": {
            "pull": {"status": "pending", "error": None, "finished_at": None},
            "publish": {"status": "pending", "trade_date": None, "error": None, "finished_at": None},
            "snapshot": {
                "status": "pending",
                "trade_date": None,
                "batch_id": None,
                "error": None,
                "finished_at": None,
            },
        },
    }


def load_stage(stage_file: Path = STAGE_FILE) -> Dict[str, Any]:
    if not stage_file.exists():
        return empty_stage()
    try:
        payload = json.loads(stage_file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return empty_stage()
    base = empty_stage()
    base.update(payload)
    stages = empty_stage()["stages"]
    stages.update(payload.get("stages") or {})
    base["stages"] = stages
    base["next_action"] = next_action(base)
    return base


def save_stage(payload: Dict[str, Any], stage_file: Path = STAGE_FILE) -> Dict[str, Any]:
    payload = dict(payload)
    payload["updated_at"] = beijing_stamp()
    payload["next_action"] = next_action(payload)
    payload["failed_stage"] = failed_stage(payload)
    stage_file.parent.mkdir(parents=True, exist_ok=True)
    stage_file.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return payload


def next_action(payload: Dict[str, Any]) -> str:
    stages = payload.get("stages") or {}
    pull = (stages.get("pull") or {}).get("status")
    publish = (stages.get("publish") or {}).get("status")
    snapshot = (stages.get("snapshot") or {}).get("status")
    if publish == "success" and snapshot != "success":
        return "snapshot"
    if pull == "success" and publish != "success":
        return "publish"
    if pull == "success" and publish == "success" and snapshot == "success":
        return "pull"
    return "pull"


def failed_stage(payload: Dict[str, Any]) -> Optional[str]:
    stages = payload.get("stages") or {}
    for name in ("pull", "publish", "snapshot"):
        if (stages.get(name) or {}).get("status") == "failed":
            return name
    return None


def start_run(stage_file: Path = STAGE_FILE, run_id: Optional[str] = None) -> Dict[str, Any]:
    current = load_stage(stage_file)
    action = next_action(current)
    if action == "pull":
        payload = empty_stage()
        payload["run_id"] = run_id or beijing_stamp()
        payload["stages"]["pull"]["status"] = "running"
        return save_stage(payload, stage_file)
    current["stages"][action]["status"] = "running"
    current["error"] = None
    return save_stage(current, stage_file)


def record_stage(
    name: str,
    status: str,
    stage_file: Path = STAGE_FILE,
    trade_date: Optional[str] = None,
    batch_id: Optional[str] = None,
    error: Optional[str] = None,
) -> Dict[str, Any]:
    payload = load_stage(stage_file)
    stage = payload["stages"].setdefault(name, {})
    stage["status"] = status
    stage["error"] = error
    stage["finished_at"] = beijing_stamp() if status in {"success", "failed", "skipped"} else None
    if trade_date:
        stage["trade_date"] = trade_date
        payload["trade_date"] = trade_date
    if batch_id:
        stage["batch_id"] = batch_id
        payload["batch_id"] = batch_id
    payload["error"] = error if status == "failed" else None
    return save_stage(payload, stage_file)


def public_stage_view(stage_file: Path = STAGE_FILE) -> Dict[str, Any]:
    payload = load_stage(stage_file)
    failed = failed_stage(payload)
    label = STAGE_LABELS.get(failed) if failed else None
    message = None
    if failed:
        error = payload.get("error") or (payload["stages"].get(failed) or {}).get("error") or "未写明原因"
        message = f"更新停在{label}：{error}"
        if failed == "snapshot" and (payload["stages"].get("publish") or {}).get("status") == "success":
            message += "。行情已经发布，重试时只生成该批次快照。"
    elif payload.get("next_action") == "snapshot":
        message = "行情已经发布，快照尚未完成。重试时只生成该批次快照。"
    return {
        "trade_date": payload.get("trade_date"),
        "batch_id": payload.get("batch_id"),
        "failed_stage": failed,
        "failed_stage_label": label,
        "next_action": payload.get("next_action"),
        "error": payload.get("error"),
        "message": message,
        "stages": payload.get("stages"),
        "updated_at": payload.get("updated_at"),
    }


def write_last_publish(trade_date: str, publish_file: Path = LAST_PUBLISH_FILE) -> None:
    publish_file.parent.mkdir(parents=True, exist_ok=True)
    publish_file.write_text(
        json.dumps({"trade_date": str(trade_date)[:10], "published_at": beijing_stamp()}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def read_last_publish(publish_file: Path = LAST_PUBLISH_FILE) -> Optional[str]:
    if not publish_file.exists():
        return None
    try:
        payload = json.loads(publish_file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    day = payload.get("trade_date")
    return str(day)[:10] if day else None
