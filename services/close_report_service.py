"""按交易日生成收盘研究报告。同一快照批次只归档一次。"""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from services.financial_compare import financial_highlights
from services.market_overview_service import market_overview
from services.research_store import DB_FILE, connect, initialize, rows
from services.score_snapshot_service import RULE_VERSION, current_snapshot
from services.signal_research_service import ensure_signal_research, list_signal_events
from services.watchlist_service import list_watch, watch_kinds_for_day


KIND_LABELS = {
    "entered": "进入",
    "still": "仍在",
    "left": "离开",
    "no_score": "无评分",
    "below": "未达标",
}


def generate_close_report(
    trade_date: str,
    db_file: Path = DB_FILE,
    price_file: Optional[Path] = None,
    include_financials: bool = True,
) -> Dict[str, Any]:
    """市场和名单绑定当前快照批次。自选摘要在生成时冻结。同一版本重复生成返回已归档报告。"""
    day = str(trade_date)[:10]
    initialize(db_file)
    current = current_snapshot(day, db_file)
    if current is None:
        return {
            "status": "no_snapshot",
            "trade_date": day,
            "message": "这一天还没有已提交的评分快照。",
        }
    existing = load_close_report(day, current["batch_id"], RULE_VERSION, db_file)
    if existing is not None:
        existing["reused"] = True
        return existing
    overview_kwargs = {"db_file": db_file}
    signal_kwargs = {"db_file": db_file}
    if price_file is not None:
        overview_kwargs["price_file"] = price_file
        signal_kwargs["price_file"] = price_file
    ensure_signal_research(**signal_kwargs)
    overview = market_overview(day, **overview_kwargs)
    if overview.get("status") != "completed":
        return overview
    top10 = _group_events(day, "top10", db_file, price_file, include_financials)
    entered = _group_events(day, "entered", db_file, price_file, False)
    still = _group_events(day, "still", db_file, price_file, False)
    left = _group_events(day, "left", db_file, price_file, False)
    generated_at = datetime.now().isoformat(timespec="seconds")
    watch = _watch_summary(day, generated_at, db_file)
    payload = {
        "status": "completed",
        "trade_date": day,
        "batch_id": current["batch_id"],
        "rule_version": RULE_VERSION,
        "generated_at": generated_at,
        "overview": overview,
        "top10": top10,
        "entered": entered,
        "still": still,
        "left": left,
        "watch": watch,
        "sectors": _sector_summary(day, db_file),
        "risks": _risk_summary(day, db_file),
        "reused": False,
    }
    markdown = render_markdown(payload)
    payload["markdown"] = markdown
    _save_report(payload, db_file)
    return payload


def load_close_report(
    trade_date: str,
    batch_id: Optional[str] = None,
    rule_version: str = RULE_VERSION,
    db_file: Path = DB_FILE,
) -> Optional[Dict[str, Any]]:
    initialize(db_file)
    day = str(trade_date)[:10]
    current = current_snapshot(day, db_file)
    batch = batch_id or (current["batch_id"] if current else None)
    if not batch:
        return None
    connection = connect(db_file)
    try:
        found = rows(
            connection,
            """
            SELECT * FROM close_report
            WHERE trade_date = ? AND batch_id = ? AND rule_version = ?
            """,
            (day, batch, rule_version),
        )
    finally:
        connection.close()
    if not found:
        return None
    payload = json.loads(found[0]["payload_json"])
    payload["markdown"] = found[0]["markdown"]
    payload["generated_at"] = found[0]["generated_at"]
    payload["status"] = "completed"
    return payload


def list_close_reports(db_file: Path = DB_FILE) -> List[Dict[str, Any]]:
    initialize(db_file)
    connection = connect(db_file)
    try:
        return rows(
            connection,
            """
            SELECT trade_date, batch_id, rule_version, generated_at
            FROM close_report
            ORDER BY trade_date DESC
            """,
        )
    finally:
        connection.close()


