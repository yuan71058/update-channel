#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""client/updater.py 单元测试 + 本地 mock HTTP 集成测试。"""
import base64
import contextlib
import hashlib
import http.server
import importlib.util
import io
import json
import os
import socketserver
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]
CLIENT_DIR = ROOT / "client"
sys.path.insert(0, str(CLIENT_DIR))

import signing  # noqa: E402

spec = importlib.util.spec_from_file_location("updater", CLIENT_DIR / "updater.py")
updater = importlib.util.module_from_spec(spec)
spec.loader.exec_module(updater)

GOOD_SHA = "A" * 64


def sha_of(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest().upper()


def write_json(path, data):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)


def make_asset(name="app-2.0.0-win-x64.zip", data=b"x", platform="win-x64", variant=None,
               url="https://github.com/o/r/releases/download/v2.0.0/app.zip", sha=None, size=None):
    a = {"name": name, "platform": platform, "size": len(data) if size is None else size,
         "sha256": sha_of(data) if sha is None else sha, "url": url}
    if variant is not None:
        a["variant"] = variant
    return a


def make_manifest(version="2.0.0", assets=None, **extra):
    m = {"app": "demo", "version": version, "channel": "stable", "notes": "test",
         "assets": assets if assets is not None else [make_asset()]}
    m.update(extra)
    return m


class FakeResp(io.BytesIO):
    def __init__(self, data: bytes, status=200, headers=None):
        super().__init__(data)
        self.status = status
        self.headers = headers or {}

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class MockServer:
    """本地 HTTP 服务：files[path] = bytes 或 (body, declared_length)。"""

    def __init__(self, files, support_range=True):
        self.files = files
        self.requests = []
        self.support_range = support_range
        outer = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                parsed = urlparse(self.path)
                outer.requests.append({"path": self.path, "route": parsed.path,
                                       "headers": {k.lower(): v for k, v in self.headers.items()}})
                entry = outer.files.get(parsed.path)
                if entry is None:
                    self.send_response(404)
                    self.end_headers()
                    return
                if isinstance(entry, tuple):
                    body, declared = entry
                else:
                    body, declared = entry, len(entry)
                rng = self.headers.get("Range")
                if rng and outer.support_range and rng.startswith("bytes=") and declared == len(body):
                    start = int(rng[len("bytes="):].split("-")[0])
                    if start >= len(body):
                        self.send_response(416)
                        self.end_headers()
                        return
                    chunk = body[start:]
                    self.send_response(206)
                    self.send_header("Content-Range", f"bytes {start}-{len(body) - 1}/{len(body)}")
                    self.send_header("Content-Length", str(len(chunk)))
                    self.end_headers()
                    self.wfile.write(chunk)
                    return
                self.send_response(200)
                self.send_header("Content-Length", str(declared))
                self.end_headers()
                self.wfile.write(body[:declared])

        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.httpd.daemon_threads = True
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    def url(self, path):
        return f"http://127.0.0.1:{self.port}{path}"

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


