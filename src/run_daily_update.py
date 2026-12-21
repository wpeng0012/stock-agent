"""按阶段执行每日更新。行情已发布而快照失败时，重试只生成该批次快照。"""
import argparse
import subprocess
import sys
from pathlib import Path
from typing import Callable, Optional


BASE_DIR = Path(__file__).resolve().parents[1]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from services.research_store import DB_FILE
from services.score_snapshot_service import snapshot_summary
from services.update_recovery_service import (
    LAST_PUBLISH_FILE,
    STAGE_FILE,
    load_stage,
    next_action,
    read_last_publish,
    record_stage,
    start_run,
)


def parse_args():
    parser = argparse.ArgumentParser(description="分阶段执行行情更新")
    parser.add_argument("--python", default=sys.executable)
    parser.add_argument("--stage-file", default=str(STAGE_FILE))
    parser.add_argument("--publish-file", default=str(LAST_PUBLISH_FILE))
    parser.add_argument("--root", default=str(BASE_DIR))
    parser.add_argument("--db-file", default=str(DB_FILE))
    return parser.parse_args()


def run_command(command, cwd: Path) -> int:
    return subprocess.run(command, cwd=cwd).returncode


def execute_daily_update(
    pull: Callable[[], int],
    publish: Callable[[], int],
    snapshot: Callable[[str], int],
    stage_file: Path = STAGE_FILE,
    publish_file: Path = LAST_PUBLISH_FILE,
    db_file: Path = DB_FILE,
    read_trade_date: Optional[Callable[[], Optional[str]]] = None,
) -> int:
    current = load_stage(stage_file)
    action = next_action(current)
    start_run(stage_file)
    trade_date = current.get("trade_date")

    if action == "pull":
        code = pull()
        if code != 0:
            record_stage("pull", "failed", stage_file, error=f"行情拉取退出码 {code}")
            print("行情拉取失败，正式文件保持不变")
            return code
        record_stage("pull", "success", stage_file)
        action = "publish"

    if action == "publish":
        code = publish()
        if code != 0:
            record_stage("publish", "failed", stage_file, error=f"数据发布退出码 {code}")
            print("数据发布失败，页面继续读取上一份已提交结果")
            return code
        trade_date = (read_trade_date or (lambda: read_last_publish(publish_file)))()
        record_stage("publish", "success", stage_file, trade_date=trade_date)
        action = "snapshot"
    else:
        trade_date = trade_date or (read_trade_date or (lambda: read_last_publish(publish_file)))()

    if action == "snapshot":
        if not trade_date:
            record_stage("snapshot", "failed", stage_file, error="发布成功但没有目标交易日")
            print("快照生成失败：没有目标交易日")
            return 1
        code = snapshot(trade_date)
        if code != 0:
            record_stage(
                "snapshot",
                "failed",
                stage_file,
                trade_date=trade_date,
                error=f"快照生成退出码 {code}",
            )
            print("快照生成失败，行情已发布，页面继续读取上一份已提交快照")
            return code
        summary = snapshot_summary(trade_date, db_file=db_file)
        record_stage(
            "snapshot",
            "success",
            stage_file,
            trade_date=trade_date,
            batch_id=summary.get("batch_id"),
        )
        print("评分快照：", summary.get("batch_id"))
    return 0


def main():
    args = parse_args()
    root = Path(args.root)
    python = args.python
    return execute_daily_update(
        pull=lambda: run_command(
            [python, str(root / "src" / "update_market_data.py"), "--all", "--workers", "5"],
            root,
        ),
        publish=lambda: run_command(
            [python, str(root / "src" / "publish_market_data.py"), "--apply", "--skip-snapshot"],
            root,
        ),
        snapshot=lambda trade_date: run_command(
            [python, str(root / "src" / "build_score_snapshot.py"), "--date", trade_date],
            root,
        ),
        stage_file=Path(args.stage_file),
        publish_file=Path(args.publish_file),
        db_file=Path(args.db_file),
    )


if __name__ == "__main__":
    raise SystemExit(main())
