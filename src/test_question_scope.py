import sys
from pathlib import Path


BASE_DIR = Path(__file__).resolve().parents[1]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from crew_app.tools import named_stock_in_query, quant_tools_for, question_jobs


def main():
    single = question_jobs("博敏电子个股评价")
    assert single == {"screen": False, "stock_report": True}
    named = question_jobs("000001能不能做短线，公告也看一下。")
    assert named == {"screen": False, "stock_report": True}
    listing = question_jobs("今天有哪些短线候选？")
    assert listing == {"screen": True, "stock_report": False}
    market = question_jobs("全市场90分以上的股票")
    assert market == {"screen": True, "stock_report": False}
    supply = "博敏电子是不是给华为供货"
    assert named_stock_in_query(supply, ("博敏电子", "柳工")) == "博敏电子"
    assert named_stock_in_query("是不是给华为供货", ("博敏电子",)) == ""
    assert question_jobs(supply) == {"screen": False, "stock_report": True}
    assert [tool.name for tool in quant_tools_for(supply)] == ["query_stock"]
    assert question_jobs("看下博敏电子公告") == {"screen": False, "stock_report": True}
    for listing_query in (
        "今天有哪些短线候选？",
        "全市场90分以上的股票",
        "离开90分的股票",
        "新进入90分的股票",
        "仍在90分以上的股票",
    ):
        assert named_stock_in_query(listing_query) == "", listing_query
        assert question_jobs(listing_query) == {"screen": True, "stock_report": False}
    print("通过：点名一只股票不筛选，只要名单不做个股报告")
    print("通过：博敏电子是不是给华为供货只做个股报告")


if __name__ == "__main__":
    main()
