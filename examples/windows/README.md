# Windows 自更新：`self-update.bat`

Windows 上正在运行的 `.exe` **不能被自己覆盖**（文件被进程锁住，`MoveFile` 会失败）。
标准做法是：主程序下载并校验好新版本 → 起一个独立进程执行 bat → 主程序退出 → bat 等进程消失后替换文件 → bat 启动新版。

`self-update.bat` 就是那个"独立进程"，已经处理了等待、重试、备份、回滚、自删。

---

## 0. 不想看到黑框？三种隐藏方式

bat 是**控制台程序，它自己隐藏不了自己**——只要 `cmd.exe` 被创建，就一定有个 console，能不能看见取决于**谁去创建它**。所以按下面的优先级选：

| 方式 | 会不会弹窗 | 依赖 | 适用 |
|---|---|---|---|
| **`updater.exe`（推荐）** | 完全不会：GUI 子系统，进程里根本没有 console | 只需编译一次，Go 单文件 | 正式分发 |
| **`launch-hidden.vbs`** | 不会：`WScript.Shell.Run(..., 0, False)` | 系统自带 WSH | 没有编译环境、想双击测试 |
| 代码里直接调 bat | 不会，但必须写对 `CreateNoWindow` | 无 | 已经有安装程序 |

### 0.1 `updater.exe`：无控制台的同款更新器

同一个流程用 Go 重写，`-H windowsgui` 编译后**没有控制台子系统**，运行中窗口句柄恒为 `0`，不会闪一下黑框，也不会被杀软当成脚本行为拦。

```bash
cd examples/windows/updater
go build -trimpath -ldflags "-H windowsgui -s -w" -o updater.exe .
```

用法（第 3 个参数既可以是**主程序自己的 PID**，也可以是进程名，传 PID 最准）：

```bat
updater.exe "%TEMP%\app-1.2.3.exe" "C:\app\app.exe" 12345 --silent
updater.exe "%TEMP%\app-1.2.3.exe" "C:\app\app.exe" app.exe --silent
```

退出码、日志（同样写 `%TEMP%\self-update.log`）、备份/重试/回滚逻辑与 bat 一致，可以直接替换，并额外加固了两点：

- **按进程名等待时校验完整路径**：通过 `QueryFullProcessImageNameW` 取进程映像路径，与 `<目标文件>` 比对（忽略大小写、规范化为绝对路径）；同名但路径不同的进程会跳过，不会结束错进程；读不到路径的同名进程也跳过。
- **启动新版本失败不假成功**：`fork/exec` 失败时尝试用 `.bak` 回滚并重新启动旧版本，**保留 `.bak` 不删除**，以退出码 `4` 退出（旧逻辑只记日志、删备份并返回 0）。

退出码：`0` 成功 / `2` 参数或文件问题 / `3` 替换失败已回滚 / `4` 新版本启动失败（已尝试回滚，保留 `.bak`）。

从代码里调就只有一行，**也不需要 shell**：

```csharp
Process.Start(new ProcessStartInfo
{
    FileName = Path.Combine(AppContext.BaseDirectory, "updater.exe"),
    Arguments = $"\"{newFile}\" \"{targetExe}\" {Environment.ProcessId} --silent",
    UseShellExecute = false,
    CreateNoWindow = true,          // 关键：不创建控制台
    WorkingDirectory = Path.GetTempPath()
});
Application.Current?.Shutdown();     // 必须退出
```

> 三个只有写这个 exe 才会踩到的坑，已经在源码里注释掉了：
> ① **自删会弹出一个 ping 窗口**——`DETACHED_PROCESS` 是"没有控制台"，`cmd` 里的 `ping` 发现没 console 就会**自己新建一个**，桌面上直接冒黑框（实测抓到 `PING hwnd=1115764`）。只能用 `CREATE_NO_WINDOW`，两者不能同时给；
> ② 自删必须手拼 `SysProcAttr.CmdLine`——`exec.Command` 会自动用反斜杠转义引号，而 `cmd.exe` 不认反斜杠转义，命令会残缺、文件删不掉；
> ③ 改 `%TEMP%` 下的日志时不能用 `%q` 打印路径，会写出 `C:\\Users\\...` 这种双反斜杠。
>
> 另外启动新版本时会先读目标的 PE 头：GUI 程序用 `DETACHED_PROCESS`，控制台程序改用 `CREATE_NEW_CONSOLE`，避免控制台程序被启动后没有 console。

