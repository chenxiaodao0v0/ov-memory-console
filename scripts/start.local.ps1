# 本地环境启动脚本（local profile）
#
#   - 配置文件  config.json（http://localhost:1933，account=demo）
#   - 端口      8765
#   - 登记库    shares.db
#   - 根密钥    从环境变量 OV_LOCAL_ROOT_KEY 读，不写进任何文件
#
# 用法：
#   $env:OV_LOCAL_ROOT_KEY = "<本地 root key>"
#   .\start.local.ps1

$ErrorActionPreference = 'Stop'
Set-Location (Split-Path $PSScriptRoot -Parent)

if (-not $env:OV_LOCAL_ROOT_KEY) {
    Write-Host "[错误] 未设置 OV_LOCAL_ROOT_KEY" -ForegroundColor Red
    Write-Host "  请先执行：" -ForegroundColor Yellow
    Write-Host '  $env:OV_LOCAL_ROOT_KEY = "<本地 root key>"' -ForegroundColor Yellow
    exit 1
}

$env:OV_ROOT_KEY = $env:OV_LOCAL_ROOT_KEY
$env:OV_CONSOLE_CONFIG = 'config.json'

Write-Host "启动本地控制台..." -ForegroundColor Cyan
Write-Host "  配置: config.json"
Write-Host "  目标: http://localhost:1933 (account=demo)"
Write-Host "  端口: http://127.0.0.1:8765/"
Write-Host ""

python app.py
