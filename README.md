# GitHub Release 自动更新（国内加速版）

用 GitHub Releases 当文件仓库，客户端经国内镜像下载更新包。免绑卡、免实名、不限下载流量。

**文档导航**

- 📘 [完整使用说明](docs/USAGE.md) —— GitHub 怎么设置、镜像怎么写、Go/Node/Python/PowerShell/C# 更新代码示例、排错表
- ⚡ 只想跑起来：直接看下面的「三、发布端」和「四、客户端接入」
- 🧩 可编译示例：[`examples/go`](examples/go)（已编译验证）、[`examples/node`](examples/node)（已运行验证）


## 一、镜像实测结论（2026-12-07，本机中国电信）

两种写法都要会，因为不同站只认其中一种：

- **A 形** `<镜像>/https://github.com/owner/repo/...`
- **B 形** `<镜像>/github.com/owner/repo/...`（去掉协议头）

| 镜像（配置里就填这个） | 可用写法 | 实测速度 | 拖 raw 清单 | 备注 |
|---|---|---|---|---|
| `ghgo.de5.net` | A / B 都行 | **424 KB/s** | ✅ | 用 HEAD 探会假性 502，GET 正常 |
| `fastgit.cc` | **仅 A 形** | 459 KB/s（已缓存） | ✅（仅 A 形） | 冷门资产首次拉取会超时，缓存后很快 |
| `gh-proxy.com` | A / B 都行 | 200–273 KB/s | ✅ | 最稳的一个 |
| `www.gh-proxy.cn/github` | base 自带 `/github`，后面再接 host | 229 KB/s | ✅ | 填 `https://www.gh-proxy.cn/github` |
| `gh.07150721.xyz` | 仅 B 形 | 65 KB/s | ✅ | |
| `gh.nxnow.top` | A / B 都行 | 37 KB/s | ✅ | 能用但慢，排最后 |
| `ghproxy.net` | B 形 | 25 KB/s | ✅ | 兜底 |
| `xiake.pro/github` | — | — | ❌ | 返回的是网页，不是代理 |
| `github.akams.cn` | — | — | ❌ | 本机连接被拒（10061） |

所有可用镜像下载同一文件的 SHA256 完全一致（`7451FBBF37FE`），是透明转发。

**实测里最容易踩的两点：**

1. `fastgit.cc` 对**没人下过的新包**会先回源，30 秒读超时基本必然触发；同一个包第二次下（已被缓存）能跑到 450 KB/s。所以它不适合排在第一位，只适合当“再来一次说不定更快”的备选。
2. `ghgo.de5.net` 用 HEAD 探活会返回 502，看起来像挂了，实际 GET 正常——探活别用 HEAD。

客户端（`updater.py` / `update.ps1`）现在对每个镜像**同时尝试 A 形和 B 形**，配置里只写 base 就行，不用记哪个站认哪种写法。


## 二、目录结构

```
github-auto-update/
├─ config/update.json          发布端+客户端共用的配置（仓库、镜像、清单地址）
├─ tools/release.ps1           打包产物 → 算 SHA256 → 传 Release → 生成 latest.json
├─ tools/make-manifest.ps1     从已存在的 Release 反向重建 latest.json
├─ client/updater.py           通用更新器（Python 3.8+，跨平台）
├─ client/update.ps1           Windows 版更新器（走系统自带 curl.exe）
├─ test/                       联调用的样例清单与配置
└─ dist/latest.json            生成的清单
```

## 三、发布端（只做一次准备 + 每次发版一条命令）

1. 仓库已就绪：`yuan71058/update-channel`（公开）。`config/update.json` 里的 `repo` 和 `manifestUrls` 已经指向它。
2. 认证：脚本会自动从 git 凭据管理器取 token（本机已缓存，`repo` 权限够用）；也可以显式设 `GH_TOKEN`。
3. 发版（**不需要安装 gh**）：

```powershell
python tools\publish.py --version 1.2.3 --files "build\*.fpk","build\*.zip" --notes "修复播放卡顿" --push-manifest
```

- `--push-manifest`：把清单同步提交到仓库根目录，`raw.githubusercontent.com/.../main/latest.json` 这个固定地址立刻生效
- `--prerelease`：标记为预发布，不会成为 `releases/latest`，适合灰度
- `--delete`：发完立刻删掉这个 release，用来空跑验证链路

如果你更习惯 GitHub CLI，`tools\release.ps1` 是等价实现（需要 `gh auth login`）。

生成的清单长这样：

