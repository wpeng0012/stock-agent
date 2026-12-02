import sys
from pathlib import Path


BASE_DIR = Path(__file__).resolve().parents[1]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from tools.review_tools import review_results


def _stock(score=100, amount=40, turnover=30, trend=30):
    return {
        "code": "000001",
        "name": "平安银行",
        "score": score,
        "score_breakdown": {
            "amount": amount,
            "turnover": turnover,
            "trend": trend,
        },
    }


def _research(evidence_ids=("E001",), cited=("E001",), status="completed", gaps=None):
    return {
        "status": status,
        "evidence": [{"evidence_id": evidence_id} for evidence_id in evidence_ids],
        "report": {
            "key_events": [{
                "evidence_ids": list(cited),
                "fact": "回购预案",
            }],
            "positive_factors": [],
            "risk_factors": [],
            "data_gaps": gaps or [],
        },
    }


def main():
    passed = review_results(
        screening={
            "status": "completed",
            "stocks": [_stock()],
            "missing_fields": [],
        },
        research=_research(),
    )
    assert passed["status"] == "passed", passed
    assert passed["issues"] == []
    print("通过：总分等于分项，证据编号存在")

    mismatched = review_results(screening={
        "status": "completed",
        "stocks": [_stock(score=90)],
        "missing_fields": [],
    })
    assert mismatched["status"] == "failed", mismatched
    assert mismatched["checks"]["score_from_breakdown"] == "failed"
    assert "90" in mismatched["issues"][0]["message"]
    print("通过：总分与分项不一致时失败")

    invented = review_results(screening={
        "status": "completed",
        "stocks": [{"code": "000001", "score": 80}],
        "missing_fields": [],
    })
    assert invented["checks"]["score_from_breakdown"] == "failed", invented
    print("通过：没有 score_breakdown 的总分失败")

    unknown = review_results(research=_research(cited=("E999",)))
    assert unknown["status"] == "failed", unknown
    assert unknown["checks"]["evidence_ids"] == "failed"
    assert "E999" in unknown["issues"][0]["message"]
    print("通过：不存在的证据编号失败")

    empty_ids = review_results(research=_research(cited=()))
    assert empty_ids["checks"]["evidence_ids"] == "failed", empty_ids
    print("通过：结论没有证据编号时失败")

    no_evidence = review_results(research={
        "status": "no_data",
        "evidence": [],
        "report": {
            "key_events": [],
            "positive_factors": [],
            "risk_factors": [],
            "data_gaps": ["指定时间范围没有取得有效证据"],
        },
    })
    assert no_evidence["status"] == "passed", no_evidence
    print("通过：没有证据且状态为 no_data 时通过")

    hidden_gap = review_results(research={
        "status": "completed",
        "evidence": [],
        "report": {"key_events": [], "data_gaps": []},
    })
    assert hidden_gap["checks"]["missing_data_status"] == "failed", hidden_gap
    print("通过：证据为空但状态为 completed 时失败")

    empty_screen = review_results(screening={
        "status": "no_data",
        "stocks": [],
        "missing_fields": ["date"],
    })
    assert empty_screen["status"] == "passed", empty_screen
    print("通过：筛选无数据且状态为 no_data 时通过")

    query_gap = review_results(screening={
        "status": "completed",
        "code": "000001",
        "score": None,
        "score_breakdown": None,
    })
    assert query_gap["checks"]["missing_data_status"] == "failed", query_gap
    print("通过：个股总分为空但状态为 completed 时失败")

    stock_gap = review_results(screening={
        "status": "completed",
        "stocks": [{"code": "000001", "score": None, "score_breakdown": None}],
        "missing_fields": [],
    })
    assert stock_gap["checks"]["missing_data_status"] == "failed", stock_gap
    print("通过：候选股票总分为空但筛选状态为 completed 时失败")

    gap_notes = review_results(research=_research(gaps=["news: timeout"]))
    assert gap_notes["checks"]["missing_data_status"] == "failed", gap_notes
    print("通过：研究写了 data_gaps 但状态为 completed 时失败")

    combined = review_results(screening={
        "status": "partial",
        "quant_result": {
            "status": "completed",
            "stocks": [_stock()],
            "missing_fields": [],
        },
        "research_results": [
            _research(),
            _research(evidence_ids=("E002",), cited=("E002",), status="partial", gaps=["news: timeout"]),
        ],
    })
    assert combined["status"] == "passed", combined
    print("通过：筛选后研究的组合结果可以一次复核")

    nothing = review_results()
    assert nothing["status"] == "no_data", nothing
    print("通过：没有输入时返回 no_data")


if __name__ == "__main__":
    main()
