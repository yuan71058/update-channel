# 使用说明（完整版）

> 对象：想用「GitHub Release 当文件仓库 + 国内镜像加速」给自己软件做自动更新的人。
> 全文基于本机 2026-12-07 的真实实测（新增镜像 2026-12-24 复测），不是抄文档。

---

## 0. 整体长什么样

```
你的电脑（发布端）                         用户设备（客户端）
┌────────────────────┐                 ┌──────────────────────┐
│ 打包 build/app.zip  │                 │ 启动时 / 每天一次      │
│ ↓ publish.py       │                 │ ↓ GET 固定清单地址     │
│ GitHub Release     │ ───镜像加速───→ │ latest.json          │
│  · app-1.2.3.zip   │                 │ ↓ 比版本号            │
│  · latest.json     │                 │ ↓ 下载（Range 续传）   │
│ 仓库根 latest.json  │                 │ ↓ SHA256 校验         │
└────────────────────┘                 │ ↓ 替换 + 重启          │
                                       └──────────────────────┘
```

三个角色分清楚，后面所有细节都围绕它们：

| 角色 | 是什么 | 谁维护 |
|---|---|---|
| **Release 资产** | 真正的安装包，单个 ≤ 2 GiB | 你每次发版上传 |
| **清单 latest.json** | 版本号 + 下载地址 + SHA256 | 脚本自动生成 |
| **镜像** | 转发 GitHub 下载的国内代理 | 第三方，随时会挂 |

---

## 1. GitHub 侧怎么设置

### 1.1 建仓库

- **必须公开**。私有仓库的 Release 下载要带 token，客户端里的“免登录直链”就失效了。
- 仓库名一次定死，**别改名、别转私有**。改名后旧链接只有有限期重定向，过了就全废。
- 仓库只放工具和清单，**不放安装包**（安装包在 Release 里）。仓库体积建议 < 1 GB。

### 1.2 两个「固定地址」，务必分清

| 地址 | 什么时候变 | 用途 |
|---|---|---|
| `https://raw.githubusercontent.com/<owner>/<repo>/main/latest.json` | 每次 publish 覆盖内容，**URL 永远不变** | 首选，改文件即发版 |
| `https://github.com/<owner>/<repo>/releases/latest/download/latest.json` | URL 不变，指向“最近一个正式 Release” | 兜底，必须先发过一版 |

两者都指向同一份 JSON，客户端两个都试，谁先回就用谁。

### 1.3 凭据：三种做法，按需选

**A. 复用 git 已缓存的凭据（零配置，本项目默认）**

先随便 `git push` 一次，Windows 的 Git Credential Manager 会把一个 OAuth token 存进凭据管理器，之后 `publish.py` 用 `git credential fill` 取出来用。

```powershell
# 验证凭据是否可用（不会打印 token 本身）
"protocol=https`nhost=github.com`n`n" | git credential fill
```

**B. 环境变量塞 token（CI 里用这个）**

```powershell
$env:GH_TOKEN = "ghp_xxxxxxxx"     # 变量名也可以叫 GHTOK / GITHUB_TOKEN
python tools\publish.py --version 1.0.0 --files "build\*.zip"
```

**C. 自己建一个 fine-grained PAT（推荐长期用，权限最小）**

GitHub → 右上头像 → Settings → Developer settings → Personal access tokens → **Fine-grained tokens** → Generate new token：

- Repository access：只勾 `update-channel` 这一个仓库
- Permissions → Repository permissions → **Contents: Read and write**（只开这一个就够）
- Expiration：90 天，到期换新

普通 PAT（classic）也可以，需要 `repo` 这个 scope。

> 权限别开大。发版只需要「写内容」一项，`admin`、`workflow` 都是多余的。

### 1.4 推荐的仓库结构

```
update-channel/
├─ latest.json              # 占位模板清单（固定地址指向它）
├─ config/update.json       # 仓库名、镜像列表、规范化清单地址
├─ tools/publish.py         # 发布器（免 gh）
├─ tools/release.ps1        # 发布器（用 gh）
├─ tools/gen-signing-key.py # 生成 Ed25519 清单签名密钥
├─ client/updater.py        # 参考客户端（Python）
├─ client/update.ps1        # 参考客户端（PowerShell）
├─ client/signing.py        # 清单签名/验签封装
├─ client/ed25519.py        # 零依赖 Ed25519（RFC 8032）
├─ examples/go/             # 可编译的 Go 示例
├─ examples/node/           # 可运行的 Node 示例
├─ docs/USAGE.md            # 本文
└─ test/                    # 样例清单/配置 + 自动化测试 + manifest.schema.json
```

> **模板说明**：本仓库是通用模板，Notepad5 已使用自己仓库的 `latest.json`；根目录 `latest.json` 只是 `fnos-play 0.0.1` 占位示例，不用于 Notepad5 生产更新。

---

## 2. 镜像加速怎么用

### 2.1 两种 URL 形式（唯一必须记住的规则）

镜像不是“替换域名”，而是**把整条 GitHub 地址拼在镜像后面**。两种拼法：

| 形式 | 拼法 | 例子 |
|---|---|---|
| **A 形** | `<镜像>/https://github.com/owner/repo/...` | `https://ghgo.de5.net/https://github.com/a/b/releases/download/v1/x.zip` |
| **B 形** | `<镜像>/github.com/owner/repo/...`（去掉协议头） | `https://ghgo.de5.net/github.com/a/b/releases/download/v1/x.zip` |

