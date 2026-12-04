import sys
from contextlib import contextmanager
from pathlib import Path


BASE_DIR = Path(__file__).resolve().parents[1]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

import services.event_research_service as research


Q3_TEXT = (
    "营业收入（元）100.0090.0011.11%300.00250.0020.00%"
    "归属于上市公司股东的净利润（元）10.008.0025.00%30.0020.0050.00%"
    "归属于上市公司股东的扣除非经常性损益的净利润"
)
BODIES = {
    "http://example/reduce": "徐缓通过大宗交易方式减持13,025,800股，占公司总股本的2.02%，减持价格区间14.39～20.10元/股，减持总金额213,879,512元",
    "http://example/place": "本次向特定对象发行股票的募集资金总额不超过30,000.00万元",
    "http://example/q3": Q3_TEXT,
    "http://example/preview": "预计净利润同比增长10%",
    "http://example/buy": "本次回购注销限制性股票数量：共计40万股。本次注销股票期权数量：共计30万份。本次回购注销限制性股票价格：6.74元/股。",
    "http://example/pledge": "徐缓先生持有公司股份59,135,019股，占公司总股本的9.12%。本次办理股份质押延期购回业务后，徐缓先生累计质押公司股份27,000,000股，占其所持有公司股份的45.66%，占公司总股本的4.16%。",
    "http://example/grant": "收到政府补助940万元",
}


def main():
    calls = []

    def resolve(url):
        return url

    @contextmanager
    def temp(url, timeout_seconds=20, max_bytes=10 * 1024 * 1024):
        calls.append((url, max_bytes))
        yield Path("unused")

    def read(_path):
        return BODIES[calls[-1][0]]

    research.resolve_cninfo_pdf = resolve
    research.temporary_pdf = temp
    research.extract_pdf_text = read

    evidence = [
        {"source_level": 1, "title": "关于回购注销部分限制性股票的法律意见书", "event_type": "repurchase", "source_url": "http://example/opinion", "published_at": "2026-10-30", "facts": {}},
        {"source_level": 1, "title": "关于回购注销部分限制性股票的公告", "event_type": "repurchase", "source_url": "http://example/buy", "published_at": "2026-10-30", "facts": {}},
        {"source_level": 1, "title": "2026年第三季度业绩预告", "event_type": "earnings", "source_url": "http://example/preview", "published_at": "2026-10-15", "facts": {}},
        {"source_level": 1, "title": "2026年第三季度报告", "event_type": "earnings", "source_url": "http://example/q3", "published_at": "2026-10-24", "facts": {}},
        {"source_level": 1, "title": "减持股份结果公告", "event_type": "holder_change", "source_url": "http://example/reduce", "published_at": "2026-10-10", "facts": {}},
        {"source_level": 1, "title": "向特定对象发行股票预案", "event_type": "private_placement", "source_url": "http://example/place", "published_at": "2026-07-07", "facts": {}},
        {"source_level": 1, "title": "关于控股股东股份质押延期购回的公告", "event_type": "guarantee_pledge", "source_url": "http://example/pledge", "published_at": "2026-11-24", "facts": {}},
        {"source_level": 1, "title": "关于获得政府补助的公告", "event_type": "other", "source_url": "http://example/grant", "published_at": "2026-11-03", "facts": {}},
    ]
    research._enrich_material_announcements(evidence)
    by_url = {item["source_url"]: item for item in evidence}
    urls = [url for url, _ in calls]
    assert "http://example/preview" not in urls, urls
    assert "http://example/opinion" not in urls, urls
    assert "http://example/q3" in urls
    assert "http://example/pledge" in urls
    assert "http://example/grant" in urls
    assert "40万股" in by_url["http://example/buy"]["facts"]["key_figures"]
    assert "27,000,000股" in by_url["http://example/pledge"]["facts"]["key_figures"]
    assert by_url["http://example/grant"]["facts"]["key_figures"] == "收到政府补助940万元"
    assert by_url["http://example/q3"]["facts"]["key_figures"].startswith("本报告期营业收入100.00元")
    assert "年初至报告期末营业收入300.00元" in by_url["http://example/q3"]["facts"]["key_figures"]
    assert "13,025,800股" in by_url["http://example/reduce"]["facts"]["key_figures"]
    assert calls[urls.index("http://example/q3")][1] == 20 * 1024 * 1024
    assert len(calls) <= 6
    print("通过：正式季报进入单股证据，业绩预告不读正文")


if __name__ == "__main__":
    main()
