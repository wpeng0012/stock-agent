from typing import Any, Dict, Iterable, List, Optional, Tuple

from tools.scoring_tools import SCORE_MAX, SCORE_TOTAL_MAX


SCORE_KEYS = ("amount", "turnover", "trend")
CONCLUSION_SECTIONS = ("key_events", "positive_factors", "risk_factors")
GAP_STATUSES = {"partial", "no_data"}
LOOKUP_STATUSES = {"not_found", "invalid", "ambiguous", "matched", "ready"}


def review_results(
    screening: Optional[Dict[str, Any]] = None,
    research: Any = None,
) -> Dict[str, Any]:
    """复核筛选和研究结果，只检查三项，不重新计算指标。"""
    if (
        isinstance(screening, dict)
        and research is None
        and "research_results" in screening
    ):
        research = screening.get("research_results")
        screening = screening.get("quant_result")

    issues: List[Dict[str, str]] = []
    checks = {
        "score_from_breakdown": "skipped",
        "evidence_ids": "skipped",
        "missing_data_status": "skipped",
    }

    score_rows = list(_iter_score_rows(screening))
    if score_rows:
        checks["score_from_breakdown"] = "passed"
        for path, row in score_rows:
            issues.extend(_check_score(path, row))

    research_rows = list(_iter_research(research))
    if research_rows:
        checks["evidence_ids"] = "passed"
        for path, item in research_rows:
            issues.extend(_check_evidence(path, item))

    gap_rows = list(_iter_gap_rows(screening, research_rows))
    if gap_rows:
        checks["missing_data_status"] = "passed"
        for path, item in gap_rows:
            issues.extend(_check_missing_status(path, item))

    for issue in issues:
        checks[issue["check"]] = "failed"

    if not any(value != "skipped" for value in checks.values()):
        status = "no_data"
    elif issues:
        status = "failed"
    else:
        status = "passed"

    return {"status": status, "checks": checks, "issues": issues}


def _iter_score_rows(
    screening: Optional[Dict[str, Any]],
) -> Iterable[Tuple[str, Dict[str, Any]]]:
    if not isinstance(screening, dict):
        return
    if "quant_result" in screening and "stocks" not in screening:
        yield from _iter_score_rows(screening.get("quant_result"))
        return
    if "stocks" in screening:
        for index, stock in enumerate(screening.get("stocks") or []):
            if isinstance(stock, dict):
                yield f"stocks[{index}]", stock
        return
    if "score" in screening or "score_breakdown" in screening:
        yield "screening", screening


def _iter_research(research: Any) -> Iterable[Tuple[str, Dict[str, Any]]]:
    if research is None:
        return
    if isinstance(research, list):
        for index, item in enumerate(research):
            if isinstance(item, dict):
                yield f"research[{index}]", item
        return
    if not isinstance(research, dict):
        return
    if "research_results" in research:
        for index, item in enumerate(research.get("research_results") or []):
            if isinstance(item, dict):
                yield f"research_results[{index}]", item
        return
    if "result" in research and isinstance(research["result"], dict):
        nested = research["result"]
        if "research_results" in nested or "evidence" in nested or "report" in nested:
            yield from _iter_research(nested)
            return
    yield "research", research


def _iter_gap_rows(
    screening: Optional[Dict[str, Any]],
    research_rows: List[Tuple[str, Dict[str, Any]]],
) -> Iterable[Tuple[str, Dict[str, Any]]]:
    if isinstance(screening, dict):
        if "quant_result" in screening and "stocks" not in screening:
            yield from _iter_gap_rows(screening.get("quant_result"), [])
        elif _is_data_result(screening):
            yield "screening", screening
    for path, item in research_rows:
        if _is_data_result(item):
            yield path, item


def _is_data_result(item: Dict[str, Any]) -> bool:
    if item.get("status") in LOOKUP_STATUSES:
        return False
    return any(
        key in item
        for key in ("stocks", "missing_fields", "evidence", "report", "score")
    )