不同站认不同形式，**两种都试**最省心。raw 文件同理，把 `github.com` 换成 `raw.githubusercontent.com` 即可。

**两条铁律：**

1. **配置里的 `manifestUrls` / `assets[].url` 只写 GitHub 原始地址**，镜像由客户端统一套一次。不要把 `https://ghgo.de5.net/raw.githubusercontent.com/...` 这类镜像地址写进清单地址，否则 `preferMirror=true` 时会先拼出一批「镜像套镜像」的无效 URL（如 `ghgo/https://ghgo...`），真正的地址排到最后，检查更新白等很多次失败请求。
2. **只有 GitHub 域名才套镜像**（`github.com`、`raw.githubusercontent.com`、`objects.githubusercontent.com`、`codeload.github.com`）。Gitee raw、自建对象存储、已经带镜像前缀的地址都原样请求，不会被套 11 个镜像。Gitee raw 可以作为可配置的备用清单源直接加到 `manifestUrls` 末尾（例如 `https://gitee.com/<owner>/<repo>/raw/main/latest.json`），适合国内访问。
3. **`defaultMirror` 指定默认加速镜像**（当前为 `https://ghgo.de5.net`）。客户端会无条件把它放在镜像候选第一位并在 `mirrors` 中自动去重，`mirrors` 里的其余镜像再按配置顺序回退。即使 `mirrors` 顺序被改动，默认加速仍是 `ghgo.de5.net`。

### 2.2 现在能用的镜像（实测）

| 镜像 | 形式 | 速度 | 拖 raw | 备注 |
|---|---|---|---|---|
| `ghgo.de5.net` | A / B | 477–484 KB/s | ✅ | **默认加速**（`defaultMirror`），首选，稳 |
| `ghproxy.felicity.land` | A / B | **487–516 KB/s** | ✅ | 2026-12-24 新增，快且稳，主力备选 |
| `xsadwsd.kdns.fr` | A / B | **476–485 KB/s** | ✅ | 2026-12-24 新增，快且稳 |
| `gh-proxy.com` | A / B | 375–543 KB/s | ✅ | 其次，也稳 |
| `www.gh-proxy.cn/github` | base 要带 `/github` | 229 KB/s | ✅ | 填 `https://www.gh-proxy.cn/github` |
| `fastgit.cc` | **仅 A 形** | 454 KB/s（已缓存） | ✅ | B 形 404；新包首次拉容易超时，别排第一 |
| `gh.07150721.xyz` | 仅 B 形 | 65 KB/s | ✅ | 慢 |
| `gh.nxnow.top` | A / B | 37 KB/s | ✅ | 能用但慢 |
| `ghproxy.icu` | A / B | 211–565 KB/s | ✅ | 2026-12-24 新增，首次请求偶发超时，重试后正常；放中后段 |
| `pull.525301.xyz` | **仅 A 形** | 71 KB/s | ✅ | 2026-12-24 新增，B 形 TLS 易超时；放兜底 |
| `ghproxy.net` | B 形 | 25 KB/s | ✅ | 兜底 |

> 2026-12-24 新增的镜像均通过三条判据（206 + `Content-Range` 总长一致 + 完整下载 SHA256 与源文件 `7451FBBF37FE...` 一致）；`pull.525301.xyz` 的 B 形会 TLS 握手超时，所以实际只有 A 形可用；`ghproxy.icu` 的 A/B 形均可用，但首次请求偶发超时，客户端重试 1 次即可兜住。

