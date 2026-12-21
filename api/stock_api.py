from typing import Optional

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel, Field

from main import run_pipeline
from services.entry_prompts import list_entry_choices
from services.score_change_service import available_snapshot_dates, compare_score_lists
from services.score_snapshot_service import list_scores, score_history, snapshot_summary
from services.financial_compare import financial_highlights
from services.signal_research_service import (
    compare_entered_still,
    export_signal_samples_csv,
    list_signal_events,
    list_signal_samples,
    signal_day_summary,
    signal_return_summary,
)
from services.close_report_service import generate_close_report
from services.disclosure_service import check_disclosures, disclosure_report, list_disclosures
from services.filing_coverage_service import filing_coverage
from services.filing_extract_service import extract_filing_figures, list_figures, list_read_attempts
from services.market_overview_service import market_overview
from services.stock_detail_service import stock_signal_detail
from services.watchlist_service import add_watch, list_watch, remove_watch, sync_watch_alerts
from services.session_status import current_session_status
from services.announcement_timeline_service import collect_timeline, list_timeline
from services.sector_board_service import collect_sectors, list_sectors, sector_members
from services.strategy_service import compare_strategies, export_compare_csv, list_strategies, run_strategy, save_strategy
from services.paper_portfolio_service import create_account, load_account, run_real_data
from services.research_note_service import add_note, export_notes, list_notes
from services.runtime_status_service import runtime_status
from services.backup_service import backup_database, restore_to_temp
from pathlib import Path
import tempfile
from crew_app.context import read_progress
from services.run_store import create_run_id, load_run, save_run
from agent.stock_report import run_stock_report
from tools.fundamental_tools import query_fundamentals
from datetime import date
from services.event_research_service import run_event_research

router = APIRouter(
    prefix="/stocks",
    tags=["stocks"]
)


class ResearchRequest(BaseModel):
    query: str = Field(default="筛选短线候选股票")
    as_of: Optional[date] = None
    top_n: int = Field(default=10, ge=1, le=100)
    progress_id: str = ""


class StockQueryRequest(BaseModel):
    stock: str = Field(min_length=1)
    as_of: Optional[date] = None
    explain: bool = False


class FundamentalRequest(BaseModel):
    stock: str = Field(min_length=1)
    as_of: Optional[date] = None


class WatchRequest(BaseModel):
    code: str = Field(min_length=1)
    name: Optional[str] = None
    note: Optional[str] = None


class DisclosureCheckRequest(BaseModel):
    codes: list[str] = Field(min_length=1, max_length=20)


class EventResearchRequest(BaseModel):
    stock: str = Field(min_length=1)
    start_date: Optional[date] = None
    end_date: Optional[date] = None
    use_model: bool = True


class StrategyRequest(BaseModel):
    name: str = Field(min_length=1)
    rule: dict = Field(default_factory=dict)


class NoteRequest(BaseModel):
    code: str = Field(min_length=1)
    trade_date: str = Field(min_length=8)
    reason: str = ""
    risk: str = ""
    review_date: Optional[str] = None
    batch_id: Optional[str] = None
    strategy_version: Optional[str] = None


class PaperAccountRequest(BaseModel):
    account_id: str = "paper-1"
    params: dict = Field(default_factory=dict)
    confirmed: bool = False


@router.get("/prompts")
def list_prompts():
    return list_entry_choices()


@router.get("/session")
def session_status():
    """页头用。返回行情截止日，以及 15:20 更新是否已经完成。"""
    return current_session_status()


@router.get("/snapshot")
def score_snapshot_status(date: Optional[str] = Query(default=None)):
    """当前研究股票池的评分快照摘要。没有已提交快照时明确返回空状态。"""
    try:
        return snapshot_summary(date)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/snapshot-dates")
def score_snapshot_dates():
    """已提交快照的交易日。查询不生成新快照。"""
    dates = available_snapshot_dates()
    return {"dates": dates, "latest": dates[-1] if dates else None}


@router.get("/signals")
def historical_signals(
    date: str = Query(...),
    group: Optional[str] = Query(default=None),
):
    """某一信号日的历史信号。查询不改快照。"""
    try:
        return list_signal_events(date, group)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/signal-day")
def historical_signal_day(date: str = Query(...)):
    """信号日的可评分数、达标数和分组数量。"""
    try:
        return signal_day_summary(date)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/signal-returns")
