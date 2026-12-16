import subprocess
import sys
from pathlib import Path


BASE_DIR = Path(__file__).resolve().parents[1]
SCRIPTS = (
    "src/test_score_rule.py",
    "src/test_question_scope.py",
    "src/test_entry_prompts.py",
    "src/test_research_window.py",
    "src/test_score_floor.py",
    "src/test_review.py",
)


def main():
    failed = []
    for script in SCRIPTS:
        print(f"\n== {script}")
        result = subprocess.run(
            [sys.executable, str(BASE_DIR / script)],
            cwd=BASE_DIR,
        )
        if result.returncode != 0:
            failed.append(script)
    if failed:
        print("未通过：" + "、".join(failed))
        return 1
    print("通过：评分、路由、研究窗口、名单进出、复核")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
