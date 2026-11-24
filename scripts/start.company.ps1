# 公司环境启动脚本（company profile）
#
# 与本地版的区别：
#   - 配置文件      config.company.local.json（本地实例专用：端口 8766、独立的库与日志）
#   - 端口          8766（避开本地 8765，可同时运行）
#   - 账本库        PostgreSQL（OV_DB_URL 指向公司 PG 的独立库，与本地数据完全隔离）
#   - 审计日志      audit.company.log
#   - 根密钥        从环境变量 OV_COMPANY_ROOT_KEY 读，不写进任何文件
#
# 用法：
#   $env:OV_COMPANY_ROOT_KEY = "<公司 root key>"
#   $env:OV_DB_URL = "postgresql://user:pass@pg-host:5432/ov_console_company"
#   .\start.company.ps1
#
# 找不到密钥或连接串时脚本会直接报错退出，不会用错环境的 key / 库。

$ErrorActionPreference = 'Stop'
Set-Location (Split-Path $PSScriptRoot -Parent)

if (-not $env:OV_COMPANY_ROOT_KEY) {
    Write-Host "[错误] 未设置 OV_COMPANY_ROOT_KEY" -ForegroundColor Red
    Write-Host "  请先执行：" -ForegroundColor Yellow
    Write-Host '  $env:OV_COMPANY_ROOT_KEY = "<公司环境 root key>"' -ForegroundColor Yellow
    exit 1
}

# ovclient 只认 OV_ROOT_KEY，这里把公司密钥映射过去
$env:OV_ROOT_KEY = $env:OV_COMPANY_ROOT_KEY
$env:OV_CONSOLE_CONFIG = 'config.company.local.json'

Write-Host "启动公司环境控制台..." -ForegroundColor Cyan
Write-Host "  配置: config.company.local.json"
Write-Host "  目标: https://intra-dev-openviking-memory.exexm.com (account=default)"
Write-Host "  端口: http://127.0.0.1:8766/"
Write-Host ""

python app.py