def run_main(argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        rc = updater.main(argv)
    return rc, out.getvalue().strip(), err.getvalue()


class VersionTests(unittest.TestCase):
    def test_vtuple_and_is_newer(self):
        self.assertEqual(updater.vtuple("1.10.0"), (1, 10, 0, 0))
        self.assertTrue(updater.is_newer("1.10.0", "1.9.0"))
        self.assertFalse(updater.is_newer("1.2.3", "1.2.3"))
        self.assertTrue(updater.is_newer("v2.0.0", "1.9.9"))
        self.assertFalse(updater.is_newer("1.2.3-beta", "1.2.3"))

    def test_should_update_downgrade(self):
        m = make_manifest(version="1.0.0")
        self.assertFalse(updater.should_update(m, "2.0.0"))
        self.assertTrue(updater.should_update(m, "2.0.0", force=True))
        m2 = make_manifest(version="1.0.0", allowDowngrade=True)
        self.assertTrue(updater.should_update(m2, "2.0.0"))
        self.assertFalse(updater.should_update(m2, "1.0.0"))
        self.assertTrue(updater.should_update(m2, "0.5.0"))


class CandidatesTests(unittest.TestCase):
    MIRRORS = ["https://m1.example", "https://m2.example"]

    def test_github_url_gets_mirror_once(self):
        url = "https://raw.githubusercontent.com/o/r/main/latest.json"
        cands = updater.candidates(url, self.MIRRORS, prefer_mirror=True)
        self.assertEqual(cands, [
            "https://m1.example/https://raw.githubusercontent.com/o/r/main/latest.json",
            "https://m1.example/raw.githubusercontent.com/o/r/main/latest.json",
            "https://m2.example/https://raw.githubusercontent.com/o/r/main/latest.json",
            "https://m2.example/raw.githubusercontent.com/o/r/main/latest.json",
            url,
        ])
        # 不存在镜像套镜像（每个镜像前缀至多出现一次）
        for c in cands:
            self.assertLessEqual(c.count("m1.example") + c.count("m2.example"), 1)

    def test_prefer_mirror_false_puts_direct_first(self):
        url = "https://github.com/o/r/releases/download/v1/a.zip"
        cands = updater.candidates(url, self.MIRRORS, prefer_mirror=False)
        self.assertEqual(cands[0], url)
        self.assertEqual(len(cands), len(set(cands)))
        self.assertEqual(len(cands), 1 + len(self.MIRRORS) * 2)

    def test_non_github_url_not_wrapped(self):
        for url in ("https://gitee.com/o/r/raw/main/latest.json",
                    "https://cdn.example.com/updates/latest.json"):
            self.assertEqual(updater.candidates(url, self.MIRRORS, True), [url])

    def test_already_mirrored_url_not_wrapped_again(self):
        url = "https://m1.example/raw.githubusercontent.com/o/r/main/latest.json"
        self.assertEqual(updater.candidates(url, self.MIRRORS, True), [url])
        url2 = "https://m1.example/https://github.com/o/r/releases/download/v1/a.zip"
        self.assertEqual(updater.candidates(url2, self.MIRRORS, True), [url2])

    def test_duplicate_mirrors_deduped(self):
        cands = updater.candidates("https://github.com/o/r/a.zip",
                                   ["https://m1.example", "https://m1.example/"], True)
        self.assertEqual(len(cands), 3)


class ResolveMirrorsTests(unittest.TestCase):
    def test_default_mirror_always_first_and_deduped(self):
        cfg = {
            "defaultMirror": "https://ghgo.de5.net/",
            "mirrors": [
                "https://m1.example",
                "https://ghgo.de5.net",
                "https://m2.example",
                "https://m1.example/",
            ],
        }
        self.assertEqual(
            updater.resolve_mirrors(cfg),
            ["https://ghgo.de5.net", "https://m1.example", "https://m2.example"],
        )

    def test_default_mirror_prepended_when_missing_from_mirrors(self):
        cfg = {"defaultMirror": "https://ghgo.de5.net", "mirrors": ["https://m1.example"]}
        self.assertEqual(
            updater.resolve_mirrors(cfg),
            ["https://ghgo.de5.net", "https://m1.example"],
        )

    def test_without_default_mirror_keeps_configured_order(self):
        cfg = {"mirrors": ["https://m1.example", "https://m2.example/"]}
        self.assertEqual(updater.resolve_mirrors(cfg), ["https://m1.example", "https://m2.example"])
        self.assertEqual(updater.resolve_mirrors({}), [])


class FetchManifestTests(unittest.TestCase):
    def test_mirror_fallback_order_and_dedupe(self):
        url = "https://raw.githubusercontent.com/o/r/main/latest.json"
        calls = []
        payload = json.dumps(make_manifest()).encode()

        def fake_get(u, timeout=20, headers=None):
            calls.append(u)
            if len(calls) == 1:
                raise OSError("first mirror down")
            return FakeResp(payload)

        with mock.patch.object(updater, "http_get", side_effect=fake_get):
            data, src = updater.fetch_manifest(urls=[url], mirrors=["https://m1.example"],
                                               prefer_mirror=True, cache_bust=False)
        self.assertEqual(data["version"], "2.0.0")
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0], "https://m1.example/" + url)
        self.assertEqual(calls[1], "https://m1.example/raw.githubusercontent.com/o/r/main/latest.json")
        self.assertEqual(len(set(calls)), len(calls))
        self.assertEqual(src, calls[1])

    def test_cache_bust_shared_by_check_and_update(self):
        manifest = make_manifest(version="1.0.0")
        payload = json.dumps(manifest).encode()
        seen = []

        def fake_get(u, timeout=20, headers=None):
            seen.append(u)
            return FakeResp(payload)

        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "update.json"
            write_json(cfg_path, {
                "preferMirror": True, "cacheBust": True, "mirrors": [],
                "manifestUrls": ["https://raw.githubusercontent.com/o/r/main/latest.json"],
            })
            with mock.patch.object(updater, "http_get", side_effect=fake_get):
                rc, out, _ = run_main(["check", "--config", str(cfg_path), "--current", "0.0.0"])
                self.assertEqual(rc, 0)
                self.assertEqual(json.loads(out)["status"], "update_available")
                self.assertIn("t=", seen[-1])

                # current == latest，走 update 但无需下载，只验证清单请求同样带 t=
                rc, out, _ = run_main(["update", "--config", str(cfg_path), "--current", "1.0.0",
                                       "--out", tmp])
                self.assertEqual(rc, 0)
                self.assertEqual(json.loads(out)["status"], "up_to_date")
                self.assertIn("t=", seen[-1])
                self.assertEqual(len(seen), 2)

            # cacheBust=false 时不加时间戳
            cfg2 = Path(tmp) / "update2.json"
            write_json(cfg2, {
                "preferMirror": True, "cacheBust": False, "mirrors": [],
                "manifestUrls": ["https://raw.githubusercontent.com/o/r/main/latest.json"],
            })
            seen.clear()
            with mock.patch.object(updater, "http_get", side_effect=fake_get):
                rc, out, _ = run_main(["update", "--config", str(cfg2), "--current", "1.0.0",
                                       "--out", tmp])
                self.assertEqual(rc, 0)
                self.assertNotIn("t=", seen[-1])

    def test_gitee_manifest_not_mirrored(self):
        seen = []

        def fake_get(u, timeout=20, headers=None):
            seen.append(u)
            return FakeResp(json.dumps(make_manifest(version="1.0.0")).encode())

        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "update.json"
            write_json(cfg_path, {
                "preferMirror": True, "cacheBust": True,
                "mirrors": ["https://m1.example"],
                "manifestUrls": ["https://gitee.com/o/r/raw/main/latest.json"],
            })
            with mock.patch.object(updater, "http_get", side_effect=fake_get):
                rc, out, _ = run_main(["check", "--config", str(cfg_path), "--current", "0.0.0"])
        self.assertEqual(rc, 0)
        self.assertEqual(seen, ["https://gitee.com/o/r/raw/main/latest.json"])

    def test_manifest_without_version_fails(self):
        with self.assertRaises(RuntimeError):
            with mock.patch.object(updater, "http_get",
                                   return_value=FakeResp(json.dumps({"assets": []}).encode())):
                updater.fetch_manifest(["https://example.com/latest.json"], [])


