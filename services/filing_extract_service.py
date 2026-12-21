"""读取已匹配正式报告 PDF，核对营业收入和归母净利润。"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional

from pypdf import PdfReader

from services.disclosure_service import list_disclosures
from services.research_store import DB_FILE, connect, initialize, rows
from tools.document_tools import resolve_cninfo_pdf, temporary_pdf
from tools.filing_figures import extract_figures_from_pages


PDF_MAX_BYTES = 40 * 1024 * 1024
SKIP_TITLE_WORDS = ("监事会", "意见", "摘要", "英文版", "说明会", "更正公告")


def extract_filing_figures(
    codes: Iterable[str],
    db_file: Path = DB_FILE,
    resolver: Optional[Callable[[str], str]] = None,
    reader: Optional[Callable[[str], Dict[str, Any]]] = None,
    report_period: Optional[str] = None,
    source_url: Optional[str] = None,
) -> Dict[str, Any]:
    """只处理已经匹配到的正式报告。失败原因按原文下载、扫描件、列错位分开记。"""
    initialize(db_file)
    resolve = resolver or (lambda url: resolve_cninfo_pdf(url, timeout_seconds=25))
    read_pdf = reader or _read_pdf_pages
    attempts = []
    missing = []
    for raw in codes:
        code = str(raw).zfill(6)
        filings = [item for item in list_disclosures(code, db_file) if _usable(item)]
        missing.extend(_missing_annuals(code, filings))
        for filing in filings:
            if report_period and filing.get("report_period") != report_period:
                continue
            if source_url and filing.get("source_url") != source_url:
                continue
            attempts.append(_extract_one(code, filing, db_file, resolve, read_pdf))
    confirmed = sum(int(item.get("confirmed_count") or 0) for item in attempts)
    failures = [
        {
            "code": item["code"],
            "report_period": item["report_period"],
            "title": item.get("title"),
            "reason": item.get("failure_reason"),
        }
        for item in attempts
        if item.get("status") == "failed"
    ]
    return {
        "codes": [str(code).zfill(6) for code in codes],
        "pdf_attempted": len(attempts),
        "pdf_confirmed": sum(1 for item in attempts if item.get("status") in {"confirmed", "partial"}),
        "indicators_confirmed": confirmed,
        "failures": failures,
        "missing_reports": missing,
        "attempts": attempts,
    }


def list_figures(code: str, db_file: Path = DB_FILE) -> List[Dict[str, Any]]:
    initialize(db_file)
    connection = connect(db_file)
    try:
        return rows(
            connection,
            """
            SELECT * FROM filing_figure
            WHERE code = ?
            ORDER BY report_period, published_at, metric, column_name
            """,
            (str(code).zfill(6),),
        )
    finally:
        connection.close()


def list_read_attempts(codes: Iterable[str], db_file: Path = DB_FILE) -> List[Dict[str, Any]]:
    initialize(db_file)
    connection = connect(db_file)
    found = []
    try:
        for raw in codes:
            found.extend(rows(
                connection,
                """
                SELECT * FROM filing_read_attempt
                WHERE code = ?
                ORDER BY report_period, published_at
                """,
                (str(raw).zfill(6),),
            ))
    finally:
        connection.close()
    return found


def attach_figures(filings: List[Dict[str, Any]], db_file: Path = DB_FILE) -> List[Dict[str, Any]]:
    if not filings:
        return filings
    code = str(filings[0].get("code") or "").zfill(6)
    grouped: Dict[str, List[Dict[str, Any]]] = {}
    for item in list_figures(code, db_file):
        grouped.setdefault(item["source_url"], []).append(item)
    attached = []
    for filing in filings:
        item = dict(filing)
        item["figures"] = grouped.get(item.get("source_url"), [])
        attached.append(item)
    return attached


def _extract_one(code, filing, db_file, resolve, read_pdf) -> Dict[str, Any]:
    record = {
        "code": code,
        "report_period": filing["report_period"],
        "source_url": filing["source_url"],
        "title": filing.get("title"),
        "published_at": filing.get("published_at"),
        "version_kind": filing.get("version_kind"),
        "pdf_url": None,
        "status": "failed",
        "failure_reason": None,
        "pages": None,
        "bytes": None,
        "confirmed_count": 0,
        "figures": [],
    }
    try:
        pdf_url = filing["source_url"] if str(filing["source_url"]).lower().endswith(".pdf") else resolve(filing["source_url"])
        record["pdf_url"] = pdf_url
        payload = read_pdf(pdf_url)
    except Exception as exc:
        record["failure_reason"] = f"原文下载失败：{type(exc).__name__}: {exc}"
        _save_attempt(record, db_file)
        return record
    record["pages"] = payload.get("pages")
    record["bytes"] = payload.get("bytes")
    extracted = extract_figures_from_pages(
        payload.get("texts") or [],
        filing.get("report_type") or "annual",
        filing["report_period"],
    )
    record["status"] = extracted["status"]
    record["failure_reason"] = extracted.get("failure_reason")
    record["confirmed_count"] = extracted.get("confirmed_count") or 0
    record["figures"] = extracted.get("figures") or []
    if record["figures"]:
        _save_figures(code, filing, pdf_url, record["figures"], db_file)
        _update_filing_numbers(code, filing, record["figures"], db_file)
    else:
        _clear_figures(code, filing, db_file)
    _save_attempt(record, db_file)
    return record


def _read_pdf_pages(pdf_url: str) -> Dict[str, Any]:
    with temporary_pdf(pdf_url, timeout_seconds=90, max_bytes=PDF_MAX_BYTES) as path:
        reader = PdfReader(str(path))
        texts = [(page.extract_text() or "") for page in reader.pages]
        return {"texts": texts, "pages": len(reader.pages), "bytes": path.stat().st_size}


def _clear_figures(code, filing, db_file) -> None:
    connection = connect(db_file)
    try:
        connection.execute(
            "DELETE FROM filing_figure WHERE code = ? AND report_period = ? AND source_url = ?",
            (code, filing["report_period"], filing["source_url"]),
        )
        connection.execute(
            """
            UPDATE filing_disclosure
            SET revenue = NULL, net_profit = NULL
            WHERE code = ? AND report_period = ? AND source_url = ?
            """,
            (code, filing["report_period"], filing["source_url"]),
        )
        connection.commit()
    finally:
        connection.close()


def _save_figures(code, filing, pdf_url, figures, db_file) -> None:
    connection = connect(db_file)
    now = datetime.now().isoformat(timespec="seconds")
    try:
        connection.execute(
            "DELETE FROM filing_figure WHERE code = ? AND report_period = ? AND source_url = ?",
            (code, filing["report_period"], filing["source_url"]),
        )
        for item in figures:
            connection.execute(
                """
                INSERT INTO filing_figure (
                    code, report_period, source_url, metric, column_name, indicator_name,
                    unit, raw_value, yuan_value, pdf_page, evidence_pages, pdf_url, version_kind, title,
                    published_at, extracted_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    code, filing["report_period"], filing["source_url"], item["metric"],
                    item["column_name"], item["indicator_name"], item["unit"], item["raw_value"],
                    item.get("yuan_value"), item.get("pdf_page"),
                    item.get("evidence_pages") or (str(item.get("pdf_page")) if item.get("pdf_page") else None),
                    pdf_url, filing.get("version_kind"),
                    filing.get("title"), filing.get("published_at"), now,
                ),
            )
        connection.commit()
    finally:
        connection.close()


