from pathlib import Path
from typing import Any, Dict, Optional

import pandas as pd


BASE_DIR = Path(__file__).resolve().parents[1]
FUNDAMENTAL_FILE = BASE_DIR / "data" / "stock_fundamental.csv"
SNAPSHOT_FILE = BASE_DIR / "data" / "financial_snapshot.csv"


def update_stock_financials(
    code: str,
    period: str = "20260930",
    announcement_date: Optional[str] = None,
    fundamental_file: Path = FUNDAMENTAL_FILE,
    snapshot_file: Path = SNAPSHOT_FILE,
) -> Dict[str, Any]:
    """用东方财富财务摘要追加一只股票的新报告期。不重算行业分位和健康分。"""
    import akshare as ak

    normalized = str(code).zfill(6)
    abstract = ak.stock_financial_abstract(normalized)
    if period not in abstract.columns:
        raise ValueError(f"财务摘要没有报告期 {period}")
    report_date = f"{period[:4]}-{period[4:6]}-{period[6:8]}"
    values = _metrics(abstract, period)
    _append_fundamental(fundamental_file, normalized, report_date, values)
    _append_snapshot(
        snapshot_file,
        normalized,
        report_date,
        announcement_date,
        values,
    )
    return {
        "status": "completed",
        "code": normalized,
        "report_date": report_date,
        "announcement_date": announcement_date,
        "revenue": values["revenue"],
        "net_profit": values["net_profit"],
        "roe": values["roe"],
        "health_score": None,
    }


def _cell(frame: pd.DataFrame, section: str, name: str, period: str) -> Optional[float]:
    matched = frame.loc[(frame["选项"] == section) & (frame["指标"] == name)]
    if matched.empty:
        return None
    value = matched.iloc[0][period]
    if pd.isna(value):
        return None
    return float(value)


def _percent(value: Optional[float]) -> Optional[float]:
    if value is None:
        return None
    return value / 100


def _metrics(frame: pd.DataFrame, period: str) -> Dict[str, Optional[float]]:
    roe = _percent(_cell(frame, "常用指标", "净资产收益率(ROE)", period))
    gross_margin = _percent(_cell(frame, "盈利能力", "毛利率", period))
    net_margin = _percent(_cell(frame, "盈利能力", "销售净利率", period))
    asset_turnover = _cell(frame, "营运能力", "总资产周转率", period)
    return {
        "roe": roe,
        "revenue": _cell(frame, "常用指标", "营业总收入", period),
        "net_profit": _cell(frame, "常用指标", "归母净利润", period),
        "gross_margin": gross_margin,
        "net_margin": net_margin,
        "net_profit_growth": _percent(_cell(frame, "成长能力", "归属母公司净利润增长率", period)),
        "receivables_turnover": _cell(frame, "营运能力", "应收账款周转率", period),
        "inventory_turnover": _cell(frame, "营运能力", "存货周转率", period),
        "current_asset_turnover": _cell(frame, "营运能力", "流动资产周转率", period),
        "asset_turnover": asset_turnover,
        "current_ratio": _cell(frame, "财务风险", "流动比率", period),
        "quick_ratio": _cell(frame, "财务风险", "速动比率", period),
        "cash_ratio": _cell(frame, "财务风险", "现金比率", period),
        "liability_to_asset": _percent(_cell(frame, "财务风险", "资产负债率", period)),
        "asset_to_equity": _cell(frame, "财务风险", "权益乘数(含少数股权的净资产)", period),
        "cfo_to_revenue": _cell(frame, "收益质量", "经营性现金净流量/营业总收入", period),
        "cfo_to_net_profit": _cell(frame, "收益质量", "经营活动净现金/归属母公司的净利润", period),
        "dupont_roe": roe,
        "dupont_asset_turnover": asset_turnover,
        "dupont_net_margin": net_margin,
    }


def _append_fundamental(path: Path, code: str, report_date: str, values: Dict[str, Optional[float]]):
    frame = pd.read_csv(path, dtype={"code": str})
    frame["code"] = frame["code"].str.zfill(6)
    name = frame.loc[frame["code"] == code, "name"]
    if name.empty:
        raise ValueError(f"基本面文件没有股票 {code}")
    row = {
        "code": code,
        "name": name.iloc[0],
        "report_date": report_date,
        "roe": values["roe"],
        "revenue": values["revenue"],
        "net_profit": values["net_profit"],
    }
    existing = frame.loc[
        (frame["code"] == code) & (frame["report_date"].astype(str) == report_date)
    ]
    if existing.empty:
        frame = pd.concat([frame, pd.DataFrame([row])], ignore_index=True)
    else:
        for key, value in row.items():
            frame.loc[existing.index, key] = value
    _write_csv(frame, path)


def _append_snapshot(
    path: Path,
    code: str,
    report_date: str,
    announcement_date: Optional[str],
    values: Dict[str, Optional[float]],
):
    frame = pd.read_csv(path, dtype={"code": str})
    frame["code"] = frame["code"].str.zfill(6)
    previous = frame.loc[frame["code"] == code]
    if previous.empty:
        raise ValueError(f"财务快照没有股票 {code}")
    base = previous.iloc[-1].to_dict()
    row = {column: None for column in frame.columns}
    row.update({
        "code": code,
        "name": base.get("name"),
        "industry": base.get("industry"),
        "report_period": report_date,
        "announcement_date": announcement_date,
        "source": "eastmoney_abstract",
        "schema_version": base.get("schema_version"),
        "is_financial_industry": base.get("is_financial_industry"),
        "peer_group": base.get("peer_group"),
    })
    row.update(values)
    existing = frame.loc[
        (frame["code"] == code) & (frame["report_period"].astype(str) == report_date)
    ]
    if existing.empty:
        frame = pd.concat([frame, pd.DataFrame([row])], ignore_index=True)
    else:
        for key, value in row.items():
            frame.loc[existing.index, key] = value
    _write_csv(frame, path)


def _write_csv(frame: pd.DataFrame, path: Path):
    temporary = path.with_suffix(".tmp")
    frame.to_csv(temporary, index=False, encoding="utf-8-sig")
    temporary.replace(path)
