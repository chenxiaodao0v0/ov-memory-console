# 按端口精确重启控制台
#
# 用法：
#   .\restart.ps1 local     只重启本地（8765）
#   .\restart.ps1 company   只重启公司（8766）
#   .\restart.ps1 all       两个都重启
#
# 为什么需要它：此前用 `Stop-Process` 匹配所有 app.py，重启一个会连带杀掉
# 另一个环境，导致"服务莫名挂掉"。这里按端口找 PID，只影响目标端口。
#
# 密钥：从环境变量读，不写进脚本
#   $env:OV_LOCAL_ROOT_KEY   /  $env:OV_COMPANY_ROOT_KEY

param(
    [Parameter(Mandatory = $true)]
    [ValidateSet('local', 'company', 'all')]
    [string]$Target
)

$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot

$profiles = @{
    local   = @{ Port = 8765; Config = 'config.json';         KeyEnv = 'OV_LOCAL_ROOT_KEY';   Label = '本地' }
    company = @{ Port = 8766; Config = 'config.company.json'; KeyEnv = 'OV_COMPANY_ROOT_KEY'; Label = '公司' }
}

function Stop-Port([int]$Port) {
    $conn = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue |
        Select-Object -First 1
    if (-not $conn) {
        Write-Host ("  :{0} 无进程监听" -f $Port) -ForegroundColor DarkGray
        return
    }
    $procId = $conn.OwningProcess
    $proc = Get-CimInstance Win32_Process -Filter "ProcessId=$procId" -ErrorAction SilentlyContinue
    if ($proc -and $proc.CommandLine -notlike '*app.py*') {
        Write-Host ("  :{0} 被其他程序占用（PID {1}），跳过" -f $Port, $procId) -ForegroundColor Yellow
        return
    }
    Stop-Process -Id $procId -Force -ErrorAction SilentlyContinue
    Write-Host ("  已停止 :{0}（PID {1}）" -f $Port, $procId) -ForegroundColor DarkGray
    Start-Sleep -Seconds 1
}

function Start-Profile([hashtable]$p) {
    $key = [Environment]::GetEnvironmentVariable($p.KeyEnv)
    if (-not $key) {
        $key = [Environment]::GetEnvironmentVariable('OV_ROOT_KEY')
    }
    if (-not $key) {
        Write-Host ("  [{0}] 缺少密钥：请先设置 `$env:{1}" -f $p.Label, $p.KeyEnv) -ForegroundColor Red
        return $false
    }
    $env:OV_ROOT_KEY = $key
    $env:OV_CONSOLE_CONFIG = $p.Config
    # 独立进程启动，避免随当前 shell 退出被回收
    Start-Process -FilePath 'python' -ArgumentList 'app.py' `
        -WorkingDirectory $PSScriptRoot -WindowStyle Hidden
    Write-Host ("  已启动 :{0}（{1} · {2}）" -f $p.Port, $p.Label, $p.Config) -ForegroundColor Green
    return $true
}

function Wait-Healthy([int]$Port, [int]$Seconds = 15) {
    for ($i = 0; $i -lt $Seconds; $i++) {
        Start-Sleep -Seconds 1
        try {
            $r = Invoke-RestMethod -Uri "http://127.0.0.1:$Port/api/health" -TimeoutSec 2
            if ($r.ok) {
                Write-Host ("  :{0} 健康检查通过 · v{1} · {2}" -f $Port, $r.version, $r.account) -ForegroundColor Green
                return $true
            }
        } catch { }
    }
    Write-Host ("  :{0} 健康检查超时" -f $Port) -ForegroundColor Red
    return $false
}

$targets = if ($Target -eq 'all') { @('local', 'company') } else { @($Target) }
foreach ($name in $targets) {
    $p = $profiles[$name]
    Write-Host ("== {0} :{1} ==" -f $p.Label, $p.Port) -ForegroundColor Cyan
    Stop-Port $p.Port
    if (Start-Profile $p) { Wait-Healthy $p.Port | Out-Null }
    Write-Host ""
}

Write-Host "当前状态：" -ForegroundColor Cyan
foreach ($name in @('local', 'company')) {
    try {
        $r = Invoke-RestMethod -Uri "http://127.0.0.1:$($profiles[$name].Port)/api/health" -TimeoutSec 3
        Write-Host ("  :{0}  v{1} · {2}" -f $profiles[$name].Port, $r.version, $r.account)
    } catch {
        $port = $profiles[$name].Port
        Write-Host "  :$port  未运行" -ForegroundColor DarkGray
    }
}