def _update_filing_numbers(code, filing, figures, db_file) -> None:
    revenue = _period_value(figures, "revenue", filing.get("report_type"))
    profit = _period_value(figures, "net_profit", filing.get("report_type"))
    connection = connect(db_file)
    try:
        connection.execute(
            """
            UPDATE filing_disclosure
            SET revenue = COALESCE(?, revenue), net_profit = COALESCE(?, net_profit)
            WHERE code = ? AND report_period = ? AND source_url = ?
            """,
            (revenue, profit, code, filing["report_period"], filing["source_url"]),
        )
        connection.commit()
    finally:
        connection.close()


def _period_value(figures, metric, report_type) -> Optional[float]:
    chosen = [item for item in figures if item["metric"] == metric]
    if not chosen:
        return None
    if report_type == "annual":
        return chosen[0].get("yuan_value")
    ytd = [item for item in chosen if item["column_name"] == "年初至报告期末"]
    return (ytd[0] if ytd else chosen[0]).get("yuan_value")


def _save_attempt(record: Dict[str, Any], db_file: Path) -> None:
    connection = connect(db_file)
    try:
        connection.execute(
            """
            INSERT INTO filing_read_attempt (
                code, report_period, source_url, title, published_at, version_kind, pdf_url,
                status, failure_reason, pages, bytes, confirmed_count, attempted_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(code, report_period, source_url) DO UPDATE SET
                title = excluded.title,
                published_at = excluded.published_at,
                version_kind = excluded.version_kind,
                pdf_url = excluded.pdf_url,
                status = excluded.status,
                failure_reason = excluded.failure_reason,
                pages = excluded.pages,
                bytes = excluded.bytes,
                confirmed_count = excluded.confirmed_count,
                attempted_at = excluded.attempted_at
            """,
            (
                record["code"], record["report_period"], record["source_url"], record.get("title"),
                record.get("published_at"), record.get("version_kind"), record.get("pdf_url"),
                record["status"], record.get("failure_reason"), record.get("pages"),
                record.get("bytes"), record.get("confirmed_count") or 0,
                datetime.now().isoformat(timespec="seconds"),
            ),
        )
        connection.commit()
    finally:
        connection.close()


def _usable(filing: Dict[str, Any]) -> bool:
    title = str(filing.get("title") or "")
    return bool(filing.get("source_url")) and not any(word in title for word in SKIP_TITLE_WORDS)


def _missing_annuals(code: str, filings: List[Dict[str, Any]]) -> List[Dict[str, str]]:
    have = {item["report_period"] for item in filings if item.get("report_type") == "annual"}
    missing = []
    for period in ("2023-12-31", "2024-12-31", "2025-12-31"):
        if period not in have:
            missing.append({
                "code": code,
                "report_period": period,
                "reason": "未找到对应公告",
            })
    return missing
