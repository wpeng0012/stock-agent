"""已提取原文是公告金额、股数和项目名称的唯一转述来源。"""
import re
from typing import Any, Dict, Iterable, List


FIGURE_RULE = (
    "金额、股数、比例和项目名称只能照抄已提取原文，"
    "不换算单位，不改项目名称，不补充原文没有的合计。"
    "已有公告原文数字时，三级新闻里的业绩预告、预亏和预盈不要写进结论。"
)
_TOKEN = re.compile(
    r"\d{1,3}(?:,\d{3})+(?:\.\d+)?"
    r"|\d+(?:\.\d+)?(?:万元|万股|万份)"
    r"|[A-Za-z]{2,}"
)
_FORECAST = re.compile(r"预亏|预盈|预减|预增|业绩预告|业绩快报|预计[^。\n]{0,12}(?:净利润|扣非)")
_COMMA_UNIT = re.compile(r"(\d{1,3}(?:,\d{3})+(?:\.\d+)?)(元|股|万元)")
_RESTATE = re.compile(
    r"[（(]?\s*"
    r"(\d{1,3}(?:,\d{3})+|\d+(?:\.\d+)?)"
    r"\s*"
    r"(万元|万股|亿元)"
    r"\s*[）)]?"
)
_NEWS_FORECAST_NOTE = "业绩预告来自三级新闻，结论只保留已提取的公告原文。"


def hold_news_forecasts(evidence: Iterable[Dict[str, Any]]) -> None:
    """已有公告原文数字时，三级新闻里的业绩预告金额不再交给模型转述。"""
    items = list(evidence)
    if not any((item.get("facts") or {}).get("key_figures") for item in items):
        return
    for item in items:
        if item.get("source_level") == 1:
            continue
        text = "".join(
            str(item.get(key) or "")
            for key in ("title", "summary", "document_excerpt")
        )
        if not _FORECAST.search(text):
            continue
        item["title"] = "三级新闻业绩预告"
        item["summary"] = _NEWS_FORECAST_NOTE
        if item.get("document_excerpt"):
            item["document_excerpt"] = _NEWS_FORECAST_NOTE
        facts = item.get("facts")
        if isinstance(facts, dict):
            facts.pop("key_figures", None)


def prefer_key_figures(evidence: Iterable[Dict[str, Any]]) -> None:
    """有原文数字时，给模型看的正文只留这句，避免从长文里另挑项目名称。"""
    for item in evidence:
        figures = (item.get("facts") or {}).get("key_figures")
        if not figures:
            continue
        item["summary"] = figures
        item["document_excerpt"] = figures


def lock_quoted_figures(
    report: Dict[str, Any], evidence: Iterable[Dict[str, Any]]
) -> Dict[str, Any]:
    """引用了已提取原文的结论，改回原文整句。"""
    by_id = {}
    titles = {}
    for item in evidence:
        evidence_id = item.get("evidence_id")
        if not evidence_id:
            continue
        titles[evidence_id] = item.get("title") or ""
        figures = (item.get("facts") or {}).get("key_figures")
        if figures:
            by_id[evidence_id] = figures
    if not by_id:
        return report
    for section in ("key_events", "positive_factors", "risk_factors"):
        for item in report.get(section) or []:
            ids = item.get("evidence_ids") or []
            if not any(evidence_id in by_id for evidence_id in ids):
                continue
            parts = []
            for evidence_id in ids:
                if evidence_id in by_id:
                    parts.append(by_id[evidence_id])
                elif titles.get(evidence_id):
                    parts.append(titles[evidence_id])
            field = "fact" if "fact" in item else "text"
            item[field] = "。".join(parts)
    return report


def collect_key_figures(calls: Iterable[Dict[str, Any]]) -> List[str]:
    found: List[str] = []

    def walk(value: Any) -> None:
        if isinstance(value, dict):
            facts = value.get("facts")
            if isinstance(facts, dict):
                figure = facts.get("key_figures")
                if isinstance(figure, str) and figure and figure not in found:
                    found.append(figure)
            for nested in value.values():
                walk(nested)
        elif isinstance(value, list):
            for nested in value:
                walk(nested)

    for call in calls:
        walk(call.get("result"))
    return found


def keeps_original_figure(text: str, figure: str) -> bool:
    """原文里的千分位数字、万股万份万元和英文项目名必须原样出现。"""
    tokens = _TOKEN.findall(figure)
    if not tokens:
        return figure in (text or "")
    compact = re.sub(r"\s+", "", text or "")
    return all(re.sub(r"\s+", "", token) in compact for token in tokens)


def _is_restatement(shown: float, original: float, scale: float) -> bool:
    target = original / scale
    if target <= 0:
        return False
    tolerance = max(1e-6, abs(target) * 1e-8)
    if abs(shown - target) <= tolerance:
        return True
    for digits in range(0, 5):
        if abs(shown - round(target, digits)) <= tolerance:
            return True
    return False


