<#
.SYNOPSIS
    把构建产物发到 GitHub Release（走系统网络直连，发布端不需要镜像），并生成 latest.json 清单

.EXAMPLE
    # 先登录一次： gh auth login   或   $env:GH_TOKEN='ghp_xxx'
    .\release.ps1 -Version 1.2.3 -Files .\build\*.zip, .\build\*.fpk -Notes "修复播放卡顿"

.EXAMPLE
    # 只生成清单不上传，用来本地自测
    .\release.ps1 -Version 1.2.3 -Files .\build\*.zip -NoUpload
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$Version,
    [Parameter(Mandatory)][string[]]$Files,
    [string]$Notes = '',
    [string]$Config = (Join-Path $PSScriptRoot '..\config\update.json'),
    [string]$Repo,
    [string]$Tag,
    [switch]$NoUpload,
    [switch]$Prerelease,
    [switch]$PushManifest
)

$ErrorActionPreference = 'Stop'
$cfg = Get-Content -LiteralPath $Config -Raw -Encoding UTF8 | ConvertFrom-Json
if (-not $Repo) { $Repo = $cfg.repo }
if (-not $Tag) { $Tag = '' + $cfg.tagPrefix + $Version }
$app = if ($cfg.app) { $cfg.app } else { ($Repo -split '/')[-1] }

# 平台识别：文件名里带 win-x64 / linux-arm64 / darwin-arm64 之类就自动归类
function Get-Platform([string]$name) {
    $rules = [ordered]@{
        'win-arm64' = 'win-arm64'; 'win64' = 'win-x64'; 'win-x64' = 'win-x64'; 'win32' = 'win-x86'; 'win-x86' = 'win-x86'; 'windows' = 'win-x64'
        'linux-arm64' = 'linux-arm64'; 'linux-x64' = 'linux-x64'; 'aarch64' = 'linux-arm64'; 'amd64' = 'linux-x64'
        'darwin-arm64' = 'mac-arm64'; 'mac-arm64' = 'mac-arm64'; 'macos' = 'mac-x64'; 'darwin-x64' = 'mac-x64'
    }
    $low = $name.ToLower()
    foreach ($k in $rules.Keys) { if ($low -like "*$k*") { return $rules[$k] } }
    return 'any'
}

$assets = @()
foreach ($f in (Get-ChildItem -Path $Files | Sort-Object Name)) {
    if ($f.Length -gt 2GB) { Write-Warning "$($f.Name) 超过 GitHub Release 单文件 2 GiB 上限，需要先拆分" }
    $hash = (Get-FileHash -LiteralPath $f.FullName -Algorithm SHA256).Hash
    $assets += [ordered]@{
        name     = $f.Name
        platform = Get-Platform $f.Name
        size     = $f.Length
        sha256   = $hash
        url      = "https://github.com/$Repo/releases/download/$Tag/$($f.Name)"
    }
    Write-Host ("  {0,-45} {1,10:N0} KB  {2}" -f $f.Name, ($f.Length / 1KB), $hash.Substring(0, 12)) -ForegroundColor DarkGray
}

$manifest = [ordered]@{
    app          = $app
    version      = $Version
    channel      = if ($Prerelease) { 'beta' } else { 'stable' }
    tag          = $Tag
    repo         = $Repo
    published_at = (Get-Date).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ssZ')
    notes        = $Notes
    assets       = $assets
}

$dist = Join-Path $PSScriptRoot '..\dist'
New-Item -ItemType Directory -Force -Path $dist | Out-Null
$manifestPath = Join-Path $dist 'latest.json'
$manifest | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath $manifestPath -Encoding UTF8

if ($NoUpload) {
    Write-Host "`n已生成清单（未上传）: $manifestPath" -ForegroundColor Green
    return
}

$gh = (Get-Command gh -ErrorAction SilentlyContinue).Source
if (-not $gh) { throw '未安装 GitHub CLI（winget install GitHub.cli），或改用 API + GH_TOKEN 上传' }

& $gh release view $Tag --repo $Repo *> $null
if ($LASTEXITCODE -ne 0) {
    $args = @('release', 'create', $Tag, '--repo', $Repo, '--title', $Tag, '--notes', ($Notes ? $Notes : $Tag))
    if ($Prerelease) { $args += '--prerelease' }
    & $gh @args
    if ($LASTEXITCODE -ne 0) { throw 'gh release create 失败' }
}

$paths = (Get-ChildItem -Path $Files).FullName
& $gh release upload $Tag @paths --repo $Repo --clobber
if ($LASTEXITCODE -ne 0) { throw '上传失败' }

# 清单也作为 release 资产，客户端就能用 releases/latest/download/latest.json 这个固定地址
& $gh release upload $Tag $manifestPath --repo $Repo --clobber
if ($LASTEXITCODE -ne 0) { throw '上传清单失败' }

if (-not $Prerelease) { & $gh release edit $Tag --repo $Repo --latest | Out-Null }

# 同步一份到仓库根目录，这就是客户端检查版本用的固定地址：
# https://raw.githubusercontent.com/<repo>/main/latest.json
if ($PushManifest) {
    $repoRoot = Resolve-Path (Join-Path $PSScriptRoot '..')
    Copy-Item -LiteralPath $manifestPath -Destination (Join-Path $repoRoot 'latest.json') -Force
    Push-Location $repoRoot
    try {
        & git add latest.json
        & git -c user.name='release-bot' -c user.email='release-bot@users.noreply.github.com' commit -m "chore: 更新 latest.json -> $Version" | Out-Null
        & git push
        if ($LASTEXITCODE -ne 0) { Write-Warning '清单已写入本地，但 git push 失败，请手动推送' }
        else { Write-Host "已推送固定清单: latest.json ($Version)" -ForegroundColor Green }
    } finally { Pop-Location }
}

Write-Host "`n发布完成: https://github.com/$Repo/releases/tag/$Tag" -ForegroundColor Green
Write-Host "清单地址: https://github.com/$Repo/releases/latest/download/latest.json" -ForegroundColor Green
Write-Host "国内加速: https://ghgo.de5.net/github.com/$Repo/releases/latest/download/latest.json" -ForegroundColor Green
