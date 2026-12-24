<#
.SYNOPSIS
    GitHub Releases 自动更新（Windows 版，依赖系统自带 curl.exe）

.EXAMPLE
    .\update.ps1 -Config ..\config\update.json -Current 1.2.3 -OutDir D:\updates -Platform win-x64
    .\update.ps1 -Config ..\config\update.json -Current 1.2.3 -Platform win-x64 -Variant zh-dir
    .\update.ps1 -Config ..\config\update.json -Current 1.2.3 -Apply "install.bat"

.NOTES
    输出一行 JSON，退出码 0 成功（含已最新），1 失败。
    可选清单签名校验仅 Python 客户端支持；配置了 publicKey / requireSignature 时本脚本会直接失败，避免绕过验签。
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$Config,
    [string]$Current = '0.0.0',
    [string]$OutDir = '.\downloads',
    [string]$Platform,
    [string]$Variant,
    [string]$Apply,
    [switch]$Force
)

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$curl = (Get-Command curl.exe -ErrorAction SilentlyContinue).Source
if (-not $curl) { throw '找不到 curl.exe（Windows 10 1803+ 自带）' }

$cfg = Get-Content -LiteralPath $Config -Raw -Encoding UTF8 | ConvertFrom-Json
$mirrors = @($cfg.mirrors | Where-Object { $_ } | ForEach-Object { "$_".Trim().TrimEnd('/') })
$defaultMirror = if ($cfg.defaultMirror) { "$($cfg.defaultMirror)".Trim().TrimEnd('/') } else { '' }
if ($defaultMirror) { $mirrors = @($defaultMirror) + @($mirrors | Where-Object { $_ -ne $defaultMirror }) }
$mirrors = @($mirrors | Select-Object -Unique)
$prefer = if ($null -eq $cfg.preferMirror) { $true } else { [bool]$cfg.preferMirror }

if (($cfg.publicKey -and "$($cfg.publicKey)".Trim()) -or $cfg.requireSignature) {
    [pscustomobject]@{ status = 'failed'; error = '配置启用了清单签名（publicKey/requireSignature），PowerShell 客户端不支持验签，请改用 Python 客户端或移除该配置' } | ConvertTo-Json -Compress
    exit 1
}

function Test-GitHubUrl([string]$url) {
    try { $hostName = ([uri]$url).Host.ToLower() } catch { return $false }
    return @('github.com', 'raw.githubusercontent.com', 'objects.githubusercontent.com', 'codeload.github.com') -contains $hostName
}

function Get-Candidates([string]$url) {
    # 只有 GitHub 域名才套镜像；Gitee raw、自建对象存储、已带镜像前缀的地址原样请求
    if (-not (Test-GitHubUrl $url)) { return @($url) }
    $list = New-Object System.Collections.Generic.List[string]
    $hostpath = $url -replace '^https?://', ''
    if ($prefer) {
        foreach ($m in $mirrors) {
            $base = $m.TrimEnd('/')
            if ($url.StartsWith($base + '/')) { continue }
            $list.Add(($base + '/' + $url))
            $list.Add(($base + '/' + $hostpath))
        }
    }
    $list.Add($url)
    if (-not $prefer) {
        foreach ($m in $mirrors) {
            $base = $m.TrimEnd('/')
            if ($url.StartsWith($base + '/')) { continue }
            $list.Add(($base + '/' + $url))
            $list.Add(($base + '/' + $hostpath))
        }
    }
    return @($list | Select-Object -Unique)
}

function ConvertTo-Comparable([string]$v) {
    $p = ($v.TrimStart('vV') -split '[.\-+]') | ForEach-Object { if ($_ -match '^(\d+)') { [int]$Matches[1] } else { 0 } }
    $a = @($p) + @(0, 0, 0, 0)
    return ($a[0..3] -join '.')
}

function Test-Newer([string]$remote, [string]$local) {
    return ([version](ConvertTo-Comparable $remote)) -gt ([version](ConvertTo-Comparable $local))
}