class SignatureVerifyTests(unittest.TestCase):
    SEED = b"\x11" * 32
    SEED_B64 = base64.b64encode(SEED).decode()
    PUB_B64 = signing.public_key_b64(SEED)

    def test_signature_ok_and_tamper_detected(self):
        signed = signing.sign_manifest(make_manifest(), self.SEED_B64)
        self.assertTrue(updater.verify_manifest(signed, {"publicKey": self.PUB_B64}))
        tampered = dict(signed, version="9.9.9")
        with self.assertRaises(RuntimeError):
            updater.verify_manifest(tampered, {"publicKey": self.PUB_B64})

    def test_missing_signature_or_public_key(self):
        unsigned = make_manifest()
        with self.assertRaises(RuntimeError):
            updater.verify_manifest(unsigned, {"publicKey": self.PUB_B64})
        with self.assertRaises(RuntimeError):
            updater.verify_manifest(unsigned, {"requireSignature": True})
        # 未配置 publicKey 时跳过验签
        self.assertFalse(updater.verify_manifest(unsigned, {"publicKey": ""}))

    def test_get_manifest_enforces_signature(self):
        signed = signing.sign_manifest(make_manifest(), self.SEED_B64)
        payload = json.dumps(signed).encode()
        cfg = {"manifestUrls": ["https://example.com/latest.json"], "mirrors": [],
               "publicKey": self.PUB_B64}
        with mock.patch.object(updater, "http_get", return_value=FakeResp(payload)):
            manifest, _ = updater.get_manifest(cfg)
            self.assertEqual(manifest["version"], "2.0.0")

        bad = dict(signed, version="6.6.6")
        with mock.patch.object(updater, "http_get", return_value=FakeResp(json.dumps(bad).encode())):
            with self.assertRaises(RuntimeError):
                updater.get_manifest(cfg)