def historical_signal_returns(
    group: str = Query(default="entered"),
    horizon: int = Query(default=5),
    date: Optional[str] = Query(default=None),
):
    """信号后区间涨跌幅汇总。date 为空时汇总全部历史信号日。"""
    try:
        return signal_return_summary(group, horizon, date)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/signal-returns/samples")
def historical_signal_samples(
    group: str = Query(default="entered"),
    horizon: int = Query(default=5),
    date: Optional[str] = Query(default=None),
):
    """逐只样本。含观察起止日、价格、收益或排除原因。"""
    try:
        samples = list_signal_samples(group, horizon, date, include_excluded=True)
        valid_count = sum(1 for item in samples if item["status"] == "valid")
        return {
            "group": group,
            "horizon": horizon,
            "trade_date": date,
            "sample_count": len(samples),
            "valid_count": valid_count,
            "samples": samples,
        }
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/signal-returns/export")
def historical_signal_export(
    group: str = Query(default="entered"),
    horizon: int = Query(default=5),
    date: Optional[str] = Query(default=None),
):
    """导出与页面相同口径的样本 CSV。"""
    try:
        content = export_signal_samples_csv(group, horizon, date)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    filename = f"signal-returns-{group}-{horizon}.csv"
    return Response(
        content=content.encode("utf-8-sig"),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/signal-compare")
def historical_signal_compare(
    horizon: int = Query(default=5),
    date: Optional[str] = Query(default=None),
):
    """新进入与仍在的信号后区间涨跌幅，含同日等权对照。"""
    try:
        return compare_entered_still(horizon, date)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/score-changes")
def score_changes(
    date: Optional[str] = Query(default=None),
    threshold: int = Query(default=90, ge=0, le=100),
    kind: Optional[str] = Query(default=None),
):
    """对照所选交易日和紧邻上一交易日的已提交快照。"""
    try:
        return compare_score_lists(trade_date=date, threshold=threshold, kind=kind)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/scores")
def score_snapshot_list(
    date: Optional[str] = Query(default=None),
    min_score: Optional[int] = Query(default=None, ge=0, le=100),
    limit: int = Query(default=100, ge=1, le=6000),
    offset: int = Query(default=0, ge=0),
    exclusion_reason: Optional[str] = Query(default=None),
):
    """按已提交快照返回评分名单。缺当天行情的股票可用 exclusion_reason 查出。"""
    try:
        return list_scores(
            trade_date=date,
            min_score=min_score,
            limit=limit,
            offset=offset,
            eligible_only=exclusion_reason is None,
            exclusion_reason=exclusion_reason,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/market-overview")
def close_market_overview(date: str = Query(...)):
    """一个交易日的涨跌平、成交额和 90 分进出。"""
    try:
        return market_overview(date)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/disclosures")
def stock_disclosures(code: str = Query(...)):
    cleaned = str(code).strip()
    if not cleaned.isdigit() or len(cleaned) > 6:
        raise HTTPException(status_code=400, detail="股票代码格式不正确")
    return {"code": cleaned.zfill(6), "filings": list_disclosures(cleaned)}


@router.post("/disclosures/check")
def check_stock_disclosures(request: DisclosureCheckRequest):
    """用本地缓存和巨潮公告核对一小批股票。不采购公告日期。"""
    try:
        result = check_disclosures(request.codes)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    result["report"] = disclosure_report(request.codes)
    return result


@router.get("/watch")
def watch_items():
    return {"items": list_watch()}


@router.post("/watch")
def watch_add(request: WatchRequest):
    try:
        return add_watch(request.code, request.name, request.note)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.delete("/watch")
def watch_remove(code: str = Query(...)):
    try:
        return remove_watch(code)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/watch-changes")
def watch_changes(date: str = Query(...)):
    try:
        return sync_watch_alerts(date)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/filing-coverage")
def stock_filing_coverage(date: str = Query(default="2026-12-18")):
    try:
        return filing_coverage(date)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/filing-figures")
def stock_filing_figures(code: str = Query(...)):
    cleaned = str(code).strip()
    if not cleaned.isdigit() or len(cleaned) > 6:
        raise HTTPException(status_code=400, detail="股票代码格式不正确")
    return {
        "code": cleaned.zfill(6),
        "figures": list_figures(cleaned),
        "attempts": list_read_attempts([cleaned]),
    }


@router.post("/filing-figures/extract")
def extract_stock_filing_figures(request: DisclosureCheckRequest):
    """读取已匹配正式报告 PDF，核对营业收入和归母净利润。"""
    try:
        return extract_filing_figures(request.codes)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/close-report")
def close_report(date: str = Query(...)):
    """按交易日读取或生成收盘日报。同一批次重复请求返回已归档报告。"""
    try:
        return generate_close_report(date)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/close-report/markdown")
def close_report_markdown(date: str = Query(...)):
    try:
        payload = generate_close_report(date)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if payload.get("status") != "completed":
        raise HTTPException(status_code=404, detail=payload.get("message") or "没有收盘日报")
    filename = f"close-report-{payload['trade_date']}.md"
    return Response(
        content=str(payload.get("markdown") or "").encode("utf-8"),
        media_type="text/markdown; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/financial-highlights")
def stock_financial_highlights(
    code: str = Query(...),
    as_of: Optional[str] = Query(default=None),
):
    """个股和 Top 10 共用的近3年财务摘要。传入截止日时按公告日期判断当时是否可见。"""
    cleaned = str(code).strip()
    if not cleaned.isdigit() or len(cleaned) > 6:
        raise HTTPException(status_code=400, detail="股票代码格式不正确")
    return financial_highlights(cleaned, as_of=as_of)


@router.get("/stock-detail")
def stock_detail(
    code: str = Query(...),
    date: str = Query(...),
    batch_id: Optional[str] = Query(default=None),
    group: Optional[str] = Query(default=None),
    horizon: int = Query(default=5),
):
    """按信号日打开个股详情。走势截止到该信号日。"""
    try:
        return stock_signal_detail(code, date, batch_id=batch_id, group_name=group, horizon=horizon)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/timeline")
def stock_timeline(code: str = Query(...), date: Optional[str] = Query(default=None)):
    cleaned = str(code).strip()
    if not cleaned.isdigit() or len(cleaned) > 6:
        raise HTTPException(status_code=400, detail="股票代码格式不正确")
    return list_timeline(cleaned, as_of=date)


@router.post("/timeline/collect")
def collect_stock_timeline(code: str = Query(...), date: Optional[str] = Query(default=None)):
    cleaned = str(code).strip()
    if not cleaned.isdigit() or len(cleaned) > 6:
        raise HTTPException(status_code=400, detail="股票代码格式不正确")
    return collect_timeline(cleaned, as_of=date)


@router.get("/sectors")
def sector_board(date: str = Query(...)):
    return list_sectors(date)


@router.get("/sectors/members")
def sector_board_members(date: str = Query(...), name: str = Query(...)):
    return sector_members(date, name)


@router.post("/sectors/collect")
def collect_sector_board(date: str = Query(...)):
    return collect_sectors(date)


@router.get("/strategies")
def strategies():
    return {"items": list_strategies()}


@router.post("/strategies")
def create_strategy(request: StrategyRequest):
    try:
        return save_strategy(request.name, request.rule)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/strategies/run")
def strategy_run(version_id: str = Query(...), date: str = Query(...)):
    try:
        return run_strategy(version_id, date)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/strategies/compare")
def strategy_compare(
    left: str = Query(...),
    right: str = Query(...),
    date: Optional[str] = Query(default=None),
    horizon: int = Query(default=5),
):
    try:
        return compare_strategies(left, right, trade_date=date, horizon=horizon)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/strategies/compare/export")
def strategy_compare_export(
    left: str = Query(...),
    right: str = Query(...),
    date: Optional[str] = Query(default=None),
    horizon: int = Query(default=5),
):
    try:
        payload = compare_strategies(left, right, trade_date=date, horizon=horizon)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return Response(
        content=export_compare_csv(payload).encode("utf-8-sig"),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="strategy-compare.csv"'},
    )


@router.get("/paper")
def paper_account(account_id: str = Query(default="paper-1")):
    return load_account(account_id)


@router.post("/paper")
def paper_create(request: PaperAccountRequest):
    return create_account(request.account_id, request.params, request.confirmed)


@router.post("/paper/run")
def paper_run(account_id: str = Query(default="paper-1")):
    return run_real_data(account_id)


@router.get("/notes")
def notes(
    code: Optional[str] = Query(default=None),
    date: Optional[str] = Query(default=None),
    strategy: Optional[str] = Query(default=None),
):
    return {"items": list_notes(code=code, trade_date=date, strategy_version=strategy)}


@router.post("/notes")
def create_note(request: NoteRequest):
    return add_note(
        request.code, request.trade_date, request.reason, request.risk,
        request.review_date, request.batch_id, request.strategy_version,
    )


@router.get("/notes/export")
def notes_export(
    fmt: str = Query(default="csv"),
    code: Optional[str] = Query(default=None),
    date: Optional[str] = Query(default=None),
    strategy: Optional[str] = Query(default=None),
):
    items = list_notes(code=code, trade_date=date, strategy_version=strategy)
    body = export_notes(items, fmt)
    media = "text/markdown; charset=utf-8" if fmt == "markdown" else "text/csv; charset=utf-8"
    filename = "research-notes.md" if fmt == "markdown" else "research-notes.csv"
    return Response(
        content=body.encode("utf-8-sig" if fmt != "markdown" else "utf-8"),
        media_type=media,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/runtime")
def runtime():
    return runtime_status()


@router.post("/backup/drill")
def backup_drill():
    folder = Path(tempfile.mkdtemp(prefix="stock-restore-"))
    backup = backup_database(target=folder / "backup.sqlite3")
    restored = restore_to_temp(backup, folder / "restored")
    restored["backup"] = str(backup)
    return restored


@router.get("/{code}/score-history")
def stock_score_history(
    code: str,
    start: Optional[str] = Query(default=None),
    end: Optional[str] = Query(default=None),
):
    cleaned = str(code).strip()
    if not cleaned.isdigit() or len(cleaned) > 6:
        raise HTTPException(status_code=400, detail="股票代码格式不正确")
    return score_history(cleaned, start=start, end=end)


@router.get("/progress")
def research_progress(id: str = ""):
    """等待时读取这次提问真正走到的步骤。没有记录就返回空。"""
    if not _progress_id_ok(id):
        return {"step": ""}
    return {"step": read_progress(id)}


def _progress_id_ok(value: str) -> bool:
    return bool(value) and len(value) <= 80 and all(
        character.isalnum() or character in "-_" for character in value
    )


@router.post("/research")
def research_stocks(request: ResearchRequest):
    progress_id = request.progress_id if _progress_id_ok(request.progress_id) else ""
    return run_pipeline(
        query=request.query,
        as_of=str(request.as_of) if request.as_of else None,
        top_n=request.top_n,
        progress_id=progress_id,
    )


def _single_stock_report(request: StockQueryRequest):
    """个股查询和个股报告使用同一份结果。分数只来自行情。"""
    run_id = create_run_id()
    result = run_stock_report(
        stock=request.stock,
        as_of=str(request.as_of) if request.as_of else None,
        explain=request.explain,
    )
    result["run_id"] = run_id
    result["explain_requested"] = request.explain
    save_run(run_id=run_id, result=result)
    return result


@router.post("/query")
def query_single_stock(request: StockQueryRequest):
    return _single_stock_report(request)


@router.post("/report")
def report_single_stock(request: StockQueryRequest):
    return _single_stock_report(request)


@router.post("/fundamentals")
def query_stock_fundamentals(request: FundamentalRequest):
    run_id = create_run_id()
    result = query_fundamentals(
        stock=request.stock,
        as_of=str(request.as_of) if request.as_of else None,
    )
    result["run_id"] = run_id
    result["task_type"] = "fundamental"
    save_run(run_id=run_id, result=result)
    return result


@router.post("/event-research")
def research_stock_events(request: EventResearchRequest):
    run_id = create_run_id()
    try:
        result = run_event_research(
            stock_code=request.stock,
            start_date=str(request.start_date) if request.start_date else None,
            end_date=str(request.end_date) if request.end_date else None,
            use_model=request.use_model,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    result["run_id"] = run_id
    save_run(run_id=run_id, result=result)
    return result

@router.get("/run")
def run_stock_agent():
    return run_pipeline(
        query="筛选短线候选股票",
        top_n=10
    )

@router.get("/runs/{run_id}")
def get_run(run_id: str):
    try:
        return load_run(run_id)
    except FileNotFoundError:
        raise HTTPException(
            status_code=404,
            detail="run not found"
        )
