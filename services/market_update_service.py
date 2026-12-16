import json
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

import akshare as ak
import numpy as np
import pandas as pd
import requests


PRICE_COLUMNS = ["open", "close", "high", "low", "volume", "amount", "turnover"]
COLUMNS = ["code", "date"] + PRICE_COLUMNS


def normalize_market_data(df: pd.DataFrame) -> pd.DataFrame:
    missing = sorted(set(COLUMNS) - set(df.columns))
    if missing:
        raise ValueError(f"缺少字段：{missing}")
    result = df[COLUMNS].copy()
    result["code"] = result["code"].astype(str).str.zfill(6)
    result["date"] = pd.to_datetime(result["date"], errors="raise").dt.strftime("%Y-%m-%d")
    for column in PRICE_COLUMNS:
        result[column] = pd.to_numeric(result[column], errors="raise")
    if result[COLUMNS].isna().any().any():
        raise ValueError("发现缺失值")
    if not np.isfinite(result[PRICE_COLUMNS].to_numpy()).all():
        raise ValueError("发现无穷大等异常数值")
    if (result[["open", "close", "high", "low"]] <= 0).any().any():
        raise ValueError("发现非正价格")
    if (result[["volume", "amount", "turnover"]] < 0).any().any():
        raise ValueError("发现负成交量、成交额或换手率")
    if (result["high"] < result[["open", "close", "low"]].max(axis=1)).any():
        raise ValueError("最高价与其他价格不一致")
    if (result["low"] > result[["open", "close", "high"]].min(axis=1)).any():
        raise ValueError("最低价与其他价格不一致")
    if (result["date"] > date.today().isoformat()).any():
        raise ValueError("发现未来日期")
    if result.duplicated(["code", "date"]).any():
        raise ValueError("存在重复股票日期")
    return result.sort_values(["code", "date"]).reset_index(drop=True)


def _tx_symbol(code: str) -> str:
    text = str(code).zfill(6)
    if text.startswith(("600", "601", "603", "605", "688", "689", "900")):
        return "sh" + text
    if text.startswith(("43", "44", "83", "87", "88", "92")):
        return "bj" + text
    return "sz" + text


def _tx_volume_multiplier(symbol: str) -> int:
    """腾讯快照里，科创板成交量已经是股，其余是手。"""
    if symbol.startswith(("sh688", "sh689")):
        return 1
    return 100


# 上交所、深交所 2025-12-22 公布的 2026 年休市。只列工作日，周末本来就不开市。
MARKET_HOLIDAYS = {
    "2026-01-01", "2026-01-02",
    "2026-02-16", "2026-02-17", "2026-02-18", "2026-02-19", "2026-02-20", "2026-02-23",
    "2026-04-06",
    "2026-05-01", "2026-05-04", "2026-05-05",
    "2026-06-19",
    "2026-09-25",
    "2026-10-01", "2026-10-02", "2026-10-05", "2026-10-06", "2026-10-07",
}


def _is_market_closed(day) -> bool:
    return day.weekday() >= 5 or day.isoformat() in MARKET_HOLIDAYS


def _next_weekday(day: str) -> str:
    """下一个交易日。周末和交易所休市日都跳过。"""
    current = datetime.strptime(str(day)[:10], "%Y-%m-%d").date() + timedelta(days=1)
    while _is_market_closed(current):
        current += timedelta(days=1)
    return current.isoformat()


def parse_tencent_quote(line: str) -> Optional[Dict[str, Any]]:
    """把一条腾讯批量快照转成和日线相同的单位。"""
    if '="' not in line or "~" not in line:
        return None
    symbol = line.split("=", 1)[0].rsplit("_", 1)[-1].strip().lower()
    payload = line.split('="', 1)[1].rsplit('"', 1)[0]
    fields = payload.split("~")
    if len(fields) < 39 or not fields[2]:
        return None
    stamp = fields[30]
    if len(stamp) < 8 or not stamp[:8].isdigit():
        return None
    try:
        amount_text = fields[35].split("/")
        if len(amount_text) >= 3 and amount_text[2]:
            amount = float(amount_text[2])
        else:
            amount = float(fields[37]) * 10000
        volume = float(fields[36] or fields[6]) * _tx_volume_multiplier(symbol)
        turnover = float(fields[38]) / 100
        quote = {
            "code": str(fields[2]).zfill(6),
            "date": f"{stamp[:4]}-{stamp[4:6]}-{stamp[6:8]}",
            "open": float(fields[5]),
            "close": float(fields[3]),
            "high": float(fields[33]),
            "low": float(fields[34]),
            "volume": volume,
            "amount": amount,
            "turnover": turnover,
            "previous_close": float(fields[4]),
        }
    except (TypeError, ValueError):
        return None
    return quote


