#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
GitHub Releases 自动更新客户端（多镜像回退 + 断点续传 + 强制 SHA256/大小校验 + 可选清单签名）

用法:
  python updater.py check  --config update.json --current 1.2.3
  python updater.py update --config update.json --current 1.2.3 --out ./downloads \
                           --platform win-x64 --variant zh-CN --apply "install.bat"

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
import urllib.parse
import urllib.request

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import signing  # noqa: E402

UA = "AutoUpdater/1.2 (+github-auto-update)"
CHUNK = 1 << 20

# 只有这些 GitHub 域名才套镜像；Gitee raw、自建对象存储等地址原样请求
GITHUB_HOSTS = {
    "github.com",
    "raw.githubusercontent.com",
    "objects.githubusercontent.com",
    "codeload.github.com",
}
SHA256_RE = re.compile(r"^[0-9a-fA-F]{64}$")
PLATFORM_ALIASES = {
    "windows": "win",
    "win64": "win-x64",
    "win32": "win-x86",
    "amd64": "x64",
    "x86-64": "x64",
    "x86_64": "x64",
    "aarch64": "arm64",
    "darwin": "mac",
    "macos": "mac",
    "osx": "mac",
}


def log(msg):
    print(msg, file=sys.stderr)


def http_get(url, timeout=20, headers=None):
    req = urllib.request.Request(url, headers={"User-Agent": UA, **(headers or {})})
    return urllib.request.urlopen(req, timeout=timeout)


def url_host(url):
    try:
        return (urllib.parse.urlparse((url or "").strip()).hostname or "").lower()
    except ValueError:
        return ""


def is_github_url(url):
    return url_host(url) in GITHUB_HOSTS


def candidates(url, mirrors, prefer_mirror=False):
    """生成候选地址。

    只有 GitHub 域名（github.com / raw.githubusercontent.com / ...）才套镜像，
    其他地址（Gitee raw、自建对象存储、已带镜像前缀的旧配置）原样返回，避免重复套镜像。
    镜像有两种流派，两种都试：
       A 形：<mirror>/https://github.com/...   （fastgit.cc 只认这种）
       B 形：<mirror>/github.com/...           （de5.net、07150721 只认这种）
    """
    url = (url or "").strip()
    if not url:
        return []
    if not is_github_url(url):
        return [url]

    hostpath = re.sub(r"^https?://", "", url)
    mirror_urls = []
    for m in mirrors or []:
        m = (m or "").strip().rstrip("/")
        if not m or m == url:
            continue
        if url.startswith(m + "/"):
            continue  # 已经是这个镜像的地址，不再套一层
        mirror_urls.append(f"{m}/{url}")        # A 形
        mirror_urls.append(f"{m}/{hostpath}")   # B 形
    out = mirror_urls + [url] if prefer_mirror else [url] + mirror_urls
    seen, uniq = set(), []
    for u in out:
        if u not in seen:
            seen.add(u)
            uniq.append(u)
    return uniq


def resolve_mirrors(cfg):
    """返回实际使用的镜像顺序：defaultMirror（默认加速）永远排第一，其余按 mirrors 顺序去重。"""
    mirrors = []
    for m in cfg.get("mirrors") or []:
        m = str(m or "").strip().rstrip("/")
        if m and m not in mirrors:
            mirrors.append(m)
    default = str(cfg.get("defaultMirror") or "").strip().rstrip("/")
    if default:
        mirrors = [default] + [m for m in mirrors if m != default]
    return mirrors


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
                if not isinstance(data, dict) or not data.get("version"):
                    raise ValueError("清单缺少 version")
                log(f"[manifest] OK {cand}")
                return data, cand
            except Exception as e:  # noqa: BLE001
                errors.append(f"{cand} -> {e}")
    raise RuntimeError("所有清单地址都失败:\n  " + "\n  ".join(errors))