> 另外测过 `xiake.pro/github` 和 `github.akams.cn`，一个只返回网页、一个连接被拒，都不可用，已从配置和文档里剔除。

### 2.3 想自己验一个新镜像？三条判据

只看状态码会被骗——有的站会返回 206 + 自己的网页。必须同时满足：

1. **HTTP 206**（说明认 Range，能续传）
2. **`Content-Range` 的总长度 = 真实文件大小**
3. **完整下载后 SHA256 与源文件一致**

```python
# 三分钟验一个镜像
import urllib.request, hashlib
ASSET = "jqlang/jq/releases/download/jq-1.7.1/jq-windows-amd64.exe"  # 拿个已知大小的小文件当靶子
SIZE = 985088
for base in ["https://gh.nxnow.top", "https://fastgit.cc"]:
    for url in (f"{base}/https://github.com/{ASSET}", f"{base}/github.com/{ASSET}"):
        try:
            # 1) 先要 1KB，看是不是真在分段
            r = urllib.request.urlopen(urllib.request.Request(url, headers={"Range": "bytes=0-1023"}), timeout=15)
            cr = r.headers.get("Content-Range", "")
            print(f"{url}\n  206={r.status==206} 总长={cr.split('/')[-1]} 期望={SIZE}")
            # 2) 再整包下，比哈希
            data = urllib.request.urlopen(url, timeout=60).read()
            print("  长度一致:", len(data) == SIZE, " sha256:", hashlib.sha256(data).hexdigest()[:12])
        except Exception as e:
            print(f"{url} -> {type(e).__name__} {e}")
```

> **别用 HEAD 探活。** `ghgo.de5.net` 用 HEAD 会回 502，看着像挂了，其实 GET 完全正常。

### 2.4 客户端的回退策略（这是能不能用的关键）

单个镜像不可靠，正确姿势：

1. 先判断地址：只有 GitHub 域名才套镜像（A 形、B 形都试）；非 GitHub 地址原样请求
2. 按配置顺序遍历镜像，每个镜像**A 形、B 形都试**
3. 每个镜像失败重试 1 次，然后换下一个
4. 全部镜像失败，最后试 GitHub 直连
5. 每个候选都从 `.part` 续传，不重新下已经下过的字节
6. 超时别设太长（15–30 秒），否则一个坏镜像能耗掉半分钟
7. `check` 和 `update` 必须共用同一套清单获取逻辑（包括 `cacheBust` 和可选验签），避免检查时拿到新清单、下载时拿到 CDN 缓存旧清单

```
候选顺序 = [镜像1/A, 镜像1/B, 镜像2/A, 镜像2/B, ..., GitHub直连]
```

`fastgit.cc` 要特别注意：新包它得先回源，30 秒读超时几乎必然触发，**重试一次通常就快了**——所以它适合放中后段当“第二次机会”。

---

## 3. 清单 latest.json 规范

```json
{
  "app": "fnos-play",
  "version": "1.2.3",
  "channel": "stable",
  "tag": "v1.2.3",
  "repo": "yuan71058/update-channel",
  "published_at": "2026-12-07T12:00:00Z",
  "notes": "修复播放卡顿",
  "assets": [
    {
      "name": "fnos-play-1.2.3-win-x64.zip",
      "platform": "win-x64",
      "size": 48231872,
      "sha256": "7451FBBF37FEFFB9BF262BD97C54F0DA558C63F0748E64152DD87B0A07B6D6AB",
      "url": "https://github.com/yuan71058/update-channel/releases/download/v1.2.3/fnos-play-1.2.3-win-x64.zip"
    }
  ]
}
```

字段含义：