### 0.2 `launch-hidden.vbs`：零编译的隐藏启动器

`launch-hidden.vbs` 放在 bat 同目录，用一个隐藏的 `cmd` 起 bat，参数与 bat 一致：

```bat
wscript.exe launch-hidden.vbs "%TEMP%\app-1.2.3.exe" "C:\app\app.exe" "app.exe" --silent
```

限制：Windows 11 24H2 起 VBScript 变成可选组件，企业策略也可能直接禁掉。禁了就用 `updater.exe`。

### 0.3 直接调 bat 时别用 `UseShellExecute = true`

`UseShellExecute = true` + `WindowStyle.Hidden` 常见结果是**黑框闪一下**（窗口已创建再隐藏）。正确写法是关掉 shell 执行、在自己的参数里禁止创建窗口：

```csharp
var psi = new ProcessStartInfo
{
    FileName = "cmd.exe",
    Arguments = $"/c \"\"{bat}\" \"{newFile}\" \"{targetExe}\" \"{procName}\"\"",
    UseShellExecute = false,   // 必须
    CreateNoWindow = true,     // 必须，等价于 CREATE_NO_WINDOW
    WorkingDirectory = Path.GetTempPath()
};
Process.Start(psi);
```

---

## 1. 用法

```bat
self-update.bat "<新文件绝对路径>" "<目标文件绝对路径>" "<进程名.exe 或 PID>" [启动参数...]
```

| 参数 | 必填 | 说明 |
|---|---|---|
| 1 | 是 | 下载并校验通过的新文件，建议放 `%TEMP%` |
| 2 | 否 | 要替换的目标。省略则默认脚本同目录的 `app.exe` |
| 3 | 否 | 等待的进程名或 PID（纯数字按 PID 处理，更安全，不会误伤同名进程）。省略则按目标文件名推断 |
| 4+ | 否 | 新版本启动参数，原样透传给 `start`（如 `--silent`） |

> 按进程名匹配时 bat 只能靠 `tasklist` 的映像名，机器上有同名程序时可能等错/杀错；需要按完整路径校验或直接传 PID，优先用 `updater.exe`。

示例：

```bat
self-update.bat "%TEMP%\app-1.2.3.exe" "C:\Users\me\AppData\Local\app\app.exe" "app.exe" --silent
self-update.bat "%TEMP%\app-1.2.3.exe" "C:\Users\me\AppData\Local\app\app.exe" 12345 --silent
```

**退出码**

| 码 | 含义 |
|---|---|
| 0 | 替换成功并已启动新版 |
| 1 | bat 自身异常（几乎都是换行符不是 CRLF，见第 4 节） |
| 2 | 参数错误 / 新文件不存在 |
| 3 | 替换连续失败，已回滚到备份 |
| 4 | 启动新版本失败，已回滚并保留备份（`app.exe.bak` 不删除） |

**日志**：`%TEMP%\self-update.log`，追加写，四步齐全说明流程跑通：

```
[周一 2026/12/07 21:19:01.65] ==== 开始自更新 ====
  新文件 = "D:\Users\TEMP\app-1.2.3.exe"
  目标   = "C:\...\app\app.exe"
  进程   = "app.exe"
[1/4] 主程序已退出（等待 10 秒）
[2/4] 已备份旧版本到 "C:\...\app\app.exe.bak"
[3/4] 替换成功
[4/4] 启动: "C:\...\app\app.exe" --silent
==== 完成 ====
```

**内部流程**

1. 轮询 `tasklist` 等主程序退出（传 PID 时用 `PID eq`，否则用 `imagename eq`），最多 **60 秒**；超时则 `taskkill /f` 强杀（防止客户端卡死永远不更新）
2. `copy` 备份成 `app.exe.bak`
3. `move /y` 替换，失败重试 **5 次 × 2 秒**（杀软/搜索索引会短暂占用文件）
4. `start` 启动新版；启动失败则用备份回滚并保留 `.bak`，退出码 4；成功则删备份
5. 起一个延迟 2 秒的独立进程删掉自己，主流程正常 `exit 0`