def verify_manifest(manifest, cfg):
    """可选清单签名校验：配置了 publicKey 就强制验签；requireSignature=true 时不允许跳过。"""
    pub = (cfg.get("publicKey") or "").strip()
    require = bool(cfg.get("requireSignature", False))
    if not pub:
        if require:
            raise RuntimeError("配置 requireSignature=true 但缺少 publicKey")
        if manifest.get("signature"):
            log("[manifest] 清单带 signature，但配置未提供 publicKey，跳过验签")
        return False
    if not manifest.get("signature"):
        raise RuntimeError("清单缺少 signature 字段（配置已提供 publicKey）")
    try:
        ok = signing.verify_manifest(manifest, pub)
    except ValueError as e:
        raise RuntimeError(f"清单签名格式非法: {e}") from None
    if not ok:
        raise RuntimeError("清单签名校验失败（清单可能被篡改）")
    log("[manifest] 签名校验通过")
    return True


def get_manifest(cfg):
    """check / update 共用同一套清单获取逻辑（含 preferMirror / cacheBust / 验签）。"""
    pref = bool(cfg.get("preferMirror", True))
    bust = bool(cfg.get("cacheBust", False))
    timeout = cfg.get("timeout", 20)
    manifest, src = fetch_manifest(cfg["manifestUrls"], resolve_mirrors(cfg),
                                   timeout=timeout, prefer_mirror=pref, cache_bust=bust)
    verify_manifest(manifest, cfg)
    return manifest, src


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


def should_update(manifest, current, force=False):
    """默认只升不降；清单显式 allowDowngrade=true 时允许降到清单版本，--force 忽略版本。"""
    remote = str(manifest.get("version") or "").strip()
    if not remote:
        raise RuntimeError("清单缺少 version")
    if force:
        return True
    if is_newer(remote, current):
        return True
    if manifest.get("allowDowngrade") is True and vtuple(remote) != vtuple(current):
        return True
    return False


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


def normalize_platform(value):
    s = (value or "").strip().lower().replace("_", "-").replace(" ", "-")
    parts = []
    for token in s.split("-"):
        if not token:
            continue
        parts.append(PLATFORM_ALIASES.get(token, token))
    return "-".join(parts)


def _normalize_name(name):
    return re.sub(r"[^a-z0-9]+", "-", (name or "").lower()).strip("-")


def parse_asset(asset):
    """严格解析资产：sha256 必须为 64 位十六进制；size 若填写必须为正整数。"""
    if not isinstance(asset, dict):
        raise RuntimeError("资产条目不是对象")
    name = str(asset.get("name") or "").strip()
    url = str(asset.get("url") or "").strip()
    sha = str(asset.get("sha256") or "").strip()
    platform = str(asset.get("platform") or "").strip()
    variant = str(asset.get("variant") or "").strip()
    if not name:
        raise RuntimeError("资产缺少 name")
    if not re.match(r"^https?://", url):
        raise RuntimeError(f"资产 {name} 的 url 非法: {url!r}")
    if not SHA256_RE.fullmatch(sha):
        raise RuntimeError(f"资产 {name} 的 sha256 缺失或格式非法（必须为 64 位十六进制）")
    size = 0
    raw_size = asset.get("size")
    if raw_size not in (None, ""):
        if isinstance(raw_size, bool):
            raise RuntimeError(f"资产 {name} 的 size 非法: {raw_size!r}")
        try:
            size = int(raw_size)
        except (TypeError, ValueError):
            raise RuntimeError(f"资产 {name} 的 size 非法: {raw_size!r}") from None
        if size <= 0:
            raise RuntimeError(f"资产 {name} 的 size 必须为正整数")
    out = dict(asset)
    out.update({"name": name, "url": url, "sha256": sha.upper(),
                "platform": platform, "variant": variant, "size": size})
    return out


