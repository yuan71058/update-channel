// GitHub Release 自动更新示例（Go）
//
// 用法：
//
//	go run . check  -current 1.0.0
//	go run . update -current 1.0.0 -out ./downloads -platform windows-amd64
//
// 只依赖标准库，可直接嵌进你的项目。
package main

import (
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"flag"
	"fmt"
	"io"
	"net/http"
	"os"
	"path/filepath"
	"regexp"
	"strconv"
	"strings"
	"time"
)

// ---------- 配置：换成你自己的仓库即可 ----------

const (
	repo = "yuan71058/update-channel"
)

var mirrors = []string{
	"https://ghgo.de5.net",
	"https://gh-proxy.com",
	"https://www.gh-proxy.cn/github",
	"https://fastgit.cc",
	"https://gh.07150721.xyz",
	"https://gh.nxnow.top",
}

var manifestURLs = []string{
	"https://ghgo.de5.net/raw.githubusercontent.com/" + repo + "/main/latest.json",
	"https://gh-proxy.com/raw.githubusercontent.com/" + repo + "/main/latest.json",
	"https://www.gh-proxy.cn/github/raw.githubusercontent.com/" + repo + "/main/latest.json",
	"https://raw.githubusercontent.com/" + repo + "/main/latest.json",
	"https://ghgo.de5.net/github.com/" + repo + "/releases/latest/download/latest.json",
	"https://github.com/" + repo + "/releases/latest/download/latest.json",
}

// ---------- 数据结构 ----------

type Asset struct {
	Name     string `json:"name"`
	Platform string `json:"platform"`
	Size     int64  `json:"size"`
	SHA256   string `json:"sha256"`
	URL      string `json:"url"`
}

type Manifest struct {
	App         string  `json:"app"`
	Version     string  `json:"version"`
	Channel     string  `json:"channel"`
	Tag         string  `json:"tag"`
	Repo        string  `json:"repo"`
	PublishedAt string  `json:"published_at"`
	Notes       string  `json:"notes"`
	Assets      []Asset `json:"assets"`
}

// ---------- 镜像地址生成 ----------

// candidates 对每个镜像同时给出 A 形与 B 形，再兜底直连。
// A 形：<mirror>/https://github.com/...   B 形：<mirror>/github.com/...
func candidates(rawURL string, preferMirror bool) []string {
	hostPath := regexp.MustCompile(`^https?://`).ReplaceAllString(rawURL, "")
	mirrorURLs := make([]string, 0, len(mirrors)*2)
	for _, m := range mirrors {
		m = strings.TrimRight(strings.TrimSpace(m), "/")
		if m == "" {
			continue
		}
		mirrorURLs = append(mirrorURLs, m+"/"+rawURL)
		mirrorURLs = append(mirrorURLs, m+"/"+hostPath)
	}
	out := []string{rawURL}
	if preferMirror {
		out = append(mirrorURLs, rawURL)
	} else {
		out = append(out, mirrorURLs...)
	}
	seen := map[string]bool{}
	uniq := out[:0]
	for _, u := range out {
		if !seen[u] {
			seen[u] = true
			uniq = append(uniq, u)
		}
	}
	return uniq
}

// ---------- 取清单 ----------

func fetchManifest(client *http.Client) (*Manifest, string, error) {
	var lastErr error
	urls := manifestURLs
	// 联调时可覆盖：UPDATE_MANIFEST_URLS="https://...,https://..."
	if v := os.Getenv("UPDATE_MANIFEST_URLS"); v != "" {
		urls = strings.Split(v, ",")
	}
	for _, u := range urls {
		for _, c := range candidates(u, true) {
			if strings.Contains(c, "raw.githubusercontent.com") {
				c += fmt.Sprintf("?t=%d", time.Now().Unix()) // 绕开 raw 的 CDN 缓存
			}
			req, _ := http.NewRequest(http.MethodGet, c, nil)
			req.Header.Set("User-Agent", "app-updater/1.0")
			resp, err := client.Do(req)
			if err != nil {
				lastErr = err
				continue
			}
			body, err := io.ReadAll(resp.Body)
			resp.Body.Close()
			if err != nil || resp.StatusCode != http.StatusOK {
				lastErr = fmt.Errorf("%s -> HTTP %d", c, resp.StatusCode)
				continue
			}
			var m Manifest
			if err := json.Unmarshal(body, &m); err != nil {
				lastErr = fmt.Errorf("%s -> 不是合法 JSON: %w", c, err)
				continue
			}
			return &m, c, nil
		}
	}
	return nil, "", fmt.Errorf("所有清单地址都失败: %v", lastErr)
}

// ---------- 版本比较 ----------

func versionParts(v string) [4]int {
	var out [4]int
	v = strings.TrimLeft(v, "vV")
	segs := regexp.MustCompile(`[.\-+]`).Split(v, -1)
	for i := 0; i < 4 && i < len(segs); i++ {
		digits := regexp.MustCompile(`^\d+`).FindString(segs[i])
		if digits == "" {
			continue
		}
		n, _ := strconv.Atoi(digits)
		out[i] = n
	}
	return out
}

