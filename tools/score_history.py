"""按行情日留下分数线名单，并和上一份已保存的交易日对照。"""
import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional


BASE_DIR = Path(__file__).resolve().parents[1]
HISTORY_DIR = BASE_DIR / "output" / "score_history"
SLICE_LABELS = {"still": "仍在", "entered": "新进入", "left": "离开"}


def remember_score_list(
    result: Dict[str, Any],
    directory: Path = HISTORY_DIR,
) -> Dict[str, Any]:
    """保存本次达标名单。返回和上一个已保存交易日的对照，没有上一份时 previous_as_of 为空。"""
    if result.get("status") != "completed" or result.get("min_score") is None:
        return {}
    as_of = str(result.get("data_as_of") or "")
    if not as_of:
        return {}
    floor = int(result["min_score"])
    stocks = [_compact(stock) for stock in result.get("stocks") or []]
    payload = {
        "data_as_of": as_of,
        "min_score": floor,
        "matched_count": len(stocks),
        "stocks": stocks,
    }
    folder = directory / str(floor)
    folder.mkdir(parents=True, exist_ok=True)
    previous = _load_previous(folder, as_of)
    (folder / f"{as_of}.json").write_text(
        json.dumps(payload, ensure_ascii=False),
        encoding="utf-8",
    )
    return _compare(payload, previous)


def history_slice_from_query(query: str) -> Optional[str]:
    """仍在、新进入、离开各是一次名单提问。没有分数时不把普通句子当成对照。"""
    text = query or ""
    if "新进入" in text or "新进" in text:
        kind = "entered"
    elif "离开" in text or "掉出" in text:
        kind = "left"
    elif "仍在" in text or "还在" in text:
        kind = "still"
    else:
        return None
    if not re.search(r"(?<!\d)\d{1,3}\s*分", text):
        return None
    return kind


def requested_min_score(query: str, floor_from_query) -> Optional[int]:
    """分数线提问用原来的分数。对照提问接受「90分」这种不带「以上」的写法。"""
    floor = floor_from_query(query)
    if floor is not None or history_slice_from_query(query) is None:
        return floor
    matched = re.search(r"(?<!\d)(\d{1,3})\s*分", query or "")
    if not matched:
        return None
    value = int(matched.group(1))
    if 0 <= value <= 100:
        return value
    return None