def _official_amounts(figures: Iterable[str]) -> Dict[str, List[float]]:
    yuan: List[float] = []
    shares: List[float] = []
    wan_yuan: List[float] = []
    for figure in figures:
        for number, unit in _COMMA_UNIT.findall(figure or ""):
            value = float(number.replace(",", ""))
            if unit == "元":
                yuan.append(value)
            elif unit == "股":
                shares.append(value)
            else:
                wan_yuan.append(value * 10000)
    return {"元": yuan, "股": shares, "万元": wan_yuan}


def strip_unit_restatements(summary: str, figures: Iterable[str]) -> str:
    """去掉把原文的元、股或万元换算成万元、万股、亿元的写法。"""
    figure_list = [figure for figure in figures if figure]
    if not summary or not figure_list:
        return summary or ""
    blob = re.sub(r"\s+", "", "".join(figure_list))
    amounts = _official_amounts(figure_list)

    def replace(match: re.Match) -> str:
        number = match.group(1)
        unit = match.group(2)
        core = re.sub(r"\s+", "", f"{number}{unit}")
        if core in blob:
            return match.group(0)
        shown = float(number.replace(",", ""))
        if unit == "万元" and any(_is_restatement(shown, value, 10000) for value in amounts["元"]):
            return ""
        if unit == "万股" and any(_is_restatement(shown, value, 10000) for value in amounts["股"]):
            return ""
        if unit == "亿元":
            originals = amounts["元"] + amounts["万元"]
            if any(_is_restatement(shown, value, 100000000) for value in originals):
                return ""
        return match.group(0)

    return _tidy(_RESTATE.sub(replace, summary))


def drop_unofficial_forecasts(summary: str, figures: Iterable[str]) -> str:
    """已有公告原文时，结论里不再保留三级新闻的业绩预告。"""
    figure_list = [figure for figure in figures if figure]
    if not summary or not figure_list:
        return summary or ""
    blob = re.sub(r"\s+", "", "".join(figure_list))
    kept: List[str] = []
    removed = False
    for chunk in _chunks(summary):
        compact = re.sub(r"\s+", "", chunk).strip("-#* ")
        if _FORECAST.search(chunk) and compact not in blob:
            removed = True
            continue
        kept.append(chunk)
    text = _tidy("".join(kept))
    if removed and _NEWS_FORECAST_NOTE not in text:
        text = f"{text}\n\n{_NEWS_FORECAST_NOTE}" if text else _NEWS_FORECAST_NOTE
    return text


def _chunks(summary: str) -> List[str]:
    chunks: List[str] = []
    for line in summary.splitlines(keepends=True):
        start = 0
        found = False
        for match in re.finditer(r"[。！？]", line):
            found = True
            chunks.append(line[start:match.end()])
            start = match.end()
        if start < len(line) or not found:
            chunks.append(line[start:])
    return chunks


_TOTAL_SCORE = re.compile(r"(\d+(?:\.\d+)?)\s*/\s*100")


def official_total_scores(calls: Iterable[Dict[str, Any]]) -> List[int]:
    """工具结果里的行情总分。模型文字里多写的总分对照这份名单删除。"""
    found: List[int] = []

    def walk(value: Any) -> None:
        if isinstance(value, dict):
            score = value.get("score")
            if _is_official_total(score) and (
                "score_breakdown" in value or value.get("score_source") == "market"
            ):
                number = int(score)
                if number not in found:
                    found.append(number)
            for nested in value.values():
                walk(nested)
        elif isinstance(value, list):
            for nested in value:
                walk(nested)

    for call in calls or []:
        if isinstance(call, dict):
            walk(call.get("result"))
    return found


def strip_extra_scores(summary: str, calls: Iterable[Dict[str, Any]]) -> str:
    """删掉不是行情总分的「xx/100」。分项满分和成交额、换手、趋势分母不动。"""
    allowed = set(official_total_scores(calls))
    if not summary or not allowed:
        return summary or ""

    def replace(match: re.Match) -> str:
        shown = float(match.group(1))
        if shown.is_integer() and int(shown) in allowed:
            return match.group(0)
        return ""

    return _tidy(_TOTAL_SCORE.sub(replace, summary))


def _is_official_total(score: Any) -> bool:
    if isinstance(score, bool) or not isinstance(score, (int, float)):
        return False
    if isinstance(score, float) and not score.is_integer():
        return False
    return 0 <= int(score) <= 100


def _tidy(text: str) -> str:
    text = re.sub(r"[（(]\s*[）)]", "", text)
    text = re.sub(r"(?:约|合|即|相当于|折合|换算为)\s*(?=[，。；）)])", "", text)
    text = re.sub(r"[，,]\s*([。；])", r"\1", text)
    text = re.sub(r"。{2,}", "。", text)
    text = re.sub(r"，{2,}", "，", text)
    text = re.sub(r"[ \t]{2,}", " ", text)
    text = re.sub(r"(?m)^[ \t]*[-*][ \t]*\n", "", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def append_missing_figures(summary: str, figures: Iterable[str]) -> str:
    missing = [figure for figure in figures if not keeps_original_figure(summary, figure)]
    if not missing:
        return summary or ""
    lines = "\n".join(f"- {figure}" for figure in missing)
    body = (summary or "").rstrip()
    return f"{body}\n\n已提取原文，金额、股数和项目名称照抄，不换算：\n{lines}"
