"""区分个股材料里已经收到的文件，和这次根本没有收到的文件。"""
import re
from typing import Any, Dict, Iterable, List, Optional


def coverage_gap(records: Iterable[Dict[str, Any]], announcements_status: Optional[str]) -> str:
    """近90日公告、最近年报、最近半年报、招股说明书。未收到不等于文件里没有。"""
    titles = [_clean_title(record.get("title")) for record in records or []]
    missing = [
        label for label, present in (
            ("最近一份年度报告", _has_annual(titles)),
            ("最近一份半年度报告", _has_semiannual(titles)),
            ("招股说明书", _has_prospectus(titles)),
        )
        if not present
    ]
    if announcements_status not in (None, "completed"):
        window = "未收到近90日公告"
    else:
        window = "近90日公告已收"
    if not missing and window == "近90日公告已收":
        return ""
    parts = [window]
    if missing:
        parts.append("未收到" + "、".join(missing))
    return "。".join(parts) + "。未收到不是文件里没有。"


def _clean_title(value: Any) -> str:
    return re.sub(r"<[^>]+>", "", str(value or ""))


def _has_annual(titles: List[str]) -> bool:
    return any(is_annual_title(title) for title in titles)


def _has_semiannual(titles: List[str]) -> bool:
    return any(is_semiannual_title(title) for title in titles)


def _has_prospectus(titles: List[str]) -> bool:
    return any(is_prospectus_title(title) for title in titles)


def is_annual_title(title: str) -> bool:
    text = _clean_title(title)
    return (
        "年度报告" in text
        and "半年度" not in text
        and "摘要" not in text
        and "问询" not in text
        and "回复" not in text
    )


def is_semiannual_title(title: str) -> bool:
    text = _clean_title(title)
    return "半年度报告" in text and "摘要" not in text


def is_prospectus_title(title: str) -> bool:
    text = _clean_title(title)
    return "招股说明书" in text and "摘要" not in text


def latest_basis_record(records: Iterable[Dict[str, Any]], predicate) -> Optional[Dict[str, Any]]:
    """同一类正式文件只留日期最新的一份。"""
    matched = [record for record in records or [] if predicate(str(record.get("title") or ""))]
    if not matched:
        return None
    return max(matched, key=lambda record: str(record.get("published_at") or ""))