```json
{
  "app": "fnos-play",
  "version": "1.7.1",
  "channel": "stable",
  "tag": "v1.7.1",
  "repo": "yuan71058/update-channel",
  "published_at": "2026-12-07T11:54:53Z",
  "notes": "修复播放卡顿",
  "assets": [
    {
      "name": "fnos-play-1.7.1-win-x64.exe",
      "platform": "win-x64",
      "size": 985088,
      "sha256": "7451FBBF...",
      "url": "https://github.com/yuan71058/update-channel/releases/download/v1.7.1/fnos-play-1.7.1-win-x64.exe"
    }
  ]
}
```

客户端只需要清单地址，镜像前缀是它自己拼的，所以换镜像不用重新发版。

## 四、客户端接入

**Python（跨平台，推荐给 NAS 应用/服务端）**

```bash
python client/updater.py check  --config config/update.json --current 1.2.2
python client/updater.py update --config config/update.json --current 1.2.2 \
        --out ./downloads --platform linux-x64
```

**Windows（PowerShell，适合打包进 exe/客户端）**

```powershell
.\client\update.ps1 -Config .\config\update.json -Current 1.2.2 -OutDir D:\updates -Platform win-x64
.\client\update.ps1 -Config .\config\update.json -Current 1.2.2 -Apply "install.bat"
```

两个都只往 stdout 吐一行 JSON，宿主程序直接解析：

```json
{"status":"downloaded","version":"1.7.1","file":"...","size":985088,"sha256":"7451...","source":"https://ghgo.de5.net/...","notes":"..."}
{"status":"up_to_date","current":"1.7.1","latest":"1.7.1"}
{"status":"failed","error":"所有清单地址都失败: ..."}
```

退出码：`0` 成功（含已最新）、`1` 失败。

## 五、更新器做了什么

1. **清单多地址**：按 `manifestUrls` 顺序试，任一成功即用；`releases/latest/download/latest.json` 这个地址永远指向最新版。
2. **镜像回退**：默认 `preferMirror: true`，先试镜像再试 GitHub 直连；每个镜像失败重试 1 次，全部失败才报错。已实测：伪造一个不存在的镜像放在第一位，能自动跳到第二个并下载成功。
3. **断点续传**：下载写 `.part` 文件，带 `Range` 头续传；服务端不认 Range 就自动从头下。已实测：预置 90% 分片后只补下剩余部分，哈希校验通过。
4. **完整性**：SHA256 不符直接删分片重下，绝不把坏包交给安装程序。
5. **原子落地**：校验通过才 `rename` 成正式文件名，中途断网不会留半个 exe 被误执行。

## 六、必须知道的几个限制

- **单文件上限 2 GiB**，超过要 `7z -v1900m` 分卷，每卷单独列进 assets；总大小和下载流量 GitHub 不收费，也不限。
- **别用仓库 raw 链接发安装包**：git 推 100 MB 以上直接拒，raw 高并发会被 GitHub 限流。清单和资产都走 Release。
- **镜像会随时挂**：`ghproxy.net` 今天只有 25 KB/s，`hub.gitmirror.com`/`ghfast.top`/`gh.llkk.cc` 今天直接超时。所以把 `mirrors` 做成可远程下发的配置（比如清单里附一份），别写死在 exe 里。
- **上传必须带 Content-Length**：`uploads.github.com` 对没有显式长度、靠 chunked 传的请求直接回 502（实测）。`publish.py` 用 `http.client` 分块发送并显式声明长度，别改回把文件对象丢给 urllib。
- **自更新替换自身**：Windows 上正在运行的 exe 不能被覆盖。正确做法是更新器只负责下载+校验，然后由一个独立的 `install.bat` 等进程退出后替换：```bat
@echo off
:wait
tasklist /fi "imagename eq fnos-play.exe" 2>nul | find /i "fnos-play.exe" >nul && (timeout /t 1 >nul & goto wait)
move /y "%~dp0fnos-play-1.7.1-win-x64.exe" "%LOCALAPPDATA%\fnos-play\fnos-play.exe"
start "" "%LOCALAPPDATA%\fnos-play\fnos-play.exe"
```

## 七、本地自测（不碰真实仓库）

```powershell
# 1. 生成一份清单（不上传）
.\tools\release.ps1 -Version 1.7.1 -Files .\test\build\* -NoUpload

# 2. 起个本地静态服务，把 test\manifest-live.json 当清单
python -m http.server 8765 --bind 127.0.0.1 -d .\test

# 3. 用 test\config-test.json 跑更新器
python .\client\updater.py update --config .\test\config-test.json --current 1.0.0 --out .\test\out-py
```
