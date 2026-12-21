"""按公告地址记住年报、半年报和招股说明书的摘录。

没找到客户或供应商段落也记住，下次不再下载。
抽取规则以后变了，仍用这里的旧摘录，直到目录被清掉。
下载失败不写入。
"""
import hashlib
import json
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Optional


BASE_DIR = Path(__file__).resolve().parents[1]
EXCERPT_DIR = BASE_DIR / "output" / "filing_excerpts"
MISS = "已读正文，未找到客户或供应商段落"


def load_excerpt(source_url: str, directory: Optional[Path] = None) -> Optional[Dict[str, Any]]:
    path = _path(source_url, directory)
    if not path.exists():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if payload.get("schema") not in {1, 2} or payload.get("source_url") != source_url:
        return None
    if payload.get("key_figures") or payload.get("document_error") == MISS:
        return payload
    return None


def remember_excerpt(
    source_url: str,
    key_figures: Optional[str] = None,
    document_error: Optional[str] = None,
    directory: Optional[Path] = None,
    quotes: Optional[list] = None,
) -> None:
    """只记抽到的原文，或明确的未找到。其他错误不记。"""
    if key_figures:
        stored = {"key_figures": key_figures, "document_error": None}
        if quotes:
            stored["quotes"] = quotes
    elif document_error == MISS:
        stored = {"key_figures": None, "document_error": MISS}
    else:
        return
    folder = directory or EXCERPT_DIR
    folder.mkdir(parents=True, exist_ok=True)
    path = _path(source_url, folder)
    payload = {
        "schema": 2 if quotes else 1,
        "source_url": source_url,
        "saved_at": datetime.now().isoformat(timespec="seconds"),
        **stored,
    }
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    temporary.replace(path)


def _path(source_url: str, directory: Optional[Path]) -> Path:
    folder = directory or EXCERPT_DIR
    digest = hashlib.sha256(source_url.encode("utf-8")).hexdigest()
    return folder / f"{digest}.json"
