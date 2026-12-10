# 发布脚本：升版本号 + 更新 CHANGELOG 头部 + 打 tag
#
# 用法：
#   .\release.ps1 0.2.1 "修复 xxx"      # 修订号
#   .\release.ps1 0.3.0 "新增 xxx"      # 次版本
#
# 做的事：
#   1. 校验工作区干净（避免把未完成改动打进版本）
#   2. 写 VERSION
#   3. git add/commit
#   4. 打 tag v<版本>
#
# 不会自动 push —— 远端由你决定何时推。

param(
    [Parameter(Mandatory = $true)][string]$Version,
    [Parameter(Mandatory = $true)][string]$Message
)

$ErrorActionPreference = 'Stop'
Set-Location (Split-Path $PSScriptRoot -Parent)

if ($Version -notmatch '^\d+\.\d+\.\d+$') {
    Write-Host "[错误] 版本号格式应为 x.y.z，收到：$Version" -ForegroundColor Red
    exit 1
}

$dirty = git status --porcelain
if ($dirty) {
    Write-Host "[错误] 工作区有未提交改动，先提交或暂存：" -ForegroundColor Red
    $dirty | ForEach-Object { Write-Host "  $_" }
    exit 1
}

$old = (Get-Content VERSION -Raw).Trim()
Set-Content -Path VERSION -Value "$Version`n" -NoNewline -Encoding utf8

# 在 CHANGELOG 顶部插入新版本小节
$changelog = Get-Content CHANGELOG.md -Raw
$marker = '---'
$idx = $changelog.IndexOf($marker)
if ($idx -lt 0) { Write-Host "[错误] CHANGELOG.md 找不到分隔线" -ForegroundColor Red; exit 1 }
$today = Get-Date -Format 'yyyy-MM-dd'
$section = @"

## $Version — $today

### 变更

- $Message

---

"@
$newChangelog = $changelog.Substring(0, $idx) + $section.TrimStart() + "`n" + $changelog.Substring($idx + $marker.Length).TrimStart()
Set-Content -Path CHANGELOG.md -Value $newChangelog -Encoding utf8

git add VERSION CHANGELOG.md
git commit -q -m "release: v$Version — $Message"
git tag -a "v$Version" -m "v$Version — $Message"

Write-Host "已发布 v$Version（原 v$old）" -ForegroundColor Green
Write-Host "  提交: $(git rev-parse --short HEAD)"
Write-Host "  提醒: 控制台需重启才会显示新版本号"
Write-Host "  推送: git push origin main --tags"
