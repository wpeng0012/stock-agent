import json
import os
import shutil
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, Iterable

import pandas as pd


KEY_COLUMNS = ["code", "date"]
LATEST_FACTOR_COLUMNS = [
    "amount_ratio_1d", "turnover_ma5", "MA10", "MA20",
]


def validate_publish_batch(
    price_preview_file: Path,
    factor_preview_file: Path,
    report_file: Path,
    expected_codes: Iterable[str],
    max_stale_ratio: float = 0.05,
) -> Dict[str, Any]:
    report = json.loads(report_file.read_text(encoding="utf-8"))
    price = pd.read_csv(price_preview_file, dtype={"code": str})
    factor = pd.read_csv(factor_preview_file, dtype={"code": str})
    expected = {str(code).zfill(6) for code in expected_codes}
    price["code"] = price["code"].str.zfill(6)
    factor["code"] = factor["code"].str.zfill(6)

    errors = []
    if report.get("failed") != 0 or not report.get("preview_published"):
        errors.append("行情更新批次未全部成功")
    if report.get("factor_build", {}).get("status") != "success":
        errors.append("因子构建未成功")
    if set(price["code"].unique()) != expected:
        errors.append("行情股票范围与计划范围不一致")
    if set(factor["code"].unique()) != expected:
        errors.append("因子股票范围与计划范围不一致")
    if price.duplicated(KEY_COLUMNS).any():
        errors.append("行情存在重复股票日期")
    if factor.duplicated(KEY_COLUMNS).any():
        errors.append("因子存在重复股票日期")
    if set(map(tuple, price[KEY_COLUMNS].to_numpy())) != set(
        map(tuple, factor[KEY_COLUMNS].to_numpy())
    ):
        errors.append("行情和因子的股票日期范围不一致")

    latest_date = factor["date"].max()
    latest = factor.loc[factor["date"] == latest_date]
    incomplete_codes = factor.loc[
        factor["date"].eq(latest_date)
        & factor[LATEST_FACTOR_COLUMNS].isna().any(axis=1),
        "code",
    ].astype(str).unique().tolist()
    incomplete_ratio = len(incomplete_codes) / len(expected) if expected else 1.0
    if incomplete_ratio > 0.05:
        errors.append(
            f"最新日期因子不完整比例过高：{incomplete_ratio:.2%}"
        )

    stale_codes = report.get("stale_codes", [])
    stale_ratio = len(stale_codes) / len(expected) if expected else 1.0
    if stale_ratio > max_stale_ratio:
        errors.append(
            f"日期落后股票比例过高：{stale_ratio:.2%}，"
            f"上限为{max_stale_ratio:.2%}"
        )

    result = {
        "status": "passed" if not errors else "failed",
        "errors": errors,
        "expected_stocks": len(expected),
        "price_stocks": price["code"].nunique(),
        "factor_stocks": factor["code"].nunique(),
        "price_rows": len(price),
        "factor_rows": len(factor),
        "data_as_of": latest_date,
        "stale_codes": stale_codes,
        "stale_ratio": stale_ratio,
        "incomplete_codes": incomplete_codes,
        "incomplete_ratio": incomplete_ratio,
    }
    if errors:
        raise ValueError("；".join(errors))
    return result


def _atomic_copy(
    source: Path,
    target: Path,
    replace_func: Callable[[Path, Path], None] = os.replace,
) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_suffix(target.suffix + ".publishing")
    shutil.copy2(source, temporary)
    try:
        replace_func(temporary, target)
    except PermissionError:
        # 某些Windows目录策略禁止替换已有文件，但允许覆盖写入。
        # 目标文件已有发布前备份，因此这里仍可恢复。
        shutil.copyfile(temporary, target)
        temporary.unlink(missing_ok=True)


def publish_incremental(
    price_preview_file: Path,
    factor_preview_file: Path,
    report_file: Path,
    official_price_file: Path,
    official_factor_file: Path,
    backup_root: Path,
    replace_func: Callable[[Path, Path], None] = os.replace,
) -> Dict[str, Any]:
    """把成功股票的新交易日追加到正式文件。失败股票保留原来的行。"""
    report = json.loads(report_file.read_text(encoding="utf-8"))
    if not report.get("preview_published"):
        raise ValueError("没有可发布的增量")
    if report.get("factor_build", {}).get("status") != "success":
        raise ValueError("因子构建未成功")
    price_delta = _read_delta(price_preview_file)
    factor_delta = _read_delta(factor_preview_file)
    price_delta, factor_delta = _align_deltas(price_delta, factor_delta)
    replace_codes = {
        str(code).zfill(6) for code in report.get("replace_codes") or []
    }

    backup_id = datetime.now().strftime("%Y%m%d%H%M%S%f")
    backup_dir = backup_root / backup_id
    backup_dir.mkdir(parents=True, exist_ok=False)
    backup_price = backup_dir / official_price_file.name
    backup_factor = backup_dir / official_factor_file.name
    shutil.copy2(official_price_file, backup_price)
    shutil.copy2(official_factor_file, backup_factor)
    try:
        if replace_codes:
            _replace_stock_rows(
                official_price_file,
                replace_codes,
                Path(report["parts_dir"]),
                price_delta,
                replace_func,
            )
            _replace_stock_rows(
                official_factor_file,
                replace_codes,
                Path(report["factor_replace_file"]).parent,
                factor_delta,
                replace_func,
                replacement_file=Path(report["factor_replace_file"]),
            )
        else:
            _append_delta(price_delta, official_price_file)
            _append_delta(factor_delta, official_factor_file)
    except Exception:
        _atomic_copy(backup_price, official_price_file, replace_func)
        _atomic_copy(backup_factor, official_factor_file, replace_func)
        raise
    _refresh_return_medians(factor_delta)
    return {
        "status": "published",
        "publish_mode": "append",
        "backup_dir": str(backup_dir),
        "appended_rows": len(price_delta),
        "failed_codes": report.get("failed_codes") or [],
        "validation": {
            "data_as_of": report.get("factor_build", {}).get("data_as_of"),
            "appended_rows": len(price_delta),
            "failed_codes": report.get("failed_codes") or [],
        },
    }


