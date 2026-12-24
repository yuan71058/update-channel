// GitHub Release 自动更新示例（Go）
//
// 用法：
//
//	go run . check  -current 1.0.0
//	go run . update -current 1.0.0 -out ./downloads -platform windows-amd64 -variant zh-dir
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
	"net/url"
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

// ghgo.de5.net 为默认加速镜像，永远第一个尝试；其余按顺序回退。
var mirrors = []string{
	"https://ghgo.de5.net",
	"https://ghproxy.felicity.land",
	"https://xsadwsd.kdns.fr",
	"https://gh-proxy.com",
	"https://www.gh-proxy.cn/github",
	"https://fastgit.cc",
	"https://gh.07150721.xyz",
	"https://gh.nxnow.top",
	"https://ghproxy.icu",
	"https://pull.525301.xyz",
	"https://ghproxy.net",
}

// 只写规范化地址（raw + Release 回退），镜像由 candidates 统一套一次。
// Gitee raw（如 https://gitee.com/<owner>/<repo>/raw/main/latest.json）也可以直接加到这里，不会被套镜像。
var manifestURLs = []string{
	"https://raw.githubusercontent.com/" + repo + "/main/latest.json",
	"https://github.com/" + repo + "/releases/latest/download/latest.json",
}

// ---------- 数据结构 ----------

type Asset struct {
	Name     string `json:"name"`
	Platform string `json:"platform"`
	Variant  string `json:"variant,omitempty"`
	Size     int64  `json:"size"`
	SHA256   string `json:"sha256"`
	URL      string `json:"url"`
}

type Manifest struct {
	App            string  `json:"app"`
	Version        string  `json:"version"`
	Channel        string  `json:"channel"`
	Tag            string  `json:"tag"`
	Repo           string  `json:"repo"`
	PublishedAt    string  `json:"published_at"`
	Notes          string  `json:"notes"`
	AllowDowngrade bool    `json:"allowDowngrade,omitempty"`
	Assets         []Asset `json:"assets"`
}

// ---------- 镜像地址生成 ----------

var githubHosts = map[string]bool{
	"github.com":               true,
	"raw.githubusercontent.com": true,
	"objects.githubusercontent.com": true,
	"codeload.github.com":      true,
}

func isGitHubURL(raw string) bool {
	u, err := url.Parse(strings.TrimSpace(raw))
	if err != nil {
		return false
	}
	return githubHosts[strings.ToLower(u.Hostname())]
}

