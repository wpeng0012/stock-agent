"""只读核查本地行情、因子和股票主表。不改正式 CSV。"""
from __future__ import annotations

import json
from collections import Counter
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

import numpy as np
import pandas as pd

from services.factor_service import FACTOR_COLUMNS
from services.market_calendar import (
    beijing_now,
    beijing_stamp,
    is_trading_day,
    last_complete_session,
    trading_days_between,
)
from services.market_update_service import COLUMNS as PRICE_FILE_COLUMNS


BASE_DIR = Path(__file__).resolve().parents[1]
PRICE_FILE = BASE_DIR / "data" / "stock_daily_price.csv"
FACTOR_FILE = BASE_DIR / "data" / "stock_factor_daily.csv"
BASIC_FILE = BASE_DIR / "data" / "stock_basic.csv"
FAILED_FILE = BASE_DIR / "data" / "failed_stock.csv"
REPORT_FILE = BASE_DIR / "output" / "market_audit_report.json"
COVERAGE_FILE = BASE_DIR / "output" / "market_coverage.json"
UPDATE_REPORT_FILE = BASE_DIR / "output" / "market_update_report.json"

SCORE_FIELDS = ["close", "amount_ratio_1d", "turnover_ma5", "MA10", "MA20"]
FACTOR_AUDIT_COLUMNS = [
    "code", "date", "name", "close", "volume", "amount", "turnover",
    "amount_ratio_1d", "turnover_ma5", "MA10", "MA20",
]
PRICE_CHUNK = 200_000
FACTOR_CHUNK = 250_000
SAMPLE_LIMIT = 20


def audit_market_data(
    price_file: Path = PRICE_FILE,
    factor_file: Path = FACTOR_FILE,
    basic_file: Path = BASIC_FILE,
    failed_file: Path = FAILED_FILE,
    update_report_file: Path = UPDATE_REPORT_FILE,
    now=None,
) -> Dict[str, Any]:
    expected_session = last_complete_session(now)
    basic = _read_basic(basic_file)
    failed_codes = _read_failed_codes(failed_file)
    price = _audit_price(price_file, expected_session)
    factor = _audit_factor(factor_file, expected_session, price.get("latest_date"))
    coverage = _coverage_summary(price, factor, basic, failed_codes, expected_session)
    update = _read_update_report(update_report_file)
    issues = _collect_issues(price, factor, coverage, basic, update, expected_session)
    status = "failed" if any(item["level"] == "error" for item in issues) else (
        "partial" if issues else "passed"
    )
    report = {
        "status": status,
        "generated_at": beijing_stamp(now),
        "timezone": "Asia/Shanghai",
        "expected_session": expected_session,
        "price_adjust": "未复权。增量更新调用 AkShare stock_zh_a_hist_tx(..., adjust='')。",
        "volume_unit": "股。科创板快照成交量已是股，其余板块按手乘 100。",
        "turnover_unit": "比值。0.01 表示 1%，评分按 0.03～0.10 判断 3%～10%。",
        "amount_unit": "元",
        "stock_pool": {
            "basic_count": int(basic["code"].nunique()) if not basic.empty else 0,
            "basic_columns": list(basic.columns),
            "failed_stock_count": len(failed_codes),
            "note": "股票主表只有 code、name，不能证明历史股票池、退市或历史 ST。",
        },
        "price": price,
        "factor": factor,
        "coverage": coverage,
        "last_update_report": update,
        "issues": issues,
        "limits": [
            "现有日线从本地文件最早日期开始，不能据此回测更早年份。",
            "历史 ST 只能看当前名称是否含 ST，不能还原当时是否 ST。",
            "停牌与无成交只能从成交量是否为 0 推断，没有独立停牌表。",
            "北交所代码规则已写在行情符号转换里，是否纳入股票池以主表和日线实际代码为准。",
        ],
    }
    return report


