import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path


BASE_DIR = Path(__file__).resolve().parents[1]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from services.event_research_service import _enrich_basis_filings
from services.filing_excerpt_cache import MISS
import services.event_research_service as events


def _item(url="http://example.test/annual"):
    return {
        "source_url": url,
        "title": "2025年年度报告",
        "facts": {"basis_role": "annual"},
    }


@contextmanager
def _pdf(*args, **kwargs):
    yield Path("unused.pdf")


def main():
    with tempfile.TemporaryDirectory() as directory:
        folder = Path(directory)
        downloads = {"n": 0}

        def resolve(url):
            downloads["n"] += 1
            return "https://example.test/file.pdf"

        def quotes(path, report_name, source_url):
            return {
                "status": "已找到披露",
                "quotes": [{
                    "text": "前五名客户销售额91,783.64万元。",
                    "page": 23,
                    "report_name": report_name,
                    "source_url": source_url,
                }],
            }

        events.resolve_cninfo_pdf = resolve
        events.temporary_pdf = _pdf
        events.excerpt_from_pdf = quotes
        first = _item()
        _enrich_basis_filings([first], directory=folder)
        assert downloads["n"] == 1
        assert first["facts"]["key_figures"] == "前五名客户销售额91,783.64万元。"
        assert first["facts"]["page"] == 23
        assert first["facts"]["excerpt_status"] == "已找到披露"

        def fail(url):
            raise AssertionError(url)

        events.resolve_cninfo_pdf = fail
        second = _item()
        _enrich_basis_filings([second], directory=folder)
        assert second["facts"]["key_figures"] == first["facts"]["key_figures"]
        assert "document_error" not in second["facts"]

    with tempfile.TemporaryDirectory() as directory:
        folder = Path(directory)
        downloads = {"n": 0}

        def resolve(url):
            downloads["n"] += 1
            return "https://example.test/file.pdf"

        events.resolve_cninfo_pdf = resolve
        events.temporary_pdf = _pdf
        events.excerpt_from_pdf = lambda path, report_name, source_url: {"status": "已读但未找到段落", "quotes": []}
        missed = _item("http://example.test/empty")
        _enrich_basis_filings([missed], directory=folder)
        assert missed["facts"]["document_error"] == MISS
        events.resolve_cninfo_pdf = fail
        again = _item("http://example.test/empty")
        _enrich_basis_filings([again], directory=folder)
        assert again["facts"]["document_error"] == MISS
        assert downloads["n"] == 1

    with tempfile.TemporaryDirectory() as directory:
        folder = Path(directory)
        downloads = {"n": 0}

        def resolve(url):
            downloads["n"] += 1
            raise TimeoutError("timeout")

        events.resolve_cninfo_pdf = resolve
        broken = _item("http://example.test/down")
        _enrich_basis_filings([broken], directory=folder)
        assert broken["facts"]["document_error"].startswith("TimeoutError")
        _enrich_basis_filings([_item("http://example.test/down")], directory=folder)
        assert downloads["n"] == 2

    print("通过：同一公告地址的摘录和未找到结果不再下载，下载失败仍会再试")


if __name__ == "__main__":
    main()
