$ErrorActionPreference = "Continue"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root
$Python = Join-Path $Root ".venv313\Scripts\python.exe"
$LogDir = Join-Path $Root "output"
$Log = Join-Path $LogDir "daily_market_update.log"
$Lock = Join-Path $LogDir "daily_market_update.lock"
New-Item -ItemType Directory -Force -Path $LogDir | Out-Null

function Write-Log([string]$Message) {
    $line = "{0} {1}" -f (Get-Date -Format "yyyy-MM-dd HH:mm:ss"), $Message
    Add-Content -Path $Log -Value $line -Encoding UTF8
}

Write-Log "开始每日行情更新 pid=$PID"

if (Test-Path $Lock) {
    $oldText = (Get-Content -Path $Lock -ErrorAction SilentlyContinue | Select-Object -First 1)
    $oldPid = 0
    [void][int]::TryParse(([string]$oldText).Trim(), [ref]$oldPid)
    $running = $null
    if ($oldPid -gt 0) {
        $running = Get-Process -Id $oldPid -ErrorAction SilentlyContinue
    }
    if ($running) {
        Write-Log "已有更新在运行，进程 $oldPid，本次不重复拉取"
        exit 0
    }
    Write-Log "发现过期锁，进程 $oldText 已不在，继续本次更新"
}

Set-Content -Path $Lock -Value $PID -Encoding ASCII
$env:PYTHONUNBUFFERED = "1"

try {
    if (-not (Test-Path $Python)) {
        Write-Log "找不到 Python：$Python"
        exit 1
    }
    Write-Log "拉取全部股票的增量日线，单只失败不影响其他股票"
    & $Python (Join-Path $Root "src\update_market_data.py") --all --workers 5
    $updateCode = $LASTEXITCODE
    Write-Log "更新结束，退出码 $updateCode"
    if ($updateCode -ne 0) {
        Write-Log "没有可发布的增量，正式文件保持不变"
        exit $updateCode
    }

    Write-Log "开始把新增日线追加到正式文件"
    & $Python (Join-Path $Root "src\publish_market_data.py") --apply
    $publishCode = $LASTEXITCODE
    Write-Log "发布结束，退出码 $publishCode"
    exit $publishCode
}
finally {
    if ((Test-Path $Lock) -and ((Get-Content -Path $Lock -ErrorAction SilentlyContinue | Select-Object -First 1) -eq "$PID")) {
        Remove-Item -Path $Lock -ErrorAction SilentlyContinue
        Write-Log "释放更新锁"
    }
}