| 字段 | 必有 | 说明 |
|---|---|---|
| `version` | ✅ | 客户端唯一用来判断要不要更新的字段 |
| `assets[].url` | ✅ | **填 GitHub 原始地址**，镜像前缀由客户端拼，这样换镜像不用重新发版 |
| `assets[].sha256` | ✅ | **强制**：必须为 64 位十六进制（大小写均可，客户端统一转大写比较）；缺失或格式非法直接报错，不会跳过校验 |
| `assets[].size` | ✅ | 正整数；若填写，下载完成后客户端会核对实际字节数，不符则删除分片判失败 |
| `assets[].platform` | 建议 | 多平台时按它筛（标准化后精确匹配，如 `windows-amd64` ≈ `win-x64`；再按文件名匹配；`any` 作为最后兜底）；找不到会报错而不是取第一个 |
| `assets[].variant` | 可选 | 同一平台多形态（如 `single` / `zh-dir` / `en-dir`），客户端用 `--variant` / `-Variant` 精确筛选；多候选并列未指定时明确报错 |
| `allowDowngrade` | 可选 | 布尔值；为 `true` 时允许客户端从更高版本回退到清单版本（`remote != local` 即更新），用于紧急回滚 |
| `signature` | 可选 | Ed25519 清单签名的 Base64；客户端配置 `publicKey` 后强制验签（见第 10 节） |
| `channel` | 建议 | `stable` / `beta`，客户端可以只订阅 stable |
| `notes` | 建议 | 更新提示里直接展示 |

> 完整的机器可校验规范见 [`test/manifest.schema.json`](../test/manifest.schema.json)，可用 `python test/validate_manifest.py <latest.json>` 校验。

**版本号规则**：`1.2.3`，按段做数字比较，所以 `1.10.0 > 1.9.0` 成立。别用 `v1.2.3-beta` 这种在本项目里也能比（后缀段按 0 处理），但不要出现 `1.2.3.4.5` 五段以上。

**多平台**：一个 release 里挂多个资产，`assets` 数组列全，客户端按平台选。

---

## 4. 发布流程

### 4.1 一条命令

```powershell
python tools\publish.py --version 1.2.3 --files "build\*.zip","build\*.fpk" --notes "修复播放卡顿" --push-manifest
```

它做的事：算 SHA256 → 建 tag `v1.2.3` → 传资产 → 生成并上传 `latest.json` → 把 `latest.json` 提交回仓库根目录（固定地址立刻生效）。

### 4.2 参数表

| 参数 | 作用 |
|---|---|
| `--version 1.2.3` | 必填，版本号 |
| `--files "build\*.zip"` | 必填，支持通配符，可传多个；会检查重复文件名和 2 GiB 上限，`latest.json` 不能当普通资产 |
| `--notes "..."` | 更新说明，会显示在客户端 |
| `--notes-file notes.md` | 从 UTF-8 文件读取更新说明（与 `--notes` 互斥） |
| `--tag v1.2.3` | 默认 `v` + 版本号 |
| `--prerelease` | 预发布，**不会**成为 `releases/latest`，适合灰度 |
| `--push-manifest` | 同步根目录 `latest.json`（推荐每次都加）；**commit/push 失败会让命令非零退出**，不再打印假成功 |
| `--allow-downgrade` | 清单写入 `allowDowngrade: true`，允许客户端回退到本版本 |
| `--sign-key signing.key` | 用 Ed25519 私钥给清单签名 |
| `--delete` | 发完立即删除该 release，用于空跑验证 |
| `--repo owner/name` | 覆盖配置里的仓库 |

**错误处理与幂等**

- 建 Release 返回 422（已存在）时复用该 Release，并同步本次的说明/预发布状态。
- 上传资产前先分页列出 Release 已有资产：**同名且大小、digest 都一致就复用（跳过上传）；同名但内容不同则先删除旧资产再上传**，重复执行同一版本不会因同名资产失败。
- 任何上传失败、清单推送失败都会以非零状态退出。

> `tools/release.ps1`（GitHub CLI 版）是基础替代方案：支持 `-Notes` / `-Prerelease` / `-PushManifest`，但**不支持** `--notes-file`、`--sign-key`、`--allow-downgrade`，`-PushManifest` 推送失败只告警；需要完整能力与严格失败语义请使用 `publish.py`。

### 4.3 灰度与回滚

- **灰度**：`--prerelease` 发出去，只让特定设备把清单地址切到该 tag 的 `latest.json` 验证，确认没问题再发正式版。
- **回滚**：客户端默认只在 `remote > local` 时更新，**只把 `latest.json` 的 `version` 和 `assets` 改回旧版本并不会让已经升级的客户端降级**（只会影响还没升级的客户端）。正确方案二选一：
  1. **推荐：发一个版本号更高、内容回退的修复版**（例如 1.2.3 有问题就发 1.2.4，包内容用 1.2.2 或带修复的构建），所有客户端都会正常“升级”到它。
  2. **清单显式允许降级**：清单写入 `"allowDowngrade": true`（`publish.py --allow-downgrade` 会自动加上）。客户端仅在该标记为 `true` 且 `remote != local` 时按清单版本下载；适合紧急回退，稳定后请发一个正常的新版本并去掉该标记。单机应急也可手动 `updater.py update --force`。

