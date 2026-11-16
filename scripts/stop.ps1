# 按端口停止控制台，避免误杀另一个环境
#
# 用法：
#   .\stop.ps1 8765    只停本地
#   .\stop.ps1 8766    只停公司
#   .\stop.ps1 all     两个都停
#
# 为什么不按进程名杀：两个环境跑的都是 `python app.py`，命令行完全一样，
# 按名字杀会把另一个一起带走（之前就是这么误停的）。

param(
    [Parameter(Mandatory = $true)][string]$Target
)

$ErrorActionPreference = 'Stop'
$ports = @()
if ($Target -eq 'all') { $ports = @(8765, 8766) }
elseif ($Target -match '^\d+$') { $ports = @([int]$Target) }
else { Write-Host "参数只能是端口号（8765/8766）或 all" -ForegroundColor Red; exit 1 }

foreach ($port in $ports) {
    $conn = Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue
    if (-not $conn) {
        Write-Host "  :$port 未在运行" -ForegroundColor DarkGray
        continue
    }
    foreach ($owner in ($conn.OwningProcess | Select-Object -Unique)) {
        try {
            Stop-Process -Id $owner -Force
            Write-Host "  :$port 已停止（PID $owner）" -ForegroundColor Green
        } catch {
            Write-Host "  :$port 停止失败：$($_.Exception.Message)" -ForegroundColor Red
        }
    }
}
