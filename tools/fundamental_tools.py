from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, Optional

import pandas as pd


BASE_DIR = Path(__file__).resolve().parents[1]
FUNDAMENTAL_FILE = BASE_DIR / "data" / "stock_fundamental.csv"
SNAPSHOT_FILE = BASE_DIR / "data" / "financial_snapshot.csv"
NUMBER_FIELDS = ("pe_ttm", "pb", "roe", "revenue", "net_profit")
SNAPSHOT_FIELDS = (
    "industry", "report_period", "announcement_date",
    "gross_margin", "net_margin", "net_profit_growth",
    "liability_to_asset", "current_ratio", "cfo_to_revenue",
    "absolute_health_score", "industry_health_percentile",
    "peer_group", "peer_count",
)


def query_fundamentals(
    stock: str,
    as_of: Optional[str] = None,
    fundamental_file: Path = FUNDAMENTAL_FILE,
    snapshot_file: Path = SNAPSHOT_FILE,
    fetcher: Optional[Callable[[str], Dict[str, Any]]] = None,
    valuation_fetcher: Optional[Callable[..., Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """返回财务和估值。没有可核验数字时返回 no_data，不编造。"""
    text = (stock or "").strip()
    if not text:
        return _empty(None, None, "请提供股票代码或名称")

    local = _from_local_file(text, as_of, fundamental_file)
    if local is not None:
        if fundamental_file == FUNDAMENTAL_FILE:
            return _fill_missing_valuation(
                _attach_snapshot(local, snapshot_file, as_of),
                as_of,
                valuation_fetcher,
            )
        return local

    code = text.zfill(6) if text.isdigit() and len(text) <= 6 else None
    if code is None:
        return _empty(None, text, "本地没有该股票的基本面，且无法从名称确定代码")

    fetch = fetcher if fetcher is not None else _fetch_akshare
    try:
        fetched = fetch(code)
    except Exception as exc:
        return _empty(code, None, f"{type(exc).__name__}: {exc}")
    if not isinstance(fetched, dict):
        return _empty(code, None, "基本面来源没有返回结构化结果")
    normalized = _normalize(fetched, code)
    if fundamental_file == FUNDAMENTAL_FILE:
        return _fill_missing_valuation(
            _attach_snapshot(normalized, snapshot_file, as_of),
            as_of,
            valuation_fetcher,
        )
    return normalized


def _from_local_file(
    text: str,
    as_of: Optional[str],
    fundamental_file: Path,
) -> Optional[Dict[str, Any]]:
    if not fundamental_file.exists():
        return None
    frame = pd.read_csv(fundamental_file, dtype={"code": str})
    if "code" not in frame.columns:
        return _empty(None, text, "基本面文件缺少 code 列")
    frame["code"] = frame["code"].str.zfill(6)
    if text.isdigit() and len(text) <= 6:
        matched = frame.loc[frame["code"] == text.zfill(6)].copy()
        code = text.zfill(6)
        name = None
    else:
        if "name" not in frame.columns:
            return None
        names = frame["name"].fillna("").astype(str).str.replace(" ", "", regex=False)
        matched = frame.loc[names.str.contains(text.replace(" ", ""), regex=False, na=False)].copy()
        code = None
        name = text
    if matched.empty:
        return None
    if "report_date" in matched.columns and as_of:
        matched = matched.loc[matched["report_date"].astype(str) <= str(as_of)]
        if matched.empty:
            return _empty(code, name, f"{as_of} 之前没有基本面数据")
    if "report_date" in matched.columns:
        matched = matched.sort_values("report_date")
    row = matched.iloc[-1]
    resolved_code = str(row["code"]).zfill(6)
    resolved_name = row["name"] if "name" in row.index else name
    return _from_mapping(row.to_dict(), resolved_code, resolved_name, "local_csv")


def _fill_missing_valuation(
    result: Dict[str, Any],
    as_of: Optional[str],
    valuation_fetcher: Optional[Callable[..., Dict[str, Any]]],
) -> Dict[str, Any]:
    """季报里没有市盈率和市净率时，按估值日补同一天的数字。不改分数。"""
    if result.get("pe_ttm") is not None and result.get("pb") is not None:
        return result
    if not result.get("code"):
        return result
    fetch = valuation_fetcher or _fetch_baidu_valuation
    try:
        fetched = fetch(str(result["code"]).zfill(6), as_of)
    except Exception as exc:
        result["valuation_status"] = "failed"
        result["valuation_error"] = f"{type(exc).__name__}: {exc}"
        return result
    if not isinstance(fetched, dict) or fetched.get("status") != "completed":
        result["valuation_status"] = "no_data"
        return result
    for field in ("pe_ttm", "pb"):
        if result.get(field) is None:
            result[field] = _number(fetched.get(field))
    result["valuation_date"] = fetched.get("valuation_date")
    result["valuation_source"] = fetched.get("source") or "baidu_gushitong"
    result["valuation_status"] = "completed"
    result["missing_fields"] = [
        field for field in NUMBER_FIELDS if result.get(field) is None
    ]
    return result


def _fetch_baidu_valuation(code: str, as_of: Optional[str]) -> Dict[str, Any]:
    import akshare as ak

    series = {
        "pe_ttm": _valuation_series(
            ak.stock_zh_valuation_baidu(symbol=code, indicator="市盈率(TTM)", period="近一年"),
            as_of,
        ),
        "pb": _valuation_series(
            ak.stock_zh_valuation_baidu(symbol=code, indicator="市净率", period="近一年"),
            as_of,
        ),
    }
    common = sorted(set(series["pe_ttm"]) & set(series["pb"]))
    if not common:
        return {"status": "no_data"}
    day = common[-1]
    return {
        "status": "completed",
        "valuation_date": day,
        "pe_ttm": series["pe_ttm"][day],
        "pb": series["pb"][day],
        "source": "baidu_gushitong",
    }


def _valuation_series(frame: pd.DataFrame, as_of: Optional[str]) -> Dict[str, float]:
    if frame is None or frame.empty:
        return {}
    rows = frame.dropna(subset=["date", "value"]).copy()
    rows["date"] = pd.to_datetime(rows["date"], errors="coerce").dt.date
    rows = rows.dropna(subset=["date"])
    if as_of:
        rows = rows.loc[rows["date"].astype(str) <= str(as_of)]
    elif datetime.now().strftime("%H:%M") < "15:05":
        rows = rows.loc[rows["date"] < datetime.now().date()]
    values = {}
    for row in rows.itertuples(index=False):
        number = _number(row.value)
        if number is not None:
            values[row.date.isoformat()] = number
    return values


def _fetch_akshare(code: str) -> Dict[str, Any]:
    import akshare as ak

    info = ak.stock_individual_info_em(symbol=code)
    table = {
        str(row["item"]): row["value"]
        for _, row in info.iterrows()
    }
    return {
        "code": code,
        "name": table.get("股票简称"),
        "pe_ttm": table.get("市盈率-动态"),
        "pb": table.get("市净率"),
        "source": "akshare",
    }


def _normalize(payload: Dict[str, Any], code: str) -> Dict[str, Any]:
    return _from_mapping(
        payload,
        str(payload.get("code") or code).zfill(6),
        payload.get("name"),
        payload.get("source") or "external",
    )


def _from_mapping(
    payload: Dict[str, Any],
    code: Optional[str],
    name: Any,
    source: Optional[str],
) -> Dict[str, Any]:
    values = {field: _number(payload.get(field)) for field in NUMBER_FIELDS}
    missing = [field for field, value in values.items() if value is None]
    report_date = payload.get("report_date")
    if report_date is not None and not isinstance(report_date, str):
        report_date = None if pd.isna(report_date) else str(report_date)
    if all(value is None for value in values.values()):
        result = _empty(code, None if pd.isna(name) else name, "没有可核验的财务或估值数字")
        result["source"] = source
        result["report_date"] = report_date
        return result
    return {
        "status": "completed",
        "code": code,
        "name": None if name is None or (not isinstance(name, str) and pd.isna(name)) else str(name),
        "report_date": report_date,
        **values,
        "source": source,
        "missing_fields": missing,
    }


def _empty(code: Optional[str], name: Any, message: str) -> Dict[str, Any]:
    return {
        "status": "no_data",
        "code": code,
        "name": None if name is None else str(name),
        "report_date": None,
        "pe_ttm": None,
        "pb": None,
        "roe": None,
        "revenue": None,
        "net_profit": None,
        "source": None,
        "missing_fields": list(NUMBER_FIELDS),
        "message": message,
    }


def _attach_snapshot(
    result: Dict[str, Any],
    snapshot_file: Path,
    as_of: Optional[str],
) -> Dict[str, Any]:
    """补充季报快照。财务数字不参与量化总分。"""
    result["score_impact"] = "财务数字不参与量化总分"
    if result.get("code") is None or not snapshot_file.exists():
        result["snapshot_status"] = "no_data"
        return result
    frame = pd.read_csv(snapshot_file, dtype={"code": str})
    if "code" not in frame.columns:
        result["snapshot_status"] = "no_data"
        return result
    frame["code"] = frame["code"].str.zfill(6)
    matched = frame.loc[frame["code"] == str(result["code"]).zfill(6)].copy()
    if as_of and "report_period" in matched.columns:
        matched = matched.loc[matched["report_period"].astype(str) <= str(as_of)]
    if matched.empty:
        result["snapshot_status"] = "no_data"
        return result
    if "report_period" in matched.columns:
        matched = matched.sort_values("report_period")
    row = matched.iloc[-1]
    snapshot = {}
    for field in SNAPSHOT_FIELDS:
        if field not in row.index:
            snapshot[field] = None
        elif field in ("industry", "report_period", "announcement_date", "peer_group"):
            value = row[field]
            snapshot[field] = None if pd.isna(value) else str(value)
        else:
            snapshot[field] = _number(row[field])
    for field in ("roe", "revenue", "net_profit"):
        if result.get(field) is None and field in row.index:
            filled = _number(row[field])
            if filled is not None:
                result[field] = filled
    result["missing_fields"] = [
        field for field in NUMBER_FIELDS if result.get(field) is None
    ]
    result["snapshot_status"] = "completed"
    result["snapshot"] = snapshot
    return result


def _number(value: Any) -> Optional[float]:
    if value is None or isinstance(value, bool):
        return None
    try:
        if pd.isna(value):
            return None
    except TypeError:
        pass
    try:
        number = float(str(value).replace(",", "").replace("%", ""))
    except (TypeError, ValueError):
        return None
    return number