// candidates 只对 GitHub 域名套镜像；其他地址原样返回，避免重复套镜像浪费请求。
// A 形：<mirror>/https://github.com/...   B 形：<mirror>/github.com/...
func candidates(rawURL string, preferMirror bool) []string {
	rawURL = strings.TrimSpace(rawURL)
	if rawURL == "" {
		return nil
	}
	if !isGitHubURL(rawURL) {
		return []string{rawURL}
	}
	hostPath := regexp.MustCompile(`^https?://`).ReplaceAllString(rawURL, "")
	mirrorURLs := make([]string, 0, len(mirrors)*2)
	for _, m := range mirrors {
		m = strings.TrimRight(strings.TrimSpace(m), "/")
		if m == "" || strings.HasPrefix(rawURL, m+"/") {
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
				sep := "?"
				if strings.Contains(c, "?") {
					sep = "&"
				}
				c += fmt.Sprintf("%st=%d", sep, time.Now().Unix()) // 绕开 raw 的 CDN 缓存
			}
			req, _ := http.NewRequest(http.MethodGet, c, nil)
			req.Header.Set("User-Agent", "app-updater/1.2")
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
			if strings.TrimSpace(m.Version) == "" {
				lastErr = fmt.Errorf("%s -> 清单缺少 version", c)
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

func vtuple(v string) [4]int {
	return versionParts(v)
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

func shouldUpdate(m *Manifest, current string, force bool) bool {
	if force || isNewer(m.Version, current) {
		return true
	}
	return m.AllowDowngrade && vtuple(m.Version) != vtuple(current)
}

// ---------- 资产选择 ----------

var sha256Re = regexp.MustCompile(`^[0-9a-fA-F]{64}$`)

var platformAliases = map[string]string{
	"windows": "win", "win64": "win-x64", "win32": "win-x86",
	"amd64": "x64", "x86-64": "x64", "x86_64": "x64",
	"aarch64": "arm64", "darwin": "mac", "macos": "mac", "osx": "mac",
}

func normalizePlatform(p string) string {
	s := strings.ToLower(strings.TrimSpace(p))
	s = strings.NewReplacer("_", "-", " ", "-").Replace(s)
	var parts []string
	for _, tok := range strings.Split(s, "-") {
		if tok == "" {
			continue
		}
		if v, ok := platformAliases[tok]; ok {
			tok = v
		}
		parts = append(parts, tok)
	}
	return strings.Join(parts, "-")
}

func normalizeName(n string) string {
	return strings.Trim(regexp.MustCompile(`[^a-z0-9]+`).ReplaceAllString(strings.ToLower(n), "-"), "-")
}

func validateAsset(a Asset) (Asset, error) {
	a.Name = strings.TrimSpace(a.Name)
	a.URL = strings.TrimSpace(a.URL)
	a.SHA256 = strings.ToUpper(strings.TrimSpace(a.SHA256))
	if a.Name == "" {
		return a, errors.New("资产缺少 name")
	}
	if !strings.HasPrefix(a.URL, "http://") && !strings.HasPrefix(a.URL, "https://") {
		return a, fmt.Errorf("资产 %s 的 url 非法", a.Name)
	}
	if !sha256Re.MatchString(a.SHA256) {
		return a, fmt.Errorf("资产 %s 的 sha256 缺失或格式非法（必须为 64 位十六进制）", a.Name)
	}
	if a.Size < 0 {
		return a, fmt.Errorf("资产 %s 的 size 非法", a.Name)
	}
	return a, nil
}

func pickAsset(raw []Asset, platform, variant string) (Asset, error) {
	if len(raw) == 0 {
		return Asset{}, errors.New("清单里没有 assets")
	}
	assets := make([]Asset, 0, len(raw))
	for _, a := range raw {
		va, err := validateAsset(a)
		if err != nil {
			return Asset{}, err
		}
		assets = append(assets, va)
	}
	if variant != "" {
		want := strings.ToLower(strings.TrimSpace(variant))
		var matched []Asset
		for _, a := range assets {
			if strings.ToLower(strings.TrimSpace(a.Variant)) == want {
				matched = append(matched, a)
			}
		}
		if len(matched) == 0 {
			return Asset{}, fmt.Errorf("没有 variant=%q 的资产", variant)
		}
		assets = matched
	}
	if platform != "" {
		want := normalizePlatform(platform)
		var chosen []Asset
		for _, a := range assets {
			if normalizePlatform(a.Platform) == want {
				chosen = append(chosen, a)
			}
		}
		if len(chosen) == 0 {
			for _, a := range assets {
				if strings.Contains(normalizeName(a.Name), want) {
					chosen = append(chosen, a)
				}
			}
		}
		if len(chosen) == 0 {
			for _, a := range assets {
				if normalizePlatform(a.Platform) == "any" {
					chosen = append(chosen, a)
				}
			}
		}
		if len(chosen) == 0 {
			return Asset{}, fmt.Errorf("没有匹配 platform=%q 的资产", platform)
		}
		assets = chosen
	}
	if len(assets) > 1 {
		names := make([]string, 0, len(assets))
		for _, a := range assets {
			names = append(names, a.Name)
		}
		return Asset{}, fmt.Errorf("有 %d 个资产并列匹配（%s），请用 -platform/-variant 明确指定", len(assets), strings.Join(names, ", "))
	}
	return assets[0], nil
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
	req.Header.Set("User-Agent", "app-updater/1.2")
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
	if have == 0 || resp.StatusCode == http.StatusOK {
		flag = os.O_CREATE | os.O_WRONLY | os.O_TRUNC // 新下载或服务端不认 Range，从头写
	}
	f, err := os.OpenFile(part, flag, 0o644)
	if err != nil {
		return err
	}
	defer f.Close()
	_, err = io.Copy(f, resp.Body)
	return err
}

func download(asset Asset, outDir string) (string, string, error) {
	if err := os.MkdirAll(outDir, 0o755); err != nil {
		return "", "", err
	}
	dest := filepath.Join(outDir, asset.Name)
	part := dest + ".part"

	// 本地已有同名且大小/哈希正确，直接复用
	if st, err := os.Stat(dest); err == nil && (asset.Size == 0 || st.Size() == asset.Size) {
		if h, err := sha256File(dest); err == nil && strings.EqualFold(h, asset.SHA256) {
			return dest, "local-cache", nil
		}
	}

	client := &http.Client{Timeout: 0} // 大文件不设总超时，靠 TCP 与镜像速度
	var lastErr error
	for _, c := range candidates(asset.URL, true) {
		for attempt := 1; attempt <= 2; attempt++ {
			lastErr = downloadOne(client, c, part, asset.Size)
			if lastErr != nil {
				continue
			}
			if asset.Size > 0 {
				st, err := os.Stat(part)
				if err != nil {
					lastErr = err
					continue
				}
				if st.Size() != asset.Size {
					os.Remove(part)
					lastErr = fmt.Errorf("大小不匹配: 期望 %d，实际 %d", asset.Size, st.Size())
					continue
				}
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
	variant := fs.String("variant", "", "资产变体，例如 single / zh-dir / en-dir")
	force := fs.Bool("force", false, "忽略版本号，强制下载")
	fs.Parse(os.Args[2:])

	client := &http.Client{Timeout: 20 * time.Second}
	m, src, err := fetchManifest(client)
	if err != nil {
		fmt.Printf(`{"status":"failed","error":%q}`+"\n", err.Error())
		os.Exit(1)
	}
	fmt.Fprintf(os.Stderr, "[manifest] %s (v%s)\n", src, m.Version)

	if !shouldUpdate(m, *current, *force) {
		fmt.Printf(`{"status":"up_to_date","current":%q,"latest":%q}`+"\n", *current, m.Version)
		return
	}
	if action == "check" {
		fmt.Printf(`{"status":"update_available","current":%q,"latest":%q,"notes":%q}`+"\n", *current, m.Version, m.Notes)
		return
	}

	asset, err := pickAsset(m.Assets, *platform, *variant)
	if err != nil {
		fmt.Printf(`{"status":"failed","error":%q}`+"\n", err.Error())
		os.Exit(1)
	}

	path, source, err := download(asset, *outDir)
	if err != nil {
		fmt.Printf(`{"status":"failed","error":%q}`+"\n", err.Error())
		os.Exit(1)
	}
	fmt.Printf(`{"status":"downloaded","version":%q,"file":%q,"size":%d,"source":%q}`+"\n",
		m.Version, path, asset.Size, source)
}