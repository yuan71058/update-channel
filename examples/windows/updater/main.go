// updater.exe —— 无窗口自更新器（Windows，GUI 子系统，运行时不弹任何黑框）
//
// 构建：
//
//	go build -trimpath -ldflags "-H windowsgui -s -w" -o updater.exe updater.go
//
// 用法：
//
//	updater.exe "<新文件>" "<目标文件>" "<主程序PID或进程名>" [启动参数...]
//
// 退出码：0 成功 / 2 参数或文件问题 / 3 替换失败已回滚
// 日志：%TEMP%\self-update.log（与 self-update.bat 共用同一份日志）
package main

import (
	"encoding/binary"
	"fmt"
	"io"
	"os"
	"os/exec"
	"path/filepath"
	"strconv"
	"strings"
	"syscall"
	"time"
	"unsafe"
)

const (
	th32csSnapProcess = 0x00000002
	invalidHandle     = ^uintptr(0)
	synchronize       = 0x00100000
	processTerminate  = 0x00000001
	waitTimeoutFlag   = 0x00000102
	createNoWindow    = 0x08000000
	createNewConsole  = 0x00000010
	detachedProcess   = 0x00000008

	waitSeconds = 60
	moveRetry   = 5
	moveGap     = 2 * time.Second
)

var (
	kernel32             = syscall.NewLazyDLL("kernel32.dll")
	procCreateSnapshot   = kernel32.NewProc("CreateToolhelp32Snapshot")
	procProcess32FirstW  = kernel32.NewProc("Process32FirstW")
	procProcess32NextW   = kernel32.NewProc("Process32NextW")
	procOpenProcess      = kernel32.NewProc("OpenProcess")
	procWaitForSingle    = kernel32.NewProc("WaitForSingleObject")
	procTerminateProcess = kernel32.NewProc("TerminateProcess")
	procCloseHandle      = kernel32.NewProc("CloseHandle")
)

type processEntry32 struct {
	Size            uint32
	CntUsage        uint32
	ProcessID       uint32
	DefaultHeapID   uintptr
	ModuleID        uint32
	CntThreads      uint32
	ParentProcessID uint32
	PriClassBase    int32
	Flags           uint32
	ExeFile         [260]uint16
}

var logFile *os.File

func logf(format string, a ...any) {
	if logFile == nil {
		return
	}
	fmt.Fprintf(logFile, format+"\r\n", a...)
	logFile.Sync()
}

func pidByName(name string) uint32 {
	snap, _, _ := procCreateSnapshot.Call(th32csSnapProcess, 0)
	if snap == invalidHandle || snap == 0 {
		return 0
	}
	defer procCloseHandle.Call(snap)

	var pe processEntry32
	pe.Size = uint32(unsafe.Sizeof(pe))
	ok, _, _ := procProcess32FirstW.Call(snap, uintptr(unsafe.Pointer(&pe)))
	for ok != 0 {
		exe := syscall.UTF16ToString(pe.ExeFile[:])
		if strings.EqualFold(exe, name) && pe.ProcessID != uint32(os.Getpid()) {
			return pe.ProcessID
		}
		ok, _, _ = procProcess32NextW.Call(snap, uintptr(unsafe.Pointer(&pe)))
	}
	return 0
}

func alivePID(pid uint32) bool {
	h, _, _ := procOpenProcess.Call(synchronize, 0, uintptr(pid))
	if h == 0 {
		return false
	}
	defer procCloseHandle.Call(h)
	r, _, _ := procWaitForSingle.Call(h, 0)
	return uint32(r) == waitTimeoutFlag
}

func killPID(pid uint32) {
	h, _, _ := procOpenProcess.Call(processTerminate, 0, uintptr(pid))
	if h == 0 {
		return
	}
	defer procCloseHandle.Call(h)
	procTerminateProcess.Call(h, 1)
}

func copyFile(src, dst string) error {
	in, err := os.Open(src)
	if err != nil {
		return err
	}
	defer in.Close()
	out, err := os.Create(dst)
	if err != nil {
		return err
	}
	if _, err = io.Copy(out, in); err != nil {
		out.Close()
		return err
	}
	return out.Close()
}

