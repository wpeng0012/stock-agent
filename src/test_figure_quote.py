import sys
from pathlib import Path


BASE_DIR = Path(__file__).resolve().parents[1]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from tools.figure_quote import (
    append_missing_figures,
    drop_unofficial_forecasts,
    hold_news_forecasts,
    keeps_original_figure,
    lock_quoted_figures,
    prefer_key_figures,
    strip_extra_scores,
    strip_unit_restatements,
)


PLACEMENT = (
    "本次向特定对象发行股票募集资金总额不超过30,000.00万元，不超过三亿元且不超过最近一年末净资产的20%。"
    "其中拟投入HDI印制电路板项目24,000.00万元，补充流动资金及偿还银行贷款6,000.00万元。"
    "预案尚需交易所审核和证监会注册，尚未完成发行"
)
PLEDGE = (
    "徐缓持有59,135,019股，占总股本9.12%。本次延期购回15,000,000股。"
    "延期购回后累计质押27,000,000股，占其所持股份45.66%，占总股本4.16%"
)
EARNINGS = "本报告期归属于上市公司股东的净利润54,573,201.38元，年初至报告期末归属于上市公司股东的净利润3,282,992.74元。"
SUBSIDY = "收到政府补助940万元。其中与收益相关99万元，占最近一个会计年度经审计净利润14.97%"
BUYBACK = "本次回购注销限制性股票共计40万股，本次注销股票期权共计30万份，回购价格6.74元/股。"


def main():
    evidence = [{
        "evidence_id": "E009",
        "title": "发行股票预案",
        "summary": "正文很长，其中写了800G项目。",
        "document_excerpt": "募集资金投向800G及以上数连产品用PCB项目。",
        "facts": {"key_figures": PLACEMENT},
    }, {
        "evidence_id": "E014",
        "title": "质押延期",
        "summary": "质押正文",
        "facts": {"key_figures": PLEDGE},
    }]
    prefer_key_figures(evidence)
    assert evidence[0]["document_excerpt"] == PLACEMENT
    assert "800G" not in evidence[0]["document_excerpt"]

    report = {
        "key_events": [{
            "evidence_ids": ["E009"],
            "fact": "拟募资不超过3亿元，投向800G及以上数连产品用PCB项目2.4亿元。",
        }],
        "positive_factors": [],
        "risk_factors": [{
            "evidence_ids": ["E014"],
            "text": "二人合计质押3821万股，占合计持股41.20%。",
        }],
    }
    locked = lock_quoted_figures(report, evidence)
    assert locked["key_events"][0]["fact"] == PLACEMENT
    assert locked["risk_factors"][0]["text"] == PLEDGE
    assert "800G" not in locked["key_events"][0]["fact"]
    assert "3821" not in locked["risk_factors"][0]["text"]

    rewritten = "定增预案拟募资不超过3亿元，投向800G项目。徐缓累计质押2700万股。"
    assert not keeps_original_figure(rewritten, PLACEMENT)
    attached = append_missing_figures(rewritten, [PLACEMENT, PLEDGE])
    assert "30,000.00万元" in attached
    assert "HDI印制电路板项目" in attached
    assert "27,000,000股" in attached
    kept = append_missing_figures(PLACEMENT, [PLACEMENT])
    assert kept == PLACEMENT

    figures = [PLACEMENT, PLEDGE, EARNINGS, SUBSIDY, BUYBACK]
    converted = (
        "年初至报告期末净利润3,282,992.74元，合328.30万元，换算为 328.299274 万元。"
        "募集资金不超过30,000.00万元（3亿元），投向HDI印制电路板项目。"
        "收到政府补助940万元。回购注销40万股。"
        "徐缓累计质押27,000,000股（2,700万股）。"
    )
    cleaned = strip_unit_restatements(converted, figures)
    assert "328.30万元" not in cleaned
    assert "328.299274" not in cleaned
    assert "3,282,992.74元" in cleaned
    assert "3亿元" not in cleaned
    assert "30,000.00万元" in cleaned
    assert "HDI" in cleaned
    assert "940万元" in cleaned
    assert "40万股" in cleaned
    assert "2,700万股" not in cleaned
    assert "27,000,000股" in cleaned

    forecast = (
        "正式财报净利润3,282,992.74元。"
        "新闻称半年度预亏5,600万元至4,200万元，扣非7,000万元至5,700万元。"
    )
    guarded = drop_unofficial_forecasts(forecast, figures)
    assert "5,600" not in guarded
    assert "4,200" not in guarded
    assert "7,000" not in guarded
    assert "3,282,992.74元" in guarded
    assert "结论只保留已提取的公告原文" in guarded
    assert drop_unofficial_forecasts(forecast, []) == forecast

    news = [{
        "source_level": 3,
        "title": "博敏电子半年度预亏5,600万元至4,200万元",
        "summary": "预计净利润-5,600万元至-4,200万元。",
        "document_excerpt": "扣非净利润-7,000万元至-5,700万元。",
        "facts": {},
    }, {
        "source_level": 1,
        "title": "2026年第三季度报告",
        "summary": EARNINGS,
        "facts": {"key_figures": EARNINGS},
    }]
    hold_news_forecasts(news)
    assert news[0]["title"] == "三级新闻业绩预告"
    assert "5,600" not in news[0]["summary"]
    assert "7,000" not in news[0]["document_excerpt"]
    assert news[1]["summary"] == EARNINGS
    untouched = [{
        "source_level": 3,
        "title": "半年度预亏5,600万元",
        "summary": "预计净利润-5,600万元。",
        "facts": {},
    }]
    hold_news_forecasts(untouched)
    assert "5,600" in untouched[0]["title"]
    scored = (
        "行情分数 30/100。成交额 0/40，换手 30/30，趋势 0/30。"
        "另写综合评分 49.00/100。"
        "成交额满分40，换手满分30，趋势满分30，合计满分100。"
    )
    calls = [{"tool": "query_stock", "result": {
        "score": 30,
        "score_source": "market",
        "score_breakdown": {"amount": 0, "turnover": 30, "trend": 0},
    }}]
    kept_score = strip_extra_scores(scored, calls)
    assert "30/100" in kept_score
    assert "49" not in kept_score
    assert "0/40" in kept_score
    assert "30/30" in kept_score
    assert "合计满分100" in kept_score
    listed = strip_extra_scores("90/100 与 100/100 保留，49/100 删掉。", [{
        "tool": "screen_stocks",
        "result": {"stocks": [
            {"score": 90, "score_breakdown": {"amount": 30, "turnover": 30, "trend": 30}},
            {"score": 100, "score_breakdown": {"amount": 40, "turnover": 30, "trend": 30}},
        ]},
    }])
    assert "90/100" in listed
    assert "100/100" in listed
    assert "49/100" not in listed
    assert strip_extra_scores(scored, []) == scored
    print("通过：改名、换算单位和三级新闻业绩预告都会收回原文")


if __name__ == "__main__":
    main()
