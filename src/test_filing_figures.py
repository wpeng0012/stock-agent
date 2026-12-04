import sys
from pathlib import Path


BASE_DIR = Path(__file__).resolve().parents[1]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from services.screen_context_service import attach_screen_context
from tools.announcement_facts import extract_key_figures


REPO_TEXT = (
    "累计回购股份数量为 13,800,000 股，占公司总股本的 1.36%，"
    "购买股份的最高成交价为 23.53 元/股，最低成交价为 18.43 元/股，"
    "支付的总金额为 296,083,908.87 元（不含交易费用）。"
)
Q3_TEXT = (
    "营业收入（元）949,629,450.61890,827,959.901,002,014,185.54-5.23%"
    "3,014,477,817.452,674,959,897.132,999,501,781.340.50%"
    "归属于上市公司股东的净利润（元）27,242,576.4342,572,778.2850,088,703.25-45.61%"
    "149,574,789.25125,018,278.31151,034,825.98-0.97%"
    "归属于上市公司股东的扣除非经常性损益的净利润"
)
SIMPLE_TEXT = (
    "营业收入（元）100.0090.0011.11%300.00250.0020.00%"
    "归属于上市公司股东的净利润（元）10.008.0025.00%30.0020.0050.00%"
    "归属于上市公司股东的扣除非经常性损益的净利润"
)


def _screen():
    return {
        "status": "completed",
        "data_as_of": "2026-12-04",
        "stocks": [{
            "code": "000034",
            "name": "神州数码",
            "score": 100,
            "score_breakdown": {"amount": 40, "turnover": 30, "trend": 30},
        }],
    }


def _fundamentals(code, as_of):
    return {"status": "no_data"}


def main():
    repurchase = extract_key_figures("repurchase", REPO_TEXT)
    assert repurchase == (
        "累计回购13,800,000股，占总股本1.36%，"
        "支付的总金额为296,083,908.87元（不含交易费用），"
        "成交价为23.53元/股，最低成交价为18.43元/股"
    ), repurchase
    quarterly = extract_key_figures("earnings", Q3_TEXT)
    assert quarterly == (
        "本报告期营业收入949,629,450.61元，年初至报告期末营业收入3,014,477,817.45元。"
        "本报告期归属于上市公司股东的净利润27,242,576.43元，年初至报告期末归属于上市公司股东的净利润149,574,789.25元"
    ), quarterly
    simple = extract_key_figures("earnings", SIMPLE_TEXT)
    assert "本报告期营业收入100.00元，年初至报告期末营业收入300.00元" in simple
    assert "年初至报告期末归属于上市公司股东的净利润30.00元" in simple
    bomin = (
        "本报告期比上年同期增减变动幅度(%)年初至报告期末比上年同期增减变动幅度(%)"
        "营业收入1,313,523,628.2348.033,177,878,586.9322.59"
        "利润总额67,437,654.08888.3338,623,291.01-17.05"
        "归属于上市公司股东的净利润54,573,201.382,342.303,282,992.74-91.82"
        "归属于上市公司股东的扣除非经常性损益的净利润39,585,676.79不适用-29,765,970.09-239.10"
    )
    bomin_figures = extract_key_figures("earnings", bomin)
    assert bomin_figures == (
        "本报告期营业收入1,313,523,628.23元，年初至报告期末营业收入3,177,878,586.93元。"
        "本报告期归属于上市公司股东的净利润54,573,201.38元，年初至报告期末归属于上市公司股东的净利润3,282,992.74元"
    ), bomin_figures
    incentive = (
        "本次回购注销限制性股票数量：共计40万股。"
        "本次注销股票期权数量：共计30万份。"
        "本次回购注销限制性股票价格：6.74元/股。"
    )
    assert extract_key_figures("repurchase", incentive) == (
        "本次回购注销限制性股票共计40万股，本次注销股票期权共计30万份，回购价格6.74元/股"
    )
    pledge = (
        "徐缓先生持有公司股份59,135,019股，占公司总股本的9.12%。"
        "本次办理股份质押延期购回业务后，徐缓先生累计质押公司股份27,000,000股，"
        "占其所持有公司股份的45.66%，占公司总股本的4.16%。"
        "本次延期购回股数（股）是否为限售股徐缓是15,000,000否"
    )
    assert extract_key_figures("guarantee_pledge", pledge) == (
        "徐缓持有59,135,019股，占总股本9.12%。本次延期购回15,000,000股。"
        "延期购回后累计质押27,000,000股，占其所持股份45.66%，占总股本4.16%"
    )
    subsidy = (
        "于近日收到政府补助940万元，其中，与收益相关的政府补助99万元,"
        "占公司最近一个会计年度经审计净利润的比例为14.97%；"
        "与资产相关的政府补助841万元，占公司最近一期经审计净资产的比例为0.19%。"
    )
    assert extract_key_figures("other", subsidy) == (
        "收到政府补助940万元。其中与收益相关99万元，占最近一个会计年度经审计净利润14.97%；"
        "与资产相关841万元，占最近一期经审计净资产0.19%"
    )
    assert extract_key_figures("guarantee_pledge", "为子公司申请银行授信提供担保") is None
    assert extract_key_figures("earnings", "预计净利润同比增长10%") is None
    assert extract_key_figures("repurchase", "董事会审议回购方案") is None
    assert extract_key_figures("holder_change", REPO_TEXT) is None

    calls = []

    def fetch(code, start, end, keyword):
        if keyword:
            return {"status": "completed", "records": []}
        return {"status": "completed", "records": [
            {"title": "关于回购股份事项的进展公告", "published_at": "2026-12-02", "source_url": "http://example/buy"},
            {"title": "2026年三季度报告", "published_at": "2026-10-30", "source_url": "http://example/q3"},
            {"title": "2026年三季度业绩预告", "published_at": "2026-10-15", "source_url": "http://example/preview"},
        ]}

    def read(event_type, url):
        calls.append((event_type, url))
        if url.endswith("/buy"):
            return extract_key_figures("repurchase", REPO_TEXT)
        if url.endswith("/q3"):
            return extract_key_figures("earnings", Q3_TEXT)
        raise AssertionError(url)

    result = attach_screen_context(
        _screen(),
        as_of="2026-12-04",
        fundamental_query=_fundamentals,
        announcement_fetcher=fetch,
        figure_reader=read,
    )
    assert result["stocks"][0]["score"] == 100
    items = {item["title"]: item for item in result["stocks"][0]["filing_highlights"]["items"]}
    assert items["关于回购股份事项的进展公告"]["key_figures"] == repurchase
    assert items["2026年三季度报告"]["key_figures"] == quarterly
    assert "key_figures" not in items["2026年三季度业绩预告"]
    assert "http://example/preview" not in [url for _, url in calls]
    print("通过：季报和回购抽出原文字段，业绩预告不读正文，分数不变")


if __name__ == "__main__":
    main()
