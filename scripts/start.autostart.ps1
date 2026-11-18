# 登录自启：确保 Docker / openviking 容器就绪，再拉起本地与公司两个控制台
#
# 由计划任务「OV-Memory-Console-Autostart」在用户登录 1 分钟后调用（Windows PowerShell 5.1）。
# 幂等：端口已在监听就跳过；密钥只在运行时从本机配置读取，不写进任务或本文件。
# 兼容性：只用 5.1 也支持的写法（Add-Content 而不是 Out-File -Path；正则而不是 Select-String.LineNumber）。

$ErrorActionPreference = 'Continue'
$repo = Split-Path $PSScriptRoot -Parent
$logDir = Join-Path $repo 'data'
$log = Join-Path $logDir 'autostart.log'
New-Item -ItemType Directory -Path $logDir -Force | Out-Null

function Say([string]$message) {
    $line = "$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')  $message"
    try { Add-Content -Path $log -Value $line -Encoding UTF8 } catch { }
    Write-Host $line
}

function Test-Port([int]$port) {
    try {
        $conn = Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction Stop
        return [bool]$conn
    } catch {
        try {
            $client = New-Object System.Net.Sockets.TcpClient
            $client.Connect('127.0.0.1', $port)
            $client.Close()
            return $true
        } catch { return $false }
    }
}

function Wait-Port([int]$port, [int]$seconds) {
    $rounds = [Math]::Ceiling($seconds / 3)
    for ($i = 0; $i -lt $rounds; $i++) {
        if (Test-Port $port) { return $true }
        Start-Sleep -Seconds 3
    }
    return $false
}

Say '=== 自启开始 ==='

# ---- 1. Docker Desktop ----
$engine = docker info --format '{{.ServerVersion}}' 2>$null
if (-not $engine) {
    Say 'Docker 引擎未就绪，尝试启动 Docker Desktop'
    $exe = 'C:\Program Files\Docker\Docker\Docker Desktop.exe'
    if (Test-Path $exe) { Start-Process $exe }
    for ($i = 0; $i -lt 60; $i++) {
        Start-Sleep -Seconds 5
        $engine = docker info --format '{{.ServerVersion}}' 2>$null
        if ($engine) { break }
    }
}
Say "Docker 引擎: $(if ($engine) { $engine } else { '不可用' })"

# ---- 2. openviking 容器 ----
if ($engine) {
    $state = (docker inspect openviking --format '{{.State.Status}}' 2>$null)
    if ($state -ne 'running') {
        docker start openviking | Out-Null
        Say "openviking 容器已启动（原状态: $(if ($state) { $state } else { '未知' })）"
    } else {
        Say 'openviking 容器已在运行'
    }
    if (-not (Wait-Port 1933 180)) { Say '警告：1933 在 180 秒内未就绪' }
    # 端口通了不代表能干活：OV 冷启动时还在加载模型，控制台此时起会卡住
    $ready = $false
    for ($i = 0; $i -lt 60; $i++) {
        try {
            $resp = Invoke-WebRequest -Uri 'http://127.0.0.1:1933/health' -TimeoutSec 5 -UseBasicParsing -ErrorAction Stop
            if ($resp.StatusCode -eq 200) { $ready = $true; break }
        } catch { }
        Start-Sleep -Seconds 5
    }
    Say ("OV 健康检查: " + $(if ($ready) { '就绪' } else { '5 分钟内未就绪' }))
}

# ---- 3. 读取密钥（运行时读取，不落盘）----
$localKey = $env:OV_LOCAL_ROOT_KEY
if (-not $localKey) {
    $conf = Join-Path $env:USERPROFILE '.openviking\ov.conf'
    if (Test-Path $conf) {
        try { $localKey = (Get-Content $conf -Raw | ConvertFrom-Json).server.root_api_key }
        catch { Say "本地密钥解析失败: $($_.Exception.Message)" }
    }
}

$companyKey = $env:OV_COMPANY_ROOT_KEY
if (-not $companyKey) {
    $inventory = Join-Path $env:USERPROFILE '.openviking\key-inventory.md'
    if (Test-Path $inventory) {
        try {
            # 显式 UTF-8：5.1 的 Get-Content -Raw 会按 ANSI 解码，中文/上下文匹配会失败
            $text = [System.IO.File]::ReadAllText($inventory, [System.Text.Encoding]::UTF8)
            # 「Root API Key」标题后第一个代码块里的第一行
            if ($text -match '(?s)Root API Key.*?```\s*\r?\n\s*([^\r\n`]+)') {
                $companyKey = $Matches[1].Trim()
            }
        } catch { Say "公司密钥解析失败: $($_.Exception.Message)" }
    }
}
Say "密钥: 本地$(if ($localKey) { '已获取' } else { '缺失' }) / 公司$(if ($companyKey) { '已获取' } else { '缺失' })"

# ---- 4. 两个控制台 ----
function Start-Console([string]$name, [int]$port, [string]$configName, [string]$rootKey) {
    if (Test-Port $port) { Say "$name 已在 $port 运行，跳过"; return }
    if (-not $rootKey) { Say "$name 缺少 root key，跳过"; return }
    $env:OV_ROOT_KEY = $rootKey
    $env:OV_CONSOLE_CONFIG = $configName
    # 起进程 + 等端口；没起来再重试一次（OV 刚就绪时首次启动仍可能超时）
    for ($attempt = 1; $attempt -le 2; $attempt++) {
        try {
            Start-Process python -ArgumentList 'app.py' -WorkingDirectory $repo -WindowStyle Hidden -ErrorAction Stop
        } catch {
            Say "$name 启动进程失败: $($_.Exception.Message)"
            return
        }
        if (Wait-Port $port 120) { Say "$name 已启动 http://127.0.0.1:$port/"; return }
        Say "$name 第 $attempt 次启动未监听端口 $port，继续重试"
    }
    Say "$name 启动失败，端口 $port 未监听"
}

Start-Console '本地控制台' 8765 'config.json' $localKey
Start-Console '公司控制台' 8766 'config.company.local.json' $companyKey   # 本地实例用这份（容器镜像用 config.company.json）

Say '=== 自启结束 ==='
