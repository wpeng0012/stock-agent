import sys
import tempfile
from pathlib import Path


BASE_DIR = Path(__file__).resolve().parents[1]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from services.paper_portfolio_service import (
    apply_fill,
    create_account,
    load_account,
    reconcile,
    run_real_data,
    value_account,
)


def main():
    with tempfile.TemporaryDirectory() as directory:
        db_file = Path(directory) / "research.sqlite3"
        create_account(
            "paper-1",
            {"initial_cash": 10000, "fee_rate": 0.0, "slippage": 0.0, "position_pct": 0.5},
            confirmed=False,
            db_file=db_file,
        )
        blocked = run_real_data("paper-1", db_file)
        assert blocked["status"] == "pending_confirmation"
        buy = apply_fill("paper-1", "f1", "2026-12-18", "000001", "buy", 100, 10, db_file)
        assert buy["status"] == "filled"
        again = apply_fill("paper-1", "f1", "2026-12-18", "000001", "buy", 100, 10, db_file)
        assert again["status"] == "reused"
        missed = apply_fill("paper-1", "f2", "2026-12-18", "000002", "buy", 100, None, db_file)
        assert missed["status"] == "unfilled"
        poor = apply_fill("paper-1", "f3", "2026-12-18", "000003", "buy", 10000, 10, db_file)
        assert poor["status"] == "unfilled"
        books = reconcile("paper-1", db_file)
        assert books["cash_matches"] is True
        assert books["positions"]["000001"] == 100
        value_account("paper-1", "2026-12-18", {"000001": 10}, db_file)
        later = value_account("paper-1", "2026-12-19", {"000001": 8}, db_file)
        assert later["valuations"][-1]["drawdown"] > 0
        account = load_account("paper-1", db_file)
        assert account["cash"] == 9000
    print("通过：模拟账户能对账现金持仓，处理不可成交、重复执行和回撤")


if __name__ == "__main__":
    main()
