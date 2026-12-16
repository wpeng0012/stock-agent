import sys
from datetime import datetime
from pathlib import Path


BASE_DIR = Path(__file__).resolve().parents[1]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from services.market_update_service import _last_complete_session, _next_weekday


def main():
    assert _next_weekday("2026-09-30") == "2026-10-08"
    assert _last_complete_session(datetime(2026, 10, 8, 9, 0)) == "2026-09-30"
    assert _last_complete_session(datetime(2026, 10, 1, 16, 0)) == "2026-09-30"
    assert _last_complete_session(datetime(2026, 10, 8, 16, 0)) == "2026-10-08"
    assert _next_weekday("2026-12-04") == "2026-12-07"
    print("通过：休市日不当成交易日，节后第一个交易日仍能接上")


if __name__ == "__main__":
    main()
