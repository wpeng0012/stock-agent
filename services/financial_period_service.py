import re
from typing import Any, Callable, Dict, Iterable, List, Optional

from services.financial_update_service import update_stock_financials


_QUARTER_END = {
    "一": "03-31",
    "1": "03-31",
    "二": "06-30",
    "2": "06-30",
    "三": "09-30",
    "3": "09-30",
    "四": "12-31",
    "4": "12-31",
}
_SKIP_WORDS = ("业绩预告", "业绩快报", "摘要")


def report_period_from_title(title: str) -> Optional[str]:
    """从正式定期报告标题得到报告期。预告、快报和摘要不算。"""
    text = re.sub(r"\s+", "", str(title or ""))
    if any(word in text for word in _SKIP_WORDS):
        return None
    quarter = re.search(r"(20\d{2})年(?:第)?([一二三四1-4])季度?(?:报告|季报)", text)
    if quarter and quarter.group(2) in _QUARTER_END:
        return f"{quarter.group(1)}-{_QUARTER_END[quarter.group(2)]}"
    half = re.search(r"(20\d{2})年(?:半年度报告|半年度报|中期报告)", text)
    if half:
        return f"{half.group(1)}-06-30"
    annual = re.search(r"(20\d{2})年年度报告", text)
    if annual:
        return f"{annual.group(1)}-12-31"
    return None


def newer_periodic_report(
    local_period: Optional[str],
    documents: Iterable[Dict[str, Any]],
) -> Optional[Dict[str, str]]:
    """在已披露的正式报告里找比本地更新的一期，并带上最晚公告日。"""
    current = str(local_period or "")[:10]
    best: Optional[Dict[str, str]] = None
    for item in documents:
        period = item.get("report_period") or report_period_from_title(item.get("title") or "")
        if not period or (current and period <= current):
            continue
        published = str(item.get("published_at") or "")[:10]
        if (
            best is None
            or period > best["report_period"]
            or (period == best["report_period"] and published > best["announcement_date"])
        ):
            best = {"report_period": period, "announcement_date": published}
    return best


def refresh_newer_financials(
    code: str,
    local_period: Optional[str],
    documents: Iterable[Dict[str, Any]],
    updater: Callable[..., Dict[str, Any]] = update_stock_financials,
) -> Dict[str, Any]:
    """本地报告期落后于正式公告时，补上新的一期。补不到就保留原来的数字。"""
    newer = newer_periodic_report(local_period, documents)
    if newer is None:
        return {"status": "current", "report_period": local_period}
    try:
        updated = updater(
            str(code).zfill(6),
            period=newer["report_period"].replace("-", ""),
            announcement_date=newer["announcement_date"] or None,
        )
    except Exception as exc:
        return {
            "status": "failed",
            "report_period": local_period,
            "attempted_period": newer["report_period"],
            "message": f"{type(exc).__name__}: {exc}",
        }
    if not isinstance(updated, dict) or updated.get("status") != "completed":
        return {
            "status": "failed",
            "report_period": local_period,
            "attempted_period": newer["report_period"],
            "message": "财务更新没有完成",
        }
    return {
        "status": "updated",
        "report_period": updated.get("report_date") or newer["report_period"],
        "announcement_date": newer["announcement_date"] or None,
    }


def periodic_reports_from_records(records: Iterable[Dict[str, Any]]) -> List[Dict[str, str]]:
    found = []
    seen = set()
    for record in records:
        title = re.sub(r"<[^>]+>", "", str(record.get("title") or "")).strip()
        period = report_period_from_title(title)
        if not period:
            continue
        published = str(record.get("published_at") or "")
        identity = (period, published[:10], title)
        if identity in seen:
            continue
        seen.add(identity)
        found.append({
            "title": title,
            "published_at": published,
            "report_period": period,
        })
    return found
