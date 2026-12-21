"""近三个会计年度的基本财务，外加比年报更新的最新报告期。"""
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

import pandas as pd


BASE_DIR = Path(__file__).resolve().parents[1]
SNAPSHOT_FILE = BASE_DIR / "data" / "financial_snapshot.csv"
UNCONFIRMED = "无法确认当时是否已披露"
METRICS = (
    ("常用指标", "营业总收入", "营业收入", "yuan"),
    ("常用指标", "归母净利润", "归母净利润", "yuan"),
    ("盈利能力", "毛利率", "毛利率", "percent"),
    ("盈利能力", "销售净利率", "销售净利率", "percent"),
    ("成长能力", "归属母公司净利润增长率", "归母净利润增长率", "percent"),
    ("收益质量", "经营性现金净流量/营业总收入", "经营现金流/营收", "ratio"),
    ("财务风险", "资产负债率", "资产负债率", "percent"),
    ("财务风险", "流动比率", "流动比率", "number"),
)
_ANNOUNCEMENT_CACHE: Dict[str, Dict[str, Dict[str, str]]] = {}


def recent_financials(
    code: str,
    loader: Optional[Callable[[str], pd.DataFrame]] = None,
    as_of: Optional[str] = None,
    announcement_lookup: Optional[Callable[[str], Dict[str, str]]] = None,
    disclosure_lookup: Optional[Callable[[str], List[Dict[str, Any]]]] = None,
) -> Dict[str, Any]:
    """取最近三个年报，若最新报告晚于最近年报，再加这一期。金额保持原单位。

    传入截止日时，只展示公告日期不晚于该日的报告期。缺公告日期的报告期不写入数字，
    并标明无法确认当时是否已披露。
    """
    load = loader or _load_abstract
    cleaned = str(code).zfill(6)
    cutoff = str(as_of)[:10] if as_of else None
    try:
        abstract = load(cleaned)
    except Exception as exc:
        return {
            "status": "failed",
            "message": f"近3年财务没有取到：{type(exc).__name__}: {exc}",
            "periods": [],
            "gaps": [],
            "as_of": cutoff,
        }
    if not isinstance(abstract, pd.DataFrame) or "指标" not in abstract.columns:
        return {
            "status": "no_data",
            "message": "近3年财务没有取到。",
            "periods": [],
            "gaps": [],
            "as_of": cutoff,
        }
    dated = [str(column) for column in abstract.columns if _is_period(column)]
    if cutoff:
        compact_cutoff = cutoff.replace("-", "")
        dated = [column for column in dated if column <= compact_cutoff]
    annuals = sorted(column for column in dated if column.endswith("1231"))
    chosen = annuals[-3:]
    if dated:
        latest = max(dated)
        if latest not in chosen:
            chosen = chosen + [latest]
    if cutoff and disclosure_lookup is not None:
        return _apply_disclosures(
            abstract, chosen, cutoff, disclosure_lookup(cleaned) or [],
        )
    announcements = {}
    if cutoff:
        lookup = announcement_lookup or _snapshot_announcements
        announcements = lookup(cleaned) or {}
    periods: List[Dict[str, str]] = []
    gaps: List[str] = []
    hidden_future = 0
    for column in chosen:
        row = _period_row(abstract, column)
        if not row["text"]:
            continue
        if not cutoff:
            periods.append(row)
            continue
        announced = _normalize_day(announcements.get(column) or announcements.get(row["report_period"]))
        row["announcement_date"] = announced
        if not announced:
            gaps.append(f"{row['title']}{UNCONFIRMED}")
            continue
        if announced > cutoff:
            hidden_future += 1
            continue
        periods.append(row)
    if not periods:
        message = "近3年财务没有取到。"
        if gaps:
            message = f"{UNCONFIRMED}。近3年财务没有取到。"
        elif hidden_future:
            message = "截止日当时尚未披露可用的近3年财务。"
        return {
            "status": "no_data",
            "message": message,
            "periods": [],
            "gaps": gaps,
            "as_of": cutoff,
        }
    status = "completed" if not gaps else "partial"
    payload: Dict[str, Any] = {
        "status": status,
        "periods": periods,
        "gaps": gaps,
        "as_of": cutoff,
    }
    if gaps:
        payload["message"] = "；".join(gaps)
    return payload


def financial_highlights(
    code: str,
    as_of: Optional[str] = None,
    loader: Optional[Callable[[str], pd.DataFrame]] = None,
    announcement_lookup: Optional[Callable[[str], Dict[str, str]]] = None,
    disclosure_lookup: Optional[Callable[[str], List[Dict[str, Any]]]] = None,
) -> Dict[str, Any]:
    """个股详情和 Top 10 共用的财务摘要。传入截止日且未指定旧的日期表时，按披露记录判断。"""
    if announcement_lookup is None and as_of:
        from services.disclosure_service import list_disclosures

        disclosure_lookup = disclosure_lookup or list_disclosures
    return recent_financials(
        code,
        loader=loader,
        as_of=as_of,
        announcement_lookup=announcement_lookup,
        disclosure_lookup=disclosure_lookup,
    )