### 4.4 大文件（> 2 GiB）

GitHub Release 单文件上限 2 GiB，超了要分卷：

```powershell
7z a -v1900m build\app-1.2.3.zip build\app\*     # 产出 app-1.2.3.zip.001 / .002 ...
python tools\publish.py --version 1.2.3 --files "build\app-1.2.3.zip.*" --push-manifest
```

客户端要把分卷当整体校验：对拼好的完整文件算 SHA256，分卷各自的 SHA 也写进清单更稳。

---

## 5. 程序更新代码怎么写

### 5.1 七步流程（所有语言一致）

1. **取清单**：按地址列表顺序请求；只对 GitHub 域名套镜像，非 GitHub 地址原样请求；raw 地址加 `?t=时间戳` 绕过 raw 的 5 分钟 CDN 缓存；配置了 `publicKey` 则验签
2. **比版本**：`remote > local` 才更新；清单 `allowDowngrade: true` 时 `remote != local` 也更新
3. **选资产**：严格匹配标准化 `platform` / 文件名，再按 `variant` 筛选；多候选并列明确报错，不要随便取 `assets[0]`
4. **校验资产元数据**：`sha256` 必须是 64 位十六进制，缺失/格式非法直接失败；`size` 若填写应为正整数
5. **下载**：写 `.part`，带 `Range: bytes=<已有长度>-`，只接受 206 或 200
6. **校验**：先核对 `size`（若填写）再核对 SHA256，不符就删 `.part` 重下，绝不把坏包交给安装程序
7. **落地**：校验通过才 `rename` 成正式文件名，然后替换/重启

> 绝对不要省略第 6 步。镜像挂了不会给你坏文件，但网络中断、运营商劫持会。

### 5.2 Go（`examples/go`，已编译验证）

```bash
cd examples/go
go run . check  -current 1.0.0
go run . update -current 1.0.0 -out ./downloads -platform windows-amd64 -variant zh-dir
```

核心就是 4 个函数，可以直接抄进你的项目：

```go
// 1) 镜像候选：只有 GitHub 域名才套 A 形 + B 形 + 直连；非 GitHub 地址原样返回
func isGitHubURL(raw string) bool {
    u, err := url.Parse(strings.TrimSpace(raw))
    if err != nil { return false }
    return githubHosts[strings.ToLower(u.Hostname())]
}

func candidates(rawURL string, preferMirror bool) []string {
    rawURL = strings.TrimSpace(rawURL)
    if !isGitHubURL(rawURL) { return []string{rawURL} }
    hostPath := regexp.MustCompile(`^https?://`).ReplaceAllString(rawURL, "")
    var mirrorURLs []string
    for _, m := range mirrors {
        m = strings.TrimRight(strings.TrimSpace(m), "/")
        if m == "" || strings.HasPrefix(rawURL, m+"/") { continue }
        mirrorURLs = append(mirrorURLs, m+"/"+rawURL, m+"/"+hostPath)
    }
    // preferMirror=true 时镜像在前、直连兜底；最后按原顺序去重
    ...
}

// 2) 断点续传
req.Header.Set("Range", fmt.Sprintf("bytes=%d-", have))
// 3) 校验：先核对 size，再比对强制 SHA256（validateAsset 已确保 64 位十六进制）
if asset.Size > 0 && st.Size() != asset.Size { os.Remove(part); return ..., errors.New("大小不匹配") }
h := sha256.Sum256(data)  // 与 asset.SHA256 比较
// 4) 原子落地
os.Rename(part, dest)
```

`examples/go/main.go` 里还包含：版本分段比较、`allowDowngrade`、清单多地址回退、`validateAsset`/`sha256File` 强制校验、严格平台 + `variant` 选包（并列报错）、已下载文件的本地复用、`UPDATE_MANIFEST_URLS` 环境变量覆盖（联调用）。

### 5.3 Node / JavaScript（`examples/node`，已运行验证）

```bash
cd examples/node
node update.mjs check  --current 1.0.0
node update.mjs update --current 1.0.0 --out ./downloads --platform win-x64 --variant zh-dir
```

关键片段（Node 18+ 自带 fetch，零依赖）：

```js
// 续传：已有 .part 就从长度往后要；只有 GitHub 地址才套镜像
const have = existsSync(part) ? statSync(part).size : 0;
const res = await fetch(url, { headers: have > 0 ? { Range: `bytes=${have}-` } : {} });
const append = have > 0 && res.status === 206;
await pipeline(Readable.fromWeb(res.body), createWriteStream(part, append ? { flags: 'a' } : { flags: 'w' }));

