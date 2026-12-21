import sys
import tempfile
from pathlib import Path


BASE_DIR = Path(__file__).resolve().parents[1]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from services.announcement_timeline_service import ingest_announcements, list_timeline
from services.research_store import initialize


def main():
    with tempfile.TemporaryDirectory() as directory:
        db_file = Path(directory) / "research.sqlite3"
        initialize(db_file)
        records = [
            {
                "title": "关于回购公司股份的预案",
                "published_at": "2026-12-01",
                "source_url": "http://example/plan",
            },
            {
                "title": "关于回购公司股份的进展 1000万元 20万股",
                "published_at": "2026-12-10",
                "source_url": "http://example/impl",
            },
            {
                "title": "关于回购公司股份实施完成的公告",
                "published_at": "2026-12-18",
                "source_url": "http://example/result",
            },
            {
                "title": "关于回购公司股份实施完成的公告",
                "published_at": "2026-12-18",
                "source_url": "http://example/result",
            },
            {
                "title": "2025年年度报告",
                "published_at": "2026-12-20",
                "source_url": "http://example/annual",
            },
        ]
        saved = ingest_announcements("000566", records, db_file)
        assert len(saved) == 4
        mid = list_timeline("000566", as_of="2026-12-10", db_file=db_file)
        assert [item["stage"] for item in mid["events"]] == ["plan", "implement"]
        assert mid["events"][1]["amount_text"] == "1000万元"
        assert mid["events"][1]["quantity_text"] == "20万股"
        later = list_timeline("000566", as_of="2026-12-18", db_file=db_file)
        assert [item["stage"] for item in later["events"]] == ["plan", "implement", "result"]
        assert all(item["published_at"] <= "2026-12-18" for item in later["events"])
        urls = [item["source_url"] for item in later["events"]]
        assert urls.count("http://example/result") == 1
        empty_amount = later["events"][0]
        assert empty_amount["amount_text"] is None
    print("通过：时间轴区分计划实施结果，重复公告去重，历史日期过滤")


if __name__ == "__main__":
    main()
