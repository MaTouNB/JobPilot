param(
    [ValidateSet("start", "status", "stop")]
    [string]$Action = "status",
    [int]$Port = $(if ($env:BOSS_CDP_PORT) { [int]$env:BOSS_CDP_PORT } else { 9333 }),
    [string]$ProfileDir = $(if ($env:BOSS_PROFILE) { $env:BOSS_PROFILE } else { Join-Path $HOME ".jobpilot\chrome-profile" })
)

$CdpUrl = "http://127.0.0.1:$Port/json/version"
$StartUrl = "https://www.zhipin.com/web/geek/chat"

function Get-CdpInfo {
    try {
        return Invoke-RestMethod -Uri $CdpUrl -TimeoutSec 2 -ErrorAction Stop
    } catch {
        return $null
    }
}

if ($Action -eq "status") {
    $info = Get-CdpInfo
    if ($null -eq $info) {
        Write-Host "状态：未运行（$CdpUrl 无响应）"
        exit 1
    }
    Write-Host "状态：运行中（端口 $Port）"
    Write-Host "Browser：$($info.Browser)"
    exit 0
}

if ($Action -eq "stop") {
    Write-Host "为避免损坏 Chrome Profile，请直接关闭 JobPilot 专用 Chrome 窗口。"
    exit 0
}

$existing = Get-CdpInfo
if ($null -ne $existing) {
    Write-Host "专用 Chrome 已在运行中（端口 $Port），无需重复启动。"
    exit 0
}

$chromeCandidates = @(
    "$env:ProgramFiles\Google\Chrome\Application\chrome.exe",
    "${env:ProgramFiles(x86)}\Google\Chrome\Application\chrome.exe",
    "$env:LocalAppData\Google\Chrome\Application\chrome.exe"
)
$chrome = $chromeCandidates | Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $chrome) {
    Write-Error "未找到 Chrome，请安装 Google Chrome 或手动带 --remote-debugging-port=$Port 启动。"
    exit 1
}

New-Item -ItemType Directory -Force -Path $ProfileDir | Out-Null
Write-Host "正在启动 JobPilot 专用 Chrome（端口 $Port，Profile: $ProfileDir）..."
Start-Process -FilePath $chrome -ArgumentList @(
    "--user-data-dir=$ProfileDir",
    "--remote-debugging-address=127.0.0.1",
    "--remote-debugging-port=$Port",
    "--no-first-run",
    "--no-default-browser-check",
    $StartUrl
)
Write-Host "已启动，请在该窗口手动完成 BOSS 直聘登录。"