// 校验：先核对 size（若清单填写），再比对强制 SHA256，通过后原子改名
if (asset.size && statSync(part).size !== asset.size) { rmSync(part); throw new Error(`大小不匹配`); }
if (await fileSha256(part) !== asset.sha256) { rmSync(part); throw new Error('sha256 不匹配'); }
renameSync(part, dest);
```

`parseAsset` 要求 `sha256` 必须是 64 位十六进制；`pickAsset` 先标准化 `platform` 精确匹配、再按名称匹配、最后 `platform: "any"` 兜底，支持 `--variant`，并列候选直接报错。Electron 里用同一套逻辑，只是 `outDir` 换成 `app.getPath('userData')`，替换完成后 `app.relaunch(); app.exit()`。

### 5.4 Python（`client/updater.py`，本项目成品）

```bash
python client/updater.py check  --config config/update.json --current 1.2.2
python client/updater.py update --config config/update.json --current 1.2.2 --out ./downloads --platform linux-x64
python client/updater.py update --config config/update.json --current 1.2.2 --platform win-x64 --variant zh-dir
```

`check` 与 `update` 共用 `get_manifest()`：同样应用 `preferMirror`、`cacheBust` 和可选验签；`--force` 忽略版本号；`--variant` 按 `assets[].variant` 筛选。

### 5.5 PowerShell（`client/update.ps1`，Windows 客户端用）

```powershell
.\client\update.ps1 -Config .\config\update.json -Current 1.2.2 -OutDir D:\updates -Platform win-x64
.\client\update.ps1 -Config .\config\update.json -Current 1.2.2 -Platform win-x64 -Variant zh-dir
```

底层用系统自带 `curl.exe` 的 `-C -` 续传，配 `--speed-limit 1024 --speed-time 30`：低于 1 KB/s 持续 30 秒自动放弃换镜像。同样只对 GitHub 域名套镜像、强制校验 SHA256 与 `size`、支持 `-Variant` 与 `allowDowngrade`。注意：PowerShell 客户端不做清单签名验证，若配置了 `publicKey`/`requireSignature` 会直接失败，请改用 Python 客户端。

### 5.6 C#（WPF / WinForms / 控制台）

```csharp
using System.Net.Http;
using System.Security.Cryptography;

static async Task<string> DownloadAsync(string url, string part, long expectSize, CancellationToken ct)
{
    var have = File.Exists(part) ? new FileInfo(part).Length : 0;
    using var req = new HttpRequestMessage(HttpMethod.Get, url);
    if (have > 0) req.Headers.Range = new System.Net.Http.Headers.RangeHeaderValue(have, null);

    using var res = await http.SendAsync(req, HttpCompletionOption.ResponseHeadersRead, ct);
    var append = have > 0 && res.StatusCode == System.Net.HttpStatusCode.PartialContent;
    using var fs = new FileStream(part, append ? FileMode.Append : FileMode.Create, FileAccess.Write);
    await using var body = await res.Content.ReadAsStreamAsync(ct);
    await body.CopyToAsync(fs, 81920, ct);
    return part;
}

static string Sha256Of(string path)
{
    using var fs = File.OpenRead(path);
    return Convert.ToHexString(SHA256.HashData(fs));   // 大写十六进制，正好对齐清单格式
}
```

调用顺序和别的语言一样：`DownloadAsync` → 核对 `size`（若清单填写）→ `Sha256Of` 与清单 `sha256` 比较 → `File.Move(part, dest, overwrite: true)`。注意清单 `sha256` 缺失或不是 64 位十六进制时应直接拒绝该资产，且比较时统一转大写（`Convert.ToHexString` 输出即大写）。

### 5.7 Linux / macOS 一行版（不写程序）

```bash
curl -L -C - --retry 3 -o app.zip.part \
  "https://ghgo.de5.net/github.com/yuan71058/update-channel/releases/latest/download/latest.json" # 清单
