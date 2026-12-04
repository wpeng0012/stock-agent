import os
import sys
from pathlib import Path


BASE_DIR = Path(__file__).resolve().parents[1]
SRC_DIR = Path(__file__).resolve().parent
for path in (BASE_DIR, SRC_DIR):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

os.environ["CREWAI_TRACING_ENABLED"] = "false"

import pandas as pd
from crewai import LLM

import crew_app.tools as crew_tools
import tools.screening_tools as screening_tools
import tools.stock_query_tools as stock_query_tools
from crew_app.stock_crew import run_stock_crew
from openai_stub import OpenAIStub


FACTORS = BASE_DIR / "output" / "test_crew_factors.csv"
CASES = [
    ("今天有哪些短线候选？", {"量化专家"}, {"研究专家", "基本面专家", "复核专家"}),
    ("研究000001最近的新闻公告。", {"研究专家"}, {"量化专家", "基本面专家", "复核专家"}),
    ("000001能不能做短线，公告也看一下。", {"量化专家"}, {"研究专家", "基本面专家", "复核专家"}),
]


def main():
    frame = pd.DataFrame([
        {
            "date": "2026-09-11",
            "code": "000001",
            "name": "平安银行",
            "close": 12.0,
            "amount_ratio_1d": 1.8,
            "turnover_ma5": 0.05,
            "MA10": 11.0,
            "MA20": 11.5,
        }
    ])
    FACTORS.parent.mkdir(parents=True, exist_ok=True)
    frame.to_csv(FACTORS, index=False)
    original_screen = screening_tools.FACTOR_FILE
    original_query = stock_query_tools.FACTOR_FILE
    screening_tools.FACTOR_FILE = FACTORS
    stock_query_tools.FACTOR_FILE = FACTORS
    original_context = crew_tools.attach_screen_context
    crew_tools.attach_screen_context = lambda result, **kwargs: result
    stub = OpenAIStub()
    base_url = stub.start()
    try:
        llm = LLM(
            model="openai/gpt-4o-mini",
            api_key="test",
            base_url=base_url,
            custom_openai=True,
            temperature=0,
        )
        for query, required, forbidden in CASES:
            result = run_stock_crew(query=query, top_n=10, llm=llm)
            called = set(result["agents_called"])
            assert required <= called, (query, result["agents_called"])
            assert called.isdisjoint(forbidden), (query, result["agents_called"])
            print(query, "->", "、".join(result["agents_called"]))
        print("通过：三句话只派到需要的专家")
    finally:
        stub.stop()
        screening_tools.FACTOR_FILE = original_screen
        stock_query_tools.FACTOR_FILE = original_query
        crew_tools.attach_screen_context = original_context
        FACTORS.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
