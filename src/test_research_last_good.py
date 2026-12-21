import sys
import tempfile
from pathlib import Path


BASE_DIR = Path(__file__).resolve().parents[1]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from services.event_classification_service import build_evidence
from services.event_research_service import _enrich_material_announcements
from services.research_collection_service import collect_research_sources
from services.filing_coverage import coverage_gap
from services.research_last_good import (
    remember_announcements,
    restore_announcements,
    reuse_missing_semiannual,
)
import services.research_collection_service as collection


def main():
    collected = {"sources": {"announcements": {
        "status": "completed",
        "records": [{
            "title": "减持股份结果",
            "source_url": "http://example.test/a",
            "published_at": "2026-10-10",
            "source_level": 1,
            "source_name": "巨潮资讯",
        }],
    }}}
    evidence = [{
        "source_url": "http://example.test/a",
        "facts": {"key_figures": "徐缓持有59,135,019股，占总股本9.16%。"},
    }]
    with tempfile.TemporaryDirectory() as directory:
        folder = Path(directory)
        remember_announcements("603936", collected, evidence, directory=folder)
        failed = {"sources": {"announcements": {"status": "timeout", "records": []}}}
        assert restore_announcements(failed, "603936", directory=folder)
        record = failed["sources"]["announcements"]["records"][0]
        assert record["key_figures"] == "徐缓持有59,135,019股，占总股本9.16%。"
        assert record["reused"] is True
        assert failed["sources"]["announcements"]["status"] == "partial"
        rebuilt = build_evidence(failed["sources"])

        def fail_download(url):
            raise AssertionError(url)

        import services.event_research_service as events
        events.resolve_cninfo_pdf = fail_download
        _enrich_material_announcements(rebuilt)
        assert rebuilt[0]["facts"]["key_figures"].startswith("徐缓持有59,135,019股")

    calls = {"n": 0}

    def flaky(code, start, end, **kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            return {"status": "timeout", "records": []}
        return {"status": "completed", "records": [{
            "title": "测试公告",
            "source_url": "http://example.test/b",
            "published_at": "2026-10-01",
            "source_level": 1,
            "source_name": "巨潮资讯",
        }]}

    saved = []
    original_fetch = collection.fetch_announcements
    original_save = collection.save_cache
    collection.fetch_announcements = flaky
    collection.save_cache = lambda key, payload: saved.append(payload)
    try:
        result = collect_research_sources(
            "000001", scopes=["announcements"], use_cache=False,
        )
    finally:
        collection.fetch_announcements = original_fetch
        collection.save_cache = original_save
    assert calls["n"] == 2, calls
    assert result["sources"]["announcements"]["retried"] is True
    assert result["sources"]["announcements"]["status"] == "completed"
    assert saved == []

    def always_timeout(code, start, end, **kwargs):
        return {"status": "timeout", "records": []}

    saved.clear()
    collection.fetch_announcements = always_timeout
    collection.save_cache = lambda key, payload: saved.append(payload)
    try:
        result = collect_research_sources(
            "000001", scopes=["announcements"], use_cache=True,
        )
    finally:
        collection.fetch_announcements = original_fetch
        collection.save_cache = original_save
    assert result["sources"]["announcements"]["retried"] is True
    assert saved == []
    print("通过：公告超时重试一次，仍失败则不写入6小时缓存")
    print("通过：失败时沿用上次成功公告和已提取数字，不再下载正文")

    prior = {"sources": {"announcements": {
        "status": "completed",
        "records": [{
            "title": "2026年半年度报告",
            "source_url": "http://example.test/semi",
            "published_at": "2026-08-25",
            "source_level": 1,
            "source_name": "巨潮资讯",
        }, {
            "title": "减持股份结果",
            "source_url": "http://example.test/a",
            "published_at": "2026-10-10",
            "source_level": 1,
            "source_name": "巨潮资讯",
        }],
    }}}
    prior_evidence = [{
        "source_url": "http://example.test/semi",
        "facts": {"key_figures": "前五名客户销售额91,783.64万元"},
    }]
    with tempfile.TemporaryDirectory() as directory:
        folder = Path(directory)
        remember_announcements("603936", prior, prior_evidence, directory=folder)
        current = {"sources": {"announcements": {
            "status": "completed",
            "records": [{
                "title": "减持股份结果",
                "source_url": "http://example.test/a",
                "published_at": "2026-10-10",
            }],
        }}}
        note = reuse_missing_semiannual(current, "603936", directory=folder)
        records = current["sources"]["announcements"]["records"]
        assert len(records) == 2
        semi = records[1]
        assert semi["title"] == "2026年半年度报告"
        assert semi["basis_role"] == "semiannual"
        assert semi["key_figures"] == "前五名客户销售额91,783.64万元"
        assert semi["reused"] is True
        assert note and "沿用" in note and "未返回" in note
        assert "半年度" not in coverage_gap(records, "completed")
        assert reuse_missing_semiannual(current, "603936", directory=folder) is None
        assert current["sources"]["announcements"]["status"] == "completed"

        import services.event_research_service as events
        events.resolve_cninfo_pdf = lambda url: (_ for _ in ()).throw(AssertionError(url))
        evidence = build_evidence(current["sources"])
        events._enrich_basis_filings(evidence)
        semi_evidence = [
            item for item in evidence
            if (item.get("facts") or {}).get("basis_role") == "semiannual"
        ]
        assert len(semi_evidence) == 1
        assert semi_evidence[0]["facts"]["key_figures"] == "前五名客户销售额91,783.64万元"

        bare = {"sources": {"announcements": {
            "status": "completed",
            "records": [{"title": "减持股份结果", "source_url": "http://example.test/a"}],
        }}}
        saved = json_load(folder, "603936")
        for record in saved["records"]:
            record.pop("key_figures", None)
        (folder / "603936.json").write_text(
            __import__("json").dumps(saved, ensure_ascii=False), encoding="utf-8",
        )
        assert reuse_missing_semiannual(bare, "603936", directory=folder) is None
        assert len(bare["sources"]["announcements"]["records"]) == 1
    print("通过：近90日公告成功但半年报未返回时，沿用上次摘录且不再下载")


def json_load(folder: Path, code: str):
    import json
    return json.loads((folder / f"{code}.json").read_text(encoding="utf-8"))


if __name__ == "__main__":
    main()