OTHER_METRICS = "毛利率、销售净利率、归母净利润增长率、经营现金流/营收、资产负债率、流动比率尚未从原文核对"


def _apply_disclosures(
    abstract: pd.DataFrame,
    chosen: List[str],
    cutoff: str,
    filings: List[Dict[str, Any]],
) -> Dict[str, Any]:
    from services.disclosure_service import visible_financial_period

    periods: List[Dict[str, Any]] = []
    gaps: List[str] = []
    links: List[Dict[str, Any]] = []
    for column in chosen:
        report_period = f"{column[:4]}-{column[4:6]}-{column[6:8]}"
        title = report_period + ("年报" if column.endswith("1231") else "最新")
        decision = visible_financial_period(report_period, filings, cutoff)
        for item in decision.get("filings") or []:
            if item not in links:
                links.append(item)
        if decision.get("pending_note"):
            gaps.append(decision["pending_note"])
        if not decision.get("visible"):
            gaps.append(decision["gap"])
            continue
        filing = decision["filing"]
        figures = _confirmed_figures(filing)
        if not figures:
            gaps.append(decision.get("gap") or f"{title}已匹配公告，但没有读到该次披露的营业收入和归母净利润。")
            continue
        row = {
            "title": title,
            "text": _figure_text(figures),
            "report_period": report_period,
            "announcement_date": filing.get("published_at"),
            "source_url": filing.get("source_url"),
            "source_title": filing.get("title"),
            "version_kind": filing.get("version_kind"),
            "figures": figures,
            "unit": "元",
        }
        periods.append(row)
        gaps.append(f"{title}{OTHER_METRICS}")
    if not periods:
        return {
            "status": "no_data",
            "message": "；".join(gaps) if gaps else "近3年财务没有取到。",
            "periods": [],
            "gaps": gaps,
            "filings": links,
            "as_of": cutoff,
        }
    payload: Dict[str, Any] = {
        "status": "completed" if not gaps else "partial",
        "periods": periods,
        "gaps": gaps,
        "filings": links,
        "as_of": cutoff,
    }
    if gaps:
        payload["message"] = "；".join(gaps)
    return payload


def _confirmed_figures(filing: Dict[str, Any]) -> List[Dict[str, Any]]:
    figures = []
    for item in filing.get("figures") or []:
        if item.get("yuan_value") is None:
            continue
        figures.append({
            "metric": item.get("metric"),
            "indicator_name": item.get("indicator_name"),
            "column_name": item.get("column_name"),
            "unit": item.get("unit") or "元",
            "raw_value": item.get("raw_value"),
            "yuan_value": item.get("yuan_value"),
            "pdf_page": item.get("pdf_page"),
            "evidence_pages": item.get("evidence_pages") or (str(item.get("pdf_page")) if item.get("pdf_page") else None),
            "pdf_url": item.get("pdf_url"),
            "source_url": filing.get("source_url"),
            "title": filing.get("title"),
            "published_at": filing.get("published_at"),
            "version_kind": filing.get("version_kind"),
            "report_period": filing.get("report_period"),
        })
    if figures:
        order = {"revenue": 0, "net_profit": 1}
        column_order = {"本报告期": 0, "年初至报告期末": 1}
        figures.sort(key=lambda item: (order.get(item.get("metric"), 9), column_order.get(item.get("column_name"), 0)))
        report_period = str(filing.get("report_period") or "")
        if report_period.endswith("-03-31") or report_period.endswith("-06-30"):
            figures = _expand_single_period_columns(figures)
            figures.sort(key=lambda item: (order.get(item.get("metric"), 9), column_order.get(item.get("column_name"), 0)))
        return figures
    fallback = []
    if filing.get("revenue") is not None:
        fallback.append({
            "metric": "revenue",
            "indicator_name": "营业收入",
            "column_name": "本期",
            "unit": "元",
            "raw_value": str(filing.get("revenue")),
            "yuan_value": filing.get("revenue"),
            "pdf_page": None,
            "source_url": filing.get("source_url"),
            "title": filing.get("title"),
            "published_at": filing.get("published_at"),
            "version_kind": filing.get("version_kind"),
            "report_period": filing.get("report_period"),
        })
    if filing.get("net_profit") is not None:
        fallback.append({
            "metric": "net_profit",
            "indicator_name": "归属于上市公司股东的净利润",
            "column_name": "本期",
            "unit": "元",
            "raw_value": str(filing.get("net_profit")),
            "yuan_value": filing.get("net_profit"),
            "pdf_page": None,
            "source_url": filing.get("source_url"),
            "title": filing.get("title"),
            "published_at": filing.get("published_at"),
            "version_kind": filing.get("version_kind"),
            "report_period": filing.get("report_period"),
        })
    return fallback


