import threading
from typing import Any, Dict, List, Optional


_lock = threading.Lock()
_calls: List[List[Dict[str, Any]]] = []
_requests: List[Dict[str, Any]] = []
_progress: Dict[str, str] = {}
_STEPS = {"筛选", "读财务", "读公告", "写回答"}


def begin_log() -> List[Dict[str, Any]]:
    bucket: List[Dict[str, Any]] = []
    with _lock:
        _calls.append(bucket)
    return bucket


def end_log(bucket: List[Dict[str, Any]]) -> None:
    with _lock:
        if bucket in _calls:
            _calls.remove(bucket)


def snapshot() -> List[Dict[str, Any]]:
    with _lock:
        if not _calls:
            return []
        return list(_calls[-1])


def record(tool: str, result: Dict[str, Any]) -> None:
    with _lock:
        if not _calls:
            return
        _calls[-1].append({"tool": tool, "result": result})


def begin_request(
    query: str,
    as_of: Optional[str],
    top_n: int,
    progress_id: str = "",
) -> Dict[str, Any]:
    payload = {
        "query": query,
        "as_of": as_of,
        "top_n": top_n,
        "progress_id": progress_id or "",
    }
    with _lock:
        _requests.append(payload)
        if payload["progress_id"]:
            _progress[payload["progress_id"]] = ""
    return payload


def end_request(payload: Dict[str, Any]) -> None:
    with _lock:
        if payload in _requests:
            _requests.remove(payload)
        progress_id = payload.get("progress_id") or ""
        if progress_id:
            _progress.pop(progress_id, None)


def set_progress(step: str) -> None:
    """只记下这次真正开始的步骤。不认识的步骤不改当前显示。"""
    if step not in _STEPS:
        return
    with _lock:
        if not _requests:
            return
        progress_id = _requests[-1].get("progress_id") or ""
        if progress_id:
            _progress[progress_id] = step


def read_progress(progress_id: str) -> str:
    with _lock:
        return _progress.get(progress_id or "", "")


def current_request() -> Dict[str, Any]:
    with _lock:
        if not _requests:
            return {}
        return dict(_requests[-1])