def take_history_slice(
    result: Dict[str, Any],
    kind: str,
    scored_now: Optional[Dict[str, Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """只留下对照中的一类。整份达标名单不再附在同一次结果里。"""
    history = result.get("history") or {}
    previous = history.get("previous_as_of")
    result["history_slice"] = kind
    result["slice_label"] = SLICE_LABELS[kind]
    if not previous:
        result["stocks"] = []
        result["matched_count"] = 0
        result["message"] = "还没有上一交易日的同分数名单，无法对照。"
        result["history"] = {"previous_as_of": None, "slice": kind, "slice_count": 0}
        return result
    entered = history.get("entered") or []
    if kind == "entered":
        stocks = [_listed(stock) for stock in entered]
    elif kind == "left":
        stocks = [_listed(stock) for stock in history.get("left") or []]
    else:
        entered_codes = {stock.get("code") for stock in entered}
        stocks = [
            stock for stock in result.get("stocks") or []
            if stock.get("code") not in entered_codes
        ]
    result["stocks"] = stocks
    result["matched_count"] = len(stocks)
    result["history"] = {
        "previous_as_of": previous,
        "previous_count": history.get("previous_count"),
        "still_count": history.get("still_count"),
        "slice": kind,
        "slice_count": len(stocks),
    }
    result["context_note"] = (
        f"这是相较{previous}{SLICE_LABELS[kind]}的股票，不是全部达标名单。"
        "公告和财务不附在这份名单上。"
    )
    if kind == "left" and scored_now is not None:
        apply_left_score_changes(result["stocks"], scored_now)
    return result


def apply_left_score_changes(
    stocks: List[Dict[str, Any]],
    scored_now: Dict[str, Dict[str, Any]],
) -> None:
    """离开名单用上一份快照做基准，减去本次完整评分。不改评分公式。"""
    for stock in stocks:
        breakdown = stock.get("score_breakdown") if isinstance(stock.get("score_breakdown"), dict) else {}
        previous = {
            "score": stock.get("score"),
            "amount": breakdown.get("amount"),
            "turnover": breakdown.get("turnover"),
            "trend": breakdown.get("trend"),
        }
        current = scored_now.get(str(stock.get("code") or ""))
        stock["previous_score"] = previous["score"]
        stock["score_change"] = _score_change(previous, current)
        if stock["score_change"]["status"] == "no_current_score":
            stock["score"] = None
            stock["score_breakdown"] = None
        elif current:
            stock["score"] = current.get("score")
            stock["score_breakdown"] = {
                "amount": current.get("amount"),
                "turnover": current.get("turnover"),
                "trend": current.get("trend"),
            }


def _score_change(
    previous: Dict[str, Any],
    current: Optional[Dict[str, Any]],
) -> Dict[str, Any]:
    parts = ("amount", "turnover", "trend")
    if not current or any(current.get(part) is None for part in parts) or current.get("score") is None:
        return {"status": "no_current_score"}
    if any(previous.get(part) is None for part in parts):
        return {"status": "missing_previous_parts"}
    return {
        "status": "compared",
        "amount": int(current["amount"]) - int(previous["amount"]),
        "turnover": int(current["turnover"]) - int(previous["turnover"]),
        "trend": int(current["trend"]) - int(previous["trend"]),
        "total": int(current["score"]) - int(previous["score"]),
    }


def append_score_history(summary: str, calls: List[Dict[str, Any]]) -> str:
    """整份分数线名单只补三类数量。单独问某一类时，只补这一类的数量。"""
    text = summary or ""
    for call in calls:
        if call.get("tool") != "screen_stocks":
            continue
        result = call.get("result") if isinstance(call.get("result"), dict) else {}
        comparison = result.get("history") or {}
        previous = comparison.get("previous_as_of")
        if not previous or previous in text:
            continue
        if comparison.get("slice"):
            label = SLICE_LABELS.get(comparison["slice"], "")
            note = (
                f"相较{previous}{label}{result.get('min_score')}分的股票，"
                f"共{comparison.get('slice_count')}只。"
            )
        else:
            entered = comparison.get("entered") or []
            left = comparison.get("left") or []
            note = (
                f"相较{previous}的{comparison.get('previous_count')}只："
                f"仍在名单{comparison.get('still_count')}只，"
                f"新进入{len(entered)}只，离开{len(left)}只。"
            )
        text = text.rstrip() + "\n\n" + note
    return text


def _compact(stock: Dict[str, Any]) -> Dict[str, Any]:
    breakdown = stock.get("score_breakdown") or {}
    return {
        "code": stock.get("code"),
        "name": stock.get("name"),
        "score": stock.get("score"),
        "amount": breakdown.get("amount"),
        "turnover": breakdown.get("turnover"),
        "trend": breakdown.get("trend"),
    }


def _load_previous(folder: Path, as_of: str) -> Optional[Dict[str, Any]]:
    dates = sorted(
        path.stem for path in folder.glob("*.json")
        if path.stem < as_of
    )
    if not dates:
        return None
    return json.loads((folder / f"{dates[-1]}.json").read_text(encoding="utf-8"))


def _compare(current: Dict[str, Any], previous: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    if not previous:
        return {"previous_as_of": None}
    previous_map = {stock["code"]: stock for stock in previous.get("stocks") or []}
    current_map = {stock["code"]: stock for stock in current.get("stocks") or []}
    entered = [_ordered(current_map[code]) for code in current_map if code not in previous_map]
    left = [_ordered(previous_map[code]) for code in previous_map if code not in current_map]
    entered.sort(key=lambda stock: (-int(stock["score"]), stock["code"]))
    left.sort(key=lambda stock: (-int(stock["score"]), stock["code"]))
    still = [code for code in current_map if code in previous_map]
    return {
        "previous_as_of": previous.get("data_as_of"),
        "previous_count": previous.get("matched_count"),
        "still_count": len(still),
        "entered": entered,
        "left": left,
    }


def _ordered(stock: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "code": stock.get("code"),
        "name": stock.get("name"),
        "score": stock.get("score"),
        "amount": stock.get("amount"),
        "turnover": stock.get("turnover"),
        "trend": stock.get("trend"),
    }


def _listed(stock: Dict[str, Any]) -> Dict[str, Any]:
    breakdown = stock.get("score_breakdown") if isinstance(stock.get("score_breakdown"), dict) else {}
    return {
        "code": stock.get("code"),
        "name": stock.get("name"),
        "score": stock.get("score"),
        "score_breakdown": {
            "amount": stock.get("amount", breakdown.get("amount")),
            "turnover": stock.get("turnover", breakdown.get("turnover")),
            "trend": stock.get("trend", breakdown.get("trend")),
        },
    }
