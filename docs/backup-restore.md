# 研究库备份与恢复

正式备份目录和保留周期待确认。下面只记录本机演练。

## 恢复命令

```
.\.venv313\Scripts\python.exe src\restore_research.py --backup <备份文件> --target <临时目录>
```

页面演练：打开 `/status`，点“恢复演练到临时目录”。

## 核验方法

恢复后核对这几张表的行数是否与备份一致：

- `snapshot_current`
- `score_snapshot`
- `watch_item`
- `close_report`
- `strategy_version`
- `filing_disclosure`

也可以运行：

```
.\.venv313\Scripts\python.exe src\test_backup_restore.py
```
