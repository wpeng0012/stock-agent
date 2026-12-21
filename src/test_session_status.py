import sys
from datetime import datetime
from pathlib import Path


BASE_DIR = Path(__file__).resolve().parents[1]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from services.session_status import describe_session, latest_factor_date


def main():
    before_close = describe_session(datetime(2026, 12, 17, 13, 46), "2026-12-16", False)
    assert before_close["state"] == "previous"
    assert before_close["expected_session"] == "2026-12-16"
    assert "今日尚未收盘，页面用的是上一个完整交易日。" in before_close["headline"]

    waiting = describe_session(datetime(2026, 10, 8, 15, 10), "2026-09-30", False)
    assert waiting["expected_session"] == "2026-10-08"
    assert waiting["state"] == "waiting"
    assert "15:20 更新尚未开始" in waiting["headline"]

    running = describe_session(datetime(2026, 10, 8, 15, 25), "2026-09-30", True)
    assert running["state"] == "running"
    assert "正在写入" in running["headline"]

    late = describe_session(datetime(2026, 10, 8, 16, 0), "2026-09-30", False)
    assert late["state"] == "late"
    assert "最近完整交易日是 2026-10-08，15:20 更新尚未完成。" in late["headline"]

    current = describe_session(datetime(2026, 10, 8, 16, 0), "2026-10-08", False)
    assert current["state"] == "current"
    assert "这是最近一个完整交易日的收盘。" in current["headline"]

    holiday = describe_session(datetime(2026, 10, 1, 11, 0), "2026-09-30", False)
    assert holiday["state"] == "previous"
    assert "今天不是交易日" in holiday["headline"]

    missing = describe_session(datetime(2026, 12, 17, 13, 46), None, False)
    assert missing["state"] == "no_data"
    assert missing["data_as_of"] is None

    unchecked = describe_session(datetime(2026, 10, 8, 16, 0), "2026-10-08", False)
    assert unchecked["state"] == "current"
    assert "覆盖率尚未核查" in unchecked["headline"]

    partial = describe_session(
        datetime(2026, 12, 21, 10, 30),
        "2026-12-18",
        False,
        {
            "data_as_of": "2026-12-18",
            "complete_for_expected_session": False,
            "coverage_ratio": 0.98,
            "latest_price_count": 5100,
            "price_codes": 5185,
            "stale_price_count": 85,
            "eligible_latest": 5000,
        },
    )
    assert partial["state"] == "partial"
    assert "不能当成全部更新成功" in partial["headline"]

    with_dates = BASE_DIR / "output" / "_session_tail_test.csv"
    try:
        with_dates.write_text("date,code\n2026-12-15,000001\n2026-12-16,000001\n", encoding="utf-8")
        assert latest_factor_date(with_dates) == "2026-12-16"
    finally:
        with_dates.unlink(missing_ok=True)

    print("通过：页头能区分尚未收盘、等待 15:20、正在写入和更新未完成")


if __name__ == "__main__":
    main()
