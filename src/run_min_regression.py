import subprocess
import sys
from pathlib import Path


BASE_DIR = Path(__file__).resolve().parents[1]
SCRIPTS = (
    "src/test_score_rule.py",
    "src/test_question_scope.py",
    "src/test_entry_prompts.py",
    "src/test_answer_sections.py",
    "src/test_direct_answer.py",
    "src/test_financial_compare.py",
    "src/test_stock_paths.py",
    "src/test_research_window.py",
    "src/test_filing_excerpt_cache.py",
    "src/test_research_last_good.py",
    "src/test_score_floor.py",
    "src/test_session_status.py",
    "src/test_market_calendar.py",
    "src/test_data_audit.py",
    "src/test_score_snapshot.py",
    "src/test_score_changes.py",
    "src/test_score_backfill.py",
    "src/test_update_recovery.py",
    "src/test_signal_research.py",
    "src/test_stock_detail.py",
    "src/test_financial_period.py",
    "src/test_screen_context.py",
    "src/test_disclosure.py",
    "src/test_filing_figures.py",
    "src/test_filing_coverage.py",
    "src/test_market_overview.py",
    "src/test_watchlist.py",
    "src/test_close_report.py",
    "src/test_review.py",
    "src/test_announcement_timeline.py",
    "src/test_counterparty_excerpt.py",
    "src/test_sector_board.py",
    "src/test_strategy.py",
    "src/test_paper_portfolio.py",
    "src/test_research_notes.py",
    "src/test_backup_restore.py",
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