function Normalize-Platform([string]$p) {
    if ([string]::IsNullOrWhiteSpace($p)) { return '' }
    $s = $p.Trim().ToLower().Replace('_', '-').Replace(' ', '-')
    $alias = @{
        'windows' = 'win'; 'win64' = 'win-x64'; 'win32' = 'win-x86'
        'amd64' = 'x64'; 'x86-64' = 'x64'; 'x86_64' = 'x64'
        'aarch64' = 'arm64'; 'darwin' = 'mac'; 'macos' = 'mac'; 'osx' = 'mac'
    }
    $parts = @($s -split '-' | Where-Object { $_ } | ForEach-Object { if ($alias.ContainsKey($_)) { $alias[$_] } else { $_ } })
    return ($parts -join '-')
}

function Normalize-Name([string]$n) {
    return (($n.ToLower() -replace '[^a-z0-9]+', '-') -replace '^-+|-+$', '')
}

function Select-Asset($manifest, [string]$platform, [string]$variant) {
    $raw = @($manifest.assets | Where-Object { $_ })
    if ($raw.Count -eq 0) { throw '清单里没有 assets' }

    $assets = @()
    foreach ($a in $raw) {
        $name = [string]$a.name
        if ([string]::IsNullOrWhiteSpace($name)) { throw '资产缺少 name' }
        if (-not $a.url -or "$($a.url)" -notmatch '^https?://') { throw "资产 $name 的 url 非法" }
        $sha = "$($a.sha256)".Trim()
        if ($sha -notmatch '^[0-9a-fA-F]{64}$') { throw "资产 $name 的 sha256 缺失或格式非法（必须为 64 位十六进制）" }
        $size = [int64]0
        if ($null -ne $a.size -and "$($a.size)" -ne '') {
            if (-not [int64]::TryParse("$($a.size)", [ref]$size) -or $size -le 0) { throw "资产 $name 的 size 非法" }
        }
        $assets += [pscustomobject]@{
            name     = $name
            url      = [string]$a.url
            sha256   = $sha.ToUpper()
            platform = [string]$a.platform
            variant  = [string]$a.variant
            size     = $size
        }
    }

    if ($variant) {
        $wantVariant = $variant.Trim().ToLower()
        $assets = @($assets | Where-Object { $_.variant.ToLower() -eq $wantVariant })
        if ($assets.Count -eq 0) {
            $avail = (@($raw | ForEach-Object { if ($_.variant) { [string]$_.variant } else { '(无)' } } | Select-Object -Unique) -join ', ')
            throw "没有 variant=$variant 的资产；可选: $avail"
        }
    }

    if ($platform) {
        $want = Normalize-Platform $platform
        $chosen = @($assets | Where-Object { (Normalize-Platform $_.platform) -eq $want })
        if ($chosen.Count -eq 0) {
            $chosen = @($assets | Where-Object { (Normalize-Name $_.name).Contains($want) })
        }
        if ($chosen.Count -eq 0) {
            $chosen = @($assets | Where-Object { (Normalize-Platform $_.platform) -eq 'any' })
        }
        if ($chosen.Count -eq 0) {
            $avail = (@($assets | ForEach-Object { "$($_.name)[$($_.platform)]" }) -join ', ')
            throw "没有匹配 platform=$platform 的资产；可选: $avail"
        }
        $assets = $chosen
    }

    if ($assets.Count -gt 1) {
        $names = (@($assets | ForEach-Object { $_.name }) -join ', ')
        throw "有 $($assets.Count) 个资产并列匹配（$names），请用 -Platform/-Variant 明确指定"
    }
    return $assets[0]
}

