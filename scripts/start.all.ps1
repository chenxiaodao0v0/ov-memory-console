# 一键启动两个环境的控制台
#
# 用法：
#   $env:OV_LOCAL_ROOT_KEY   = "<本地 root key>"
#   $env:OV_COMPANY_ROOT_KEY = "<公司 root key>"
#   .\start.all.ps1
#
# 只启动已配置密钥的环境：某个 key 没设就跳过那个环境，不会报错退出。
# 启动后：
#   本地 http://127.0.0.1:8765/
#   公司 http://127.0.0.1:8766/

$ErrorActionPreference = 'Stop'
Set-Location (Split-Path $PSScriptRoot -Parent)

function Test-Port([int]$Port) {
    try {
        $client = [System.Net.Sockets.TcpClient]::new()
        $client.Connect('127.0.0.1', $Port)
        $client.Close()
        return $true
    } catch {
        return $false
    }
}

function Start-Env([string]$Name, [string]$KeyVar, [string]$Config, [int]$Port) {
    if (Test-Port $Port) {
        Write-Host "  [$Name] 端口 $Port 已在运行，跳过" -ForegroundColor DarkGray
        return
    }
    $key = [Environment]::GetEnvironmentVariable($KeyVar)
    if (-not $key) {
        Write-Host "  [$Name] 未设置 $KeyVar，跳过" -ForegroundColor Yellow
        return
    }
    # ovclient 只认 OV_ROOT_KEY，每个进程启动时继承当前环境变量
    $env:OV_ROOT_KEY = $key
    $env:OV_CONSOLE_CONFIG = $Config
    Start-Process python -ArgumentList 'app.py' -WorkingDirectory (Split-Path $PSScriptRoot -Parent) -WindowStyle Hidden
    Start-Sleep -Seconds 3
    if (Test-Port $Port) {
        Write-Host "  [$Name] 已启动 http://127.0.0.1:$Port/" -ForegroundColor Green
    } else {
        Write-Host "  [$Name] 启动失败，请手动运行 python app.py 查看报错" -ForegroundColor Red
    }
}

Write-Host "启动记忆共享控制台..." -ForegroundColor Cyan
Start-Env '本地' 'OV_LOCAL_ROOT_KEY' 'config.json' 8765
Start-Env '公司' 'OV_COMPANY_ROOT_KEY' 'config.company.local.json' 8766
Write-Host ""
Write-Host "提示：停止某个环境用 .\stop.ps1 8765 或 .\stop.ps1 8766"
