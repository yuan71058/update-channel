<#
.SYNOPSIS
    GitHub Releases 自动更新（Windows 版，依赖系统自带 curl.exe）

.EXAMPLE
    .\update.ps1 -Config ..\config\update.json -Current 1.2.3 -OutDir D:\updates -Platform win-x64
    .\update.ps1 -Config ..\config\update.json -Current 1.2.3 -Apply "install.bat"

.NOTES
    输出一行 JSON，退出码 0 成功（含已最新），1 失败。
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$Config,
    [string]$Current = '0.0.0',
    [string]$OutDir = '.\downloads',
    [string]$Platform,
    [string]$Apply,
    [switch]$Force
)

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$curl = (Get-Command curl.exe -ErrorAction SilentlyContinue).Source
if (-not $curl) { throw '找不到 curl.exe（Windows 10 1803+ 自带）' }

$cfg = Get-Content -LiteralPath $Config -Raw -Encoding UTF8 | ConvertFrom-Json
$mirrors = @($cfg.mirrors | Where-Object { $_ })
$prefer = if ($null -eq $cfg.preferMirror) { $true } else { [bool]$cfg.preferMirror }

function Get-Candidates([string]$url) {
    # A 形 <mirror>/https://github.com/... 与 B 形 <mirror>/github.com/... 都试
    $list = New-Object System.Collections.Generic.List[string]
    $hostpath = $url -replace '^https?://', ''
    if ($prefer) {
        foreach ($m in $mirrors) {
            $list.Add(($m.TrimEnd('/') + '/' + $url))
            $list.Add(($m.TrimEnd('/') + '/' + $hostpath))
        }
    }
    $list.Add($url)
    if (-not $prefer) {
        foreach ($m in $mirrors) {
            $list.Add(($m.TrimEnd('/') + '/' + $url))
            $list.Add(($m.TrimEnd('/') + '/' + $hostpath))
        }
    }
    return $list | Select-Object -Unique
}

function ConvertTo-Comparable([string]$v) {
    $p = ($v.TrimStart('vV') -split '[.\-+]') | ForEach-Object { if ($_ -match '^(\d+)') { [int]$Matches[1] } else { 0 } }
    $a = @($p) + @(0, 0, 0, 0)
    return ($a[0..3] -join '.')
}

function Test-Newer([string]$remote, [string]$local) {
    return ([version](ConvertTo-Comparable $remote)) -gt ([version](ConvertTo-Comparable $local))
}

# 1. 取清单
$manifest = $null
foreach ($u in $cfg.manifestUrls) {
    foreach ($c in Get-Candidates $u) {
        $target = $c
        if ($cfg.cacheBust -and $target -match 'raw\.githubusercontent\.com') {
            $sep = if ($target -match '\?') { '&' } else { '?' }
            $target = $target + $sep + 't=' + [DateTimeOffset]::UtcNow.ToUnixTimeSeconds()
        }
        try {
            $raw = & $curl -sSL --max-time 20 --retry 2 -A 'AutoUpdater/1.1' $target
            if ($LASTEXITCODE -eq 0 -and $raw) {
                $manifest = $raw | ConvertFrom-Json
                Write-Host "[manifest] OK $target" -ForegroundColor DarkGray
                break
            }
        } catch { }
    }
    if ($manifest) { break }
}
if (-not $manifest) {
    [pscustomobject]@{ status = 'failed'; error = '所有清单地址都失败' } | ConvertTo-Json -Compress
    exit 1
}

if (-not $Force -and -not (Test-Newer $manifest.version $Current)) {
    [pscustomobject]@{ status = 'up_to_date'; current = $Current; latest = $manifest.version } | ConvertTo-Json -Compress
    exit 0
}

# 2. 选资产
$asset = $manifest.assets | Where-Object { $Platform -and ("$($_.platform) $($_.name)" -like "*$Platform*") } | Select-Object -First 1
if (-not $asset) { $asset = $manifest.assets | Select-Object -First 1 }
if (-not $asset) {
    [pscustomobject]@{ status = 'failed'; error = '清单里没有 assets' } | ConvertTo-Json -Compress
    exit 1
}

New-Item -ItemType Directory -Force -Path $OutDir | Out-Null
$dest = Join-Path $OutDir $asset.name
$part = "$dest.part"

$used = $null; $lastErr = $null
foreach ($c in Get-Candidates $asset.url) {
    try {
        Write-Host "[download] $c" -ForegroundColor DarkGray
        # -C - 断点续传；速度低于 1KB/s 持续 30 秒则放弃，换下一个镜像
        & $curl -L -C - --retry 3 --retry-delay 2 --speed-limit 1024 --speed-time 30 `
            -A 'AutoUpdater/1.1' -o $part $c
        if ($LASTEXITCODE -ne 0) { throw "curl exit $LASTEXITCODE" }
        $hash = (Get-FileHash -LiteralPath $part -Algorithm SHA256).Hash
        if ($asset.sha256 -and $hash -ne $asset.sha256.ToUpper()) { throw "sha256 不匹配" }
        Move-Item -LiteralPath $part -Destination $dest -Force
        $used = $c
        break
    } catch {
        $lastErr = "$c -> $($_.Exception.Message)"
        Write-Host "  失败: $($_.Exception.Message)" -ForegroundColor Yellow
    }
}

if (-not $used) {
    [pscustomobject]@{ status = 'failed'; error = $lastErr } | ConvertTo-Json -Compress
    exit 1
}

if ($Apply) { Start-Process -FilePath 'cmd.exe' -ArgumentList '/c', $Apply -WorkingDirectory (Split-Path -Parent $dest) }

[pscustomobject]@{
    status  = 'downloaded'
    version = $manifest.version
    file    = $dest
    size    = (Get-Item -LiteralPath $dest).Length
    sha256  = (Get-FileHash -LiteralPath $dest -Algorithm SHA256).Hash
    source  = $used
    notes   = $manifest.notes
} | ConvertTo-Json -Compress
exit 0
