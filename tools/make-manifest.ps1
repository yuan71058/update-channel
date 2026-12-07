<#
.SYNOPSIS
    从已存在的 GitHub Release 重建 latest.json（换机器发布、或只是改说明时用）

.EXAMPLE
    .\make-manifest.ps1 -Tag v1.2.3
    .\make-manifest.ps1 -Tag v1.2.3 -Files .\build\*   # API 没返回 digest 时，用本地文件算哈希
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$Tag,
    [Parameter(Mandatory)][string]$Version,
    [string]$Notes = '',
    [string]$Config = (Join-Path $PSScriptRoot '..\config\update.json'),
    [string]$Repo,
    [string[]]$Files,
    [switch]$Push
)

$ErrorActionPreference = 'Stop'
$cfg = Get-Content -LiteralPath $Config -Raw -Encoding UTF8 | ConvertFrom-Json
if (-not $Repo) { $Repo = $cfg.repo }
$app = if ($cfg.app) { $cfg.app } else { ($Repo -split '/')[-1] }
$gh = (Get-Command gh -ErrorAction SilentlyContinue).Source
if (-not $gh) { throw '未安装 GitHub CLI' }

$rel = & $gh api "repos/$Repo/releases/tags/$Tag" | ConvertFrom-Json
if ($LASTEXITCODE -ne 0) { throw "取不到 release $Tag" }

$localHashes = @{}
if ($Files) {
    foreach ($f in (Get-ChildItem -Path $Files)) {
        $localHashes[$f.Name] = (Get-FileHash -LiteralPath $f.FullName -Algorithm SHA256).Hash
    }
}

function Get-Platform([string]$name) {
    $low = $name.ToLower()
    if ($low -match 'win-arm64') { return 'win-arm64' }
    if ($low -match 'win-(x64|amd64)|win64|\.exe$') { return 'win-x64' }
    if ($low -match 'win-x86|win32') { return 'win-x86' }
    if ($low -match 'arm64|aarch64') { return 'linux-arm64' }
    if ($low -match 'linux|\.fpk$|\.deb$|\.rpm$|\.tar\.gz$') { return 'linux-x64' }
    if ($low -match 'mac|darwin') { return 'mac-x64' }
    return 'any'
}

$assets = @()
foreach ($a in $rel.assets) {
    if ($a.name -eq 'latest.json') { continue }
    $sha = $localHashes[$a.name]
    if (-not $sha -and $a.digest) { $sha = ($a.digest -replace '^sha256:', '').ToUpper() }
    if (-not $sha) { Write-Warning "$($a.name) 没有哈希来源（API 未返回 digest，请用 -Files 指定本地文件）" }
    $assets += [ordered]@{
        name     = $a.name
        platform = Get-Platform $a.name
        size     = $a.size
        sha256   = $sha
        url      = $a.browser_download_url
    }
}

$manifest = [ordered]@{
    app          = $app
    version      = $Version
    channel      = if ($rel.prerelease) { 'beta' } else { 'stable' }
    tag          = $Tag
    repo         = $Repo
    published_at = $rel.published_at
    notes        = if ($Notes) { $Notes } else { $rel.body }
    assets       = $assets
}

$dist = Join-Path $PSScriptRoot '..\dist'
New-Item -ItemType Directory -Force -Path $dist | Out-Null
$manifestPath = Join-Path $dist 'latest.json'
$manifest | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath $manifestPath -Encoding UTF8
Write-Host "已生成: $manifestPath" -ForegroundColor Green

if ($Push) {
    & $gh release upload $Tag $manifestPath --repo $Repo --clobber
    Write-Host "已上传清单到 $Tag" -ForegroundColor Green
}
