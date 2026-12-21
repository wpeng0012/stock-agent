"""汇总最近一次行情发布、评分、日报、异常和重试结果。"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, Optional

from services.close_report_service import list_close_reports
from services.research_store import DB_FILE, initialize
from services.score_snapshot_service import snapshot_summary
from services.session_status import current_session_status
from services.update_recovery_service import LAST_PUBLISH_FILE, load_stage


def runtime_status(
    db_file: Path = DB_FILE,
    stage_file: Optional[Path] = None,
    publish_file: Path = LAST_PUBLISH_FILE,
) -> Dict[str, Any]:
    initialize(db_file)
    session = current_session_status()
    snapshot = snapshot_summary(db_file=db_file)
    reports = list_close_reports(db_file)
    stage = load_stage() if stage_file is None else load_stage(stage_file)
    publish = _read_json(publish_file)
    return {
        "status": "completed",
        "session": session,
        "snapshot": {
            "status": snapshot.get("status"),
            "data_as_of": snapshot.get("data_as_of"),
            "batch_id": snapshot.get("batch_id"),
            "qualified_90_count": snapshot.get("qualified_90_count"),
            "eligible_count": snapshot.get("eligible_count"),
        },
        "close_report": reports[0] if reports else None,
        "update_stage": stage,
        "last_publish": publish,
        "failed_stage": stage.get("failed_stage"),
        "retry": stage.get("next_action"),
        "message": session.get("headline"),
    }


def _read_json(path: Path) -> Optional[Dict[str, Any]]:
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