class AssetSelectionTests(unittest.TestCase):
    def test_platform_alias_and_strict_match(self):
        m = make_manifest(assets=[
            make_asset(name="demo-2.0.0-linux-x64.tar.gz", platform="linux-x64"),
            make_asset(name="demo-2.0.0-win-x64.zip", platform="win-x64"),
        ])
        self.assertEqual(updater.pick_asset(m, "windows-amd64")["name"], "demo-2.0.0-win-x64.zip")
        self.assertEqual(updater.pick_asset(m, "linux-amd64")["name"], "demo-2.0.0-linux-x64.tar.gz")
        with self.assertRaises(RuntimeError):
            updater.pick_asset(m, "win-arm64")

    def test_platform_by_name_when_platform_field_missing(self):
        m = make_manifest(assets=[
            make_asset(name="demo-2.0.0-win-x64.zip", platform=""),
            make_asset(name="demo-2.0.0-linux-x64.tar.gz", platform=""),
        ])
        self.assertEqual(updater.pick_asset(m, "win-x64")["name"], "demo-2.0.0-win-x64.zip")

    def test_platform_any_fallback(self):
        m = make_manifest(assets=[make_asset(name="demo-2.0.0-all.zip", platform="any")])
        self.assertEqual(updater.pick_asset(m, "win-x64")["name"], "demo-2.0.0-all.zip")

    def test_multiple_ambiguous_raises(self):
        m = make_manifest(assets=[
            make_asset(name="demo-a.zip", platform="win-x64"),
            make_asset(name="demo-b.zip", platform="win-x64"),
        ])
        with self.assertRaises(RuntimeError) as cm:
            updater.pick_asset(m, "win-x64")
        self.assertIn("并列", str(cm.exception))
        # 未指定 platform 且多资产：同样报错，不再随便取第一个
        with self.assertRaises(RuntimeError):
            updater.pick_asset(m, None)

    def test_single_asset_no_platform_ok(self):
        m = make_manifest(assets=[make_asset(name="only.zip", platform="win-x64")])
        self.assertEqual(updater.pick_asset(m)["name"], "only.zip")

    def test_variant_filter(self):
        m = make_manifest(assets=[
            make_asset(name="demo-single.exe", platform="win-x64", variant="single"),
            make_asset(name="demo-zh.zip", platform="win-x64", variant="zh-dir"),
            make_asset(name="demo-en.zip", platform="win-x64", variant="en-dir"),
        ])
        self.assertEqual(updater.pick_asset(m, "win-x64", "zh-dir")["name"], "demo-zh.zip")
        self.assertEqual(updater.pick_asset(m, "win-x64", "SINGLE")["name"], "demo-single.exe")
        with self.assertRaises(RuntimeError) as cm:
            updater.pick_asset(m, "win-x64", "fr-dir")
        self.assertIn("zh-dir", str(cm.exception))
        # 只给 platform、多个 variant 并列 → 明确报错
        with self.assertRaises(RuntimeError) as cm:
            updater.pick_asset(m, "win-x64")
        self.assertIn("--variant", str(cm.exception))

    def test_missing_or_bad_sha256_rejected(self):
        for bad in (None, "", "abc", "Z" * 64, "A" * 63):
            asset = make_asset()
            if bad is None:
                asset.pop("sha256", None)
            else:
                asset["sha256"] = bad
            with self.assertRaises(RuntimeError) as cm:
                updater.pick_asset(make_manifest(assets=[asset]), "win-x64")
            self.assertIn("sha256", str(cm.exception))

    def test_bad_size_rejected(self):
        for bad in ("abc", 0, -5, True):
            asset = make_asset()
            asset["size"] = bad
            with self.assertRaises(RuntimeError):
                updater.parse_asset(asset)

    def test_sha_normalized_uppercase(self):
        asset = make_asset(sha="a" * 64, data=b"x")
        parsed = updater.parse_asset(asset)
        self.assertEqual(parsed["sha256"], "A" * 64)


