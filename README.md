<div align="center">

# GitHub Release 自动更新

**用 GitHub Releases 当文件仓库，客户端走国内镜像下载。免绑卡、免实名、不限流量。**

![status](https://img.shields.io/badge/status-working-brightgreen)
![mirrors](https://img.shields.io/badge/可用镜像-7%20个-blue)
![python](https://img.shields.io/badge/Python-3.8%2B-3776AB)
![powershell](https://img.shields.io/badge/PowerShell-7%2B-5391FE)
![go](https://img.shields.io/badge/Go-1.21%2B-00ADD8)
![node](https://img.shields.io/badge/Node-18%2B-339933)

[快速开始](#-快速开始) · [镜像列表](#-镜像加速) · [发布新版本](#-发版本) · [客户端接入](#-客户端接入) · [完整文档](docs/USAGE.md)

</div>

---

## 📖 这是什么

给独立开发者 / 小团队用的**软件自动更新骨架**。不用买对象存储、不用绑信用卡、不用备案域名，把安装包挂在 GitHub Release 上，客户端通过国内镜像下载，改一个 JSON 文件就算发版。

适合这些场景：

| 适合 ✅ | 不适合 ❌ |
|---|---|
| NAS 应用、桌面工具、小客户端的版本更新 | 每天百万次下载的分发 |
| 用户在内地、需要绕开 raw 下载慢的问题 | 需要 CDN 鉴权、防盗链的业务 |
| 想零成本起步，用户量几百到几万 | 单文件超过 2 GiB 又不想分卷 |
| 需要灰度、回滚、SHA256 完整性校验 | 必须私有分发（Release 直链得公开） |

**特性**

- 🔁 **固定地址查版本** —— 一个 URL 永不变，改文件即生效
- 🚀 **7 个国内镜像自动回退** —— 单个挂了不影响更新，全挂还有直连兜底
- ⏯️ **断点续传** —— `Range` + `.part`，下载一半断网不用重来
- 🔒 **SHA256 强制校验** —— 镜像不可信也没关系，坏包绝不落地
- 🧩 **多语言示例** —— Go / Node / Python / PowerShell / C#，都验证过能跑
- 📦 **发布一条命令** —— 打包、算哈希、建 Release、更新清单全自动

---

## 🎯 它是怎么工作的

```mermaid
flowchart LR
    subgraph PUB["发布端"]
        A["打包产物<br/>build/app.zip"] --> B["tools/publish.py"]
    end
    subgraph GH["GitHub"]
        C["Release<br/>app-1.2.3.zip + latest.json"]
        D["仓库根 latest.json"]
    end
    B --> C
    B --> D
    subgraph MIR["国内镜像"]
        M1["ghgo.de5.net"]
        M2["gh-proxy.com"]
        M3["其他 5 个镜像"]
    end
    C --> M1
    C --> M2
    C --> M3
    subgraph CLI["客户端"]
        E["拉取 latest.json"] --> F{"比版本号"}
        F -- "已最新" --> G["什么都不做"]
        F -- "有新版本" --> H["下载 .part 续传"]
        H --> I{"SHA256 校验"}
        I -- "不一致" --> H
        I -- "一致" --> J["原子替换并重启"]
    end
    M1 --> E
    M2 --> E
    M3 --> E
    D --> E
```

三个角色分清楚，后面所有细节都围绕它们：

| 角色 | 是什么 | 谁维护 |
|---|---|---|
| **Release 资产** | 真正的安装包，单文件 ≤ 2 GiB | 每次发版上传 |
| **清单 `latest.json`** | 版本号 + 下载地址 + SHA256 | 脚本自动生成 |
| **镜像** | 转发 GitHub 下载的国内代理 | 第三方，随时会挂 |

---

## ⚡ 快速开始

```powershell
# 0. 克隆
git clone https://github.com/yuan71058/update-channel.git
cd update-channel

# 1. 改成你自己的仓库
#    编辑 config/update.json，把 repo 和 manifestUrls 里的
#    yuan71058/update-channel 全部替换掉

# 2. 发第一版（不需要装 gh，复用 git 凭据）
python tools\publish.py --version 1.0.0 --files "build\*" --notes "首个版本" --push-manifest

# 3. 验证
python client\updater.py check --config config\update.json --current 0.0.0
# → {"status":"update_available","latest":"1.0.0",...}
```

三步之后，客户端只要 GET 下面这个地址就能知道有没有新版本：

```
https://raw.githubusercontent.com/<owner>/<repo>/main/latest.json
```

---

## 🚀 镜像加速

镜像不是「替换域名」，而是**把整条 GitHub 地址拼在镜像后面**。两种拼法都要会，因为不同站只认其中一种：

| 形式 | 拼法 | 例子 |
|---|---|---|
| **A 形** | `<镜像>/https://github.com/owner/repo/...` | `https://ghgo.de5.net/https://github.com/a/b/releases/download/v1/x.zip` |
| **B 形** | `<镜像>/github.com/owner/repo/...` | `https://ghgo.de5.net/github.com/a/b/releases/download/v1/x.zip` |

> 本项目客户端对每个镜像**同时尝试 A 形和 B 形**，配置里只写 base 就行，不用记哪个站认哪种写法。

### 可用镜像（2026-12-07 实测，本机中国电信）

| 镜像（配置里填这个） | 可用写法 | 实测速度 | 拖 raw 清单 | 备注 |
|---|---|:---:|:---:|---|
| `ghgo.de5.net` | A / B | **424 KB/s** | ✅ | 首选，最稳 |
| `gh-proxy.com` | A / B | 200–273 KB/s | ✅ | 次选 |
| `www.gh-proxy.cn/github` | base 自带 `/github` | 229 KB/s | ✅ | 填 `https://www.gh-proxy.cn/github` |
| `fastgit.cc` | **仅 A 形** | 459 KB/s（已缓存） | ✅ | 新包首次拉取容易超时，别排第一 |
| `gh.07150721.xyz` | 仅 B 形 | 65 KB/s | ✅ | 慢 |
| `gh.nxnow.top` | A / B | 37 KB/s | ✅ | 能用但慢 |
| `ghproxy.net` | B 形 | 25 KB/s | ✅ | 兜底 |

所有镜像下载同一文件的 SHA256 完全一致（`7451FBBF37FE`），是透明转发，没有二次加工。

### 两个必须知道的坑

1. **别用 HEAD 探活**。`ghgo.de5.net` 用 HEAD 会回 502，看着像挂了，实际 GET 完全正常。
2. **`fastgit.cc` 的首次回源**。没人下过的新包它得先去 GitHub 拉，30 秒读超时基本必然触发；同一个包第二次下（已缓存）能跑到 450 KB/s。所以它排在中后段，当「第二次机会」。

### 客户端回退顺序

```
镜像1/A → 镜像1/B → 镜像2/A → 镜像2/B → ... → GitHub 直连
```

每个镜像失败重试 1 次再换下一个；超时设 15–30 秒，别让一个坏镜像吃掉半分钟。想自己验一个新镜像？看 [完整文档 2.3 节](docs/USAGE.md#23-想自己验一个新镜像三条判据) 的三条判据（206 + 长度 + SHA256），只看状态码会被骗。

---

## 📦 发版本

### 一条命令

```powershell
python tools\publish.py --version 1.2.3 --files "build\*.zip","build\*.fpk" --notes "修复播放卡顿" --push-manifest
```

做的事：算 SHA256 → 建 tag `v1.2.3` → 传资产 → 生成并上传 `latest.json` → 把清单提交回仓库根目录。

### 参数

| 参数 | 作用 |
|---|---|
| `--version 1.2.3` | **必填**，版本号 |
| `--files "build\*.zip"` | **必填**，支持通配符，可传多个 |
| `--notes "..."` | 更新说明，会显示在客户端 |
| `--tag v1.2.3` | 默认 `v` + 版本号 |
| `--prerelease` | 预发布，**不会**成为 `releases/latest`，适合灰度 |
| `--push-manifest` | 同步根目录 `latest.json`（推荐每次都加） |
| `--delete` | 发完立即删除该 release，用于空跑验证 |
| `--repo owner/name` | 覆盖配置里的仓库 |

也支持用 GitHub CLI 的等价实现：`.\tools\release.ps1 -Version 1.2.3 -Files .\build\* -PushManifest`（需先 `gh auth login`）。

### 凭据怎么来

脚本按顺序找：`GH_TOKEN` / `GHTOK` / `GITHUB_TOKEN` 环境变量 → `git credential fill` 缓存的 OAuth token。

想用长期 token，去 GitHub → Settings → Developer settings → **Fine-grained tokens**，只勾目标仓库的 **Contents: Read and write**，90 天轮换一次即可。权限别开大。

### 灰度 / 回滚 / 大文件

- **灰度**：`--prerelease` 发出去，让指定设备把清单地址切到该 tag 验证，稳定后再发正式版
- **回滚**：不用删包。把根目录 `latest.json` 的 `version` 和 `assets` 改回旧版本提交一次即可（老包还在老 release 里）
- **> 2 GiB**：`7z a -v1900m` 分卷，把所有分卷一起传，客户端拼回完整文件后再校验

---

## 🔌 客户端接入

### 现成的两个客户端

```bash
# Python（跨平台，NAS / 服务端用）
python client/updater.py check  --config config/update.json --current 1.2.2
python client/updater.py update --config config/update.json --current 1.2.2 --out ./downloads --platform linux-x64
```

```powershell
# PowerShell（Windows 客户端用，走系统 curl.exe）
.\client\update.ps1 -Config .\config\update.json -Current 1.2.2 -OutDir D:\updates -Platform win-x64
```

两者都往 stdout 吐**一行 JSON**，宿主程序直接解析：

```json
{"status":"downloaded","version":"1.2.3","file":"...","size":48231872,"sha256":"7451...","source":"https://ghgo.de5.net/...","notes":"修复播放卡顿"}
{"status":"up_to_date","current":"1.2.3","latest":"1.2.3"}
{"status":"failed","error":"所有清单地址都失败: ..."}
```

退出码：`0` 成功（含已最新）、`1` 失败。

### 自己写客户端

七步流程，任何语言都通用：

1. **取清单** —— 多地址依次试，raw 地址加 `?t=时间戳` 绕过 5 分钟 CDN 缓存
2. **比版本** —— `remote > local` 才更新（按段做数字比较，`1.10.0 > 1.9.0`）
3. **选资产** —— 按 `platform` 或文件名匹配
4. **选地址** —— 镜像 A/B 形 + 直连，逐个试
5. **下载** —— 写 `.part`，带 `Range: bytes=<已有长度>-`
6. **校验** —— SHA256 不符就删分片重下，**这一步不能省**
7. **落地** —— 校验通过才 `rename`，然后替换 + 重启

已在本机验证过的完整示例：

| 语言 | 位置 | 验证方式 |
|---|---|---|
| **Go** | [`examples/go`](examples/go) | `go vet` 无告警、编译通过、实跑下载 1.8 MB 包并校验成功 |
| **Node** | [`examples/node`](examples/node) | 实跑 check + update 成功 |
| **Python** | [`client/updater.py`](client/updater.py) | 多镜像/续传/回退/幂等全部实测 |
| **PowerShell** | [`client/update.ps1`](client/update.ps1) | 实测下载 + SHA256 校验 |
| **C#** | [文档 5.6 节](docs/USAGE.md#56-cwpf--winforms--控制台) | 片段已用 `dotnet build` 编译验证 |
| **Windows 自更新** | [`examples/windows`](examples/windows) | 实机跑通：等待运行中的主程序退出 → 替换 → 备份清理 → bat 自删，退出码 0 |

Windows 上运行中的 exe 不能覆盖自己，必须交给独立进程。仓库里的 [`examples/windows/self-update.bat`](examples/windows/self-update.bat) 已经处理了等待超时强杀、替换重试、失败回滚和自删：

```bat
self-update.bat "%TEMP%\app-1.2.3.exe" "C:\app\app.exe" "app.exe" --silent
```

调用方式（C# / Python / Node / PowerShell 四种）、五个必踩的坑（CRLF、`timeout` 在重定向下失效、嵌套引号、UAC、自删）和自测脚本见 👉 **[examples/windows/README.md](examples/windows/README.md)**

**不想看到黑框**：bat 是控制台程序，自己隐藏不了。同目录提供 [`updater/`](examples/windows/updater) —— 用 Go 编成 `-H windowsgui` 的 `updater.exe`，没有控制台子系统，运行中窗口句柄恒为 `0`，参数与 bat 一致，逻辑（等待、重试、回滚、自删）完全相同：

```bat
updater.exe "%TEMP%\app-1.2.3.exe" "C:\app\app.exe" 12345 --silent
```

`go build -trimpath -ldflags "-H windowsgui -s -w" -o updater.exe .` 即可产出，约 2 MB，可直接随程序分发。

---

## 🗂 项目结构

```
update-channel/
├─ latest.json                 # 固定地址指向它（客户端查版本）
├─ config/update.json          # 仓库名、镜像顺序、清单地址
├─ tools/
│  ├─ publish.py               # 发布器：API 直传，免 gh（推荐）
│  ├─ release.ps1              # 发布器：走 gh CLI
│  └─ make-manifest.ps1        # 从已有 Release 反向重建清单
├─ client/
│  ├─ updater.py               # 参考客户端（Python）
│  └─ update.ps1               # 参考客户端（PowerShell）
├─ examples/
│  ├─ go/                      # Go 示例（可编译）
│  ├─ node/update.mjs          # Node 示例（可运行）
│  └─ windows/                 # 自更新：无窗口 updater.exe + bat + VBS 隐藏启动 + 四语言调用示例（实机验证）
├─ docs/USAGE.md               # 完整使用说明（8 章，含排错表）
└─ test/                       # 本地联调用样例清单与配置
```

---

## ⚠️ 限制与风险

| 项 | 说明 |
|---|---|
| 单文件大小 | Release 资产 **≤ 2 GiB**；git 推 > 100 MB 直接拒，所以包必须走 Release |
| 下载流量 | Release 资产**不限流量、不计费**；但别拿 raw 当 CDN 高并发拉大文件，会被限流 |
| API 频率 | 未认证 `api.github.com` **60 次/小时/IP**，所以版本检查走静态文件，别轮询 API |
| 缓存延迟 | raw 的内容有 **约 5 分钟 CDN 缓存**，加 `?t=` 时间戳可立即生效（已默认开启） |
| 仓库可见性 | **必须公开**。私有仓库下载要 token，等于把仓库密码发给所有用户 |
| 镜像可靠性 | 第三方服务，说关就关。配置里放 5–7 个，任意一个活着就不影响更新 |
| 完整性 | 镜像不改包，但**保证来自你自己的 SHA256 校验，不是来自镜像** |

---

## ❓ 常见问题

**Q：能用私有仓库吗？**
不能用于免登录直链。私有仓库所有下载都要 `Authorization` 头，客户端内置 token 等于公开凭据。

**Q：GitHub 会不会封号？**
正常发版不会。会被限流的是：拿 raw 当 CDN 给成千上万人高并发拉大文件、用 `api.github.com` 无认证高频轮询。每天检查一两次，用 Release 资产，完全没问题。

**Q：镜像挂了怎么办？**
7 个候选任意一个活着就行；全挂还有 GitHub 直连兜底（慢但能通）。要紧业务建议再加一级自建源（NAS + Cloudflare Tunnel 或对象存储）。

**Q：多久检查一次合适？**
启动时一次 + 每 24 小时一次足够。做成秒级轮询既浪费也会被限流。

**Q：版本号有什么要求？**
`1.2.3` 这种按段数字比较，`1.10.0 > 1.9.0` 正确。别超过四段。

更多细节（GitHub 逐步设置、C# 完整片段、9 类报错的处理）见 👉 **[docs/USAGE.md](docs/USAGE.md)**

---

<div align="center">

**如果这个项目帮你省下了对象存储的钱，点个 ⭐ 就行。**

`Latest: 0.0.1（占位）` · `Last sync: 2026-12-07`

</div>
