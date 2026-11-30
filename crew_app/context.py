import threading
from typing import Any, Dict, List, Optional


_lock = threading.Lock()
_calls: List[List[Dict[str, Any]]] = []
_requests: List[Dict[str, Any]] = []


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


def begin_request(query: str, as_of: Optional[str], top_n: int) -> Dict[str, Any]:
    payload = {"query": query, "as_of": as_of, "top_n": top_n}
    with _lock:
        _requests.append(payload)
    return payload


def end_request(payload: Dict[str, Any]) -> None:
    with _lock:
        if payload in _requests:
            _requests.remove(payload)


def current_request() -> Dict[str, Any]:
    with _lock:
        if not _requests:
            return {}
        return dict(_requests[-1])