class DownloadTests(unittest.TestCase):
    DATA = (b"hello-update-channel-" * 5000)  # 105 KB

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def _setup_server(self, manifest, files=None, support_range=True):
        routes = {"/manifest.json": json.dumps(manifest).encode(),
                  "/app.bin": self.DATA}
        if files:
            routes.update(files)
        srv = MockServer(routes, support_range=support_range)
        self.addCleanup(srv.close)
        return srv

    def _config(self, srv, extra=None):
        cfg = {"preferMirror": True, "cacheBust": True, "mirrors": [],
               "manifestUrls": [srv.url("/manifest.json")]}
        if extra:
            cfg.update(extra)
        path = Path(self.tmp.name) / "update.json"
        write_json(path, cfg)
        return str(path)

    def _update_argv(self, cfg_path, **kw):
        argv = ["update", "--config", cfg_path, "--current", kw.get("current", "1.0.0"),
                "--out", str(Path(self.tmp.name) / "out")]
        if kw.get("platform", "win-x64"):
            argv += ["--platform", kw.get("platform", "win-x64")]
        if kw.get("variant"):
            argv += ["--variant", kw["variant"]]
        return argv

    def test_download_success_then_local_cache(self):
        asset = make_asset(name="app-2.0.0-win-x64.zip", data=self.DATA,
                           url="https://github.com/o/r/releases/download/v2.0.0/app.bin")
        # 下载地址指向本机 mock：非 GitHub 地址原样请求
        srv = self._setup_server(make_manifest(assets=[asset]))
        # 重新构造指向本地服务器的资产
        asset["url"] = srv.url("/app.bin")
        srv.files["/manifest.json"] = json.dumps(make_manifest(assets=[asset])).encode()
        cfg_path = self._config(srv)

        rc, out, _ = run_main(self._update_argv(cfg_path))
        self.assertEqual(rc, 0)
        res = json.loads(out)
        self.assertEqual(res["status"], "downloaded")
        self.assertEqual(res["size"], len(self.DATA))
        self.assertEqual(res["sha256"], sha_of(self.DATA))
        self.assertTrue(os.path.exists(res["file"]))

        rc, out, _ = run_main(self._update_argv(cfg_path))
        self.assertEqual(rc, 0)
        res2 = json.loads(out)
        self.assertEqual(res2["status"], "downloaded")
        self.assertEqual(res2["source"], "local-cache")

    def test_missing_sha256_fails_without_download(self):
        asset = make_asset(name="app.zip", data=self.DATA)
        asset.pop("sha256")
        asset["url"] = "https://example.com/app.bin"
        srv = self._setup_server(make_manifest(assets=[asset]))
        cfg_path = self._config(srv)
        rc, out, _ = run_main(self._update_argv(cfg_path))
        self.assertEqual(rc, 1)
        res = json.loads(out)
        self.assertEqual(res["status"], "failed")
        self.assertIn("sha256", res["error"])
        self.assertEqual([r["route"] for r in srv.requests], ["/manifest.json"])

    def test_bad_sha256_format_fails(self):
        asset = make_asset(name="app.zip", data=self.DATA, sha="not-a-hash")
        srv = self._setup_server(make_manifest(assets=[asset]))
        cfg_path = self._config(srv)
        rc, out, _ = run_main(self._update_argv(cfg_path))
        self.assertEqual(rc, 1)
        self.assertIn("sha256", json.loads(out)["error"])

    def test_truncated_download_size_mismatch(self):
        asset = make_asset(name="app-2.0.0-win-x64.zip", data=self.DATA)
        srv = self._setup_server(make_manifest(assets=[asset]),
                                 files={"/app.bin": (self.DATA, len(self.DATA) - 100)})
        asset["url"] = srv.url("/app.bin")
        srv.files["/manifest.json"] = json.dumps(make_manifest(assets=[asset])).encode()
        cfg_path = self._config(srv)

        rc, out, _ = run_main(self._update_argv(cfg_path))
        self.assertEqual(rc, 1)
        res = json.loads(out)
        self.assertEqual(res["status"], "failed")
        self.assertIn("大小不匹配", res["error"])
        out_dir = Path(self.tmp.name) / "out"
        self.assertFalse((out_dir / asset["name"]).exists())
        self.assertFalse((out_dir / (asset["name"] + ".part")).exists())

    def test_sha256_mismatch_fails_and_cleans_part(self):
        asset = make_asset(name="app-2.0.0-win-x64.zip", data=self.DATA)
        srv = self._setup_server(make_manifest(assets=[asset]))
        asset["url"] = srv.url("/app.bin")
        asset["sha256"] = "B" * 64  # 合法格式但与内容不符
        srv.files["/manifest.json"] = json.dumps(make_manifest(assets=[asset])).encode()
        cfg_path = self._config(srv)

        rc, out, _ = run_main(self._update_argv(cfg_path))
        self.assertEqual(rc, 1)
        self.assertIn("sha256 不匹配", json.loads(out)["error"])
        out_dir = Path(self.tmp.name) / "out"
        self.assertFalse((out_dir / asset["name"]).exists())
        self.assertFalse((out_dir / (asset["name"] + ".part")).exists())

    def test_range_resume_206(self):
        srv = MockServer({"/app.bin": self.DATA})
        self.addCleanup(srv.close)
        part = Path(self.tmp.name) / "app.bin.part"
        part.write_bytes(self.DATA[:1234])
        updater.fetch_resume(srv.url("/app.bin"), str(part), len(self.DATA))
        self.assertEqual(part.read_bytes(), self.DATA)
        self.assertEqual(srv.requests[-1]["headers"].get("range"), "bytes=1234-")

    def test_range_ignored_restarts_from_zero(self):
        srv = MockServer({"/app.bin": self.DATA}, support_range=False)
        self.addCleanup(srv.close)
        part = Path(self.tmp.name) / "app.bin.part"
        part.write_bytes(b"X" * 1234)
        updater.fetch_resume(srv.url("/app.bin"), str(part), len(self.DATA))
        self.assertEqual(part.read_bytes(), self.DATA)

    def test_update_resumes_from_existing_part(self):
        asset = make_asset(name="app-2.0.0-win-x64.zip", data=self.DATA)
        srv = self._setup_server(make_manifest(assets=[asset]))
        asset["url"] = srv.url("/app.bin")
        srv.files["/manifest.json"] = json.dumps(make_manifest(assets=[asset])).encode()
        cfg_path = self._config(srv)
        out_dir = Path(self.tmp.name) / "out"
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / (asset["name"] + ".part")).write_bytes(self.DATA[:777])

        rc, out, _ = run_main(self._update_argv(cfg_path))
        self.assertEqual(rc, 0)
        res = json.loads(out)
        self.assertEqual(res["status"], "downloaded")
        bin_reqs = [r for r in srv.requests if r["route"] == "/app.bin"]
        self.assertEqual(bin_reqs[0]["headers"].get("range"), "bytes=777-")
        self.assertEqual((out_dir / asset["name"]).read_bytes(), self.DATA)

    def test_variant_selection_downloads_right_asset(self):
        zh = b"ZH-CONTENT" * 100
        en = b"EN-CONTENT" * 100
        zh_asset = make_asset(name="app-2.0.0-win-x64-zh.zip", data=zh, variant="zh-dir",
                              url="https://example.com/zh")
        en_asset = make_asset(name="app-2.0.0-win-x64-en.zip", data=en, variant="en-dir",
                              url="https://example.com/en")
        srv = self._setup_server(make_manifest(assets=[zh_asset, en_asset]),
                                 files={"/zh": zh, "/en": en})
        zh_asset["url"] = srv.url("/zh")
        en_asset["url"] = srv.url("/en")
        srv.files["/manifest.json"] = json.dumps(make_manifest(assets=[zh_asset, en_asset])).encode()
        cfg_path = self._config(srv)

        rc, out, _ = run_main(self._update_argv(cfg_path, variant="zh-dir"))
        self.assertEqual(rc, 0)
        res = json.loads(out)
        self.assertEqual(res["variant"], "zh-dir")
        self.assertEqual(Path(res["file"]).read_bytes(), zh)

        # 不指定 variant 时多个并列 → 报错
        rc, out, _ = run_main(self._update_argv(cfg_path))
        self.assertEqual(rc, 1)
        self.assertIn("并列", json.loads(out)["error"])

    def test_allow_downgrade_via_check(self):
        manifest = make_manifest(version="1.0.0", allowDowngrade=True)
        srv = self._setup_server(manifest)
        cfg_path = self._config(srv)
        rc, out, _ = run_main(["check", "--config", cfg_path, "--current", "2.0.0"])
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out)["status"], "update_available")

        manifest_no = make_manifest(version="1.0.0")
        srv.files["/manifest.json"] = json.dumps(manifest_no).encode()
        rc, out, _ = run_main(["check", "--config", cfg_path, "--current", "2.0.0"])
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out)["status"], "up_to_date")

    def test_cli_subprocess_exit_codes(self):
        asset = make_asset(name="app-2.0.0-win-x64.zip", data=self.DATA)
        srv = self._setup_server(make_manifest(assets=[asset]))
        asset["url"] = srv.url("/app.bin")
        srv.files["/manifest.json"] = json.dumps(make_manifest(assets=[asset])).encode()
        cfg_path = self._config(srv)
        updater_py = str(CLIENT_DIR / "updater.py")

        r = subprocess.run([sys.executable, updater_py, "check", "--config", cfg_path,
                            "--current", "0.0.0"], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout.strip())["status"], "update_available")
        self.assertEqual(len(r.stdout.strip().splitlines()), 1)

        # 清单地址错误 → 非零退出 + 单行 failed JSON
        bad_cfg = Path(self.tmp.name) / "bad.json"
        write_json(bad_cfg, {"mirrors": [], "manifestUrls": [srv.url("/missing.json")]})
        r = subprocess.run([sys.executable, updater_py, "check", "--config", str(bad_cfg),
                            "--current", "0.0.0"], capture_output=True, text=True)
        self.assertEqual(r.returncode, 1)
        self.assertEqual(json.loads(r.stdout.strip())["status"], "failed")


if __name__ == "__main__":
    unittest.main()