---

## 2. 从代码里怎么调

### C# / .NET（WPF、WinForms、控制台）

关键点：`UseShellExecute = true`，否则 `.bat` 无法执行；路径含空格时**自己加引号**。

```csharp
static void LaunchUpdater(string newFile, string targetExe, string procName, string extraArgs = "")
{
    // bat 复制到 %TEMP%，避免程序目录只读、也便于自删
    var bat = Path.Combine(Path.GetTempPath(), "self-update.bat");
    File.Copy(Path.Combine(AppContext.BaseDirectory, "self-update.bat"), bat, true);

    var psi = new ProcessStartInfo
    {
        FileName = "cmd.exe",
        Arguments = $"/c \"\"{bat}\" \"{newFile}\" \"{targetExe}\" \"{procName}\" {extraArgs}\"",
        UseShellExecute = false,   // 别用 true，否则黑框会闪一下
        CreateNoWindow = true,     // 不创建控制台
        WorkingDirectory = Path.GetTempPath()
    };
    Process.Start(psi);

    // 立刻退出，把文件锁让出去
    Application.Current?.Shutdown();
    // 控制台程序：Environment.Exit(0);
}
```

> `Arguments` 里那串 `\"\"...\"\"` 是 cmd 的经典嵌套引号写法：外层 `"` 给 `cmd /c`，内层 `""` 才是脚本路径。少一层就会出现"路径被当成命令名"、bat 秒退且没有日志。

### Python

```python
import os, shutil, subprocess, sys, tempfile

def launch_updater(new_file: str, target_exe: str, proc_name: str, extra: str = ""):
    bat = os.path.join(tempfile.gettempdir(), "self-update.bat")
    shutil.copy2(os.path.join(os.path.dirname(os.path.abspath(sys.argv[0])), "self-update.bat"), bat)

    cmd = f'""{bat}" "{new_file}" "{target_exe}" "{proc_name}" {extra}"'
    subprocess.Popen(
        ["cmd.exe", "/c", cmd],
        creationflags=subprocess.CREATE_NO_WINDOW | subprocess.DETACHED_PROCESS,
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        close_fds=True,
        cwd=tempfile.gettempdir(),
    )
    sys.exit(0)   # 必须退出，否则文件一直被锁
```

### Node.js

```js
const { spawn } = require('child_process');
const fs = require('fs');
const os = require('os');
const path = require('path');

function launchUpdater(newFile, targetExe, procName, extra = '') {
  const bat = path.join(os.tmpdir(), 'self-update.bat');
  fs.copyFileSync(path.join(__dirname, 'self-update.bat'), bat);

  const cmd = `""${bat}" "${newFile}" "${targetExe}" "${procName}" ${extra}"`;
  spawn('cmd.exe', ['/c', cmd], {
    detached: true,
    stdio: 'ignore',
    windowsHide: true,
    cwd: os.tmpdir(),
  }).unref();

  process.exit(0);   // 让出文件锁
}
```

### PowerShell

```powershell
Copy-Item "$PSScriptRoot\self-update.bat" "$env:TEMP\self-update.bat" -Force
Start-Process cmd.exe -ArgumentList '/c', "`"`"$env:TEMP\self-update.bat`" `"$new`" `"$target`" `"app.exe`"`"" -WindowStyle Hidden
exit
```

---

## 3. 和更新器怎么配合

```
检查版本（raw latest.json）
  → 下载到 %TEMP%\app-1.2.3.exe.part
  → 续传 + SHA256 校验（必须过）
  → 改名为 %TEMP%\app-1.2.3.exe
  → 调 self-update.bat
  → 立即 exit