def fetch_batch_quotes(codes: List[str], timeout: int = 15) -> Dict[str, Dict[str, Any]]:
    """一次请求多只股票的收盘快照。某一批失败时，这些股票留待单只日线。"""
    found: Dict[str, Dict[str, Any]] = {}
    session = requests.Session()
    headers = {"Referer": "https://gu.qq.com"}
    ordered = [str(code).zfill(6) for code in codes]
    for start in range(0, len(ordered), 60):
        chunk = ordered[start:start + 60]
        url = "https://qt.gtimg.cn/q=" + ",".join(_tx_symbol(code) for code in chunk)
        try:
            response = session.get(url, headers=headers, timeout=timeout)
            response.encoding = "gbk"
            response.raise_for_status()
        except Exception:
            continue
        for line in response.text.split(";"):
            parsed = parse_tencent_quote(line)
            if parsed:
                found[parsed["code"]] = parsed
    return found


def _accept_batch_bar(
    old: pd.DataFrame,
    quote: Optional[Dict[str, Any]],
    session: str,
) -> Optional[pd.DataFrame]:
    """只接受紧接上一个交易日、昨收和本地收盘一致、成交量单位说得通的快照。"""
    if not quote or quote.get("date") != session:
        return None
    if _next_weekday(str(old["date"].max())) != session:
        return None
    last = old.sort_values("date").iloc[-1]
    if not np.isclose(float(quote["previous_close"]), float(last["close"]), rtol=1e-6, atol=1e-4):
        return None
    if float(quote["volume"]) > 0:
        vwap = float(quote["amount"]) / float(quote["volume"])
        if vwap < float(quote["low"]) * 0.99 or vwap > float(quote["high"]) * 1.01:
            return None
    row = pd.DataFrame([{
        "code": str(last["code"]).zfill(6),
        "date": quote["date"],
        "open": quote["open"],
        "close": quote["close"],
        "high": quote["high"],
        "low": quote["low"],
        "volume": quote["volume"],
        "amount": quote["amount"],
        "turnover": quote["turnover"],
    }])
    try:
        return normalize_market_data(row)
    except ValueError:
        return None


def fetch_history(code: str, start_date: str, retries: int = 2) -> pd.DataFrame:
    symbol = ("sh" if code.startswith("6") else "sz") + code
    last_error = None
    for attempt in range(retries):
        try:
            result = ak.stock_zh_a_hist_tx(
                symbol=symbol,
                start_date=start_date,
                end_date=date.today().strftime("%Y%m%d"),
                adjust="",
            )
            if result is None or result.empty:
                raise ValueError("接口返回空数据")
            result["code"] = code
            return normalize_market_data(result)
        except Exception as exc:
            last_error = exc
            if attempt + 1 < retries:
                time.sleep(1)
    raise RuntimeError(str(last_error)) from last_error


def check_overlap(old: pd.DataFrame, new: pd.DataFrame) -> int:
    matched = old.merge(new, on=["code", "date"], suffixes=("_old", "_new"))
    if matched.empty:
        raise ValueError("没有重叠日期，无法验证数据口径")
    different = []
    for column in PRICE_COLUMNS:
        same = np.isclose(
            matched[f"{column}_old"], matched[f"{column}_new"],
            rtol=1e-6, atol=1e-8,
        )
        if not same.all():
            different.append(column)
    if different:
        raise ValueError(f"重叠数据有差异：{different}")
    return len(matched)


def _align_volume_unit(old: pd.DataFrame, new: pd.DataFrame) -> pd.DataFrame:
    """本地成交量有的按手、有的按股。重叠日若稳定相差 100 倍，把历史换成股。"""
    matched = old.merge(new, on=["code", "date"], suffixes=("_old", "_new"))
    if matched.empty:
        return old
    base = matched["volume_old"].replace(0, np.nan)
    ratio = (matched["volume_new"] / base).replace([np.inf, -np.inf], np.nan).dropna()
    if ratio.empty or bool(ratio.between(0.99, 1.01).all()):
        return old
    if bool(ratio.between(99, 101).all()):
        aligned = old.copy()
        aligned["volume"] = aligned["volume"] * 100
        return aligned
    return old


