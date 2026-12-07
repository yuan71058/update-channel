' launch-hidden.vbs —— 以「完全隐藏窗口」方式启动同目录的 self-update.bat
'
' 用法：
'   wscript.exe launch-hidden.vbs "<新文件>" "<目标文件>" "<进程名>" [启动参数...]
'
' 作用：bat 是控制台程序，自己没法隐藏窗口；WScript.Shell.Run 的第 2 个参数传 0
'       就能让它彻底无窗口运行（Windows Script Host 是系统自带，无需额外安装）。
'
' 注意：Windows 11 24H2 起 VBScript 逐步可选化，企业策略也可能禁用。
'       禁用了就直接用 updater.exe（同样是静默的，不依赖脚本宿主）。

Option Explicit

Dim Q, bat, cmd, i, sh

Q = Chr(34)

If WScript.Arguments.Count < 3 Then
    MsgBox "用法: launch-hidden.vbs " & Q & "<新文件>" & Q & " " & Q & "<目标文件>" & Q & " " & Q & "<进程名>" & Q & " [启动参数...]", 48, "self-update"
    WScript.Quit 2
End If

bat = Left(WScript.ScriptFullName, InStrRev(WScript.ScriptFullName, "\")) & "self-update.bat"

cmd = "cmd /c " & Q & Q & bat & Q
For i = 0 To WScript.Arguments.Count - 1
    cmd = cmd & " " & Q & WScript.Arguments(i) & Q
Next
cmd = cmd & Q

Set sh = CreateObject("WScript.Shell")
sh.Run cmd, 0, False
