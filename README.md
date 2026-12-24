<div align="center">

# GitHub Release 自动更新

**用 GitHub Releases 当文件仓库，客户端走国内镜像下载。免绑卡、免实名、不限流量。**

> **⚠️ 当前用途**：本仓库同时提供通用自动更新模板，仓库根目录的 `latest.json` 已配置为 **FastGithub** 的正式更新清单（`app=fastgithub`，Windows 客户端读取 `win-x64` 资产）；`config/update.json` 为对应的发布配置。模板通用说明仍适用于其他项目，其他项目请使用自己的仓库与 `app` 标识。

![status](https://img.shields.io/badge/status-working-brightgreen)
![mirrors](https://img.shields.io/badge/可用镜像-11%20个-blue)
![python](https://img.shields.io/badge/Python-3.8%2B-3776AB)
![powershell](https://img.shields.io/badge/PowerShell-7%2B-5391FE)
![go](https://img.shields.io/badge/Go-1.21%2B-00ADD8)
![node](https://img.shields.io/badge/Node-18%2B-339933)

[快速开始](#-快速开始) · [镜像列表](#-镜像加速) · [发布新版本](#-发版本) · [客户端接入](#-客户端接入) · [自动化测试](#-自动化测试) · [清单签名](#-清单签名可选) · [请作者喝可乐](#-请作者喝可乐) · [完整文档](docs/USAGE.md)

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
- 🚀 **11 个国内镜像自动回退** —— 只对 GitHub 域名套镜像，单个挂了不影响更新，全挂还有直连兜底
- ⏯️ **断点续传** —— `Range` + `.part`，下载一半断网不用重来
- 🔒 **SHA256 强制校验 + 大小校验** —— 清单缺少/写错 `sha256` 直接报错，坏包和截断包绝不落地
- 🎯 **严格的资产选择** —— 标准化平台匹配 + 名称匹配 + `variant` 变体筛选，多个候选并列明确报错
- 🔐 **可选清单签名** —— Ed25519 签名 + 客户端内置公钥验签，零第三方依赖（见[清单签名](#-清单签名可选)）
- 🧩 **多语言示例** —— Go / Node / Python / PowerShell / C#，都验证过能跑
- 📦 **发布一条命令** —— 打包、算哈希、建 Release、更新清单全自动，失败非零退出、同名资产幂等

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
        M2["ghproxy.felicity.land"]
        M3["其他 9 个镜像"]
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

**三个配置原则（很重要）**

1. **`manifestUrls` 只写规范化地址**（GitHub raw + Release 回退，见 `config/update.json`），不要提前拼好镜像前缀；由客户端统一套一次镜像。否则 `preferMirror=true` 时会先生成一批「镜像套镜像」的无效 URL，白等很多次失败请求。
2. **只有 GitHub 域名才套镜像**（`github.com` / `raw.githubusercontent.com` / `objects.githubusercontent.com` / `codeload.github.com`）。Gitee raw、自建对象存储、已经带镜像前缀的地址都会原样请求，不会被套 11 个 GitHub 镜像。
3. **`defaultMirror` 指定默认加速镜像**，当前为 `https://ghgo.de5.net`：客户端无论 `mirrors` 顺序怎么排，都会先把它放在镜像候选第一位并在 `mirrors` 中自动去重，其余镜像再按 `mirrors` 顺序回退。

国内访问 raw 不稳时，可以直接把 Gitee raw 作为备用清单源加在 `manifestUrls` 末尾（普通 HTTPS 地址，不会被套镜像）：

```json
"manifestUrls": [
  "https://raw.githubusercontent.com/<owner>/<repo>/main/latest.json",
  "https://github.com/<owner>/<repo>/releases/latest/download/latest.json",
  "https://gitee.com/<owner>/<repo>/raw/main/latest.json"
]
```

### 可用镜像（2026-12-07 实测，新增镜像 2026-12-24 实测；本机中国电信）

| 镜像（配置里填这个） | 可用写法 | 实测速度 | 拖 raw 清单 | 备注 |
|---|---|:---:|:---:|---|
| `ghgo.de5.net` | A / B | **477–484 KB/s** | ✅ | **默认加速**（`defaultMirror`），首选，最稳 |
| `ghproxy.felicity.land` | A / B | **487–516 KB/s** | ✅ | 2026-12-24 新增，快且稳，主力备选 |
| `xsadwsd.kdns.fr` | A / B | **476–485 KB/s** | ✅ | 2026-12-24 新增，快且稳 |
| `gh-proxy.com` | A / B | 375–543 KB/s | ✅ | 次选 |
| `www.gh-proxy.cn/github` | base 自带 `/github` | 229 KB/s | ✅ | 填 `https://www.gh-proxy.cn/github` |
| `fastgit.cc` | **仅 A 形** | 454 KB/s（已缓存） | ✅ | B 形 404；新包首次拉取容易超时，别排第一 |
| `gh.07150721.xyz` | 仅 B 形 | 65 KB/s | ✅ | 慢 |
| `gh.nxnow.top` | A / B | 37 KB/s | ✅ | 能用但慢 |
| `ghproxy.icu` | A / B | 211–565 KB/s | ✅ | 2026-12-24 新增，首次请求偶发超时，重试后正常；放中后段 |
| `pull.525301.xyz` | **仅 A 形** | 71 KB/s | ✅ | 2026-12-24 新增，B 形 TLS 易超时；放兜底 |
| `ghproxy.net` | B 形 | 25 KB/s | ✅ | 兜底 |

所有可用写法下载同一文件的 SHA256 完全一致（`7451FBBF37FE`），是透明转发，没有二次加工。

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
| `--files "build\*.zip"` | **必填**，支持通配符，可传多个；同名文件、超过 2 GiB 会直接报错 |
| `--notes "..."` | 更新说明，会显示在客户端 |
| `--notes-file notes.md` | 从 UTF-8 文件读取更新说明（与 `--notes` 互斥） |
| `--tag v1.2.3` | 默认 `v` + 版本号 |
| `--prerelease` | 预发布，**不会**成为 `releases/latest`，适合灰度 |
| `--push-manifest` | 同步根目录 `latest.json`（推荐每次都加）；**提交或推送失败会让命令非零退出**，不再假成功 |
| `--allow-downgrade` | 清单写入 `allowDowngrade: true`，允许客户端回退到本版本（见回滚说明） |
| `--sign-key key.txt` | 用 Ed25519 私钥给清单签名（见[清单签名](#-清单签名可选)） |
| `--delete` | 发完立即删除该 release，用于空跑验证 |
| `--repo owner/name` | 覆盖配置里的仓库 |

重复发布同一个 tag 时，Release 会复用并同步本次说明；上传前会先列出已有资产——**同名且大小/哈希一致直接复用，同名但内容不同先删旧资产再上传**，不会因为资产已存在而失败。

也提供 GitHub CLI 版 `.\tools\release.ps1 -Version 1.2.3 -Files .\build\* -PushManifest`（需先 `gh auth login`）。它是基础替代方案：不支持 `--notes-file`、`--sign-key`、`--allow-downgrade`，`-PushManifest` 推送失败只告警不会让命令失败；需要这些能力请用 `publish.py`。

### 凭据怎么来

脚本按顺序找：`GH_TOKEN` / `GHTOK` / `GITHUB_TOKEN` 环境变量 → `git credential fill` 缓存的 OAuth token。

想用长期 token，去 GitHub → Settings → Developer settings → **Fine-grained tokens**，只勾目标仓库的 **Contents: Read and write**，90 天轮换一次即可。权限别开大。

### 灰度 / 回滚 / 大文件

- **灰度**：`--prerelease` 发出去，让指定设备把清单地址切到该 tag 验证，稳定后再发正式版
- **回滚**：客户端默认只在 `remote > local` 时更新，所以**只把根目录 `latest.json` 的 `version` 和 `assets` 改回旧版本，并不会让已经升级的客户端降级**（它只会影响还没升级的客户端）。正确做法二选一：
  1. **推荐：发一个版本号更高、内容回退的修复版**（例如 1.2.3 有问题就发 1.2.4，包内容用 1.2.2 或带修复的构建）。所有客户端都会正常“升级”到它，无需特殊逻辑。
  2. **显式降级**：在清单里加 `"allowDowngrade": true`（`publish.py --allow-downgrade` 会自动写入）。客户端只在 `remote != local` 且该标记为 `true` 时允许按清单版本下载，适合紧急回退；恢复稳定后请发一个正常的新版本并去掉该标记。单机应急也可以手动执行 `updater.py update --force`。
- **> 2 GiB**：`7z a -v1900m` 分卷，把所有分卷一起传，客户端拼回完整文件后再校验

---

## 🔌 客户端接入

### 现成的两个客户端

```bash
# Python（跨平台，NAS / 服务端用）
python client/updater.py check  --config config/update.json --current 1.2.2
python client/updater.py update --config config/update.json --current 1.2.2 --out ./downloads --platform linux-x64
python client/updater.py update --config config/update.json --current 1.2.2 --platform win-x64 --variant zh-dir
```

```powershell
# PowerShell（Windows 客户端用，走系统 curl.exe）
.\client\update.ps1 -Config .\config\update.json -Current 1.2.2 -OutDir D:\updates -Platform win-x64
.\client\update.ps1 -Config .\config\update.json -Current 1.2.2 -Platform win-x64 -Variant zh-dir
```

两者都往 stdout 吐**一行 JSON**（日志走 stderr），宿主程序直接解析：

```json
{"status":"downloaded","version":"1.2.3","file":"...","size":48231872,"sha256":"7451...","source":"https://ghgo.de5.net/...","notes":"修复播放卡顿"}
{"status":"up_to_date","current":"1.2.3","latest":"1.2.3"}
{"status":"failed","error":"所有清单地址都失败: ..."}
```

退出码：`0` 成功（含已最新）、`1` 失败。

补充约定：

- `check` 和 `update` 共用同一套清单获取逻辑，`preferMirror`、`cacheBust`、`publicKey` 验签对两个入口一致生效。
- **资产选择是严格的**：先标准化 `platform` 精确匹配（如 `windows-amd64` 等价 `win-x64`），再按文件名匹配，最后才兜底 `platform: "any"`；指定 `--variant` 时按 `assets[].variant` 精确筛选；找不到或多候选并列都会明确报错，不再随便取第一个。
- **`sha256` 是强制校验**：清单里缺失或不是 64 位十六进制直接报错；`size` 若填写，下载完成后还会核对实际字节数。
- 清单 `allowDowngrade: true` 时，`remote != local` 也视为可更新（用于显式回滚）；`--force` 可强制下载。
- 配置了 `publicKey` 时 Python 客户端会强制验证清单签名；PowerShell 客户端不支持验签，检测到 `publicKey`/`requireSignature` 会直接失败而不是跳过。

### 自己写客户端

七步流程，任何语言都通用：

1. **取清单** —— 多地址依次试；GitHub 地址套镜像（A/B 形）+ 直连，非 GitHub 地址原样请求；raw 地址加 `?t=时间戳` 绕过 5 分钟 CDN 缓存；如配置了公钥则验签
2. **比版本** —— `remote > local` 才更新（按段做数字比较，`1.10.0 > 1.9.0`）；`allowDowngrade: true` 时允许按清单版本降级
3. **选资产** —— 严格按标准化 `platform` / 文件名匹配，支持 `variant`；并列候选要报错
4. **校验清单** —— `assets[].sha256` 必须是 64 位十六进制，缺失/非法直接拒绝，不能变成可选
5. **下载** —— 写 `.part`，带 `Range: bytes=<已有长度>-`
6. **校验** —— 核对 `size`（若填写）+ SHA256，不符就删分片重下，**这一步不能省**
7. **落地** —— 校验通过才 `rename`，然后替换 + 重启

已在本机验证过的完整示例：

| 语言 | 位置 | 验证方式 |
|---|---|---|
| **Go** | [`examples/go`](examples/go) | `go vet` 无告警、编译通过；镜像仅 GitHub、强制 SHA256/`size`、`variant` 严格选包 |
| **Node** | [`examples/node`](examples/node) | `node --check` 通过；本地 mock HTTP 实跑 check + update（含 `variant`、并列报错）成功 |
| **Python** | [`client/updater.py`](client/updater.py) | 单元测试 + 本地 mock HTTP 覆盖多镜像/续传/截断/回退/幂等/签名/缓存绕过 |
| **PowerShell** | [`client/update.ps1`](client/update.ps1) | 本地 mock HTTP 实跑下载 + SHA256/size 校验 + `variant` 选择 + 并列报错 |
| **C#** | [文档 5.6 节](docs/USAGE.md#56-cwpf--winforms--控制台) | 片段已用 `dotnet build` 编译验证 |
| **Windows 自更新** | [`examples/windows`](examples/windows) | 实机跑通：正常替换退出码 0 且不误杀同名进程；启动失败退出码 4 回滚并保留 `.bak` |

Windows 上运行中的 exe 不能覆盖自己，必须交给独立进程。仓库里的 [`examples/windows/self-update.bat`](examples/windows/self-update.bat) 已经处理了等待超时强杀、替换重试、失败回滚和自删：

```bat
self-update.bat "%TEMP%\app-1.2.3.exe" "C:\app\app.exe" "app.exe" --silent
```

调用方式（C# / Python / Node / PowerShell 四种）、六个必踩的坑（CRLF、`timeout` 在重定向下失效、嵌套引号、UAC、自删、自删弹窗）和自测脚本见 👉 **[examples/windows/README.md](examples/windows/README.md)**

**不想看到黑框**：bat 是控制台程序，自己隐藏不了。同目录提供 [`updater/`](examples/windows/updater) —— 用 Go 编成 `-H windowsgui` 的 `updater.exe`，没有控制台子系统，运行中窗口句柄恒为 `0`，参数与 bat 一致，逻辑（等待、重试、回滚、自删）完全相同：

```bat
updater.exe "%TEMP%\app-1.2.3.exe" "C:\app\app.exe" 12345 --silent
```

`updater.exe` 还会用完整映像路径校验按进程名找到的进程（不会误杀同名程序），新版本启动失败会回滚旧版本、保留 `.bak` 并返回退出码 4；参数与 bat 兼容，第 3 个参数推荐直接传 PID。

`go build -trimpath -ldflags "-H windowsgui -s -w" -o updater.exe .` 即可产出，约 2 MB，可直接随程序分发。

---

## 🗂 项目结构

```
update-channel/
├─ latest.json                 # 占位模板清单（演示固定地址；Notepad5 用自己的仓库）
├─ config/update.json          # 仓库名、镜像顺序、规范化清单地址、可选验签公钥
├─ tools/
│  ├─ publish.py               # 发布器：API 直传，免 gh（推荐）
│  ├─ release.ps1              # 发布器：走 gh CLI
│  ├─ make-manifest.ps1        # 从已有 Release 反向重建清单
│  └─ gen-signing-key.py       # 生成 Ed25519 清单签名密钥
├─ client/
│  ├─ updater.py               # 参考客户端（Python）
│  ├─ update.ps1               # 参考客户端（PowerShell）
│  ├─ signing.py               # 清单签名/验签封装
│  └─ ed25519.py               # 零依赖 Ed25519 实现（RFC 8032）
├─ examples/
│  ├─ go/                      # Go 示例（可编译）
│  ├─ node/update.mjs          # Node 示例（可运行）
│  └─ windows/                 # 自更新：无窗口 updater.exe + bat + VBS 隐藏启动 + 四语言调用示例（实机验证）
├─ docs/USAGE.md               # 完整使用说明（含排错表、测试、签名）
└─ test/                       # 样例清单/配置 + 自动化测试 + JSON Schema 校验
```

---

## 🧪 自动化测试

```powershell
# 全部单元测试 + 本地 mock HTTP 测试（版本比较、镜像去重、资产选择、SHA 缺失/错误、Range 续传、下载截断、签名等）
python -m unittest discover -s test -p "test_*.py" -v

# 清单 JSON Schema 校验（内置 latest.json + test/manifest-*.json）
python test\validate_manifest.py
python test\validate_manifest.py dist\latest.json   # 指定文件
```

- 测试只用 Python 标准库（`unittest` + `http.server`），不需要联网或第三方包。
- `test/manifest.schema.json` 是清单的 JSON Schema（Draft 2020-12）；已安装 `jsonschema` 时校验脚本优先用它，否则使用等价的内置校验。
- Go / Node / PowerShell 示例也做了同步加固（镜像仅 GitHub、强制 SHA256、`variant`、严格资产选择），可用 `go vet ./...`、`node --check` 验证语法。

---

## 🔏 清单签名（可选）

默认的 SHA256 只能防止镜像篡改下载文件，防不住仓库/账号被入侵后同时改清单和哈希。需要更强保证时启用 Ed25519 清单签名：

```powershell
# 1. 生成密钥：私钥写进文件（务必保密、不要提交），同时打印公钥
python tools\gen-signing-key.py signing.key

# 2. 把输出里的 publicKey(Base64) 填进 config/update.json 的 publicKey，
#    需要强制验签再把 requireSignature 设为 true

# 3. 发布时加 --sign-key，清单会附带 signature 字段
python tools\publish.py --version 1.2.3 --files "build\*.zip" --sign-key signing.key --push-manifest
```

- 签名对象：去掉 `signature` 字段后的清单按 `json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))` 规范化后的 UTF-8 字节；`signature` 为 64 字节 Ed25519 签名的 Base64。
- 客户端（`client/updater.py`）在配置了 `publicKey` 时强制验签，缺签名、签名格式非法或验签失败都会拒绝清单；`requireSignature: true` 时缺少 `publicKey` 也会报错。
- `client/ed25519.py` 是零依赖的 RFC 8032 实现（已用官方测试向量验证），不装任何加密库也能用；PowerShell 客户端不支持验签，检测到 `publicKey`/`requireSignature` 会直接失败提示改用 Python 客户端。
- 签名只能保护“清单未被篡改”；私钥请离线保存并限制仓库写权限，泄露后立即轮换公钥并重新发版。

---

## ⚠️ 限制与风险

| 项 | 说明 |
|---|---|
| 单文件大小 | Release 资产 **≤ 2 GiB**；git 推 > 100 MB 直接拒，所以包必须走 Release |
| 下载流量 | Release 资产**不限流量、不计费**；但别拿 raw 当 CDN 高并发拉大文件，会被限流 |
| API 频率 | 未认证 `api.github.com` **60 次/小时/IP**，所以版本检查走静态文件，别轮询 API |
| 缓存延迟 | raw 的内容有 **约 5 分钟 CDN 缓存**，加 `?t=` 时间戳可立即生效（已默认开启） |
| 仓库可见性 | **必须公开**。私有仓库下载要 token，等于把仓库密码发给所有用户 |
| 镜像可靠性 | 第三方服务，说关就关。配置里放 5–11 个，任意一个活着就不影响更新 |
| 完整性 | 镜像不改包，但**保证来自你自己的 SHA256 校验，不是来自镜像** |
| 清单防篡改 | 默认只校验包哈希；仓库/账号可能被入侵时启用**可选 Ed25519 清单签名**，客户端内置公钥验签后再信任清单里的 SHA256 |

---

## ❓ 常见问题

**Q：能用私有仓库吗？**
不能用于免登录直链。私有仓库所有下载都要 `Authorization` 头，客户端内置 token 等于公开凭据。

**Q：GitHub 会不会封号？**
正常发版不会。会被限流的是：拿 raw 当 CDN 给成千上万人高并发拉大文件、用 `api.github.com` 无认证高频轮询。每天检查一两次，用 Release 资产，完全没问题。

**Q：镜像挂了怎么办？**
11 个候选任意一个活着就行；全挂还有 GitHub 直连兜底（慢但能通）。要紧业务建议再加一级自建源（NAS + Cloudflare Tunnel 或对象存储）。

**Q：多久检查一次合适？**
启动时一次 + 每 24 小时一次足够。做成秒级轮询既浪费也会被限流。

**Q：版本号有什么要求？**
`1.2.3` 这种按段数字比较，`1.10.0 > 1.9.0` 正确。别超过四段。

更多细节（GitHub 逐步设置、C# 完整片段、排错表、自动化测试、清单签名）见 👉 **[docs/USAGE.md](docs/USAGE.md)**

---

## ☕ 请作者喝可乐

如果这个项目帮到了你，欢迎请作者喝一瓶可乐，感谢支持 ❤️

<div align="center">
  <img src="docs/wechat-pay.png" alt="微信支付 · 请作者喝可乐" width="280">
  <br>
  <sub>微信扫一扫 · 请作者喝可乐</sub>
</div>

---

<div align="center">

**如果这个项目帮你省下了对象存储的钱，点个 ⭐ 就行。**

`模板占位示例 · 根目录 latest.json 仅用于演示，Notepad5 请使用自己仓库的清单 · 2026-12-22`

</div>