func isNewer(remote, local string) bool {
	a, b := versionParts(remote), versionParts(local)
	for i := 0; i < 4; i++ {
		if a[i] != b[i] {
			return a[i] > b[i]
		}
	}
	return false
}

// ---------- 下载（支持断点续传） ----------

func sha256File(path string) (string, error) {
	f, err := os.Open(path)
	if err != nil {
		return "", err
	}
	defer f.Close()
	h := sha256.New()
	if _, err := io.Copy(h, f); err != nil {
		return "", err
	}
	return strings.ToUpper(hex.EncodeToString(h.Sum(nil))), nil
}

// downloadOne 把 url 下到 part，已存在则从断点续传。
func downloadOne(client *http.Client, url, part string, expectSize int64) error {
	have := int64(0)
	if st, err := os.Stat(part); err == nil {
		have = st.Size()
	}
	if expectSize > 0 && have == expectSize {
		return nil
	}
	if expectSize > 0 && have > expectSize {
		os.Remove(part)
		have = 0
	}

	req, _ := http.NewRequest(http.MethodGet, url, nil)
	req.Header.Set("User-Agent", "app-updater/1.0")
	if have > 0 {
		req.Header.Set("Range", fmt.Sprintf("bytes=%d-", have))
	}
	resp, err := client.Do(req)
	if err != nil {
		return err
	}
	defer resp.Body.Close()
	if resp.StatusCode != http.StatusOK && resp.StatusCode != http.StatusPartialContent {
		return fmt.Errorf("HTTP %d", resp.StatusCode)
	}

	flag := os.O_CREATE | os.O_WRONLY | os.O_APPEND
	if have > 0 && resp.StatusCode == http.StatusOK {
		flag = os.O_CREATE | os.O_WRONLY | os.O_TRUNC // 服务端不认 Range，从头写
	}
	f, err := os.OpenFile(part, flag, 0o644)
	if err != nil {
		return err
	}
	defer f.Close()
	_, err = io.Copy(f, resp.Body)
	return err
}

func download(asset Asset, mirrors []string, outDir string) (string, string, error) {
	if err := os.MkdirAll(outDir, 0o755); err != nil {
		return "", "", err
	}
	dest := filepath.Join(outDir, asset.Name)
	part := dest + ".part"

	// 本地已有同名且哈希正确，直接复用
	if h, err := sha256File(dest); err == nil && strings.EqualFold(h, asset.SHA256) {
		return dest, "local-cache", nil
	}

	client := &http.Client{Timeout: 0} // 大文件不设总超时，靠 TCP 与镜像速度
	var lastErr error
	for _, c := range candidates(asset.URL, true) {
		for attempt := 1; attempt <= 2; attempt++ {
			lastErr = downloadOne(client, c, part, asset.Size)
			if lastErr != nil {
				continue
			}
			h, err := sha256File(part)
			if err != nil {
				lastErr = err
				continue
			}
			if !strings.EqualFold(h, asset.SHA256) {
				os.Remove(part)
				lastErr = errors.New("sha256 不匹配，已删除分片重下")
				continue
			}
			if err := os.Rename(part, dest); err != nil {
				return "", "", err
			}
			return dest, c, nil
		}
	}
	return "", "", fmt.Errorf("下载失败: %v", lastErr)
}

// ---------- main ----------

func main() {
	action := "check"
	if len(os.Args) > 1 {
		action = os.Args[1]
	}
	fs := flag.NewFlagSet(action, flag.ExitOnError)
	current := fs.String("current", "0.0.0", "当前版本号")
	outDir := fs.String("out", "./downloads", "下载目录")
	platform := fs.String("platform", "", "目标平台，例如 windows-amd64")
	fs.Parse(os.Args[2:])

	client := &http.Client{Timeout: 20 * time.Second}
	m, src, err := fetchManifest(client)
	if err != nil {
		fmt.Printf(`{"status":"failed","error":%q}`+"\n", err.Error())
		os.Exit(1)
	}
	fmt.Fprintf(os.Stderr, "[manifest] %s (v%s)\n", src, m.Version)

	if !isNewer(m.Version, *current) {
		fmt.Printf(`{"status":"up_to_date","current":%q,"latest":%q}`+"\n", *current, m.Version)
		return
	}
	if action == "check" {
		fmt.Printf(`{"status":"update_available","current":%q,"latest":%q,"notes":%q}`+"\n", *current, m.Version, m.Notes)
		return
	}
	if len(m.Assets) == 0 {
		fmt.Printf(`{"status":"failed","error":"清单里没有 assets"}` + "\n")
		os.Exit(1)
	}

	asset := m.Assets[0]
	if *platform != "" {
		for _, a := range m.Assets {
			if strings.Contains(strings.ToLower(a.Platform+" "+a.Name), strings.ToLower(*platform)) {
				asset = a
				break
			}
		}
	}

	path, source, err := download(asset, mirrors, *outDir)
	if err != nil {
		fmt.Printf(`{"status":"failed","error":%q}`+"\n", err.Error())
		os.Exit(1)
	}
	fmt.Printf(`{"status":"downloaded","version":%q,"file":%q,"size":%d,"source":%q}`+"\n",
		m.Version, path, asset.Size, source)
}