# 真正下载（示例，实际请脚本化）
curl -L -C - --retry 3 -o app-1.2.3.tar.gz \
  "https://ghgo.de5.net/github.com/yuan71058/update-channel/releases/download/v1.2.3/app-1.2.3-linux-x64.tar.gz"
sha256sum app-1.2.3.tar.gz    # 与清单里的 sha256 比对
```

### 5.8 自更新：替换正在运行的程序

**Windows**（exe 不能被自己覆盖）——下载校验完后交给独立的 bat / `updater.exe`（完整实现见 [`examples/windows`](../examples/windows/README.md)）：

```bat
@echo off
:wait
tasklist /fi "imagename eq fnos-play.exe" 2>nul | find /i "fnos-play.exe" >nul && (timeout /t 1 >nul & goto wait)
move /y "%~dp0fnos-play-1.2.3-win-x64.exe" "%LOCALAPPDATA%\fnos-play\fnos-play.exe"
start "" "%LOCALAPPDATA%\fnos-play\fnos-play.exe"
```

> 上面只是最小示意，缺少重试、备份回滚和自删。仓库里的 `self-update.bat` 支持传进程名或 PID；`updater.exe`（Go `-H windowsgui`）还会按完整路径校验进程、启动失败时回滚旧版本、保留 `.bak` 并返回退出码 4。按进程名等待时优先用 `updater.exe`，或直接传主程序 PID。

**Linux**（原子替换 + 重新 exec）：

```bash
mv -f app-1.2.3.tar.gz.new /opt/app/app.tar.gz && tar -xzf /opt/app/app.tar.gz -C /opt/app && exec /opt/app/bin/app
```
正在运行的进程只要不覆盖自身 inode 就不会出错，替换后用 `systemctl restart` 或 `exec` 拉起。

**macOS**：不能只换里面的可执行文件（签名会失效），要整包替换 `.app` 再 `open`。

---

## 6. 排错表

| 现象 | 原因 | 处理 |
|---|---|---|
| 清单一直 404 | 还没发过 Release，或分支不是 `main` | 先发一版；确认 `raw.../main/latest.json` 里的分支名 |
| 版本号没变 | raw 的 CDN 缓存（约 5 分钟） | 请求加 `?t=时间戳`；本项目已默认开启 |
| `HTTP 403` 拉 raw | 触发了 GitHub 限流 | 换镜像、加 UA、降频（别拿 `api.github.com` 轮询） |
| 上传 Release 报 502 | 请求没有显式 `Content-Length`（chunked） | 用本项目 `publish.py`，它手动声明长度 |
| 某个镜像突然全 404 | 站点改了路径规则 | 跑 2.3 的探测脚本，从配置里摘掉 |
| 下载卡在某个镜像 | 该镜像回源慢（fastgit 的新包） | 缩短读超时，重试一次，然后换下一个 |
| `sha256 不匹配` | 传输被截断/劫持 | 删 `.part` 重下；连续两次就换镜像 |
| `git push` 报 connection reset | 网络抖动（国内常见） | 重试 3 次，或走代理 |
| 客户端拿不到 token 发版 | 凭据过期 | 重新 `git push` 一次，或设 `GH_TOKEN` |
| `publish.py --push-manifest` 退出码非零 | `git add/commit/push` 失败 | 看 stderr 的 git 报错；修复后重新执行即可，资产上传是幂等的 |
| `资产 ... 的 sha256 缺失或格式非法` | 清单没写 `sha256` 或不是 64 位十六进制 | 用 `publish.py`/`make-manifest.ps1` 重新生成清单；客户端不会跳过校验 |
| `有 N 个资产并列匹配` | 多个资产同平台/同变体，未指定 `platform`/`variant` | 客户端加 `--platform` / `--variant`，或发布时保证每个平台+变体组合唯一 |
| `没有匹配 platform=... 的资产` | 平台名不匹配且无 `platform: any` 兜底 | 检查清单 `platform` 字段或文件名里的平台标记 |
| `大小不匹配` | 下载被截断或服务端返回不完整 | 客户端已删分片并换镜像重试；检查镜像/网络 |
| `清单签名校验失败` | 清单被改动、公钥不匹配或清单未重新签名 | 确认发布时用了同一把 `--sign-key`；检查客户端配置的 `publicKey` |
| PowerShell 客户端报“不支持验签” | 配置启用了 `publicKey`/`requireSignature` | 改用 Python 客户端，或移除验签配置 |

---

## 7. FAQ

**Q：能用私有仓库吗？**
不能用于“免登录直链”。私有仓库所有下载都要 `Authorization` 头，客户端就得内置 token，等于把仓库密码发给所有用户。

**Q：GitHub 会不会封我？**
正常发版不会。会被限流的是两件事：一是拿 `raw` 当 CDN 给成千上万人高并发拉大文件，二是用 `api.github.com` 无认证高频轮询（60 次/小时/IP）。用 Release 资产 + 每天检查一两次，完全没问题。

**Q：镜像挂了怎么办？**
配置里 5–11 个候选，任意一个活着就能更新；全挂还有 GitHub 直连兜底（慢但能通）。真要紧的业务，建议加一个自建源（NAS + Tunnel，或对象存储）作为最后一级。

**Q：这些镜像安全吗？第三方会不会改我的包？**
镜像都是透明转发，实测 SHA256 与源文件一致。但这个保证来自你自己的校验，不是来自镜像——**所以客户端必须校验 SHA256**。这也是为什么清单里 `sha256` 字段不能省。

**Q：更新包有多大限制？**
单文件 2 GiB、单 release 1000 个资产，总大小和下载流量不限且免费。超过 2 GiB 用分卷。

**Q：多久检查一次合适？**
桌面软件启动时查一次 + 每 24 小时一次足够。别做成秒级轮询，既浪费也被限流。

---

## 8. 最小可用清单（照着做就能跑）

1. 建公开仓库 `owner/update-channel`
2. 把本仓库的 `config/update.json` 里 `repo` 和 `manifestUrls` 全部替换成你的仓库
3. `git push` 一次，让凭据管理器缓存账号
4. `python tools/publish.py --version 1.0.0 --files "build\*" --notes "首个版本" --push-manifest`
5. 用 `python client/updater.py check --config config/update.json --current 0.0.0` 验证返回 `update_available`
6. 把 `client/updater.py` 或 `examples/go`、`examples/node` 里的配置换成你的仓库，接进你自己的程序

---

## 9. 自动化测试

```powershell
python -m unittest discover -s test -p "test_*.py" -v
python test\validate_manifest.py
```

测试覆盖：

- `test/test_updater.py`：版本比较、`allowDowngrade`、镜像候选去重（GitHub-only / 不套镜像套镜像 / A/B 形顺序）、`check`/`update` 共用 `cacheBust`、签名强制验签、资产严格选择与 `variant`、SHA256 缺失/格式非法、`size` 校验、Range 206 续传、服务端忽略 Range 重下、下载截断/哈希不符清理、本地缓存复用、CLI 退出码（本地 mock HTTP）。
- `test/test_ed25519.py`：RFC 8032 官方测试向量、清单签名/验签、篡改检测。
- `test/test_publish.py`：重复文件名、2 GiB 上限、`latest.json` 拒绝、同名资产复用/替换判定、`--notes-file`、`--push-manifest` 失败非零退出、清单 Schema 校验。
- `test/manifest.schema.json` + `test/validate_manifest.py`：清单 JSON Schema（jsonschema 未安装时用等价内置校验）。

## 10. 清单签名（可选增强）

如果这个骨架要给别人正式使用，建议加 Ed25519（minisign 同类思路）清单签名，防仓库/账号被入侵后同时改清单和哈希：

```powershell
python tools\gen-signing-key.py signing.key       # 输出私钥文件 + 公钥(Base64)
# 把公钥填进 config/update.json 的 publicKey；需要强制验签再把 requireSignature 设为 true
python tools\publish.py --version 1.2.3 --files "build\*.zip" --sign-key signing.key --push-manifest
```

- 签名内容：去掉 `signature` 字段后的清单，按 `json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))` 规范化后的 UTF-8 字节。
- 清单字段：`"signature": "<64 字节 Ed25519 签名的 Base64>"`。
- 客户端：配置 `publicKey` 后强制验签；`requireSignature: true` 时缺少 `publicKey` 也报错。`client/ed25519.py` 零依赖实现（RFC 8032，已用官方向量验证）；PowerShell 客户端不支持验签，检测到相关配置会失败提示。
- 私钥务必离线保存、不要提交仓库；泄露后立即轮换公钥并重新发版。
