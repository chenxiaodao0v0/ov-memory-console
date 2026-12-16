#!/usr/bin/env pwsh
<#
.SYNOPSIS
    以公司环境为基础启动 App（带 CDP 调试端口），供长官在打包前先测。

.DESCRIPTION
    打包前必须先跑这一步：用**公司控制台**（而不是本地 dev 实例）
    起一个带 --remote-debugging-port 的 App，把 CDP 地址交给长官测试。
    测试通过后再 `npm run build:win` 出安装包。

    为什么必须这样：
      · 本地 dev 控制台的 OV 是空数据，测不出真实问题
      · 安装包一旦发出去，界面问题只能靠再发一版修复

.PARAMETER Port
    CDP 端口，默认 9222。

.PARAMETER Build
    先跑 `npm run build:win`（生成 win-unpacked）再启动。默认用现有产物。

.PARAMETER Dev
    用 `npm run dev` 起开发模式（改代码即时生效，适合调试）。

.EXAMPLE
    # 打包前测试（默认用 dist/win-unpacked 的产物）
    pwsh app/scripts/dev-cdp.ps1

    # 指定端口
    pwsh app/scripts/dev-cdp.ps1 -Port 9223

    # 开发模式
    pwsh app/scripts/dev-cdp.ps1 -Dev
#>
param(
    [int]$Port = 9222,
    [switch]$Build,
    [switch]$Dev
)

$ErrorActionPreference = "Stop"
$appDir = Split-Path $PSScriptRoot -Parent
Set-Location $appDir

$companyConsole = "https://intra-dev-openviking-memory.exexm.com/admin"

# 1) 停掉正在运行的实例（单实例锁会让新实例直接退出）
Get-Process | Where-Object { $_.ProcessName -match 'OpenViking|记忆代理|electron' } |
    ForEach-Object {
        Write-Host "  停止 $($_.ProcessName) pid=$($_.Id)"
        Stop-Process -Id $_.Id -Force -ErrorAction SilentlyContinue
    }
Start-Sleep -Seconds 3

# 2) 可选：先构建
if ($Build) {
    Write-Host "  构建 App（npm run build:win）…"
    npm run build:win
    if ($LASTEXITCODE -ne 0) { throw "构建失败（exit $LASTEXITCODE）" }
}

# 3) 启动
Remove-Item Env:\ELECTRON_RUN_AS_NODE -ErrorAction SilentlyContinue
$env:OV_AGENT_CONSOLE_URL = $companyConsole

if ($Dev) {
    Write-Host "  启动开发模式（CDP $Port）：$companyConsole"
    # 源码模式（electron .），不产生安装包
    Start-Process -FilePath "cmd.exe" `
        -ArgumentList "/c", "npm start -- --remote-debugging-port=$Port" `
        -WorkingDirectory $appDir -WindowStyle Hidden
} else {
    $exe = Join-Path $appDir "dist\win-unpacked\OpenViking记忆代理.exe"
    if (-not (Test-Path $exe)) {
        throw "找不到 $exe —— 先执行 npm run build:win（或加 -Build）"
    }
    Write-Host "  启动打包版（CDP $Port）：$companyConsole"
    Start-Process -FilePath $exe -ArgumentList "--remote-debugging-port=$Port" `
        -WorkingDirectory (Split-Path $exe)
}

# 4) 等端口就绪
$ready = $false
for ($i = 0; $i -lt 40; $i++) {
    Start-Sleep -Milliseconds 800
    if (Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue) {
        $ready = $true
        break
    }
}
if (-not $ready) { throw "CDP 端口 $Port 没起来（看 App 是否崩溃）" }

# 5) 打印可测地址
$pages = Invoke-RestMethod "http://127.0.0.1:$Port/json" -TimeoutSec 10
$main = $pages | Where-Object { $_.type -eq "page" -and $_.url -like "*index.html*" } | Select-Object -First 1
Write-Host ""
Write-Host "  ================ 可以测试了 ================" -ForegroundColor Green
Write-Host "  CDP 地址 : http://127.0.0.1:$Port"
if ($main) { Write-Host "  页面地址 : $($main.url)"; Write-Host "  WS 地址  : $($main.webSocketDebuggerUrl)" }
Write-Host "  控制台   : $companyConsole"
Write-Host "  版本     : $((Get-Content (Join-Path $appDir 'package.json') -Raw | ConvertFrom-Json).version)"
Write-Host "  ===========================================" -ForegroundColor Green
Write-Host ""
Write-Host "  测试通过后再执行：cd app; npm run build:win"