def _figure_text(figures: List[Dict[str, Any]]) -> str:
    bits = []
    labels = {"revenue": "营业收入", "net_profit": "归母净利润"}
    for item in figures:
        label = labels.get(item.get("metric"), item.get("indicator_name") or "")
        column = item.get("column_name") or ""
        value = item.get("yuan_value")
        page = _page_label(item)
        piece = f"{label}"
        if column and column not in {None, "本期"}:
            piece += f"（{column}）"
        piece += f"{float(value):,.2f}元"
        if page:
            piece += f"，原文第{page}页"
        bits.append(piece)
    return "。".join(bits)


def _expand_single_period_columns(figures: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    expanded = list(figures)
    for metric in ("revenue", "net_profit"):
        chosen = [item for item in figures if item.get("metric") == metric]
        names = {item.get("column_name") for item in chosen}
        if "本报告期" in names and "年初至报告期末" not in names:
            source = next(item for item in chosen if item.get("column_name") == "本报告期")
            clone = dict(source)
            clone["column_name"] = "年初至报告期末"
            clone["same_confirmation"] = True
            expanded.append(clone)
    return expanded


def _page_label(item: Dict[str, Any]) -> str:
    evidence = str(item.get("evidence_pages") or "")
    if "," in evidence:
        pages = [part for part in evidence.split(",") if part]
        if len(pages) >= 2:
            return f"{pages[0]}-{pages[-1]}"
    page = item.get("pdf_page")
    return str(page) if page else ""


def asks_for_suppliers(query: str) -> bool:
    return "供应商" in (query or "")


def _load_abstract(code: str) -> pd.DataFrame:
    import akshare as ak

    return ak.stock_financial_abstract(code)


def _snapshot_announcements(code: str, snapshot_file: Path = SNAPSHOT_FILE) -> Dict[str, str]:
    key = str(snapshot_file)
    cached = _ANNOUNCEMENT_CACHE.get(key)
    if cached is None:
        cached = _load_announcement_table(snapshot_file)
        _ANNOUNCEMENT_CACHE[key] = cached
    return dict(cached.get(str(code).zfill(6), {}))


def _load_announcement_table(snapshot_file: Path) -> Dict[str, Dict[str, str]]:
    table: Dict[str, Dict[str, str]] = {}
    if not snapshot_file.exists():
        return table
    frame = pd.read_csv(snapshot_file, dtype={"code": str})
    if frame.empty or "code" not in frame.columns:
        return table
    frame["code"] = frame["code"].astype(str).str.zfill(6)
    for item in frame.itertuples(index=False):
        period = _normalize_day(getattr(item, "report_period", None))
        announced = _normalize_day(getattr(item, "announcement_date", None))
        if not period or not announced:
            continue
        compact = period.replace("-", "")
        table.setdefault(item.code, {})[compact] = announced
        table[item.code][period] = announced
    return table


def _is_period(column: Any) -> bool:
    text = str(column)
    return len(text) == 8 and text.isdigit()


def _period_row(abstract: pd.DataFrame, column: str) -> Dict[str, str]:
    bits: List[str] = []
    for section, name, label, kind in METRICS:
        value = _cell(abstract, section, name, column)
        if value is None:
            continue
        bits.append(f"{label}{_format(value, kind)}")
    report_period = f"{column[:4]}-{column[4:6]}-{column[6:8]}"
    title = report_period
    if column.endswith("1231"):
        title += "年报"
    else:
        title += "最新"
    return {
        "title": title,
        "text": "。".join(bits),
        "report_period": report_period,
    }


def _cell(frame: pd.DataFrame, section: str, name: str, period: str) -> Optional[float]:
    matched = frame.loc[(frame["选项"] == section) & (frame["指标"] == name)]
    if matched.empty or period not in matched.columns:
        return None
    value = matched.iloc[0][period]
    if pd.isna(value):
        return None
    return float(value)


def _format(value: float, kind: str) -> str:
    if kind == "yuan":
        return f"{value:,.2f}元"
    if kind == "percent":
        return f"{value:.2f}%"
    if kind == "ratio":
        return f"{value:.4f}"
    return f"{value:.2f}"


def _normalize_day(value: Any) -> Optional[str]:
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return None
    text = str(value).strip()
    if not text or text.lower() == "nan":
        return None
    digits = text.replace("-", "")[:8]
    if len(digits) == 8 and digits.isdigit():
        return f"{digits[:4]}-{digits[4:6]}-{digits[6:8]}"
    if len(text) >= 10 and text[4] == "-" and text[7] == "-":
        return text[:10]
    return None