# 1. 取清单（check / update 共用：preferMirror + cacheBust）
$manifest = $null
foreach ($u in $cfg.manifestUrls) {
    foreach ($c in Get-Candidates $u) {
        $target = $c
        if ($cfg.cacheBust -and $target -match 'raw\.githubusercontent\.com') {
            $sep = if ($target -match '\?') { '&' } else { '?' }
            $target = $target + $sep + 't=' + [DateTimeOffset]::UtcNow.ToUnixTimeSeconds()
        }
        try {
            $raw = & $curl -sSL --max-time 20 --retry 2 -A 'AutoUpdater/1.2' $target
            if ($LASTEXITCODE -eq 0 -and $raw) {
                $manifest = $raw | ConvertFrom-Json
                [Console]::Error.WriteLine("[manifest] OK $target")
                break
            }
        } catch { }
    }
    if ($manifest) { break }
}
if (-not $manifest -or -not $manifest.version) {
    [pscustomobject]@{ status = 'failed'; error = '所有清单地址都失败' } | ConvertTo-Json -Compress
    exit 1
}

$needsUpdate = $Force -or (Test-Newer $manifest.version $Current) -or `
    (($manifest.allowDowngrade -eq $true) -and ((ConvertTo-Comparable $manifest.version) -ne (ConvertTo-Comparable $Current)))
if (-not $needsUpdate) {
    [pscustomobject]@{ status = 'up_to_date'; current = $Current; latest = $manifest.version } | ConvertTo-Json -Compress
    exit 0
}

# 2. 选资产（严格平台/变体匹配，sha256 缺失或格式非法直接失败）
try {
    $asset = Select-Asset $manifest $Platform $Variant
} catch {
    [pscustomobject]@{ status = 'failed'; error = $_.Exception.Message } | ConvertTo-Json -Compress
    exit 1
}

New-Item -ItemType Directory -Force -Path $OutDir | Out-Null
$dest = Join-Path $OutDir $asset.name
$part = "$dest.part"

$used = $null; $lastErr = $null
foreach ($c in Get-Candidates $asset.url) {
    try {
        [Console]::Error.WriteLine("[download] $c")
        # -C - 断点续传；速度低于 1KB/s 持续 30 秒则放弃，换下一个镜像
        & $curl -L -C - --retry 3 --retry-delay 2 --speed-limit 1024 --speed-time 30 `
            -A 'AutoUpdater/1.2' -o $part $c
        if ($LASTEXITCODE -ne 0) { throw "curl exit $LASTEXITCODE" }

        $actualSize = (Get-Item -LiteralPath $part).Length
        if ($asset.size -gt 0 -and $actualSize -ne $asset.size) {
            Remove-Item -LiteralPath $part -Force -ErrorAction SilentlyContinue
            throw "大小不匹配: 期望 $($asset.size)，实际 $actualSize"
        }
        $hash = (Get-FileHash -LiteralPath $part -Algorithm SHA256).Hash
        if ($hash -ne $asset.sha256) {
            Remove-Item -LiteralPath $part -Force -ErrorAction SilentlyContinue
            throw "sha256 不匹配: 期望 $($asset.sha256.Substring(0, 12))…，实际 $($hash.Substring(0, 12))…"
        }
        Move-Item -LiteralPath $part -Destination $dest -Force
        $used = $c
        break
    } catch {
        $lastErr = "$c -> $($_.Exception.Message)"
        [Console]::Error.WriteLine("  失败: $($_.Exception.Message)")
    }
}

if (-not $used) {
    [pscustomobject]@{ status = 'failed'; error = $lastErr } | ConvertTo-Json -Compress
    exit 1
}

if ($Apply) { Start-Process -FilePath 'cmd.exe' -ArgumentList '/c', $Apply -WorkingDirectory (Split-Path -Parent $dest) }

$result = [ordered]@{
    status  = 'downloaded'
    version = $manifest.version
    file    = $dest
    size    = (Get-Item -LiteralPath $dest).Length
    sha256  = (Get-FileHash -LiteralPath $dest -Algorithm SHA256).Hash
    source  = $used
    notes   = $manifest.notes
}
if ($asset.variant) { $result['variant'] = $asset.variant }
[pscustomobject]$result | ConvertTo-Json -Compress
exit 0