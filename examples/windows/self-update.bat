@echo off
chcp 65001 >nul
setlocal EnableExtensions EnableDelayedExpansion

REM ============================================================================
REM  self-update.bat —— 等主程序退出后替换自身，再启动新版本
REM
REM  用法：
REM    self-update.bat "新文件绝对路径" "目标文件绝对路径" "<进程名.exe 或 PID>" [启动参数...]
REM
REM  示例：
REM    self-update.bat "%TEMP%\app-1.2.3.exe" "C:\app\app.exe" "app.exe" --silent
REM    self-update.bat "%TEMP%\app-1.2.3.exe" "C:\app\app.exe" 12345 --silent
REM
REM  参数 2 省略时默认替换脚本同目录的 app.exe；参数 3 省略时按目标文件名推断。
REM  传 PID 比传进程名更安全（不会误伤同名程序）；需要按完整路径校验请用 updater.exe。
REM  退出码：0 成功 / 2 参数或文件有问题 / 3 替换失败已回滚 / 4 启动新版失败已回滚（保留备份）
REM ============================================================================

set "NEWFILE=%~1"
set "TARGET=%~2"
set "PNAME=%~3"
set "LOGFILE=%TEMP%\self-update.log"
set "WAIT_SECONDS=60"
set "MOVE_RETRY=5"
set "USE_PID="

>>"%LOGFILE%" echo.
>>"%LOGFILE%" echo [%date% %time%] ==== 开始自更新 ====
>>"%LOGFILE%" echo   新文件 = "%NEWFILE%"
>>"%LOGFILE%" echo   目标   = "%TARGET%"

if "%NEWFILE%"=="" goto :usage
if not exist "%NEWFILE%" (
    >>"%LOGFILE%" echo [错误] 新文件不存在: "%NEWFILE%"
    echo [错误] 新文件不存在: "%NEWFILE%"
    exit /b 2
)
if "%TARGET%"=="" set "TARGET=%~dp0app.exe"
if "%PNAME%"=="" for %%F in ("%TARGET%") do set "PNAME=%%~nxF"
>>"%LOGFILE%" echo   进程   = "%PNAME%"

REM 第 3 个参数全是数字时按 PID 处理，否则按进程名处理
for /f "delims=0123456789" %%i in ("%PNAME%") do set "USE_PID=1"

REM ---------- 1. 等主程序退出（超时则强杀） ----------
set /a waited=0
:waitloop
if defined USE_PID (
    tasklist /fi "PID eq %PNAME%" /nh 2>nul | find /i "%PNAME%" >nul
) else (
    tasklist /fi "imagename eq %PNAME%" /nh 2>nul | find /i "%PNAME%" >nul
)
if errorlevel 1 goto :doreplace
set /a waited+=1
if !waited! geq %WAIT_SECONDS% (
    >>"%LOGFILE%" echo [警告] 等待 %WAIT_SECONDS% 秒仍未退出，强制结束
    if defined USE_PID (
        taskkill /f /pid %PNAME% >nul 2>&1
    ) else (
        taskkill /f /im "%PNAME%" >nul 2>&1
    )
    ping 127.0.0.1 -n 3 >nul
    goto :doreplace
)
ping 127.0.0.1 -n 2 >nul
goto :waitloop

:doreplace
>>"%LOGFILE%" echo [1/4] 主程序已退出（等待 !waited! 秒）

REM ---------- 2. 备份旧版本 ----------
set "BACKUP=%TARGET%.bak"
if exist "%TARGET%" (
    copy /y "%TARGET%" "%BACKUP%" >nul 2>&1
    if exist "%BACKUP%" (
        >>"%LOGFILE%" echo [2/4] 已备份旧版本到 "%BACKUP%"
    ) else (
        >>"%LOGFILE%" echo [2/4] 备份失败，继续尝试替换
    )
) else (
    >>"%LOGFILE%" echo [2/4] 目标不存在，按首次安装处理
)

REM ---------- 3. 替换（杀软/索引可能短暂占用文件，重试几次） ----------
set /a n=0
:moveloop
move /y "%NEWFILE%" "%TARGET%" >nul 2>&1
if not errorlevel 1 goto :replaced
set /a n+=1
>>"%LOGFILE%" echo [3/4] 第 !n! 次替换失败，2 秒后重试
if !n! geq %MOVE_RETRY% goto :rollback
ping 127.0.0.1 -n 3 >nul
goto :moveloop

:replaced
>>"%LOGFILE%" echo [3/4] 替换成功

REM ---------- 4. 启动新版本（参数 4 及以后原样透传） ----------
set "EXTRA="
:collect
if "%~4"=="" goto :startapp
set "EXTRA=%EXTRA% %~4"
shift
goto :collect

:startapp
>>"%LOGFILE%" echo [4/4] 启动: "%TARGET%"%EXTRA%
start "" "%TARGET%"%EXTRA%
if errorlevel 1 goto :startfail
del /q "%BACKUP%" >nul 2>&1
>>"%LOGFILE%" echo ==== 完成 ====

REM 自删除：直接删会让 cmd 报 "The batch file cannot be found" 并把退出码变成 1，
REM 所以交给一个独立的延迟进程去删，本进程正常 exit 0
start "" /b cmd /c ping 127.0.0.1 -n 3 ^>nul ^& del /f /q "%~f0"
exit /b 0

:startfail
>>"%LOGFILE%" echo [错误] 启动新版本失败，回滚到备份（保留 %BACKUP%）
if exist "%BACKUP%" (
    copy /y "%BACKUP%" "%TARGET%" >nul 2>&1
    start "" "%TARGET%"%EXTRA%
)
start "" /b cmd /c ping 127.0.0.1 -n 3 ^>nul ^& del /f /q "%~f0"
exit /b 4

:rollback
>>"%LOGFILE%" echo [错误] 替换失败，回滚到备份
if exist "%BACKUP%" (
    copy /y "%BACKUP%" "%TARGET%" >nul 2>&1
    start "" "%TARGET%"
)
exit /b 3

:usage
echo.
echo 用法: self-update.bat "新文件路径" "目标文件路径" "进程名.exe 或 PID" [启动参数...]
echo 示例: self-update.bat "%TEMP%\app-1.2.3.exe" "C:\app\app.exe" "app.exe" --silent
echo.
exit /b 2