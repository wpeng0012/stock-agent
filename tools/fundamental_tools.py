from pathlib import Path
from typing import Any, Callable, Dict, Optional

import pandas as pd


BASE_DIR = Path(__file__).resolve().parents[1]
FUNDAMENTAL_FILE = BASE_DIR / "data" / "stock_fundamental.csv"
NUMBER_FIELDS = ("pe_ttm", "pb", "roe", "revenue", "net_profit")


def query_fundamentals(
    stock: str,
    as_of: Optional[str] = None,
    fundamental_file: Path = FUNDAMENTAL_FILE,
    fetcher: Optional[Callable[[str], Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """返回财务和估值。没有可核验数字时返回 no_data，不编造。"""
    text = (stock or "").strip()
    if not text:
        return _empty(None, None, "请提供股票代码或名称")

    local = _from_local_file(text, as_of, fundamental_file)
    if local is not None:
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
    return _normalize(fetched, code)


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
