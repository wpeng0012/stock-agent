import sys
import tempfile
from pathlib import Path

import pandas as pd


BASE_DIR = Path(__file__).resolve().parents[1]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from services.market_update_service import (
    _accept_batch_bar,
    parse_tencent_quote,
    update_market_preview,
)


PINGAN = (
    'v_sz000001="51~平安银行~000001~12.19~12.10~12.09~1533255~0~0~12.19~1~'
    "12.18~1~12.17~1~12.16~1~12.15~1~12.20~1~12.21~1~12.22~1~12.23~1~12.24~1~~"
    "20261204154900~0.09~0.74~12.20~11.92~12.19/1533255/1849946977~1533255~184995~0.79"
    '~5.44";'
)
STAR = (
    'v_sh688981="1~中芯国际~688981~129.25~130.00~132.50~58225089~0~0~129.24~1~'
    "129.23~1~129.22~1~129.21~1~129.20~1~129.25~1~129.26~1~129.27~1~129.28~1~129.29~1~~"
    "20261204154927~-0.75~-0.58~132.51~127.01~129.25/58225089/7517558702~58225089~751756~2.91"
    '~129.64";'
)


def _old(close: float) -> pd.DataFrame:
    return pd.DataFrame([{
        "code": "000001",
        "date": "2026-12-03",
        "open": close,
        "close": close,
        "high": close,
        "low": close,
        "volume": 1000.0,
        "amount": 12000.0,
        "turnover": 0.01,
    }])


def main():
    pingan = parse_tencent_quote(PINGAN)
    star = parse_tencent_quote(STAR)
    assert pingan["volume"] == 153325500
    assert pingan["amount"] == 1849946977
    assert abs(pingan["turnover"] - 0.0079) < 1e-12
    assert pingan["previous_close"] == 12.10
    assert star["volume"] == 58225089
    assert star["amount"] == 7517558702

    accepted = _accept_batch_bar(_old(12.10), pingan, "2026-12-04")
    assert accepted is not None
    assert float(accepted.iloc[0]["close"]) == 12.19
    assert _accept_batch_bar(_old(99), pingan, "2026-12-04") is None
    broken = dict(pingan)
    broken["amount"] = 1
    assert _accept_batch_bar(_old(12.10), broken, "2026-12-04") is None

    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        source = root / "price.csv"
        _old(12.10).to_csv(source, index=False)
        called = {"history": 0}

        def quotes(codes):
            assert codes == ["000001"]
            return {"000001": pingan}

        def fail_history(code, start_date, retries=2):
            called["history"] += 1
            raise RuntimeError("不应再请求单只日线")

        import services.market_update_service as service
        original = service.fetch_history
        original_session = service._last_complete_session
        service.fetch_history = fail_history
        service._last_complete_session = lambda now=None: "2026-12-04"
        try:
            report = update_market_preview(
                source_file=source,
                preview_file=root / "preview.csv",
                report_file=root / "report.json",
                codes=["000001"],
                parts_dir=root / "parts",
                quote_fetcher=quotes,
            )
        finally:
            service.fetch_history = original
            service._last_complete_session = original_session
        assert called["history"] == 0, called
        assert report["succeeded"] == 1
        assert report["details"][0]["quote_source"] == "tencent_batch"
        assert report["details"][0]["added_rows"] == 1
        assert report["details"][0]["new_latest"] == "2026-12-04"
        preview = pd.read_csv(root / "preview.csv", dtype={"code": str})
        assert list(preview["date"]) == ["2026-12-04"]
        assert float(preview.iloc[0]["volume"]) == 153325500
    print("通过：批量快照单位与单日追加")


if __name__ == "__main__":
    main()
