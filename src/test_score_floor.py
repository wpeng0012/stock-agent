import copy
import sys
import tempfile
from pathlib import Path

import pandas as pd


BASE_DIR = Path(__file__).resolve().parents[1]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from tools.score_history import (
    append_score_history,
    history_slice_from_query,
    requested_min_score,
    take_history_slice,
)
from tools.screening_tools import (
    append_score_roster,
    score_floor_from_query,
    screen_candidates,
)


def _row(code, ratio, close):
    return {
        "date": "2026-12-09",
        "code": code,
        "name": f"股票{code}",
        "close": close,
        "amount_ratio_1d": ratio,
        "turnover_ma5": 0.05,
        "MA10": 11.0,
        "MA20": 10.0,
    }


def main():
    assert score_floor_from_query("筛选90分以上的股票") == 90
    assert score_floor_from_query("全市场90分的股票") == 90
    assert score_floor_from_query("今天有哪些短线候选") is None

    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "factors.csv"
        pd.DataFrame([
            _row("000001", 1.8, 12),
            _row("000002", 1.3, 12),
            _row("000003", 0.8, 12),
            _row("000004", 1.8, 9),
        ]).to_csv(path, index=False)
        history = Path(directory) / "history"
        limited = screen_candidates(top_n=1, factor_file=path, history_dir=history)
        assert len(limited["stocks"]) == 1
        assert limited["min_score"] is None
        assert not history.exists()
        full = screen_candidates(top_n=1, min_score=90, factor_file=path, history_dir=history)
        assert [item["code"] for item in full["stocks"]] == ["000001", "000002"]
        assert full["matched_count"] == 2
        assert all(item["score"] >= 90 for item in full["stocks"])
        assert "000003" not in [item["code"] for item in full["stocks"]]
        assert full["history"]["previous_as_of"] is None
        next_day = pd.DataFrame([
            _row("000001", 1.8, 12),
            _row("000003", 1.8, 12),
            _row("000004", 1.8, 9),
        ])
        next_day["date"] = "2026-12-10"
        next_path = Path(directory) / "next.csv"
        next_day.to_csv(next_path, index=False)
        later = screen_candidates(
            as_of="2026-12-10", top_n=1, min_score=90,
            factor_file=next_path, history_dir=history,
        )
        assert later["history"]["previous_as_of"] == "2026-12-09"
        assert later["history"]["previous_count"] == 2
        assert later["history"]["still_count"] == 1
        assert [item["code"] for item in later["history"]["entered"]] == ["000003"]
        assert [item["code"] for item in later["history"]["left"]] == ["000002"]
        compared = append_score_history("名单如下。", [{
            "tool": "screen_stocks",
            "result": later,
        }])
        assert "相较2026-12-09的2只" in compared
        assert "新进入1只" in compared
        assert "离开1只" in compared
        assert "000003" not in compared
        assert "000002" not in compared
        entered = take_history_slice(copy.deepcopy(later), "entered")
        left = take_history_slice(copy.deepcopy(later), "left")
        stayed = take_history_slice(copy.deepcopy(later), "still")
        assert [item["code"] for item in entered["stocks"]] == ["000003"]
        assert [item["code"] for item in left["stocks"]] == ["000002"]
        assert [item["code"] for item in stayed["stocks"]] == ["000001"]
        assert "entered" not in entered["history"]
        left_text = append_score_roster("只问离开。", [{
            "tool": "screen_stocks",
            "result": left,
        }])
        assert "000002" in left_text
        assert "000003" not in left_text
        assert "离开90分" in left_text
        assert history_slice_from_query("离开90分的股票") == "left"
        assert history_slice_from_query("新进入90分的股票") == "entered"
        assert history_slice_from_query("仍在90分以上的股票") == "still"
        assert history_slice_from_query("全市场90分以上的股票") is None
        assert requested_min_score("离开90分的股票", score_floor_from_query) == 90
        missing = take_history_slice(copy.deepcopy(full), "left")
        assert missing["stocks"] == []
        assert "无法对照" in missing["message"]

    summary = append_score_roster("只写了前几名。", [{
        "tool": "screen_stocks",
        "result": full,
    }])
    assert "000001" in summary and "000002" in summary
    assert "共2只" in summary
    print("通过：分数线返回全部达标股票，不受前N名限制")


if __name__ == "__main__":
    main()
