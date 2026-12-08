import sys
from pathlib import Path


BASE_DIR = Path(__file__).resolve().parents[1]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from agent.stock_report import build_alignment_summary
from tools.explanation_tools import explain_stock_score
from tools.review_tools import review_results
from tools.scoring_tools import score_rule_fields


def main():
    rule = score_rule_fields()
    assert rule["score_max"] == {"amount": 40, "turnover": 30, "trend": 30}
    assert rule["score_total_max"] == 100
    assert "成交额满分40" in rule["score_rule"]
    assert "合计满分100" in rule["score_rule"]

    alignment = build_alignment_summary(
        {
            "score": 80,
            "data_as_of": "2026-12-04",
            "score_breakdown": {"amount": 20, "turnover": 30, "trend": 30},
            "factors": {
                "amount_ratio_1d": 1.11,
                "turnover_ma5": 0.0893,
                "close": 13.01,
                "MA10": 12.70,
                "MA20": 12.60,
            },
        },
        {"status": "partial", "start_date": "2026-09-06", "end_date": "2026-12-04", "evidence": []},
        {"status": "completed", "report_date": "2026-09-30"},
    )
    assert alignment["score_total_max"] == 100
    assert alignment["lines"][0] == (
        "行情截止 2026-12-04，分数 80/100，只来自行情。"
        "成交额 20/40，换手 30/30，趋势 30/30。"
    )

    reasons = " ".join(explain_stock_score({
        "price": 13.01,
        "score": 80,
        "score_breakdown": {"amount": 20, "turnover": 30, "trend": 30},
        "factors": {"amount_ratio_1d": 1.11, "turnover_ma5": 0.0893, "MA10": 12.7, "MA20": 12.6},
    })["reasons"])
    assert "该项满分40" in reasons
    assert "该项满分30" in reasons

    reviewed = review_results(screening={
        "status": "completed",
        "score": 80,
        "score_breakdown": {"amount": 20, "turnover": 30, "trend": 30},
        "score_max": {"amount": 30, "turnover": 30, "trend": 30},
        "score_total_max": 90,
    })
    messages = " ".join(item["message"] for item in reviewed["issues"])
    assert "满分不是成交额40" in messages
    assert "合计满分不是 100" in messages
    print("通过：评分满分固定为40、30、30，合计100")


if __name__ == "__main__":
    main()
