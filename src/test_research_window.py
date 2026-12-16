import sys
from datetime import date
from pathlib import Path


BASE_DIR = Path(__file__).resolve().parents[1]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from services.research_collection_service import (
    RESEARCH_LOOKBACK_DAYS,
    default_research_start,
)
import services.event_research_service as events


def main():
    end = "2026-12-11"
    start = default_research_start(end)
    assert RESEARCH_LOOKBACK_DAYS == 89
    assert (date.fromisoformat(end) - date.fromisoformat(start)).days == 89

    captured = {}

    def fake_collect(code, name, start_date, end_date, *args, **kwargs):
        captured["code"] = code
        captured["start"] = start_date
        captured["end"] = end_date
        raise RuntimeError("stop-after-window")

    original_collect = events.collect_research_sources
    original_resolve = events.resolve_stock
    events.collect_research_sources = fake_collect
    events.resolve_stock = lambda stock: {
        "status": "matched",
        "code": "603936",
        "name": "博敏电子",
    }
    try:
        try:
            events.run_event_research("603936", end_date=end)
        except RuntimeError as exc:
            assert str(exc) == "stop-after-window"
        else:
            raise AssertionError("研究工具应在确定日期后进入采集")
    finally:
        events.collect_research_sources = original_collect
        events.resolve_stock = original_resolve

    assert captured["code"] == "603936"
    assert captured["end"] == end
    assert (date.fromisoformat(captured["end"]) - date.fromisoformat(captured["start"])).days == 89
    print("通过：不写日期时研究窗口是截止日前89天")


if __name__ == "__main__":
    main()