def _last_complete_session(now: datetime = None) -> str:
    """最近一个已收盘的交易日。15:05 前不含当天，周末和休市日往前跳。"""
    current = now or datetime.now()
    day = current.date()
    if current.strftime("%H:%M") < "15:05":
        day = day - timedelta(days=1)
    while _is_market_closed(day):
        day = day - timedelta(days=1)
    return day.isoformat()


def _write_part(frame: pd.DataFrame, part_file: Path):
    temporary_part = part_file.with_suffix(".tmp")
    frame.to_csv(temporary_part, index=False, encoding="utf-8-sig")
    temporary_part.replace(part_file)


def _success_detail(
    code: str,
    old: pd.DataFrame,
    merged: pd.DataFrame,
    overlap_rows: int,
    volume_scaled: bool,
    skipped: bool,
) -> Dict[str, Any]:
    return {
        "code": code,
        "status": "success",
        "old_latest": str(old["date"].max()),
        "new_latest": str(merged["date"].max()),
        "old_rows": len(old),
        "new_rows": len(merged),
        "added_rows": len(merged) - len(old),
        "overlap_rows": overlap_rows,
        "volume_scaled": volume_scaled,
        "skipped": skipped,
    }


def _drop_incomplete_session(frame: pd.DataFrame) -> pd.DataFrame:
    """15:05 前丢掉当天未收盘的K线，正式批次只用完整交易日。"""
    now = datetime.now()
    if now.strftime("%H:%M") >= "15:05":
        return frame
    today = now.strftime("%Y-%m-%d")
    return frame.loc[frame["date"] < today].reset_index(drop=True)


def merge_history(old: pd.DataFrame, new: pd.DataFrame) -> pd.DataFrame:
    merged = pd.concat([old, new], ignore_index=True)
    merged = merged.drop_duplicates(["code", "date"], keep="last")
    return normalize_market_data(merged)


def _update_one_stock(
    source: pd.DataFrame,
    code: str,
    part_file: Path,
    quotes: Optional[Dict[str, Dict[str, Any]]] = None,
):
    old = normalize_market_data(source.loc[source["code"] == code])
    if old.empty:
        raise ValueError("本地没有该股票历史数据")
    old_latest = str(old["date"].max())
    session = _last_complete_session()
    if old_latest >= session:
        _write_part(old, part_file)
        return _success_detail(code, old, old, overlap_rows=0, volume_scaled=False, skipped=True)
    batch_bar = _accept_batch_bar(old, (quotes or {}).get(code), session)
    if batch_bar is not None:
        merged = merge_history(old, batch_bar)
        _write_part(merged, part_file)
        detail = _success_detail(
            code, old, merged, overlap_rows=0, volume_scaled=False, skipped=False,
        )
        detail["quote_source"] = "tencent_batch"
        return detail
    start_date = (
        pd.Timestamp(old_latest) - timedelta(days=7)
    ).strftime("%Y%m%d")
    new = _drop_incomplete_session(fetch_history(code, start_date))
    original_volume = old["volume"].copy()
    old = _align_volume_unit(old, new)
    volume_scaled = not original_volume.equals(old["volume"])
    overlap_rows = check_overlap(old, new)
    merged = merge_history(old, new)
    pd.testing.assert_frame_equal(merged, merge_history(merged, new))
    if not set(old["date"]).issubset(set(merged["date"])):
        raise AssertionError("历史日期没有完整保留")

    _write_part(merged, part_file)
    detail = _success_detail(
        code, old, merged, overlap_rows, volume_scaled, skipped=False,
    )
    detail["quote_source"] = "tencent_hist"
    return detail


