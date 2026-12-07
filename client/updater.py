#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
GitHub Releases 自动更新客户端（多镜像回退 + 断点续传 + SHA256 校验）

用法:
  python updater.py check  --config update.json --current 1.2.3
  python updater.py update --config update.json --current 1.2.3 --out ./downloads \
                           --platform win-x64 --apply "install.bat"

输出: 单行 JSON，便于被宿主程序（fnOS 应用、短剧客户端等）直接解析
  退出码 0 = 成功（含已是最新）  1 = 失败  2 = 有更新但仅检查模式
"""
import argparse
import hashlib
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request

UA = "AutoUpdater/1.1 (+github-auto-update)"
CHUNK = 1 << 20


def log(msg):
    print(msg, file=sys.stderr)


def http_get(url, timeout=20, headers=None):
    req = urllib.request.Request(url, headers={"User-Agent": UA, **(headers or {})})
    return urllib.request.urlopen(req, timeout=timeout)


def candidates(url, mirrors, prefer_mirror=False):
    """生成候选地址。镜像有两种流派，两种都试：
       A 形：<mirror>/https://github.com/...   （fastgit.cc 只认这种）
       B 形：<mirror>/github.com/...           （de5.net、07150721 只认这种）
    """
    hostpath = re.sub(r"^https?://", "", url)
    mirror_urls = []
    for m in mirrors:
        m = (m or "").strip().rstrip("/")
        if not m:
            continue
        mirror_urls.append(f"{m}/{url}")        # A 形
        mirror_urls.append(f"{m}/{hostpath}")   # B 形
    out = mirror_urls + [url] if prefer_mirror else [url] + mirror_urls
    seen, uniq = set(), []
    for u in out:
        if u not in seen:
            seen.add(u)
            uniq.append(u)
    return uniq


def fetch_manifest(urls, mirrors, timeout=20, prefer_mirror=False, cache_bust=False):
    errors = []
    for u in urls:
        for cand in candidates(u, mirrors, prefer_mirror):
            # raw.githubusercontent 有约 5 分钟 CDN 缓存，加时间戳绕过（只对 raw 生效）
            if cache_bust and "raw.githubusercontent.com" in cand:
                cand = f"{cand}{'&' if '?' in cand else '?'}t={int(time.time())}"
            try:
                with http_get(cand, timeout=timeout) as r:
                    data = json.loads(r.read().decode("utf-8"))
                log(f"[manifest] OK {cand}")
                return data, cand
            except Exception as e:  # noqa: BLE001
                errors.append(f"{cand} -> {e}")
    raise RuntimeError("所有清单地址都失败:\n  " + "\n  ".join(errors))


def vtuple(v):
    parts = re.split(r"[.\-+]", str(v).strip().lstrip("vV"))
    out = []
    for p in parts[:4]:
        m = re.match(r"^(\d+)", p)
        out.append(int(m.group(1)) if m else 0)
    while len(out) < 4:
        out.append(0)
    return tuple(out)


def is_newer(remote, local):
    return vtuple(remote) > vtuple(local)


def sha256_of(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(CHUNK), b""):
            h.update(block)
    return h.hexdigest().upper()


def fetch_resume(url, part_path, expect_size, timeout=30):
    """支持 Range 续传；服务端不认 Range 时自动从头下"""
    have = os.path.getsize(part_path) if os.path.exists(part_path) else 0
    if expect_size and have == expect_size:
        return
    if expect_size and have > expect_size:
        os.remove(part_path)
        have = 0

    headers = {"User-Agent": UA}
    if have:
        headers["Range"] = f"bytes={have}-"
    try:
        resp = http_get(url, timeout=timeout, headers=headers)
    except urllib.error.HTTPError as e:
        if e.code == 416 and expect_size and have == expect_size:
            return
        raise

    with resp:
        if have and resp.status != 206:
            have = 0  # 服务端忽略了 Range
        total = resp.headers.get("Content-Length")
        mode = "ab" if have else "wb"
        done = have
        with open(part_path, mode) as f:
            while True:
                chunk = resp.read(CHUNK)
                if not chunk:
                    break
                f.write(chunk)
                done += len(chunk)
                if total and os.environ.get("UPDATER_PROGRESS"):
                    pct = done * 100 // (have + int(total))
                    print(f"\r  {pct:3d}%  {done/1048576:.1f} MB", end="", file=sys.stderr)
    if os.environ.get("UPDATER_PROGRESS"):
        print("", file=sys.stderr)


def pick_asset(manifest, platform):
    assets = manifest.get("assets") or []
    if platform:
        for a in assets:
            if platform.lower() in (a.get("platform", "") + " " + a.get("name", "")).lower():
                return a
    if not assets:
        raise RuntimeError("清单里没有 assets")
    return assets[0]


def cmd_check(cfg, args):
    pref = bool(cfg.get("preferMirror", True))
    bust = bool(cfg.get("cacheBust", False))
    manifest, src = fetch_manifest(cfg["manifestUrls"], cfg["mirrors"],
                                   prefer_mirror=pref, cache_bust=bust)
    remote = manifest["version"]
    info = {
        "status": "update_available" if is_newer(remote, args.current) else "up_to_date",
        "current": args.current,
        "latest": remote,
        "notes": manifest.get("notes", ""),
        "published_at": manifest.get("published_at"),
        "manifest_from": src,
    }
    print(json.dumps(info, ensure_ascii=False))
    return 0


def cmd_update(cfg, args):
    pref = bool(cfg.get("preferMirror", True))
    manifest, src = fetch_manifest(cfg["manifestUrls"], cfg["mirrors"], prefer_mirror=pref)
    remote = manifest["version"]
    if not args.force and not is_newer(remote, args.current):
        print(json.dumps({"status": "up_to_date", "current": args.current, "latest": remote},
                         ensure_ascii=False))
        return 0

    asset = pick_asset(manifest, args.platform)
    name = asset["name"]
    expect_sha = (asset.get("sha256") or "").upper()
    expect_size = int(asset.get("size") or 0)

    os.makedirs(args.out, exist_ok=True)
    dest = os.path.join(args.out, name)
    part = dest + ".part"

    if os.path.exists(dest) and expect_sha and sha256_of(dest) == expect_sha:
        log(f"[skip] 已存在且校验通过: {dest}")
        used = "local-cache"
    else:
        used, last_err = None, None
        for cand in candidates(asset["url"], cfg["mirrors"], pref):
            for attempt in (1, 2):
                try:
                    log(f"[download] {cand} (第 {attempt} 次)")
                    fetch_resume(cand, part, expect_size)
                    if expect_sha and sha256_of(part) != expect_sha:
                        log("  校验失败，删除分片后重试")
                        os.remove(part)
                        raise RuntimeError("sha256 mismatch")
                    os.replace(part, dest)
                    used = cand
                    break
                except Exception as e:  # noqa: BLE001
                    last_err = f"{cand} -> {e}"
                    log(f"  失败: {e}")
            if used:
                break
        if not used:
            print(json.dumps({"status": "failed", "error": str(last_err)}, ensure_ascii=False))
            return 1

    result = {
        "status": "downloaded",
        "version": remote,
        "file": dest,
        "size": os.path.getsize(dest),
        "sha256": sha256_of(dest),
        "source": used,
        "notes": manifest.get("notes", ""),
    }
    if args.apply:
        import subprocess
        subprocess.Popen(args.apply, shell=True, cwd=os.path.dirname(os.path.abspath(dest)) or ".")
        result["applied"] = args.apply
    print(json.dumps(result, ensure_ascii=False))
    return 0


def load_cfg(path):
    with open(path, "r", encoding="utf-8") as f:
        cfg = json.load(f)
    cfg.setdefault("mirrors", [])
    if not cfg.get("manifestUrls"):
        raise SystemExit("配置缺少 manifestUrls")
    return cfg


def main():
    ap = argparse.ArgumentParser(description="GitHub Releases 自动更新客户端")
    ap.add_argument("action", choices=["check", "update"])
    ap.add_argument("--config", required=True)
    ap.add_argument("--current", default="0.0.0")
    ap.add_argument("--out", default="./downloads")
    ap.add_argument("--platform", default=None)
    ap.add_argument("--apply", default=None, help="下载完成后执行的安装命令")
    ap.add_argument("--force", action="store_true", help="忽略版本号，强制下载")
    args = ap.parse_args()

    cfg = load_cfg(args.config)
    try:
        return cmd_check(cfg, args) if args.action == "check" else cmd_update(cfg, args)
    except SystemExit:
        raise
    except Exception as e:  # noqa: BLE001
        print(json.dumps({"status": "failed", "error": str(e)}, ensure_ascii=False))
        return 1


if __name__ == "__main__":
    sys.exit(main())