def write_audit_outputs(
    report: Dict[str, Any],
    report_file: Path = REPORT_FILE,
    coverage_file: Path = COVERAGE_FILE,
) -> Dict[str, Path]:
    report_file.parent.mkdir(parents=True, exist_ok=True)
    report_file.write_text(
        json.dumps(report, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    coverage = {
        "generated_at": report["generated_at"],
        "expected_session": report["expected_session"],
        "status": report["status"],
        **report["coverage"],
        "issues": report["issues"],
    }
    coverage_file.write_text(
        json.dumps(coverage, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return {"report_file": report_file, "coverage_file": coverage_file}


def refresh_coverage_snapshot(
    price_file: Path = PRICE_FILE,
    factor_file: Path = FACTOR_FILE,
    basic_file: Path = BASIC_FILE,
    failed_file: Path = FAILED_FILE,
    coverage_file: Path = COVERAGE_FILE,
    now=None,
) -> Dict[str, Any]:
    """发布后重算覆盖率。只写覆盖快照，不改行情文件。"""
    report = audit_market_data(
        price_file=price_file,
        factor_file=factor_file,
        basic_file=basic_file,
        failed_file=failed_file,
        now=now,
    )
    write_audit_outputs(report, coverage_file=coverage_file)
    return report["coverage"]


def load_coverage_snapshot(coverage_file: Path = COVERAGE_FILE) -> Optional[Dict[str, Any]]:
    if not coverage_file.exists():
        return None
    try:
        payload = json.loads(coverage_file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(payload, dict):
        return None
    return payload


def _read_basic(path: Path) -> pd.DataFrame:
    if not path.exists():
        return pd.DataFrame(columns=["code", "name"])
    frame = pd.read_csv(path, dtype={"code": str})
    if "code" in frame.columns:
        frame["code"] = frame["code"].astype(str).str.zfill(6)
    return frame


def _read_failed_codes(path: Path) -> List[str]:
    if not path.exists():
        return []
    frame = pd.read_csv(path, dtype=str)
    if "code" not in frame.columns:
        return []
    return sorted({str(code).zfill(6) for code in frame["code"].dropna()})


def _audit_price(path: Path, expected_session: str) -> Dict[str, Any]:
    result: Dict[str, Any] = {
        "file": str(path),
        "exists": path.exists(),
        "bytes": path.stat().st_size if path.exists() else 0,
    }
    if not path.exists():
        result["errors"] = ["行情文件不存在"]
        return result

    header = pd.read_csv(path, nrows=0)
    columns = list(header.columns)
    missing_columns = [name for name in PRICE_FILE_COLUMNS if name not in columns]
    extra_columns = [name for name in columns if name not in PRICE_FILE_COLUMNS]
    stats = _empty_price_stats()
    latest_by_code: Dict[str, str] = {}
    dates = set()
    codes = set()
    duplicate_keys = 0
    seen_keys = set()

    for chunk in pd.read_csv(path, dtype={"code": str}, chunksize=PRICE_CHUNK):
        chunk["code"] = chunk["code"].astype(str).str.zfill(6)
        stats["rows"] += len(chunk)
        codes.update(chunk["code"].tolist())
        if missing_columns:
            continue
        chunk["date"] = chunk["date"].astype(str).str[:10]
        dates.update(chunk["date"].tolist())
        keys = list(zip(chunk["code"], chunk["date"]))
        for key in keys:
            if key in seen_keys:
                duplicate_keys += 1
            else:
                seen_keys.add(key)
        _accumulate_price_quality(chunk, stats)
        grouped = chunk.groupby("code")["date"].max()
        for code, day in grouped.items():
            previous = latest_by_code.get(code)
            if previous is None or str(day) > previous:
                latest_by_code[str(code)] = str(day)

    latest_date = max(dates) if dates else None
    first_date = min(dates) if dates else None
    calendar_days = trading_days_between(first_date, latest_date) if first_date and latest_date else []
    extra_dates = sorted(day for day in dates if not is_trading_day(day))
    missing_dates = [day for day in calendar_days if day not in dates]
    date_counts = _count_by_date(path, "date") if not missing_columns else {}
    latest_codes = [code for code, day in latest_by_code.items() if day == latest_date]
    stale_codes = sorted(code for code, day in latest_by_code.items() if latest_date and day < latest_date)
    result.update({
        "columns": columns,
        "missing_columns": missing_columns,
        "extra_columns": extra_columns,
        "rows": stats["rows"],
        "codes": len(codes),
        "first_date": first_date,
        "latest_date": latest_date,
        "duplicate_keys": duplicate_keys,
        "non_trading_dates": extra_dates[:SAMPLE_LIMIT],
        "non_trading_date_count": len(extra_dates),
        "missing_trading_dates": missing_dates[:SAMPLE_LIMIT],
        "missing_trading_date_count": len(missing_dates),
        "latest_date_count": int(date_counts.get(latest_date, 0)) if latest_date else 0,
        "latest_codes": len(latest_codes),
        "stale_count": len(stale_codes),
        "stale_codes": stale_codes[:SAMPLE_LIMIT],
        "expected_session_count": int(date_counts.get(expected_session, 0)),
        "date_coverage_tail": _tail_counts(date_counts, 8),
        "quality": {key: stats[key] for key in stats if key != "rows"},
        "code_prefixes": _prefix_counts(codes),
        "errors": [],
    })
    if missing_columns:
        result["errors"].append("行情缺少字段：" + "、".join(missing_columns))
    return result


def _audit_factor(
    path: Path,
    expected_session: str,
    price_latest: Optional[str],
) -> Dict[str, Any]:
    result: Dict[str, Any] = {
        "file": str(path),
        "exists": path.exists(),
        "bytes": path.stat().st_size if path.exists() else 0,
    }
    if not path.exists():
        result["errors"] = ["因子文件不存在"]
        return result

    header = pd.read_csv(path, nrows=0)
    columns = list(header.columns)
    missing_columns = [name for name in FACTOR_COLUMNS if name not in columns]
    usecols = [name for name in FACTOR_AUDIT_COLUMNS if name in columns]
    stats = {
        "rows": 0,
        "missing_name": 0,
        "missing_score_fields_latest": 0,
        "st_latest": 0,
        "eligible_latest": 0,
        "zero_volume_latest": 0,
    }
    latest_by_code: Dict[str, str] = {}
    dates = set()
    codes = set()
    duplicate_keys = 0
    seen_keys = set()
    latest_date = None
    date_counts: Counter = Counter()

    for chunk in pd.read_csv(path, dtype={"code": str}, usecols=usecols or None, chunksize=FACTOR_CHUNK):
        if "code" not in chunk.columns or "date" not in chunk.columns:
            break
        chunk["code"] = chunk["code"].astype(str).str.zfill(6)
        chunk["date"] = chunk["date"].astype(str).str[:10]
        stats["rows"] += len(chunk)
        codes.update(chunk["code"].tolist())
        dates.update(chunk["date"].tolist())
        date_counts.update(chunk["date"].tolist())
        for key in zip(chunk["code"], chunk["date"]):
            if key in seen_keys:
                duplicate_keys += 1
            else:
                seen_keys.add(key)
        grouped = chunk.groupby("code")["date"].max()
        for code, day in grouped.items():
            previous = latest_by_code.get(code)
            if previous is None or str(day) > previous:
                latest_by_code[str(code)] = str(day)

    latest_date = max(dates) if dates else None
    first_date = min(dates) if dates else None
    if latest_date and all(name in columns for name in ["code", "date", "name"] + SCORE_FIELDS):
        latest_rows = _read_factor_date(path, latest_date)
        stats["missing_name"] = int(latest_rows["name"].isna().sum()) if "name" in latest_rows.columns else 0
        names = latest_rows["name"].fillna("").astype(str).str.upper().str.replace(" ", "", regex=False)
        st_mask = names.str.contains("ST", na=False)
        stats["st_latest"] = int(st_mask.sum())
        missing_score = latest_rows[SCORE_FIELDS].isna().any(axis=1)
        stats["missing_score_fields_latest"] = int(missing_score.sum())
        if "volume" in latest_rows.columns:
            stats["zero_volume_latest"] = int((pd.to_numeric(latest_rows["volume"], errors="coerce").fillna(0) == 0).sum())
        stats["eligible_latest"] = int((~st_mask & ~missing_score).sum())

    stale_codes = sorted(code for code, day in latest_by_code.items() if latest_date and day < latest_date)
    extra_dates = sorted(day for day in dates if not is_trading_day(day))
    calendar_days = trading_days_between(first_date, latest_date) if first_date and latest_date else []
    missing_dates = [day for day in calendar_days if day not in dates]
    result.update({
        "columns": columns,
        "missing_columns": missing_columns,
        "rows": stats["rows"],
        "codes": len(codes),
        "first_date": first_date,
        "latest_date": latest_date,
        "duplicate_keys": duplicate_keys,
        "non_trading_dates": extra_dates[:SAMPLE_LIMIT],
        "non_trading_date_count": len(extra_dates),
        "missing_trading_dates": missing_dates[:SAMPLE_LIMIT],
        "missing_trading_date_count": len(missing_dates),
        "latest_date_count": int(date_counts.get(latest_date, 0)) if latest_date else 0,
        "stale_count": len(stale_codes),
        "stale_codes": stale_codes[:SAMPLE_LIMIT],
        "expected_session_count": int(date_counts.get(expected_session, 0)),
        "date_coverage_tail": _tail_counts(dict(date_counts), 8),
        "latest_matches_price": latest_date == price_latest,
        "quality": {
            "missing_name_latest": stats["missing_name"],
            "st_latest": stats["st_latest"],
            "missing_score_fields_latest": stats["missing_score_fields_latest"],
            "eligible_latest": stats["eligible_latest"],
            "zero_volume_latest": stats["zero_volume_latest"],
        },
        "errors": [],
    })
    if missing_columns:
        result["errors"].append("因子缺少字段：" + "、".join(missing_columns[:12]))
    return result


def _coverage_summary(
    price: Dict[str, Any],
    factor: Dict[str, Any],
    basic: pd.DataFrame,
    failed_codes: Iterable[str],
    expected_session: str,
) -> Dict[str, Any]:
    price_codes = int(price.get("codes") or 0)
    latest_price = int(price.get("latest_date_count") or 0)
    latest_factor = int(factor.get("latest_date_count") or 0)
    expected_price = int(price.get("expected_session_count") or 0)
    expected_factor = int(factor.get("expected_session_count") or 0)
    basic_codes = set(basic["code"]) if not basic.empty and "code" in basic.columns else set()
    failed = set(failed_codes)
    coverage_ratio = (latest_price / price_codes) if price_codes else 0.0
    complete = bool(
        price.get("latest_date")
        and price.get("latest_date") == expected_session
        and factor.get("latest_date") == expected_session
        and price.get("stale_count") == 0
        and factor.get("stale_count") == 0
        and latest_price == price_codes
        and latest_factor == int(factor.get("codes") or 0)
    )
    return {
        "data_as_of": price.get("latest_date"),
        "factor_as_of": factor.get("latest_date"),
        "expected_session": expected_session,
        "price_codes": price_codes,
        "factor_codes": int(factor.get("codes") or 0),
        "basic_codes": len(basic_codes),
        "failed_stock_count": len(failed),
        "basic_without_price": max(len(basic_codes) - price_codes, 0),
        "latest_price_count": latest_price,
        "latest_factor_count": latest_factor,
        "expected_session_price_count": expected_price,
        "expected_session_factor_count": expected_factor,
        "stale_price_count": int(price.get("stale_count") or 0),
        "stale_factor_count": int(factor.get("stale_count") or 0),
        "coverage_ratio": round(coverage_ratio, 6),
        "eligible_latest": int((factor.get("quality") or {}).get("eligible_latest") or 0),
        "complete_for_expected_session": complete,
        "note": "覆盖率按最新行情日有记录的股票数 / 日线股票数计算。最大日期本身不能证明全部更新成功。",
    }


def _collect_issues(price, factor, coverage, basic, update, expected_session) -> List[Dict[str, str]]:
    issues: List[Dict[str, str]] = []
    if price.get("errors"):
        issues.extend({"level": "error", "message": message} for message in price["errors"])
    if factor.get("errors"):
        issues.extend({"level": "error", "message": message} for message in factor["errors"])
    if price.get("duplicate_keys"):
        issues.append({"level": "error", "message": f"行情有 {price['duplicate_keys']} 条重复股票日期"})
    if factor.get("duplicate_keys"):
        issues.append({"level": "error", "message": f"因子有 {factor['duplicate_keys']} 条重复股票日期"})
    quality = price.get("quality") or {}
    for key, label in (
        ("invalid_ohlc", "OHLC 不合法"),
        ("non_positive_price", "非正价格"),
        ("negative_flow", "负成交量、成交额或换手"),
        ("future_dates", "未来日期"),
        ("missing_values", "缺失值"),
    ):
        if quality.get(key):
            issues.append({"level": "error", "message": f"行情{label} {quality[key]} 条"})
    if price.get("non_trading_date_count"):
        issues.append({"level": "error", "message": f"行情含 {price['non_trading_date_count']} 个非交易日"})
    if factor.get("non_trading_date_count"):
        issues.append({"level": "error", "message": f"因子含 {factor['non_trading_date_count']} 个非交易日"})
    if price.get("missing_trading_date_count"):
        issues.append({"level": "warn", "message": f"行情缺少 {price['missing_trading_date_count']} 个交易日"})
    if coverage.get("data_as_of") != expected_session:
        issues.append({
            "level": "warn",
            "message": f"行情最新日 {coverage.get('data_as_of')}，最近完整交易日是 {expected_session}",
        })
    if not coverage.get("complete_for_expected_session"):
        issues.append({
            "level": "warn",
            "message": (
                f"最新日覆盖未齐：行情 {coverage.get('latest_price_count')}/{coverage.get('price_codes')}，"
                f"落后 {coverage.get('stale_price_count')} 只"
            ),
        })
    if price.get("latest_date") != factor.get("latest_date"):
        issues.append({"level": "error", "message": "行情和因子的最新日期不一致"})
    if price.get("codes") != factor.get("codes"):
        issues.append({"level": "warn", "message": "行情和因子的股票数量不一致"})
    if list(basic.columns) == ["code", "name"] or set(basic.columns) <= {"code", "name"}:
        issues.append({"level": "info", "message": "股票主表只有代码和名称，缺少上市、退市和历史 ST"})
    if update.get("failed"):
        issues.append({
            "level": "warn",
            "message": f"最近一次更新报告失败 {update.get('failed')} 只，成功 {update.get('succeeded')} 只",
        })
    if update.get("stale_count"):
        issues.append({
            "level": "warn",
            "message": f"最近一次更新报告有 {update.get('stale_count')} 只日期落后",
        })
    turnover = quality.get("turnover_above_one")
    if turnover:
        issues.append({
            "level": "info",
            "message": f"有 {turnover} 条换手率大于 1，需确认是否仍是比值口径",
        })
    return issues


def _read_update_report(path: Path) -> Dict[str, Any]:
    if not path.exists():
        return {"exists": False}
    try:
        report = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"exists": True, "readable": False}
    return {
        "exists": True,
        "readable": True,
        "created_at": report.get("created_at"),
        "requested": report.get("requested"),
        "succeeded": report.get("succeeded"),
        "failed": report.get("failed"),
        "batch_latest": report.get("batch_latest"),
        "stale_count": len(report.get("stale_codes") or []),
        "failed_codes": (report.get("failed_codes") or [])[:SAMPLE_LIMIT],
        "publish_mode": report.get("publish_mode"),
        "factor_build": report.get("factor_build"),
    }


def _empty_price_stats() -> Dict[str, int]:
    return {
        "rows": 0,
        "missing_values": 0,
        "non_positive_price": 0,
        "negative_flow": 0,
        "invalid_ohlc": 0,
        "future_dates": 0,
        "zero_volume": 0,
        "turnover_above_one": 0,
        "vwap_outside_range": 0,
    }


def _accumulate_price_quality(chunk: pd.DataFrame, stats: Dict[str, int]) -> None:
    numeric = ["open", "close", "high", "low", "volume", "amount", "turnover"]
    values = chunk[numeric].apply(pd.to_numeric, errors="coerce")
    stats["missing_values"] += int(
        chunk[PRICE_FILE_COLUMNS].isna().any(axis=1).sum()
        + values.isna().any(axis=1).sum()
    )
    stats["non_positive_price"] += int((values[["open", "close", "high", "low"]] <= 0).any(axis=1).sum())
    stats["negative_flow"] += int((values[["volume", "amount", "turnover"]] < 0).any(axis=1).sum())
    high_bad = values["high"] < values[["open", "close", "low"]].max(axis=1)
    low_bad = values["low"] > values[["open", "close", "high"]].min(axis=1)
    stats["invalid_ohlc"] += int((high_bad | low_bad).sum())
    calendar_today = beijing_now().date().isoformat()
    stats["future_dates"] += int((chunk["date"] > calendar_today).sum())
    stats["zero_volume"] += int((values["volume"] == 0).sum())
    stats["turnover_above_one"] += int((values["turnover"] > 1).sum())
    traded = values["volume"] > 0
    vwap = values["amount"] / values["volume"].replace(0, np.nan)
    outside = traded & ((vwap < values["low"] * 0.99) | (vwap > values["high"] * 1.01))
    stats["vwap_outside_range"] += int(outside.fillna(False).sum())


def _count_by_date(path: Path, column: str) -> Dict[str, int]:
    counts: Counter = Counter()
    for chunk in pd.read_csv(path, usecols=[column], dtype=str, chunksize=PRICE_CHUNK):
        counts.update(chunk[column].astype(str).str[:10].tolist())
    return dict(counts)


def _read_factor_date(path: Path, day: str) -> pd.DataFrame:
    frames = []
    usecols = [name for name in FACTOR_AUDIT_COLUMNS]
    header = pd.read_csv(path, nrows=0)
    usecols = [name for name in usecols if name in header.columns]
    for chunk in pd.read_csv(path, dtype={"code": str}, usecols=usecols, chunksize=FACTOR_CHUNK):
        chunk["date"] = chunk["date"].astype(str).str[:10]
        part = chunk.loc[chunk["date"] == day]
        if not part.empty:
            frames.append(part)
    if not frames:
        return pd.DataFrame(columns=usecols)
    return pd.concat(frames, ignore_index=True)


def _tail_counts(counts: Dict[str, int], limit: int) -> List[Dict[str, Any]]:
    days = sorted(counts)[-limit:]
    return [{"date": day, "count": int(counts[day])} for day in days]


def _prefix_counts(codes: Iterable[str]) -> Dict[str, int]:
    buckets = Counter()
    for code in codes:
        text = str(code).zfill(6)
        if text.startswith(("43", "44", "83", "87", "88", "92")):
            buckets["bj"] += 1
        elif text.startswith(("688", "689")):
            buckets["star"] += 1
        elif text.startswith(("300", "301")):
            buckets["chinext"] += 1
        elif text.startswith("6"):
            buckets["sh"] += 1
        else:
            buckets["sz"] += 1
    return dict(buckets)
