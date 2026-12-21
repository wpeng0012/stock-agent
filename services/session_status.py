"""打开页面时说明行情截止到哪一天、覆盖是否齐全，以及 15:20 更新走到哪一步。"""
import os
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Optional

from services.data_audit_service import load_coverage_snapshot
from services.market_calendar import is_market_closed, last_complete_session
from services.update_recovery_service import STAGE_FILE, public_stage_view


BASE_DIR = Path(__file__).resolve().parents[1]
FACTOR_FILE = BASE_DIR / "data" / "stock_factor_daily.csv"
LOCK_FILE = BASE_DIR / "output" / "daily_market_update.lock"
COVERAGE_FILE = BASE_DIR / "output" / "market_coverage.json"
STAGE_PATH = STAGE_FILE
UPDATE_CLOCK = "15:20"
_DATE = re.compile(r"20\d{2}-\d{2}-\d{2}")


def describe_session(
    now: datetime,
    data_as_of: Optional[str],
    updating: bool,
    coverage: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """用已经算好的截止日、覆盖快照和是否正在写入，生成页头那一句。"""
    expected = last_complete_session(now)
    clock = now.strftime("%H:%M")
    coverage_view = _coverage_view(data_as_of, coverage)
    if not data_as_of:
        payload = {
            "data_as_of": None,
            "expected_session": expected,
            "state": "no_data",
            "headline": "本地还没有行情截止日。",
        }
        payload.update(coverage_view)
        return payload
    if updating:
        state = "running"
        detail = "15:20 更新正在写入。"
    elif data_as_of == expected and is_market_closed(now.date()):
        state = "previous"
        detail = "今天不是交易日，页面用的是上一个完整交易日。"
    elif data_as_of == expected and clock < "15:05":
        state = "previous"
        detail = "今日尚未收盘，页面用的是上一个完整交易日。"
    elif data_as_of == expected:
        state = "current"
        detail = "这是最近一个完整交易日的收盘。"
    elif now.date().isoformat() == expected and clock < UPDATE_CLOCK:
        state = "waiting"
        detail = "今日已经收盘，15:20 更新尚未开始。"
    else:
        state = "late"
        detail = f"最近完整交易日是 {expected}，15:20 更新尚未完成。"

    if coverage_view.get("coverage_state") == "partial" and state in {"current", "previous"}:
        state = "partial"
        detail = (
            f"{detail}最新日只有 {coverage_view.get('latest_price_count')}/"
            f"{coverage_view.get('price_codes')} 只有行情，不能当成全部更新成功。"
        )
    elif coverage_view.get("coverage_state") == "unchecked" and data_as_of:
        detail = f"{detail}覆盖率尚未核查，不能只凭最大日期认定全部更新成功。"

    headline = f"行情截止 {data_as_of}。{detail}"
    if coverage_view.get("coverage_ratio") is not None and coverage_view.get("coverage_state") != "unchecked":
        headline += (
            f"覆盖 {coverage_view['latest_price_count']}/{coverage_view['price_codes']}"
            f"（{coverage_view['coverage_ratio']:.2%}）。"
        )
    payload = {
        "data_as_of": data_as_of,
        "expected_session": expected,
        "state": state,
        "headline": headline,
    }
    payload.update(coverage_view)
    return payload


def latest_factor_date(factor_file: Path = FACTOR_FILE) -> Optional[str]:
    """正式因子文件末尾是每日追加的新日期。只读这一段，不扫描整份文件。"""
    if not factor_file.exists():
        return None
    size = factor_file.stat().st_size
    if size <= 0:
        return None
    with factor_file.open("rb") as handle:
        handle.seek(max(0, size - 1_000_000))
        chunk = handle.read().decode("utf-8", errors="ignore")
    dates = _DATE.findall(chunk)
    return max(dates) if dates else None


def update_running(lock_file: Path = LOCK_FILE) -> bool:
    """锁里的进程还在，才算 15:20 更新正在写入。过期锁不算。"""
    if not lock_file.exists():
        return False
    text = lock_file.read_text(encoding="utf-8", errors="ignore").strip().splitlines()
    if not text or not text[0].strip().isdigit():
        return False
    return _pid_running(int(text[0].strip()))


def current_session_status(
    now: Optional[datetime] = None,
    factor_file: Path = FACTOR_FILE,
    lock_file: Path = LOCK_FILE,
    coverage_file: Path = COVERAGE_FILE,
    stage_file: Path = STAGE_PATH,
) -> Dict[str, Any]:
    data_as_of = latest_factor_date(factor_file)
    coverage = load_coverage_snapshot(coverage_file)
    if coverage and coverage.get("data_as_of") and data_as_of and coverage.get("data_as_of") != data_as_of:
        coverage = None
    payload = describe_session(
        now or datetime.now(),
        data_as_of,
        update_running(lock_file),
        coverage,
    )
    stage = public_stage_view(stage_file)
    payload["update_stage"] = stage
    if stage.get("message"):
        payload["headline"] = f"{payload['headline']}{stage['message']}"
        if stage.get("failed_stage"):
            payload["state"] = "late" if payload.get("state") in {"current", "previous", "partial"} else payload.get("state")
    return payload


def _coverage_view(
    data_as_of: Optional[str],
    coverage: Optional[Dict[str, Any]],
) -> Dict[str, Any]:
    if not coverage:
        return {
            "coverage_state": "unchecked",
            "coverage_ratio": None,
            "latest_price_count": None,
            "price_codes": None,
            "stale_price_count": None,
            "eligible_latest": None,
            "complete_for_expected_session": False,
        }
    complete = bool(coverage.get("complete_for_expected_session"))
    ratio = coverage.get("coverage_ratio")
    return {
        "coverage_state": "complete" if complete else "partial",
        "coverage_ratio": ratio,
        "latest_price_count": coverage.get("latest_price_count"),
        "price_codes": coverage.get("price_codes"),
        "stale_price_count": coverage.get("stale_price_count"),
        "eligible_latest": coverage.get("eligible_latest"),
        "complete_for_expected_session": complete,
        "coverage_generated_at": coverage.get("generated_at"),
        "coverage_data_as_of": coverage.get("data_as_of") or data_as_of,
    }


def _pid_running(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        import ctypes
        handle = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)
        if not handle:
            return False
        ctypes.windll.kernel32.CloseHandle(handle)
        return True
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True
