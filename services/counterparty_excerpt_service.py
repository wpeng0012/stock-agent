"""把客户和供应商原文整理成带报告名、页码和链接的摘录。"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Dict, List, Optional

from pypdf import PdfReader

from services.filing_excerpt_cache import MISS, load_excerpt, remember_excerpt
from tools.document_tools import (
    _COUNTERPARTY_MARKERS,
    resolve_cninfo_pdf,
    temporary_pdf,
)


STATUS_MISSING = "未取得文件"
STATUS_EMPTY = "已读但未找到段落"
STATUS_FOUND = "已找到披露"


def excerpt_from_pdf(pdf_path: Path, report_name: str, source_url: str) -> Dict[str, Any]:
    reader = PdfReader(str(pdf_path))
    pages = [(page.extract_text() or "") for page in reader.pages]
    return excerpt_from_pages(pages, report_name, source_url)


def excerpt_from_pages(
    pages: List[str],
    report_name: str,
    source_url: str,
) -> Dict[str, Any]:
    quotes = []
    for index, text in enumerate(pages):
        for item in quotes_from_page(text or ""):
            quotes.append({
                "text": item,
                "page": index + 1,
                "report_name": report_name,
                "source_url": source_url,
            })
    if quotes:
        return {"status": STATUS_FOUND, "quotes": quotes, "message": None}
    return {"status": STATUS_EMPTY, "quotes": [], "message": MISS}


def quotes_from_page(text: str, max_quotes: int = 4) -> List[str]:
    raw = text or ""
    sentences = [part.strip() for part in re.split(r"(?<=[。；;])", raw) if part.strip()]
    picked = []
    header = _table_header(raw)
    for sentence in sentences:
        compact = re.sub(r"\s+", "", sentence)
        if not any(marker in compact for marker in _COUNTERPARTY_MARKERS):
            continue
        if "目录" in compact and "销售额" not in compact and "采购额" not in compact:
            continue
        line = sentence if sentence.endswith(("。", "；", ";")) else sentence + "。"
        if header and header not in line:
            line = f"{header} {line}"
        picked.append(line)
        if len(picked) >= max_quotes:
            break
    if not picked and header:
        rows = [line.strip() for line in raw.splitlines() if line.strip()]
        body = [line for line in rows if any(marker in line for marker in ("客户", "供应商", "销售额", "采购额"))]
        if body:
            picked.append(" | ".join([header] + body[:6]))
    return picked


def collect_counterparty_excerpts(
    filings: List[Dict[str, Any]],
    reader=None,
    cache_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    if not filings:
        return {"status": STATUS_MISSING, "files": [], "quotes": [], "message": STATUS_MISSING}
    files = []
    quotes = []
    for filing in filings:
        url = filing.get("source_url")
        title = filing.get("title") or filing.get("report_name") or "未命名报告"
        if not url:
            files.append({"title": title, "status": STATUS_MISSING, "source_url": None})
            continue
        cached = load_excerpt(url, cache_dir)
        if cached and cached.get("key_figures"):
            item = {
                "title": title,
                "status": STATUS_FOUND,
                "source_url": url,
                "quotes": [{"text": cached["key_figures"], "page": None, "report_name": title, "source_url": url}],
            }
            files.append(item)
            quotes.extend(item["quotes"])
            continue
        if cached and cached.get("document_error") == MISS:
            files.append({"title": title, "status": STATUS_EMPTY, "source_url": url, "quotes": []})
            continue
        try:
            pages = (reader or _read_pages)(url)
        except Exception:
            files.append({"title": title, "status": STATUS_MISSING, "source_url": url, "quotes": []})
            continue
        extracted = excerpt_from_pages(pages, title, url)
        files.append({"title": title, "status": extracted["status"], "source_url": url, "quotes": extracted["quotes"]})
        quotes.extend(extracted["quotes"])
        try:
            if extracted["quotes"]:
                remember_excerpt(url, key_figures="。".join(item["text"] for item in extracted["quotes"]), directory=cache_dir)
            else:
                remember_excerpt(url, document_error=MISS, directory=cache_dir)
        except OSError:
            pass
    if quotes:
        status = STATUS_FOUND
    elif any(item["status"] == STATUS_EMPTY for item in files):
        status = STATUS_EMPTY
    else:
        status = STATUS_MISSING
    return {"status": status, "files": files, "quotes": quotes, "message": None if quotes else status}


def _table_header(text: str) -> str:
    for line in (text or "").splitlines():
        compact = re.sub(r"\s+", "", line)
        if "客户名称" in compact or "供应商名称" in compact or ("序号" in compact and ("销售额" in compact or "采购额" in compact)):
            return line.strip()
    return ""


def _read_pages(url: str) -> List[str]:
    pdf_url = url if str(url).lower().endswith(".pdf") else resolve_cninfo_pdf(url, timeout_seconds=25)
    with temporary_pdf(pdf_url, timeout_seconds=60, max_bytes=40 * 1024 * 1024) as path:
        reader = PdfReader(str(path))
        return [(page.extract_text() or "") for page in reader.pages]
