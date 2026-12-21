"""把研究库备份恢复到指定目录。正式备份位置和保留周期待确认。"""
import argparse
from pathlib import Path

from services.backup_service import restore_to_temp


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--backup", required=True)
    parser.add_argument("--target", required=True)
    args = parser.parse_args()
    result = restore_to_temp(Path(args.backup), Path(args.target))
    print(result["status"], result["restored"])
    print(result["verify"])
    return 0 if result["status"] == "completed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