def render_markdown(payload: Dict[str, Any]) -> str:
    overview = payload.get("overview") or {}
    ratio = overview.get("qualified_ratio")
    ratio_text = "—" if ratio is None else f"{ratio * 100:.2f}%"
    lines = [
        f"# {payload['trade_date']} 收盘研究报告",
        "",
        f"- 快照批次：{payload['batch_id']}",
        f"- 规则版本：{payload['rule_version']}",
        f"- 生成时间：{payload['generated_at']}",
        "",
        "## 市场概况",
        "",
        f"- 股票池：{overview.get('pool_label')}，共 {overview.get('pool_count')} 只",
        f"- 上涨 {overview.get('up_count')}，下跌 {overview.get('down_count')}，平盘 {overview.get('flat_count')}",
        f"- 90 分以上：{overview.get('qualified_90_count')} / {overview.get('eligible_count')} ≈ {ratio_text}",
        f"- 新进入 {overview.get('entered_count')}，仍在 {overview.get('still_count')}，离开 {overview.get('left_count')}",
        f"- 总成交额：{overview.get('amount')} 元",
        "",
        "## Top 10",
        "",
    ]
    for item in payload.get("top10") or []:
        lines.append(
            f"- [{item['code']} {item.get('name') or ''}](/detail?code={item['code']}&date={payload['trade_date']}&batch={payload['batch_id']}&group=top10&from=report)"
            f" 分数 {item.get('score')}"
        )
        financials = item.get("financials") or {}
        for period in financials.get("periods") or []:
            lines.append(f"  - {period.get('title')} {period.get('text')}")
        if not (financials.get("periods") or []):
            lines.append("  - 当时可见财务尚未从原文核对")
    lines.extend(["", "## 90 分名单变化", ""])
    lines.append(f"- 新进入 {overview.get('entered_count')}：[名单](/overview?date={payload['trade_date']})")
    lines.append(f"- 仍在 {overview.get('still_count')}")
    lines.append(f"- 离开 {overview.get('left_count')}")
    watch = payload.get("watch") or {}
    lines.extend(["", "## 自选摘要", "", f"- 生成时间：{watch.get('generated_at')}"])
    for item in watch.get("items") or []:
        lines.append(
            f"- {item['code']} {item.get('name') or ''} {KIND_LABELS.get(item.get('kind'), item.get('kind'))}"
            f" 分数 {item.get('score') if item.get('score') is not None else '—'}"
            f" 备注 {item.get('note') or '无'}"
        )
    if not (watch.get("items") or []):
        lines.append("- 生成时没有自选股")
    sectors = payload.get("sectors") or {}
    lines.extend(["", "## 板块摘要", ""])
    if sectors.get("status") != "completed":
        lines.append(f"- {sectors.get('message') or '板块成分没有取到，覆盖范围为空。'}")
    else:
        lines.append(f"- 采集时间：{sectors.get('collected_at')}，来源：{sectors.get('source')}")
        for item in (sectors.get("sectors") or [])[:10]:
            lines.append(
                f"- {item['sector_name']} 涨跌 {item.get('change_pct')}，样本 {item.get('sample_count')}，高分 {item.get('high_score_count')}"
            )
    risks = payload.get("risks") or {}
    lines.extend(["", "## 风险摘要", ""])
    if not (risks.get("events") or []):
        lines.append(f"- {risks.get('message') or '当日没有已保存的风险事项。'}")
    else:
        for item in risks.get("events") or []:
            lines.append(f"- {item['code']} {item['published_at']} {item['title']}")
    lines.append("")
    return "\n".join(lines)


def _group_events(
    day: str,
    group: str,
    db_file: Path,
    price_file: Optional[Path],
    include_financials: bool,
) -> List[Dict[str, Any]]:
    kwargs = {"db_file": db_file}
    if price_file is not None:
        kwargs["price_file"] = price_file
    payload = list_signal_events(day, group, **kwargs)
    events = []
    from services.disclosure_service import list_disclosures

    for item in payload.get("events") or []:
        row = dict(item)
        if group == "top10" and include_financials:
            row["financials"] = financial_highlights(
                item["code"],
                as_of=day,
                disclosure_lookup=lambda code: list_disclosures(code, db_file),
            )
        events.append(row)
    return events


def _watch_summary(day: str, generated_at: str, db_file: Path) -> Dict[str, Any]:
    kinds = {item["code"]: item for item in watch_kinds_for_day(day, db_file)}
    items = []
    for watch in list_watch(db_file):
        current = kinds.get(watch["code"]) or {}
        items.append({
            "code": watch["code"],
            "name": watch.get("name") or current.get("name"),
            "note": watch.get("note"),
            "kind": current.get("kind"),
            "score": current.get("score"),
            "previous_score": current.get("previous_score"),
        })
    return {"generated_at": generated_at, "items": items}


def _sector_summary(day: str, db_file: Path) -> Dict[str, Any]:
    from services.sector_board_service import list_sectors

    return list_sectors(day, db_file=db_file)


def _risk_summary(day: str, db_file: Path) -> Dict[str, Any]:
    initialize(db_file)
    connection = connect(db_file)
    try:
        events = rows(
            connection,
            """
            SELECT * FROM announcement_event
            WHERE published_at = ?
            ORDER BY code, source_url
            """,
            (day,),
        )
    finally:
        connection.close()
    risk_types = {
        "holder_change", "repurchase", "private_placement", "earnings",
        "legal_risk", "risk_notice", "share_unlock", "merger",
    }
    picked = [item for item in events if item.get("event_type") in risk_types]
    return {
        "status": "completed" if picked else "no_data",
        "events": picked[:30],
        "message": None if picked else "当日没有已保存的风险事项，覆盖范围仅含已采集公告。",
    }


def _save_report(payload: Dict[str, Any], db_file: Path) -> None:
    stored = dict(payload)
    markdown = stored.pop("markdown")
    stored.pop("reused", None)
    connection = connect(db_file)
    try:
        connection.execute(
            """
            INSERT OR IGNORE INTO close_report (
                trade_date, batch_id, rule_version, generated_at, payload_json, markdown
            ) VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                payload["trade_date"], payload["batch_id"], payload["rule_version"],
                payload["generated_at"], json.dumps(stored, ensure_ascii=False), markdown,
            ),
        )
        connection.commit()
    finally:
        connection.close()