def _read_delta(path: Path) -> pd.DataFrame:
    if not path.exists():
        return pd.DataFrame(columns=KEY_COLUMNS)
    frame = pd.read_csv(path, dtype={"code": str})
    if frame.empty:
        return frame
    frame["code"] = frame["code"].str.zfill(6)
    return frame


def _align_deltas(price: pd.DataFrame, factor: pd.DataFrame):
    if price.empty or factor.empty:
        return price.iloc[0:0], factor.iloc[0:0]
    price_keys = set(map(tuple, price[KEY_COLUMNS].to_numpy()))
    factor_keys = set(map(tuple, factor[KEY_COLUMNS].to_numpy()))
    common = price_keys & factor_keys
    if not common:
        return price.iloc[0:0], factor.iloc[0:0]
    price_mask = [tuple(row) in common for row in price[KEY_COLUMNS].to_numpy()]
    factor_mask = [tuple(row) in common for row in factor[KEY_COLUMNS].to_numpy()]
    return price.loc[price_mask], factor.loc[factor_mask]


def _append_delta(delta: pd.DataFrame, target: Path):
    if delta.empty:
        return
    with target.open("a+", encoding="utf-8", newline="") as handle:
        handle.seek(0, os.SEEK_END)
        if handle.tell():
            handle.seek(handle.tell() - 1)
            if handle.read(1) != "\n":
                handle.write("\n")
        delta.to_csv(handle, index=False, header=False)


def _replace_stock_rows(
    official_file: Path,
    codes: set,
    parts_dir: Path,
    delta: pd.DataFrame,
    replace_func: Callable[[Path, Path], None],
    replacement_file: Path = None,
):
    official = pd.read_csv(official_file, dtype={"code": str})
    official["code"] = official["code"].str.zfill(6)
    kept = official.loc[~official["code"].isin(codes)]
    if replacement_file is not None:
        replacement = _read_delta(replacement_file)
    else:
        frames = [
            pd.read_csv(parts_dir / f"{code}.csv", dtype={"code": str})
            for code in sorted(codes)
        ]
        replacement = pd.concat(frames, ignore_index=True) if frames else kept.iloc[0:0]
        replacement["code"] = replacement["code"].astype(str).str.zfill(6)
    extra = delta.loc[~delta["code"].isin(codes)] if not delta.empty else delta
    merged = pd.concat([kept, replacement, extra], ignore_index=True)
    temporary = official_file.with_suffix(official_file.suffix + ".publishing")
    merged.to_csv(temporary, index=False, encoding="utf-8-sig")
    replace_func(temporary, official_file)


def publish_batch(
    price_preview_file: Path,
    factor_preview_file: Path,
    report_file: Path,
    official_price_file: Path,
    official_factor_file: Path,
    backup_root: Path,
    expected_codes: Iterable[str],
    max_stale_ratio: float = 0.05,
    replace_func: Callable[[Path, Path], None] = os.replace,
) -> Dict[str, Any]:
    report = json.loads(report_file.read_text(encoding="utf-8"))
    if report.get("publish_mode") == "append":
        return publish_incremental(
            price_preview_file=price_preview_file,
            factor_preview_file=factor_preview_file,
            report_file=report_file,
            official_price_file=official_price_file,
            official_factor_file=official_factor_file,
            backup_root=backup_root,
            replace_func=replace_func,
        )
    validation = validate_publish_batch(
        price_preview_file=price_preview_file,
        factor_preview_file=factor_preview_file,
        report_file=report_file,
        expected_codes=expected_codes,
        max_stale_ratio=max_stale_ratio,
    )

    backup_id = datetime.now().strftime("%Y%m%d%H%M%S%f")
    backup_dir = backup_root / backup_id
    backup_dir.mkdir(parents=True, exist_ok=False)
    backup_price = backup_dir / official_price_file.name
    backup_factor = backup_dir / official_factor_file.name
    shutil.copy2(official_price_file, backup_price)
    shutil.copy2(official_factor_file, backup_factor)

    try:
        _atomic_copy(price_preview_file, official_price_file, replace_func)
        _atomic_copy(factor_preview_file, official_factor_file, replace_func)
    except Exception:
        _atomic_copy(backup_price, official_price_file)
        _atomic_copy(backup_factor, official_factor_file)
        raise
    _refresh_return_medians(pd.read_csv(
        factor_preview_file, usecols=lambda name: name in {"date", "return_5d", "return_20d"}
    ))

    return {
        "status": "published",
        "backup_dir": str(backup_dir),
        "validation": validation,
    }


def _refresh_return_medians(factor: pd.DataFrame) -> None:
    """发布已经成功后再更新中位数。这里失败不回滚正式行情。"""
    try:
        from services.factor_median_service import update_return_medians

        update_return_medians(factor)
    except Exception:
        return