func main() {
	args := os.Args[1:]
	if len(args) < 3 {
		os.Exit(2)
	}
	newFile, target, who := args[0], args[1], args[2]
	extra := args[3:]

	var lf, _ = os.OpenFile(filepath.Join(os.Getenv("TEMP"), "self-update.log"),
		os.O_APPEND|os.O_CREATE|os.O_WRONLY, 0o644)
	logFile = lf
	defer func() { logFile.Close() }()

	logf("")
	logf("[%s] ==== 开始自更新（updater.exe，无窗口） ====", time.Now().Format("2006/01/02 15:04:05.00"))
	logf("  新文件 = \"%s\"", newFile)
	logf("  目标   = \"%s\"", target)
	logf("  进程   = \"%s\"", who)

	if st, err := os.Stat(newFile); err != nil || st.IsDir() {
		logf("[错误] 新文件不存在: \"%s\"", newFile)
		os.Exit(2)
	}

	// ---------- 1. 等主程序退出 ----------
	waited := 0
	deadline := time.Now().Add(waitSeconds * time.Second)
	pid, _ := strconv.ParseUint(who, 10, 32)
	for {
		running := false
		if pid > 0 {
			running = alivePID(uint32(pid))
		} else if p := pidByName(who); p != 0 {
			pid = uint64(p) // 抓到 PID 后固定跟踪，避免哈希变化
			running = true
		}
		if !running {
			break
		}
		if time.Now().After(deadline) {
			logf("[警告] 等待 %d 秒仍未退出，强制结束", waitSeconds)
			killPID(uint32(pid))
			time.Sleep(2 * time.Second)
			break
		}
		time.Sleep(time.Second)
		waited++
	}
	logf("[1/4] 主程序已退出（等待 %d 秒）", waited)

	// ---------- 2. 备份旧版本 ----------
	backup := target + ".bak"
	if _, err := os.Stat(target); err == nil {
		if err := copyFile(target, backup); err == nil {
			logf("[2/4] 已备份旧版本到 \"%s\"", backup)
		} else {
			logf("[2/4] 备份失败（%v），继续尝试替换", err)
		}
	} else {
		logf("[2/4] 目标不存在，按首次安装处理")
	}

	// ---------- 3. 替换 ----------
	var lastErr error
	for i := 1; i <= moveRetry; i++ {
		if lastErr = os.Rename(newFile, target); lastErr == nil {
			break
		}
		logf("[3/4] 第 %d 次替换失败（%v），%s 后重试", i, lastErr, moveGap)
		if i < moveRetry {
			time.Sleep(moveGap)
		}
	}
	if lastErr != nil {
		logf("[错误] 替换失败，回滚到备份")
		if _, err := os.Stat(backup); err == nil {
			if copyFile(backup, target) == nil {
				startApp(target, nil)
			}
		}
		os.Exit(3)
	}
	logf("[3/4] 替换成功")

	// ---------- 4. 启动新版本 ----------
	logf("[4/4] 启动: \"%s\" %s", target, strings.Join(extra, " "))
	if err := startApp(target, extra); err != nil {
		logf("[警告] 启动失败: %v", err)
	}
	os.Remove(backup)
	logf("==== 完成 ====")

	// 延迟删除自己：交给「隐藏控制台」的 cmd，2 秒后删。
	// 注意 1：必须自己拼 CmdLine，exec.Command 会用反斜杠转义引号，cmd 不认，命令会残缺
	// 注意 2：只能用 CREATE_NO_WINDOW，绝不能加 DETACHED_PROCESS ——
	//         DETACHED_PROCESS 是「没有控制台」，ping 会自己新开一个控制台窗口弹出来
	self, _ := os.Executable()
	c := exec.Command("cmd.exe")
	c.SysProcAttr = &syscall.SysProcAttr{
		HideWindow:    true,
		CreationFlags: createNoWindow,
		CmdLine:       `cmd.exe /c ping 127.0.0.1 -n 3 >nul & del /f /q "` + self + `"`,
	}
	_ = c.Start()
	os.Exit(0)
}

// startApp 启动新版本。
// GUI 程序用 DETACHED_PROCESS（不挂控制台）；控制台程序改用 CREATE_NEW_CONSOLE，
// 否则它会没有 console，轻则少一行输出、重则自己再弹一个窗口。
func startApp(target string, extra []string) error {
	c := exec.Command(target, extra...)
	c.Dir = filepath.Dir(target)
	flags := uint32(detachedProcess)
	if isConsoleExe(target) {
		flags = createNewConsole
	}
	c.SysProcAttr = &syscall.SysProcAttr{CreationFlags: flags}
	return c.Start()
}

// isConsoleExe 读 PE 头判断子系统：2=GUI，3=控制台
func isConsoleExe(path string) bool {
	f, err := os.Open(path)
	if err != nil {
		return false
	}
	defer f.Close()
	var dos [0x40]byte
	if _, err := io.ReadFull(f, dos[:]); err != nil || dos[0] != 'M' || dos[1] != 'Z' {
		return false
	}
	peOff := int64(binary.LittleEndian.Uint32(dos[0x3c:0x40]))
	var sub [2]byte
	if _, err := f.ReadAt(sub[:], peOff+0x5C); err != nil {
		return false
	}
	return binary.LittleEndian.Uint16(sub[:]) == 3
}
