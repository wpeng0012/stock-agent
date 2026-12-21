import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import pandas as pd


BASE_DIR = Path(__file__).resolve().parents[1]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from services.score_snapshot_service import generate_score_snapshot, snapshot_row_count, snapshot_summary
from services.session_status import current_session_status
from services.update_recovery_service import load_stage, public_stage_view, write_last_publish
sys.path.insert(0, str(BASE_DIR / "src"))
from run_daily_update import execute_daily_update


def _write_market(work: Path, day: str):
    price = pd.DataFrame([
        {"code": "000001", "date": "2026-12-17", "open": 10, "close": 10, "high": 10, "low": 10, "volume": 1000, "amount": 10000, "turnover": 0.04},
        {"code": "000001", "date": day, "open": 12, "close": 12, "high": 12, "low": 12, "volume": 1000, "amount": 10000, "turnover": 0.04},
    ])
    factor = pd.DataFrame([
        {"code": "000001", "date": "2026-12-17", "name": "平安银行", "close": 10, "amount_ratio_1d": 1.1, "turnover_ma5": 0.05, "MA10": 11, "MA20": 10},
        {"code": "000001", "date": day, "name": "平安银行", "close": 12, "amount_ratio_1d": 1.8, "turnover_ma5": 0.05, "MA10": 11, "MA20": 10},
    ])
    price_file = work / "price.csv"
    factor_file = work / "factor.csv"
    basic_file = work / "basic.csv"
    price.to_csv(price_file, index=False)
    factor.to_csv(factor_file, index=False)
    basic_file.write_text("code,name\n000001,平安银行\n", encoding="utf-8")
    return price_file, factor_file, basic_file


def main():
    with tempfile.TemporaryDirectory() as directory:
        work = Path(directory)
        price_file, factor_file, basic_file = _write_market(work, "2026-12-18")
        db_file = work / "research.sqlite3"
        stage_file = work / "update_stage.json"
        publish_file = work / "last_publish.json"
        previous = generate_score_snapshot(
            "2026-12-17",
            price_file=price_file,
            factor_file=factor_file,
            basic_file=basic_file,
            db_file=db_file,
            backfill=True,
        )
        assert previous["row_count"] == 1

        def pull_ok():
            return 0

        def publish_fail():
            return 2

        def snapshot_unused(trade_date):
            raise AssertionError("发布失败时不应生成快照")

        code = execute_daily_update(
            pull_ok, publish_fail, snapshot_unused,
            stage_file=stage_file, publish_file=publish_file, db_file=db_file,
        )
        assert code == 2
        stage = load_stage(stage_file)
        assert stage["stages"]["publish"]["status"] == "failed"
        assert stage["failed_stage"] == "publish"
        assert snapshot_summary("2026-12-17", db_file=db_file)["batch_id"] == previous["batch_id"]
        assert snapshot_summary("2026-12-18", db_file=db_file)["status"] == "no_snapshot"
        view = public_stage_view(stage_file)
        assert "数据发布" in (view["message"] or "")

        def publish_ok():
            write_last_publish("2026-12-18", publish_file)
            return 0

        def snapshot_fail(trade_date):
            assert trade_date == "2026-12-18"
            return 3

        code = execute_daily_update(
            pull_ok, publish_ok, snapshot_fail,
            stage_file=stage_file, publish_file=publish_file, db_file=db_file,
        )
        assert code == 3
        stage = load_stage(stage_file)
        assert stage["stages"]["publish"]["status"] == "success"
        assert stage["stages"]["snapshot"]["status"] == "failed"
        assert stage["next_action"] == "snapshot"
        assert snapshot_summary("2026-12-17", db_file=db_file)["batch_id"] == previous["batch_id"]
        view = public_stage_view(stage_file)
        assert "快照生成" in (view["message"] or "")
        session = current_session_status(
            factor_file=factor_file,
            lock_file=work / "missing.lock",
            coverage_file=work / "missing.json",
            stage_file=stage_file,
        )
        assert "快照生成" in session["headline"]

        pulls = {"count": 0}
        publishes = {"count": 0}

        def pull_again():
            pulls["count"] += 1
            return 0

        def publish_again():
            publishes["count"] += 1
            return 0

        def snapshot_ok(trade_date):
            generate_score_snapshot(
                trade_date,
                price_file=price_file,
                factor_file=factor_file,
                basic_file=basic_file,
                db_file=db_file,
            )
            return 0

        code = execute_daily_update(
            pull_again, publish_again, snapshot_ok,
            stage_file=stage_file, publish_file=publish_file, db_file=db_file,
        )
        assert code == 0
        assert pulls["count"] == 0
        assert publishes["count"] == 0
        recovered = snapshot_summary("2026-12-18", db_file=db_file)
        assert recovered["status"] == "completed"
        assert snapshot_row_count(db_file) == 2
        again = execute_daily_update(
            pull_again, publish_again, snapshot_ok,
            stage_file=stage_file, publish_file=publish_file, db_file=db_file,
        )
        assert again == 0
        assert snapshot_row_count(db_file, recovered["batch_id"]) == 1
        assert snapshot_summary("2026-12-18", db_file=db_file)["batch_id"] == recovered["batch_id"]

        lock_file = work / "daily_market_update.lock"
        holder = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(20)"])
        try:
            lock_file.write_text(str(holder.pid), encoding="ascii")
            script = BASE_DIR / "scripts" / "daily_market_update.ps1"
            # 只验证锁判断：把脚本里的锁文件换成临时锁，避免碰到正式更新。
            text = script.read_text(encoding="utf-8")
            temp_script = work / "daily_market_update.ps1"
            temp_script.write_text(
                text.replace(
                    '$Lock = Join-Path $LogDir "daily_market_update.lock"',
                    f'$Lock = "{lock_file.as_posix()}"',
                ).replace(
                    '$LogDir = Join-Path $Root "output"',
                    f'$LogDir = "{work.as_posix()}"',
                ).replace(
                    '$Root = Split-Path -Parent $PSScriptRoot',
                    f'$Root = "{BASE_DIR.as_posix()}"',
                ),
                encoding="utf-8",
            )
            before = stage_file.read_text(encoding="utf-8")
            result = subprocess.run(
                ["powershell", "-NoProfile", "-File", str(temp_script)],
                cwd=BASE_DIR,
                capture_output=True,
                text=True,
            )
            assert result.returncode == 0
            log = (work / "daily_market_update.log").read_text(encoding="utf-8")
            assert "已有更新在运行" in log
            assert stage_file.read_text(encoding="utf-8") == before
        finally:
            holder.terminate()
            holder.wait(timeout=5)

    print("通过：发布失败和快照失败都能看出阶段，恢复后只留一份快照，重复启动不会重跑")


if __name__ == "__main__":
    main()
