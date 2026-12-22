#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
不依赖 gh 的发布器：GitHub REST API 建 Release + 上传资产 + 生成/上传 latest.json

凭据来源（按顺序）：
  1. 环境变量 GH_TOKEN / GHTOK / GITHUB_TOKEN
  2. git 凭据管理器里已缓存的 github.com 凭据（git credential fill）

用法:
  python tools/publish.py --version 1.0.0 --files build/*.zip build/*.fpk --notes "首个版本"
  python tools/publish.py --version 1.0.0 --files build/*.zip --notes-file CHANGELOG.md --push-manifest
  python tools/publish.py --version 0.0.1 --files build/smoke.zip --delete   # 测试后删掉这个 release
  python tools/publish.py --version 1.0.0 --files build/*.zip --sign-key signing.key --push-manifest
"""
import argparse
import glob
import hashlib
import http.client
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

API = "https://api.github.com"
UPLOAD = "https://uploads.github.com"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MAX_ASSET_SIZE = 2 * 1024 ** 3  # GitHub Release 单文件上限 2 GiB

_CLIENT_DIR = os.path.join(ROOT, "client")
if _CLIENT_DIR not in sys.path:
    sys.path.insert(0, _CLIENT_DIR)

import signing  # noqa: E402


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
        raw = e.read().decode("utf-8", "replace")
        try:
            parsed = json.loads(raw) if raw.strip() else {}
        except json.JSONDecodeError:
            parsed = {"message": raw[:300]}
        return e.code, parsed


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


def collect_files(patterns):
    paths = []
    for p in patterns:
        matched = sorted(glob.glob(p))
        if not matched:
            print(f"[warn] 没有匹配到文件: {p}", file=sys.stderr)
        paths.extend(matched)
    if not paths:
        raise SystemExit("没有匹配到任何文件")
    seen, uniq = set(), []
    for p in paths:
        key = os.path.normcase(os.path.abspath(p))
        if key not in seen:
            seen.add(key)
            uniq.append(p)
    return uniq


def validate_files(paths):
    """检查文件存在、非 latest.json、文件名不重复、单文件不超过 2 GiB。"""
    seen_names = {}
    for p in paths:
        if not os.path.isfile(p):
            raise SystemExit(f"不是文件: {p}")
        name = os.path.basename(p)
        key = name.lower()
        if key == "latest.json":
            raise SystemExit("不能把 latest.json 当普通资产上传（清单由脚本自动生成）")
        if key in seen_names:
            raise SystemExit(f"文件名重复: {name}（{seen_names[key]} 与 {p}）")
        seen_names[key] = p
        size = os.path.getsize(p)
        if size > MAX_ASSET_SIZE:
            raise SystemExit(
                f"{name} 大小 {size} 字节超过 GitHub Release 单文件 2 GiB（{MAX_ASSET_SIZE} 字节）上限，请分卷")
    return paths


def plan_asset_action(existing, size, sha256):
    """existing 为 GitHub API 返回的同名资产（或 None）。

    返回: reuse（大小和 digest 都一致，直接复用）/ replace（同名但内容不同，先删再传）/ upload（不存在）。
    """
    if not existing:
        return "upload"
    digest = str(existing.get("digest") or "").lower()
    if existing.get("size") == size and digest == f"sha256:{sha256.lower()}":
        return "reuse"
    return "replace"


def list_release_assets(repo, rel_id, tok):
    """分页拉取 release 现有资产，返回 {name: asset}。"""
    out = {}
    page = 1
    while True:
        st, data = call(
            "GET",
            f"{API}/repos/{repo}/releases/{rel_id}/assets?per_page=100&page={page}",
            tok,
        )
        if st >= 300:
            raise SystemExit(f"查询 release 现有资产失败: {st} {data}")
        items = data if isinstance(data, list) else []
        for a in items:
            if a.get("name"):
                out[a["name"]] = a
        if len(items) < 100:
            break
        page += 1
    return out


def ensure_release_asset(repo, rel_id, tok, name, local_path, size, sha, existing_map):
    """幂等上传：同名同大小同哈希则复用；同名不同内容先删旧资产再上传。"""
    existing = existing_map.get(name)
    action = plan_asset_action(existing, size, sha)
    if action == "reuse":
        print(f"[reuse] {name} 已存在且大小/哈希一致，跳过上传", file=sys.stderr)
        return existing
    if action == "replace":
        st, body = call("DELETE", f"{API}/repos/{repo}/releases/assets/{existing['id']}", tok)
        if st >= 300 and st != 404:
            raise SystemExit(f"删除同名旧资产失败: {name} -> {st} {body}")
        print(f"[replace] 已删除同名旧资产: {name}", file=sys.stderr)
    st, a = upload_asset(
        f"{UPLOAD}/repos/{repo}/releases/{rel_id}/assets?name={urllib.parse.quote(name)}", tok, local_path)
    if st >= 300:
        raise SystemExit(f"上传失败: {name} -> {st} {a}")
    existing_map[name] = a
    return a


def push_manifest_to_repo(version, root=ROOT):
    """把根目录 latest.json 提交并推送到远端；任何一步失败都抛 RuntimeError（调用方非零退出）。"""
    steps = [
        (["git", "add", "latest.json"], True),
        (["git", "-c", "user.name=release-bot",
          "-c", "user.email=release-bot@users.noreply.github.com",
          "commit", "-m", f"chore: latest.json -> {version}"], False),
        (["git", "push"], True),
    ]
    for cmd, fatal in steps:
        r = subprocess.run(cmd, cwd=root, capture_output=True, text=True)
        if r.returncode == 0:
            continue
        output = ((r.stderr or "") + "\n" + (r.stdout or "")).strip()
        if not fatal and "nothing to commit" in output:
            continue
        raise RuntimeError(f"`{' '.join(cmd)}` 失败: {output[:400]}")


def resolve_notes(args):
    if getattr(args, "notes_file", None):
        with open(args.notes_file, "r", encoding="utf-8") as f:
            return f.read().strip()
    return args.notes or ""


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--version", required=True)
    ap.add_argument("--files", nargs="+", required=True)
    notes_group = ap.add_mutually_exclusive_group()
    notes_group.add_argument("--notes", default="")
    notes_group.add_argument("--notes-file", default=None, help="从 UTF-8 文本文件读取更新说明")
    ap.add_argument("--tag", default=None)
    ap.add_argument("--config", default=os.path.join(ROOT, "config", "update.json"))
    ap.add_argument("--repo", default=None)
    ap.add_argument("--prerelease", action="store_true")
    ap.add_argument("--push-manifest", action="store_true", help="把 latest.json 提交并推送到仓库根目录（失败则命令失败）")
    ap.add_argument("--delete", action="store_true", help="上传完成后删掉这个 release（自测用）")
    ap.add_argument("--allow-downgrade", action="store_true", help="在清单写入 allowDowngrade=true，允许客户端回退到本版本")
    ap.add_argument("--sign-key", default=None, help="Ed25519 私钥文件（Base64 32 字节种子）；填写后给清单签名")
    args = ap.parse_args(argv)

    with open(args.config, "r", encoding="utf-8") as f:
        cfg = json.load(f)
    repo = args.repo or cfg["repo"]
    tag = args.tag or (cfg.get("tagPrefix", "v") + args.version)
    app = cfg.get("app") or repo.split("/")[-1]
    notes = resolve_notes(args)
    tok = token()

    paths = validate_files(collect_files(args.files))

    # 1. 建 release（已存在则复用，并同步本次说明/预发布状态）
    body = {"tag_name": tag, "name": tag, "body": notes or tag,
            "draft": False, "prerelease": args.prerelease, "make_latest": "false" if args.prerelease else "true"}
    st, rel = call("POST", f"{API}/repos/{repo}/releases", tok, body)
    if st == 422:  # 已存在
        st, rel = call("GET", f"{API}/repos/{repo}/releases/tags/{tag}", tok)
        if st < 300 and rel.get("id"):
            pst, prel = call("PATCH", f"{API}/repos/{repo}/releases/{rel['id']}", tok, {
                "body": notes or tag,
                "prerelease": bool(args.prerelease),
                "make_latest": "false" if args.prerelease else "true",
            })
            if pst < 300 and isinstance(prel, dict) and prel.get("id"):
                rel = prel
            else:
                print(f"[warn] 更新已有 release 说明失败: {pst} {prel}", file=sys.stderr)
    if st >= 300:
        raise SystemExit(f"建 release 失败: {st} {rel}")
    rel_id = rel["id"]
    print(f"[release] {tag} id={rel_id}", file=sys.stderr)

    # 2. 上传资产（幂等：同名同内容复用，同名不同内容替换）
    existing_map = list_release_assets(repo, rel_id, tok)
    assets = []
    for p in paths:
        name = os.path.basename(p)
        size = os.path.getsize(p)
        sha = sha256_of(p)
        print(f"[upload] {name}  {size/1048576:.1f} MB  {sha[:12]}", file=sys.stderr)
        a = ensure_release_asset(repo, rel_id, tok, name, p, size, sha, existing_map)
        url = (a or {}).get("browser_download_url") or f"https://github.com/{repo}/releases/download/{tag}/{name}"
        assets.append({"name": name, "platform": platform_of(name), "size": size, "sha256": sha, "url": url})

    # 3. 生成并上传 latest.json（客户端用 releases/latest/download/latest.json 这个固定地址）
    manifest = {
        "app": app, "version": args.version,
        "channel": "beta" if args.prerelease else "stable",
        "tag": tag, "repo": repo,
        "published_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "notes": notes, "assets": assets,
    }
    if args.allow_downgrade:
        manifest["allowDowngrade"] = True
    if args.sign_key:
        with open(args.sign_key, "r", encoding="utf-8") as f:
            key_text = f.read().strip()
        try:
            seed = signing.decode_seed(key_text)
        except ValueError as e:
            raise SystemExit(f"签名私钥无效: {e}")
        manifest = signing.sign_manifest(manifest, key_text)
        print(f"[sign] 清单已签名，公钥(Base64): {signing.public_key_b64(seed)}", file=sys.stderr)

    dist = os.path.join(ROOT, "dist")
    os.makedirs(dist, exist_ok=True)
    mpath = os.path.join(dist, "latest.json")
    with open(mpath, "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)
    msize = os.path.getsize(mpath)
    msha = sha256_of(mpath)
    manifest_asset = ensure_release_asset(repo, rel_id, tok, "latest.json", mpath, msize, msha, existing_map)
    print(f"[manifest] latest.json 已作为资产上传 (id={manifest_asset.get('id', '?')})", file=sys.stderr)

    # 4. 同步一份到仓库根目录，供 raw 固定地址使用；推送失败必须让整个命令失败
    if args.push_manifest and not args.delete:
        root_manifest = os.path.join(ROOT, "latest.json")
        with open(root_manifest, "w", encoding="utf-8") as f:
            json.dump(manifest, f, ensure_ascii=False, indent=2)
        try:
            push_manifest_to_repo(args.version, ROOT)
        except RuntimeError as e:
            raise SystemExit(f"[error] 同步根目录 latest.json 失败: {e}")
        print("[manifest] 已提交并推送到仓库根目录", file=sys.stderr)

    if args.delete:
        st, _ = call("DELETE", f"{API}/repos/{repo}/releases/{rel_id}", tok)
        print(f"[cleanup] release {tag} 已删除 ({st})", file=sys.stderr)

    print(json.dumps({"status": "ok", "tag": tag, "version": args.version,
                      "assets": [a["name"] for a in assets],
                      "release_url": f"https://github.com/{repo}/releases/tag/{tag}"}, ensure_ascii=False))


if __name__ == "__main__":
    main()