def _check_score(path: str, row: Dict[str, Any]) -> List[Dict[str, str]]:
    score = row.get("score")
    breakdown = row.get("score_breakdown")
    label = row.get("code") or path
    if score is None and breakdown is None:
        return []
    if not isinstance(breakdown, dict):
        return [_issue(
            "score_from_breakdown",
            path,
            f"{label} 有总分，但没有 score_breakdown",
        )]

    missing = [key for key in SCORE_KEYS if key not in breakdown]
    if missing:
        return [_issue(
            "score_from_breakdown",
            path,
            f"{label} 的 score_breakdown 缺少 {', '.join(missing)}",
        )]

    numbers = [_as_number(breakdown.get(key)) for key in SCORE_KEYS]
    score_number = _as_number(score)
    if score_number is None or any(number is None for number in numbers):
        return [_issue(
            "score_from_breakdown",
            path,
            f"{label} 的总分或分项不是数字",
        )]

    total = sum(numbers)
    if score_number != total:
        return [_issue(
            "score_from_breakdown",
            path,
            f"{label} 的总分 {score_number:g} 不等于分项之和 {total:g}",
        )]
    issues = []
    for key, number in zip(SCORE_KEYS, numbers):
        if number > SCORE_MAX[key]:
            issues.append(_issue(
                "score_from_breakdown",
                path,
                f"{label} 的{key}得分 {number:g} 超过满分 {SCORE_MAX[key]}",
            ))
    if score_number > SCORE_TOTAL_MAX:
        issues.append(_issue(
            "score_from_breakdown",
            path,
            f"{label} 的总分 {score_number:g} 超过满分 {SCORE_TOTAL_MAX}",
        ))
    score_max = row.get("score_max")
    if isinstance(score_max, dict) and any(score_max.get(key) != cap for key, cap in SCORE_MAX.items()):
        issues.append(_issue(
            "score_from_breakdown",
            path,
            f"{label} 的满分不是成交额40、换手30、趋势30",
        ))
    if row.get("score_total_max") not in (None, SCORE_TOTAL_MAX):
        issues.append(_issue(
            "score_from_breakdown",
            path,
            f"{label} 的合计满分不是 {SCORE_TOTAL_MAX}",
        ))
    return issues


def _check_evidence(path: str, item: Dict[str, Any]) -> List[Dict[str, str]]:
    evidence = item.get("evidence") or []
    valid_ids = {
        entry.get("evidence_id")
        for entry in evidence
        if isinstance(entry, dict) and entry.get("evidence_id")
    }
    report = item.get("report") or {}
    issues = []
    for section in CONCLUSION_SECTIONS:
        conclusions = report.get(section) or []
        if not isinstance(conclusions, list):
            continue
        for index, conclusion in enumerate(conclusions):
            if not isinstance(conclusion, dict):
                continue
            evidence_ids = conclusion.get("evidence_ids") or []
            location = f"{path}.{section}[{index}]"
            if not evidence_ids:
                issues.append(_issue(
                    "evidence_ids",
                    location,
                    f"{location} 没有 evidence_ids",
                ))
                continue
            unknown = [eid for eid in evidence_ids if eid not in valid_ids]
            if unknown:
                issues.append(_issue(
                    "evidence_ids",
                    location,
                    f"{location} 引用了证据列表中不存在的 {', '.join(map(str, unknown))}",
                ))
    return issues


def _check_missing_status(path: str, item: Dict[str, Any]) -> List[Dict[str, str]]:
    reasons = _gap_reasons(item)
    if not reasons:
        return []
    status = item.get("status")
    if status in GAP_STATUSES:
        return []
    return [_issue(
        "missing_data_status",
        path,
        f"{path} 缺少数据（{'; '.join(reasons)}），状态却是 {status}",
    )]


def _gap_reasons(item: Dict[str, Any]) -> List[str]:
    reasons = []
    if item.get("missing_fields"):
        reasons.append("missing_fields 不为空")
    if "stocks" in item and not item.get("stocks"):
        reasons.append("股票列表为空")
    for stock in item.get("stocks") or []:
        if isinstance(stock, dict) and stock.get("score") is None:
            label = stock.get("code") or "股票"
            reasons.append(f"{label} 总分为空")
    if "score" in item and item.get("score") is None and "stocks" not in item:
        reasons.append("总分为空")
    if "evidence" in item and not item.get("evidence"):
        reasons.append("证据列表为空")
    report = item.get("report") if isinstance(item.get("report"), dict) else {}
    if report.get("data_gaps"):
        reasons.append("data_gaps 不为空")
    return reasons


def _as_number(value: Any) -> Optional[float]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _issue(check: str, path: str, message: str) -> Dict[str, str]:
    return {"check": check, "path": path, "message": message}
