"""从定期报告正文核对营业收入和归属于上市公司股东的净利润。只取主要会计数据表。"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Sequence, Tuple


REVENUE_LABELS = ("营业收入（元）", "营业收入(元)", "营业收入（万元）", "营业收入(万元)")
PROFIT_LABELS = (
    "归属于上市公司股东的净利润（元）",
    "归属于上市公司股东的净利润(元)",
    "归属于上市公司股东的净利润（万元）",
    "归属于上市公司股东的净利润(万元)",
    "归属于上市公司股东 的净利润（元）",
    "归属于上市公司股东 的净利润(元)",
)
STOP_MARKERS = ("分季度主要财务", "营业收入扣除", "境内外会计准则", "非经常性损益")
MAIN_MARKERS = ("主要会计数据", "主要财务数据")
HEADER_RE = re.compile(
    r"^\s*.{0,48}?(?:年度报告|半年度报告|季度报告)(?:全文|正文)?\s*\d+\s*"
)
PROFIT_HEAD = "归属于上市公司股东的净利"
PROFIT_TAIL = "润（元）"
PROFIT_TAIL_WAN = "润（万元）"


def extract_figures_from_pages(
    pages: Sequence[str],
    report_type: str,
    report_period: str,
) -> Dict[str, Any]:
    """按页查找主要会计数据。季度报告同时保存本报告期和年初至报告期末。"""
    if not pages or not any((page or "").strip() for page in pages):
        return _failed("扫描件或正文无法提取")
    prepared = [_prepare_page(page) for page in pages]
    start = _find_main_page(prepared)
    if start is None:
        if _looks_scanned(pages):
            return _failed("扫描件或正文无法提取")
        return _failed("未找到主要会计数据表")
    window = []
    for index in range(start, min(len(prepared), start + 3)):
        window.append((index + 1, prepared[index]))
    window, stitch = _stitch_cross_page(window, report_type, report_period)
    figures: List[Dict[str, Any]] = []
    reasons: List[str] = []
    revenue = _extract_metric(window, "revenue", REVENUE_LABELS, report_type, report_period, stitch)
    profit = _extract_metric(window, "net_profit", PROFIT_LABELS, report_type, report_period, stitch)
    if revenue["figures"]:
        figures.extend(revenue["figures"])
    elif revenue["reason"]:
        reasons.append(revenue["reason"])
    if profit["figures"]:
        figures.extend(profit["figures"])
    elif profit["reason"]:
        reasons.append(profit["reason"])
    if not figures:
        return _failed(reasons[0] if reasons else "表格列错位")
    status = "confirmed" if revenue["figures"] and profit["figures"] else "partial"
    return {
        "status": status,
        "failure_reason": "；".join(reasons) if reasons else None,
        "figures": figures,
        "confirmed_count": len({item["metric"] for item in figures}),
    }


def _extract_metric(
    window: List[Tuple[int, str]],
    metric: str,
    labels: Sequence[str],
    report_type: str,
    report_period: str,
    stitch: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    joined, _spans = _join_window(window)
    block = _main_block(joined)
    found = _find_label(block, labels)
    if found is None:
        reason = "跨页后仍无法排除错列" if metric == "net_profit" and stitch and stitch.get("attempted") else "表格列错位"
        return {"figures": [], "reason": reason}
    label, start = found
    tail = _cut_after_metric(block[start:], metric)
    amounts = _row_amounts(tail)
    page_no = _page_for(window, amounts[0] if amounts else label)
    evidence = None
    if metric == "net_profit" and stitch and stitch.get("pages"):
        evidence = stitch["pages"]
        page_no = int(str(evidence).split(",")[0])
    if report_type == "annual":
        if not amounts or not _plausible(amounts[0]):
            return {"figures": [], "reason": "表格列错位"}
        column = f"{report_period[:4]}年"
        return {"figures": [_figure(metric, label, column, amounts[0], page_no, evidence)], "reason": None}
    compact_block = re.sub(r"\s+", "", block)
    if "本报告期" not in compact_block:
        return {"figures": [], "reason": "表格列错位"}
    if "年初至报告期末" in compact_block:
        if len(amounts) < 2 or not _plausible(amounts[0]) or not _plausible(amounts[1]):
            return {"figures": [], "reason": "表格列错位"}
        return {
            "figures": [
                _figure(metric, label, "本报告期", amounts[0], page_no, evidence),
                _figure(metric, label, "年初至报告期末", amounts[1], _page_for(window, amounts[1]), evidence),
            ],
            "reason": None,
        }
    if not amounts or not _plausible(amounts[0]):
        return {"figures": [], "reason": "表格列错位"}
    return {"figures": [_figure(metric, label, "本报告期", amounts[0], page_no, evidence)], "reason": None}


def _figure(
    metric: str,
    label: str,
    column: str,
    raw: str,
    page_no: int,
    evidence_pages: Optional[str] = None,
) -> Dict[str, Any]:
    unit = "万元" if "万元" in label else "元"
    yuan = _yuan(raw, unit)
    indicator = re.sub(r"\s+", "", label)
    if metric == "net_profit":
        indicator = "归属于上市公司股东的净利润（元）" if unit == "元" else "归属于上市公司股东的净利润（万元）"
    elif metric == "revenue":
        indicator = "营业收入（元）" if unit == "元" else "营业收入（万元）"
    return {
        "metric": metric,
        "indicator_name": indicator,
        "column_name": column,
        "unit": unit,
        "raw_value": raw,
        "yuan_value": yuan,
        "pdf_page": page_no,
        "evidence_pages": evidence_pages or str(page_no),
    }


def _prepare_page(text: str) -> str:
    return _repair_numbers(_normalize(_strip_running_header(text or "")))


def _strip_running_header(text: str) -> str:
    cleaned = (text or "").replace("\u3000", " ")
    return HEADER_RE.sub("", cleaned, count=1)


def _stitch_cross_page(
    window: List[Tuple[int, str]],
    report_type: str,
    report_period: str,
) -> Tuple[List[Tuple[int, str]], Dict[str, Any]]:
    pages = list(window)
    info: Dict[str, Any] = {"attempted": False, "pages": None}
    for index in range(len(pages) - 1):
        left_no, left = pages[index]
        right_no, right = pages[index + 1]
        if right_no != left_no + 1:
            continue
        if not _needs_profit_stitch(left, right):
            continue
        info["attempted"] = True
        stitched = _try_stitch_profit(left, right, report_type, report_period)
        if stitched is None:
            return pages, info
        pages[index] = (left_no, stitched[0])
        pages[index + 1] = (right_no, stitched[1])
        info["pages"] = f"{left_no},{right_no}"
        return pages, info
    return pages, info


def _needs_profit_stitch(left: str, right: str) -> bool:
    compact_left = re.sub(r"\s+", "", left)
    compact_right = re.sub(r"\s+", "", right)
    if "归属于上市公司股东的净利润" in compact_left:
        return False
    if PROFIT_HEAD not in compact_left:
        return False
    return compact_right.startswith(PROFIT_TAIL) or compact_right.startswith(PROFIT_TAIL_WAN) or PROFIT_TAIL in compact_right[:40]


def _try_stitch_profit(
    left: str,
    right: str,
    report_type: str,
    report_period: str,
) -> Optional[Tuple[str, str]]:
    if not _same_table_context(left, right, report_type, report_period):
        return None
    tail_label = PROFIT_TAIL if PROFIT_TAIL in re.sub(r"\s+", "", right)[:40] or right.find("润") >= 0 else PROFIT_TAIL_WAN
    compact_right = re.sub(r"\s+", "", right)
    if compact_right.startswith(PROFIT_TAIL):
        tail_label = PROFIT_TAIL
        unit_mark = "（元）"
    elif compact_right.startswith(PROFIT_TAIL_WAN):
        tail_label = PROFIT_TAIL_WAN
        unit_mark = "（万元）"
    else:
        return None
    if unit_mark == "（元）" and "（元）" not in left and "营业收入" in left:
        if "万元" in left and "元" not in left:
            return None
    head_span = _find_compact_span(left, PROFIT_HEAD)
    if head_span is None:
        return None
    left_row = left[head_span[1]:]
    right_after = _after_compact_prefix(right, tail_label)
    if right_after is None:
        return None
    completed = _complete_split_row(left_row, right_after)
    if completed is None:
        return None
    rebuilt_left = left[:head_span[0]] + "归属于上市公司股东的净利润" + unit_mark + " " + completed
    rebuilt_right = _drop_compact_prefix_and_fragments(right, tail_label, right_after, completed, left_row)
    if "归属于上市公司股东的净利润" not in re.sub(r"\s+", "", rebuilt_left):
        return None
    amounts = _row_amounts(completed)
    if not amounts or not _plausible(amounts[0]):
        return None
    return rebuilt_left, rebuilt_right


def _same_table_context(left: str, right: str, report_type: str, report_period: str) -> bool:
    if not any(marker in left for marker in MAIN_MARKERS) and "营业收入" not in left:
        return False
    if "营业收入" not in left:
        return False
    if "（元）" not in left and "（万元）" not in left and "(元)" not in left:
        return False
    year = report_period[:4]
    if report_type == "annual":
        if f"{year}年" not in re.sub(r"\s+", "", left) and f"{year} 年" not in left:
            return False
    elif "本报告期" not in left:
        return False
    right_compact = re.sub(r"\s+", "", right)
    if "主要会计数据" in right_compact and "营业收入" in right_compact and PROFIT_TAIL not in right_compact[:20]:
        return False
    return True


def _complete_split_row(left_row: str, right_after: str) -> Optional[str]:
    left_tokens = _row_tokens(left_row)
    fragments = _leading_fragments(right_after)
    if not left_tokens:
        return None
    completed = []
    frag_index = 0
    used_fragment = False
    for token in left_tokens:
        if token == "不适用":
            completed.append(token)
            continue
        if _incomplete_amount(token):
            if frag_index >= len(fragments):
                return None
            joined = _join_fragment(token, fragments[frag_index])
            if joined is None:
                return None
            completed.append(joined)
            frag_index += 1
            used_fragment = True
        else:
            completed.append(token)
    if not used_fragment:
        return None
    if frag_index != len(fragments) and fragments:
        # leftover fragments must belong to this row; unused extras mean alignment is unclear
        if any(_looks_amount_fragment(item) for item in fragments[frag_index:]):
            return None
    return " ".join(completed)


def _row_tokens(text: str) -> List[str]:
    tokens = re.findall(r"-?[\d,]+(?:\.\d*)?%?|不适用", text)
    kept = []
    for token in tokens:
        if token.endswith("%"):
            continue
        kept.append(token)
        if len(kept) >= 8:
            break
    return kept


def _leading_fragments(text: str) -> List[str]:
    cut = text
    compact = re.sub(r"\s+", "", text)
    end = len(text)
    for stop in ("归属于上市公司股东", "扣除非经常性损益", "经营活动产生的现金", "基本每股收益"):
        found = compact.find(stop)
        if found > 0:
            end = min(end, _map_compact_index(text, found))
    cut = text[:end]
    return re.findall(r"\d+(?:\.\d+)?", cut)


def _incomplete_amount(token: str) -> bool:
    if token.endswith("."):
        return True
    if re.fullmatch(r"-?[\d,]+,\d{2}", token):
        return True
    if re.fullmatch(r"-?[\d,]+\.\d", token):
        return True
    return False


def _join_fragment(token: str, fragment: str) -> Optional[str]:
    if token.endswith(".") and re.fullmatch(r"\d{1,2}", fragment):
        return token + fragment
    if re.fullmatch(r"-?[\d,]+,\d{2}", token) and re.fullmatch(r"\d\.\d+", fragment):
        return token + fragment
    if re.fullmatch(r"-?[\d,]+\.\d", token) and re.fullmatch(r"\d", fragment):
        return token + fragment
    return None


def _looks_amount_fragment(token: str) -> bool:
    return bool(re.fullmatch(r"\d{1,2}(?:\.\d+)?", token))


def _find_compact_span(text: str, needle: str) -> Optional[Tuple[int, int]]:
    compact_needle = re.sub(r"\s+", "", needle)
    seen = 0
    start = None
    for index, char in enumerate(text):
        if char.isspace():
            continue
        if start is None:
            start = index
        if seen < len(compact_needle) and char == compact_needle[seen]:
            seen += 1
            if seen >= len(compact_needle):
                return start, index + 1
        else:
            seen = 1 if char == compact_needle[0] else 0
            start = index if seen else None
    return None


def _after_compact_prefix(text: str, prefix: str) -> Optional[str]:
    compact_prefix = re.sub(r"\s+", "", prefix)
    seen = 0
    for index, char in enumerate(text):
        if char.isspace():
            continue
        if char != compact_prefix[seen]:
            if seen == 0:
                continue
            return None
        seen += 1
        if seen >= len(compact_prefix):
            return text[index + 1:]
    return None


def _drop_compact_prefix_and_fragments(
    right: str,
    prefix: str,
    right_after: str,
    completed: str,
    left_row: str,
) -> str:
    fragments = _leading_fragments(right_after)
    rest = right_after
    for fragment in fragments:
        found = rest.find(fragment)
        if found < 0:
            break
        rest = rest[found + len(fragment):]
    return rest.lstrip()


def _join_window(window: List[Tuple[int, str]]) -> Tuple[str, List[Tuple[int, int, int]]]:
    joined = ""
    spans = []
    for page_no, text in window:
        start = len(joined)
        joined += text + " "
        spans.append((start, len(joined), page_no))
    return joined, spans


def _page_for(window: List[Tuple[int, str]], token: str) -> int:
    compact = re.sub(r"\s+", "", token or "")
    for page_no, text in window:
        if token and token in text:
            return page_no
        if compact and compact in re.sub(r"\s+", "", text):
            return page_no
    return window[0][0] if window else 1


def _looks_toc(text: str) -> bool:
    compact = (text or "").lstrip()
    return compact.startswith("目录") or (text or "").count("...") >= 8


def _find_main_page(pages: Sequence[str]) -> Optional[int]:
    for index, text in enumerate(pages):
        if _looks_toc(text):
            continue
        if "主要会计数据" in text:
            return index
    for index, text in enumerate(pages):
        if _looks_toc(text):
            continue
        if "营业收入扣除" in text or "分季度主要财务" in text:
            continue
        if "营业收入" in text and "归属于上市公司股东" in text and "净利润" in text:
            if "本报告期" in text or re.search(r"20\d{2}\s*年", text):
                return index
        if "营业收入" in text and PROFIT_HEAD in re.sub(r"\s+", "", text):
            if "本报告期" in text or re.search(r"20\d{2}\s*年", text):
                return index
    return None


def _main_block(text: str) -> str:
    start = 0
    for marker in MAIN_MARKERS:
        found = text.find(marker)
        if found >= 0:
            start = found
            break
    block = text[start:]
    end = len(block)
    for marker in STOP_MARKERS:
        found = block.find(marker)
        if found > 0:
            end = min(end, found)
    return block[:end]


def _find_label(block: str, labels: Sequence[str]) -> Optional[Tuple[str, int]]:
    for label in labels:
        found = block.find(label)
        if found >= 0:
            return label, found + len(label)
    loose = re.sub(r"\s+", "", block)
    for label in labels:
        compact_label = re.sub(r"\s+", "", label)
        found = loose.find(compact_label)
        if found >= 0:
            return label, _map_compact_index(block, found + len(compact_label))
    return None


def _map_compact_index(text: str, compact_index: int) -> int:
    seen = 0
    for index, char in enumerate(text):
        if char.isspace():
            continue
        seen += 1
        if seen >= compact_index:
            return index + 1
    return len(text)


def _cut_after_metric(tail: str, metric: str) -> str:
    stops = ["归属于上市公司股东", "扣除非经常性损益", "经营活动产生的现金", "基本每股收益"]
    if metric == "net_profit":
        stops = ["扣除非经常性损益", "经营活动产生的现金", "基本每股收益"]
    end = len(tail)
    for stop in stops:
        found = tail.find(stop)
        if found > 0:
            end = min(end, found)
    return tail[:end]


def _row_amounts(text: str) -> List[str]:
    tokens = re.findall(r"-?[\d,]+\.\d+%?|不适用", text)
    amounts = []
    for token in tokens:
        if token.endswith("%") or token == "不适用" or not _plausible(token):
            continue
        amounts.append(token)
        if len(amounts) >= 4:
            break
    return amounts


def _repair_numbers(text: str) -> str:
    repaired = re.sub(r"-\s+", "-", text or "")
    repaired = re.sub(r"(\d)\.\s+(\d{1,2})(?![\d,])", r"\1.\2", repaired)
    previous = None
    while previous != repaired:
        previous = repaired
        repaired = re.sub(r"([\d,]*\d,\d{1,2})\s+(\d{1,3}\.\d+)", r"\1\2", repaired)
        repaired = re.sub(r"(\d\.\d)\s+(\d)(?![\d.])", r"\1\2", repaired)
    return repaired


def _plausible(raw: str) -> bool:
    try:
        value = abs(float(raw.replace(",", "")))
    except ValueError:
        return False
    return "," in raw or value >= 1000


def _normalize(text: str) -> str:
    cleaned = (text or "").replace("\u3000", " ")
    cleaned = cleaned.replace("(", "（").replace(")", "）")
    return re.sub(r"\s+", " ", cleaned)


def _yuan(raw: str, unit: str) -> Optional[float]:
    try:
        value = float(raw.replace(",", ""))
    except ValueError:
        return None
    if unit == "万元":
        return value * 10000
    return value


def _looks_scanned(pages: Sequence[str]) -> bool:
    text = "".join(pages or [])
    letters = sum(1 for char in text if char.isalnum() or "\u4e00" <= char <= "\u9fff")
    return letters < 40


def _failed(reason: str) -> Dict[str, Any]:
    return {
        "status": "failed",
        "failure_reason": reason,
        "figures": [],
        "confirmed_count": 0,
    }
