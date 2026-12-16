import sys
from pathlib import Path


BASE_DIR = Path(__file__).resolve().parents[1]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from agent.stock_report import append_material_gaps, build_alignment_summary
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
    gapped = build_alignment_summary(
        {"score": 90, "data_as_of": "2026-12-10", "score_breakdown": {"amount": 30, "turnover": 30, "trend": 30}},
        {"status": "completed", "report": {"data_gaps": [
            "investor_qa: 当前上证e互动接口会全量翻页，V0.3暂不调用",
            "events: timeout",
            "近90日公告已收。未收到最近一份年度报告、最近一份半年度报告、招股说明书。未收到不是文件里没有。",
        ]}},
        {"status": "completed"},
    )
    gap_text = " ".join(gapped["lines"])
    assert "上证e互动不调用，董秘问答未采集" in gap_text
    assert "events: timeout" in gap_text
    assert "未收到最近一份年度报告" in gap_text
    assert "未收到不是文件里没有" in gap_text
    gap_line = next(line for line in gapped["lines"] if line.startswith("材料缺口："))
    attached = append_material_gaps("总分 90/100。", [{
        "tool": "query_stock",
        "result": {"alignment": {"lines": gapped["lines"]}},
    }])
    assert attached.endswith(gap_line)
    assert append_material_gaps(gap_line, [{
        "tool": "query_stock",
        "result": {"alignment": {"lines": [gap_line]}},
    }]) == gap_line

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
