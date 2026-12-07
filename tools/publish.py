#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
不依赖 gh 的发布器：GitHub REST API 建 Release + 上传资产 + 生成/上传 latest.json

凭据来源（按顺序）：
  1. 环境变量 GH_TOKEN / GHTOK
  2. git 凭据管理器里已缓存的 github.com 凭据（git credential fill）

用法:
  python tools/publish.py --version 1.0.0 --files build/*.zip build/*.fpk --notes "首个版本"
  python tools/publish.py --version 1.0.0 --files build/*.zip --push-manifest
  python tools/publish.py --version 0.0.1 --files build/smoke.zip --delete   # 测试后删掉这个 release
"""
import argparse
import glob
import hashlib
import http.client
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

API = "https://api.github.com"
UPLOAD = "https://uploads.github.com"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def token():
    for k in ("GH_TOKEN", "GHTOK", "GITHUB_TOKEN"):
        if os.environ.get(k):
            return os.environ[k].strip()
    try:
        out = subprocess.run(
            ["git", "credential", "fill"],
            input="protocol=https\nhost=github.com\n\n",
            capture_output=True, text=True, timeout=20,
        ).stdout
        for line in out.splitlines():
            if line.startswith("password="):
                return line.split("=", 1)[1].strip()
    except Exception:  # noqa: BLE001
        pass
    raise SystemExit("没有可用凭据：请设置 GH_TOKEN，或先 git push 让凭据管理器缓存住账号")


def call(method, url, tok, body=None, timeout=120):
    headers = {"Authorization": f"Bearer {tok}", "User-Agent": "publish.py", "Accept": "application/vnd.github+json"}
    data = json.dumps(body).encode() if body is not None else None
    if data:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            txt = r.read().decode("utf-8", "replace")
            return r.status, (json.loads(txt) if txt.strip() else {})
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read().decode("utf-8", "replace") or "{}")


def upload_asset(url, tok, path, retries=3):
    """上传资产。必须显式 Content-Length 并分块发送，否则 uploads.github.com 会 502"""
    u = urllib.parse.urlparse(url)
    target = u.path + (f"?{u.query}" if u.query else "")
    size = os.path.getsize(path)
    last = (0, {})
    for attempt in range(1, retries + 1):
        conn = http.client.HTTPSConnection(u.hostname, timeout=1800)
        try:
            conn.putrequest("POST", target)
            conn.putheader("Authorization", f"Bearer {tok}")
            conn.putheader("User-Agent", "publish.py")
            conn.putheader("Accept", "application/vnd.github+json")
            conn.putheader("Content-Type", "application/octet-stream")
            conn.putheader("Content-Length", str(size))
            conn.endheaders()
            with open(path, "rb") as f:
                for block in iter(lambda: f.read(1 << 20), b""):
                    conn.send(block)
            r = conn.getresponse()
            txt = r.read().decode("utf-8", "replace")
            body = json.loads(txt) if txt.strip() else {}
            last = (r.status, body)
            if r.status < 300:
                return last
        except Exception as e:  # noqa: BLE001
            last = (0, {"error": str(e)})
        finally:
            conn.close()
        if attempt < retries:
            wait = 3 * attempt
            print(f"  上传失败({last[0]})，{wait}s 后重试 {attempt}/{retries - 1}", file=sys.stderr)
            time.sleep(wait)
    return last


def sha256_of(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest().upper()


def platform_of(name):
    low = name.lower()
    for k, v in (("win-arm64", "win-arm64"), ("win-x64", "win-x64"), ("win64", "win-x64"),
                 ("win32", "win-x86"), ("win-x86", "win-x86"), ("linux-arm64", "linux-arm64"),
                 ("aarch64", "linux-arm64"), ("linux", "linux-x64"), (".fpk", "linux-x64"),
                 ("mac", "mac-x64"), ("darwin", "mac-x64")):
        if k in low:
            return v
    return "any"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--version", required=True)
    ap.add_argument("--files", nargs="+", required=True)
    ap.add_argument("--notes", default="")
    ap.add_argument("--tag", default=None)
    ap.add_argument("--config", default=os.path.join(ROOT, "config", "update.json"))
    ap.add_argument("--repo", default=None)
    ap.add_argument("--prerelease", action="store_true")
    ap.add_argument("--push-manifest", action="store_true", help="把 latest.json 提交到仓库根目录（固定版本检查地址）")
    ap.add_argument("--delete", action="store_true", help="上传完成后删掉这个 release（自测用）")
    args = ap.parse_args()

    cfg = json.load(open(args.config, encoding="utf-8"))
    repo = args.repo or cfg["repo"]
    tag = args.tag or (cfg.get("tagPrefix", "v") + args.version)
    app = cfg.get("app") or repo.split("/")[-1]
    tok = token()

    paths = []
    for p in args.files:
        paths.extend(sorted(glob.glob(p)))
    if not paths:
        raise SystemExit("没有匹配到任何文件")

    # 1. 建 release（已存在则复用）
    body = {"tag_name": tag, "name": tag, "body": args.notes or tag,
            "draft": False, "prerelease": args.prerelease, "make_latest": "false" if args.prerelease else "true"}
    st, rel = call("POST", f"{API}/repos/{repo}/releases", tok, body)
    if st == 422:  # 已存在
        st, rel = call("GET", f"{API}/repos/{repo}/releases/tags/{tag}", tok)
    if st >= 300:
        raise SystemExit(f"建 release 失败: {st} {rel}")
    rel_id = rel["id"]
    print(f"[release] {tag} id={rel_id}", file=sys.stderr)

    # 2. 上传资产
    assets = []
    for p in paths:
        name = os.path.basename(p)
        size = os.path.getsize(p)
        sha = sha256_of(p)
        print(f"[upload] {name}  {size/1048576:.1f} MB  {sha[:12]}", file=sys.stderr)
        st, a = upload_asset(
            f"{UPLOAD}/repos/{repo}/releases/{rel_id}/assets?name={urllib.parse.quote(name)}", tok, p)
        if st >= 300:
            raise SystemExit(f"上传失败: {st} {a}")
        assets.append({"name": name, "platform": platform_of(name), "size": size, "sha256": sha,
                       "url": a["browser_download_url"]})

    # 3. 生成并上传 latest.json（客户端用 releases/latest/download/latest.json 这个固定地址）
    manifest = {
        "app": app, "version": args.version,
        "channel": "beta" if args.prerelease else "stable",
        "tag": tag, "repo": repo,
        "published_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "notes": args.notes, "assets": assets,
    }
    dist = os.path.join(ROOT, "dist")
    os.makedirs(dist, exist_ok=True)
    mpath = os.path.join(dist, "latest.json")
    with open(mpath, "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)
    st, _ = upload_asset(f"{UPLOAD}/repos/{repo}/releases/{rel_id}/assets?name=latest.json", tok, mpath)
    print(f"[manifest] latest.json 已作为资产上传 ({st})", file=sys.stderr)

    # 4. 同步一份到仓库根目录，供 raw 固定地址使用
    if args.push_manifest and not args.delete:
        root_manifest = os.path.join(ROOT, "latest.json")
        with open(root_manifest, "w", encoding="utf-8") as f:
            json.dump(manifest, f, ensure_ascii=False, indent=2)
        cmds = [["git", "add", "latest.json"],
                ["git", "-c", "user.name=release-bot", "-c", "user.email=release-bot@users.noreply.github.com",
                 "commit", "-m", f"chore: latest.json -> {args.version}"],
                ["git", "push"]]
        for c in cmds:
            r = subprocess.run(c, cwd=ROOT, capture_output=True, text=True)
            if r.returncode != 0 and c[1] != "commit":
                print(f"[warn] {' '.join(c)} 失败: {r.stderr.strip()[:200]}", file=sys.stderr)
        print("[manifest] 已提交到仓库根目录", file=sys.stderr)

    if args.delete:
        st, _ = call("DELETE", f"{API}/repos/{repo}/releases/{rel_id}", tok)
        print(f"[cleanup] release {tag} 已删除 ({st})", file=sys.stderr)

    print(json.dumps({"status": "ok", "tag": tag, "version": args.version,
                      "assets": [a["name"] for a in assets],
                      "release_url": f"https://github.com/{repo}/releases/tag/{tag}"}, ensure_ascii=False))


if __name__ == "__main__":
    main()
