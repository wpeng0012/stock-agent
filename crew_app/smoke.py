"""用三句话检查层级 Crew 会不会少叫人。

有 DEEPSEEK_API_KEY 时走真实经理。没有密钥时明确退出，不把结果假装成已经通过。
"""

import os
import sys
from pathlib import Path


BASE_DIR = Path(__file__).resolve().parents[1]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

os.environ.setdefault("CREWAI_TRACING_ENABLED", "false")

from crew_app.stock_crew import run_stock_crew


CASES = [
    ("今天有哪些短线候选？", {"量化专家"}, {"研究专家", "基本面专家"}),
    ("研究000001最近的新闻公告。", {"研究专家"}, {"量化专家", "基本面专家"}),
    ("000001能不能做短线，公告也看一下。", {"量化专家", "研究专家"}, {"基本面专家"}),
]


def main() -> None:
    if not os.getenv("DEEPSEEK_API_KEY"):
        raise SystemExit("未配置 DEEPSEEK_API_KEY，没有运行真实经理。")

    failed = False
    for query, required, forbidden in CASES:
        result = run_stock_crew(query=query, top_n=10)
        called = set(result["agents_called"])
        print(query)
        print("  叫了:", "、".join(result["agents_called"]) or "没有")
        print("  状态:", result["status"])
        missing = required - called
        extra = forbidden & called
        if missing or extra:
            failed = True
            print("  不符合预期。缺少:", "、".join(missing) or "无", "多叫了:", "、".join(extra) or "无")
    if failed:
        raise SystemExit(1)
    print("通过：三句话都没有把不相关的专家叫齐")


if __name__ == "__main__":
    main()
