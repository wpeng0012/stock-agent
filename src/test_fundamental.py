import sys
from pathlib import Path


BASE_DIR = Path(__file__).resolve().parents[1]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

import pandas as pd

from tools.fundamental_tools import query_fundamentals


SAMPLE = BASE_DIR / "output" / "test_fundamental.csv"


def main():
    frame = pd.DataFrame([
        {
            "code": "000001",
            "name": "平安银行",
            "report_date": "2026-06-30",
            "pe_ttm": 5.2,
            "pb": 0.55,
            "roe": 0.08,
            "revenue": 1000,
            "net_profit": 80,
        }
    ])
    SAMPLE.parent.mkdir(parents=True, exist_ok=True)
    frame.to_csv(SAMPLE, index=False)
    try:
        result = query_fundamentals("000001", fundamental_file=SAMPLE, fetcher=lambda code: {})
        assert result["status"] == "completed", result
        assert result["pe_ttm"] == 5.2
        assert result["pb"] == 0.55
        assert result["source"] == "local_csv"
        assert result["missing_fields"] == []
        print("通过：本地文件返回市盈率、市净率和财务数字")

        missing_code = query_fundamentals(
            "000002",
            fundamental_file=SAMPLE,
            fetcher=lambda code: {
                "code": code,
                "name": "万科",
                "pe_ttm": 7,
                "pb": 0.4,
                "source": "fixture",
            },
        )
        assert missing_code["status"] == "completed", missing_code
        assert missing_code["pe_ttm"] == 7
        assert "roe" in missing_code["missing_fields"]
        print("通过：本地没有该代码时使用外部来源的数字")

        named = query_fundamentals("平安银行", fundamental_file=SAMPLE)
        assert named["code"] == "000001", named
        print("通过：可以用名称命中本地基本面")
    finally:
        SAMPLE.unlink(missing_ok=True)

    absent = query_fundamentals(
        "000001",
        fundamental_file=SAMPLE,
        fetcher=lambda code: (_ for _ in ()).throw(RuntimeError("源不可用")),
    )
    assert absent["status"] == "no_data", absent
    assert absent["pe_ttm"] is None
    print("通过：来源失败时返回 no_data，不编造数字")


if __name__ == "__main__":
    main()