```

下载/校验/镜像回退那部分直接用 [`client/updater.py`](../../client/updater.py) 或 [`examples/go`](../go)，**不要**在 bat 里做下载：bat 没有校验能力，断网时会把半个包换上去。

---

## 4. 六个必踩的坑（都已实测）

| 坑 | 现象 | 处理 |
|---|---|---|
| **换行符不是 CRLF** | bat 一启动就 `exit 1`，日志甚至一行都不写 | 存成 **CRLF + UTF-8 无 BOM**。用 git 的话在 `.gitattributes` 里加 `*.bat text eol=crlf` |
| **`timeout /t` 在重定向 stdin 下失效** | 报 `ERROR: Input redirection is not supported`，等待循环空转、倒计时秒变几十秒 | 本项目已改用 `ping 127.0.0.1 -n N >nul` 做延时，任何 stdio 环境都稳 |
| **路径含空格 / 嵌套引号** | bat 秒退、无日志、退出码 1 | 调用方按上面示例写嵌套引号；bat 内部已用 `%~1` 去引号 |
| **装在 `Program Files`** | `move` 全部失败 → 退出码 3 回滚 | 需要管理员权限：程序自身以管理员启动，或 bat 用 `powershell Start-Process -Verb RunAs` 提权（会弹 UAC） |
| **隐藏运行时自删偶尔失败** | 用 VBS / 无窗口方式启动，`self-update.bat` 有时会留下来 | 不影响更新结果，下次覆盖重写即可；要求绝对干净就用 `updater.exe`（实测能删掉自己） |
| **自删弹出 ping 黑框** | 桌面上闪一个 `ping` 窗口 | 自删子进程只能用 `CREATE_NO_WINDOW`，加了 `DETACHED_PROCESS` 就会弹；bat 里的 `start /b` 没问题（它继承隐藏 console） |

另外两点经验：

- **杀软**：新下的 exe 首次执行常被杀软短暂扫描锁定，所以脚本才做 5 次重试；企业环境建议给程序目录加白名单。
- **必须退出自己**：调用完 `Process.Start` 后主程序一定要退，否则脚本会等满 60 秒再强杀，用户会看到一个"卡住 1 分钟"的更新过程。

---

## 5. 不依赖你的程序也能自测

用系统自带的两个 exe 冒充"旧版"和"新版"，比对 SHA256 即可验证替换真的发生：

```powershell
$t = "$env:TEMP\bat-test"; New-Item -ItemType Directory -Force $t | Out-Null
Copy-Item C:\Windows\System32\ping.exe  "$t\app.exe"       -Force   # 冒充正在运行的旧版
Copy-Item C:\Windows\System32\where.exe "$t\app-1.2.3.exe" -Force   # 冒充新版
Copy-Item .\self-update.bat "$t\self-update.bat" -Force

"旧: " + (Get-FileHash "$t\app.exe" -Algorithm SHA256).Hash.Substring(0,12)
Start-Process "$t\app.exe" -ArgumentList '-n','13','127.0.0.1' -WindowStyle Hidden  # 跑 12 秒
Start-Sleep -Milliseconds 400
cmd /c "`"$t\self-update.bat`" `"$t\app-1.2.3.exe`" `"$t\app.exe`" app.exe <nul"

Start-Sleep 3
"新: " + (Get-FileHash "$t\app.exe" -Algorithm SHA256).Hash.Substring(0,12)
"新文件已移走: $(-not (Test-Path "$t\app-1.2.3.exe")) / 备份已清理: $(-not (Test-Path "$t\app.exe.bak"))"
Get-Content "$env:TEMP\self-update.log"
```

本仓库的实测结果（2026-12-07，Windows + PowerShell 7）：

| 入口 | 实测数据 |
|---|---|
| `self-update.bat` | 主程序运行中启动，真实耗时 12.9 s、日志 `等待 10 秒`、退出码 **0**、stdout **0 字节**、哈希 `C2E4D2ACEFB2` → `774429D1E66A` |
| `updater.exe` | `PE Subsystem = 2`（GUI）、运行中 `MainWindowHandle = 0`、等 5 s 后替换、退出码 **0**、自删和备份清理都成功 |
| `launch-hidden.vbs` | 等 4 s、替换成功、无可见窗口（残留 conhost 的 `MainWindowHandle` 也是 0） |

三种入口替换后的哈希都与新文件一致，`.bak` 都已清掉。

---

## 6. 想换成 exe 版更新器？

已经提供了：见上面的 `updater.exe`（Go 编译的 `-H windowsgui` 单文件，参数、退出码和日志与 bat 兼容）。它额外支持按完整路径校验目标进程、启动失败回滚并保留备份且返回非零退出码，正式分发建议优先使用它；bat 适合作为零编译的备用入口或对照实现。