def update_market_preview(
    source_file: Path,
    preview_file: Path,
    report_file: Path,
    codes: Iterable[str],
    parts_dir: Path = None,
    previous_details: List[Dict[str, Any]] = None,
    max_workers: int = 5,
    quote_fetcher=None,
) -> Dict[str, Any]:
    if max_workers < 1 or max_workers > 10:
        raise ValueError("max_workers必须在1到10之间")
    source = pd.read_csv(source_file, dtype={"code": str})
    source["code"] = source["code"].str.zfill(6)
    selected_codes = list(dict.fromkeys(str(code).zfill(6) for code in codes))
    details: List[Dict[str, Any]] = []
    parts_dir = parts_dir or preview_file.parent / "market_update_parts"
    parts_dir.mkdir(parents=True, exist_ok=True)
    previous_by_code = {
        item["code"]: item for item in (previous_details or [])
    }

    def write_checkpoint(status: str = "running"):
        succeeded_now = sum(item["status"] == "success" for item in details)
        failed_now = sum(item["status"] == "failed" for item in details)
        checkpoint = {
            "status": status,
            "created_at": datetime.now().isoformat(timespec="seconds"),
            "requested": len(selected_codes),
            "requested_codes": selected_codes,
            "completed": len(details),
            "succeeded": succeeded_now,
            "failed": failed_now,
            "details": details,
        }
        report_file.parent.mkdir(parents=True, exist_ok=True)
        report_file.write_text(
            json.dumps(checkpoint, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    write_checkpoint()

    pending_codes = []
    for code in selected_codes:
        part_file = parts_dir / f"{code}.csv"
        previous = previous_by_code.get(code)
        if previous and previous.get("status") == "success" and part_file.exists():
            detail = dict(previous)
            detail["resumed"] = True
            details.append(detail)
            print(f"跳过已完成 {code}")
            if len(details) % 25 == 0:
                write_checkpoint()
            continue
        pending_codes.append(code)

    latest_by_code = source.groupby("code")["date"].max().astype(str).to_dict()
    session = _last_complete_session()
    one_step = [
        code for code in pending_codes
        if code in latest_by_code and _next_weekday(latest_by_code[code]) == session
    ]
    fetch_quotes = quote_fetcher or fetch_batch_quotes
    quotes = fetch_quotes(one_step) if one_step else {}
    print(f"批量快照 {len(quotes)} 只，只差一个交易日的有 {len(one_step)} 只")

    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        tasks = {}
        for code in pending_codes:
            print(f"提交更新 {code}")
            part_file = parts_dir / f"{code}.csv"
            future = executor.submit(_update_one_stock, source, code, part_file, quotes)
            tasks[future] = code

        for future in as_completed(tasks):
            code = tasks[future]
            try:
                detail = future.result()
                print(
                    f"成功 {code}：{detail['old_latest']} → "
                    f"{detail['new_latest']}，新增 {detail['added_rows']} 条"
                )
            except Exception as exc:
                detail = {
                    "code": code,
                    "status": "failed",
                    "error_type": type(exc).__name__,
                    "error": str(exc),
                }
                print(f"失败 {code}：{type(exc).__name__}: {exc}")
            details.append(detail)
            if len(details) % 25 == 0:
                write_checkpoint()

    detail_order = {code: index for index, code in enumerate(selected_codes)}
    details.sort(key=lambda item: detail_order[item["code"]])

    succeeded = sum(item["status"] == "success" for item in details)
    failed = len(details) - succeeded
    successful_latest_dates = [
        item["new_latest"]
        for item in details
        if item["status"] == "success"
    ]
    batch_latest = max(successful_latest_dates) if successful_latest_dates else None
    stale_codes = [
        item["code"]
        for item in details
        if item["status"] == "success"
        and item["new_latest"] < batch_latest
    ] if batch_latest else []
    report: Dict[str, Any] = {
        "status": "completed",
        "created_at": datetime.now().isoformat(timespec="seconds"),
        "requested": len(selected_codes),
        "requested_codes": selected_codes,
        "completed": len(details),
        "succeeded": succeeded,
        "failed": failed,
        "batch_latest": batch_latest,
        "stale_codes": stale_codes,
        "preview_published": succeeded > 0,
        "publish_mode": "append",
        "failed_codes": [
            item["code"] for item in details if item["status"] != "success"
        ],
        "replace_codes": [
            item["code"] for item in details
            if item["status"] == "success" and item.get("volume_scaled")
        ],
        "parts_dir": str(parts_dir),
        "details": details,
    }
    if report["preview_published"]:
        _write_price_delta(preview_file, parts_dir, details)
    report_file.parent.mkdir(parents=True, exist_ok=True)
    report_file.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report


def _write_price_delta(preview_file: Path, parts_dir: Path, details: List[Dict[str, Any]]):
    """只写出成功股票的新交易日。成交量单位被改正的股票留待整段替换。"""
    frames = []
    for item in details:
        if item.get("status") != "success" or item.get("volume_scaled"):
            continue
        if int(item.get("added_rows") or 0) <= 0:
            continue
        part = pd.read_csv(parts_dir / f"{item['code']}.csv", dtype={"code": str})
        added = part.loc[part["date"].astype(str) > str(item["old_latest"])]
        if not added.empty:
            frames.append(added)
    preview = (
        normalize_market_data(pd.concat(frames, ignore_index=True))
        if frames else pd.DataFrame(columns=COLUMNS)
    )
    temporary = preview_file.with_suffix(".tmp")
    preview.to_csv(temporary, index=False, encoding="utf-8-sig")
    temporary.replace(preview_file)