def pick_asset(manifest, platform=None, variant=None):
    """严格选择资产：platform 先精确匹配标准化值再按名称匹配；支持 variant；并列时报错。"""
    raw_assets = manifest.get("assets")
    if not isinstance(raw_assets, list) or not raw_assets:
        raise RuntimeError("清单里没有 assets")
    assets = [parse_asset(a) for a in raw_assets]

    if variant:
        want = variant.strip().lower()
        matched = [a for a in assets if a["variant"].lower() == want]
        if not matched:
            avail = ", ".join(sorted({a["variant"] or "(无)" for a in assets}))
            raise RuntimeError(f"没有 variant={variant!r} 的资产；可选: {avail}")
        assets = matched

    if platform:
        want = normalize_platform(platform)
        chosen = [a for a in assets if normalize_platform(a["platform"]) == want]
        if not chosen:
            chosen = [a for a in assets if want in _normalize_name(a["name"])]
        if not chosen:
            # 通用包（platform=any）作为最后兜底；仍要求唯一，否则下面会报并列错误
            chosen = [a for a in assets if normalize_platform(a["platform"]) == "any"]
        if not chosen:
            avail = ", ".join(
                f"{a['name']}[{(a['platform'] or 'any')}"
                f"{('/' + a['variant']) if a['variant'] else ''}]" for a in assets)
            raise RuntimeError(f"没有匹配 platform={platform!r} 的资产；可选: {avail}")
        assets = chosen

    if len(assets) > 1:
        names = ", ".join(a["name"] for a in assets)
        missing = []
        if not platform:
            missing.append("--platform")
        if not variant:
            missing.append("--variant")
        hint = "/".join(missing) if missing else "--platform/--variant"
        raise RuntimeError(f"有 {len(assets)} 个资产并列匹配（{names}），请用 {hint} 明确指定")
    return assets[0]


def cmd_check(cfg, args):
    manifest, src = get_manifest(cfg)
    remote = manifest["version"]
    info = {
        "status": "update_available" if should_update(manifest, args.current, bool(args.force)) else "up_to_date",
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
    manifest, src = get_manifest(cfg)
    remote = manifest["version"]
    if not should_update(manifest, args.current, bool(args.force)):
        print(json.dumps({"status": "up_to_date", "current": args.current, "latest": remote},
                         ensure_ascii=False))
        return 0

    asset = pick_asset(manifest, args.platform, getattr(args, "variant", None))
    name = asset["name"]
    expect_sha = asset["sha256"]  # 已在 parse_asset 中确认是 64 位十六进制
    expect_size = asset["size"]

    os.makedirs(args.out, exist_ok=True)
    dest = os.path.join(args.out, name)
    part = dest + ".part"

    if (os.path.exists(dest)
            and (not expect_size or os.path.getsize(dest) == expect_size)
            and sha256_of(dest) == expect_sha):
        log(f"[skip] 已存在且校验通过: {dest}")
        used = "local-cache"
    else:
        used, last_err = None, None
        for cand in candidates(asset["url"], resolve_mirrors(cfg), pref):
            for attempt in (1, 2):
                try:
                    log(f"[download] {cand} (第 {attempt} 次)")
                    fetch_resume(cand, part, expect_size)
                    actual_size = os.path.getsize(part)
                    if expect_size and actual_size != expect_size:
                        os.remove(part)
                        raise RuntimeError(f"大小不匹配: 期望 {expect_size}，实际 {actual_size}")
                    got_sha = sha256_of(part)
                    if got_sha != expect_sha:
                        os.remove(part)
                        raise RuntimeError(f"sha256 不匹配: 期望 {expect_sha[:12]}…，实际 {got_sha[:12]}…")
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
        "manifest_from": src,
    }
    if asset.get("variant"):
        result["variant"] = asset["variant"]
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


def main(argv=None):
    ap = argparse.ArgumentParser(description="GitHub Releases 自动更新客户端")
    ap.add_argument("action", choices=["check", "update"])
    ap.add_argument("--config", required=True)
    ap.add_argument("--current", default="0.0.0")
    ap.add_argument("--out", default="./downloads")
    ap.add_argument("--platform", default=None, help="目标平台，如 win-x64 / linux-arm64")
    ap.add_argument("--variant", default=None, help="资产变体（清单 assets[].variant），如 single / zh-dir / en-dir")
    ap.add_argument("--apply", default=None, help="下载完成后执行的安装命令")
    ap.add_argument("--force", action="store_true", help="忽略版本号，强制下载")
    args = ap.parse_args(argv)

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