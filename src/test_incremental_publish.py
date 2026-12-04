import json
import sys
import tempfile
from pathlib import Path


BASE_DIR = Path(__file__).resolve().parents[1]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from services.data_publish_service import publish_batch


def main():
    with tempfile.TemporaryDirectory() as temporary_dir:
        work = Path(temporary_dir)
        official_price = work / "price.csv"
        official_factor = work / "factor.csv"
        price_delta = work / "price_delta.csv"
        factor_delta = work / "factor_delta.csv"
        report_file = work / "report.json"
        official_price.write_text(
            "code,date,close\n000001,2026-12-01,11\n000002,2026-12-01,8\n",
            encoding="utf-8",
        )
        official_factor.write_text(
            "code,date,close,score\n000001,2026-12-01,11,60\n000002,2026-12-01,8,40\n",
            encoding="utf-8",
        )
        price_delta.write_text(
            "code,date,close\n000001,2026-12-02,12\n000003,2026-12-02,9\n",
            encoding="utf-8",
        )
        factor_delta.write_text(
            "code,date,close,score\n000001,2026-12-02,12,60\n",
            encoding="utf-8",
        )
        report_file.write_text(json.dumps({
            "preview_published": True,
            "publish_mode": "append",
            "failed_codes": ["000002"],
            "replace_codes": [],
            "factor_build": {"status": "success", "data_as_of": "2026-12-02"},
        }), encoding="utf-8")

        result = publish_batch(
            price_preview_file=price_delta,
            factor_preview_file=factor_delta,
            report_file=report_file,
            official_price_file=official_price,
            official_factor_file=official_factor,
            backup_root=work / "backups",
            expected_codes=["000001", "000002"],
        )
        price = official_price.read_text(encoding="utf-8")
        factor = official_factor.read_text(encoding="utf-8")
        assert "000001,2026-12-02,12" in price, price
        assert "000003" not in price
        assert "000002,2026-12-01,8" in price
        assert "000001,2026-12-02,12,60" in factor, factor
        assert "000002,2026-12-01,8,40" in factor
        assert result["failed_codes"] == ["000002"]
        assert result["appended_rows"] == 1
        print("通过：成功股票追加新日期")
        print("通过：失败股票保留原记录")
        print("通过：没有因子的新行不会写入")


if __name__ == "__main__":
    main()
