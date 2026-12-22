#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""tools/publish.py 与 test/validate_manifest.py 测试。"""
import argparse
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
TOOLS_DIR = ROOT / "tools"

spec = importlib.util.spec_from_file_location("publish", TOOLS_DIR / "publish.py")
publish = importlib.util.module_from_spec(spec)
spec.loader.exec_module(publish)

vspec = importlib.util.spec_from_file_location("validate_manifest",
                                               ROOT / "test" / "validate_manifest.py")
validate_manifest = importlib.util.module_from_spec(vspec)
vspec.loader.exec_module(validate_manifest)


def git(cwd, *args, check=True):
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=check)


class PublishFileTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)

    def test_collect_files_and_duplicate_name_rejected(self):
        (self.dir / "a.bin").write_bytes(b"a")
        sub = self.dir / "sub"
        sub.mkdir()
        (sub / "a.bin").write_bytes(b"aa")
        (self.dir / "b.bin").write_bytes(b"b")

        paths = publish.collect_files([str(self.dir / "*.bin"), str(sub / "*.bin")])
        self.assertEqual(len(paths), 3)
        with self.assertRaises(SystemExit) as cm:
            publish.validate_files(paths)
        self.assertIn("文件名重复", str(cm.exception))

    def test_latest_json_rejected(self):
        p = self.dir / "latest.json"
        p.write_text("{}", encoding="utf-8")
        with self.assertRaises(SystemExit) as cm:
            publish.validate_files([str(p)])
        self.assertIn("latest.json", str(cm.exception))

    def test_over_2gib_rejected(self):
        p = self.dir / "big.bin"
        p.write_bytes(b"x")
        with mock.patch.object(publish.os.path, "getsize", return_value=publish.MAX_ASSET_SIZE + 1):
            with self.assertRaises(SystemExit) as cm:
                publish.validate_files([str(p)])
        self.assertIn("2 GiB", str(cm.exception))

    def test_no_files_matched(self):
        with self.assertRaises(SystemExit):
            publish.collect_files([str(self.dir / "nope-*.zip")])

    def test_plan_asset_action(self):
        sha = "A" * 64
        self.assertEqual(publish.plan_asset_action(None, 10, sha), "upload")
        # 同名同大小同 digest → 复用（幂等）
        self.assertEqual(
            publish.plan_asset_action({"size": 10, "digest": f"sha256:{sha.lower()}"}, 10, sha), "reuse")
        # 同名同大小但 API 没返回 digest → 无法确认，替换
        self.assertEqual(publish.plan_asset_action({"size": 10}, 10, sha), "replace")
        # 同名不同大小/哈希 → 替换
        self.assertEqual(
            publish.plan_asset_action({"size": 11, "digest": f"sha256:{sha.lower()}"}, 10, sha), "replace")
        self.assertEqual(
            publish.plan_asset_action({"size": 10, "digest": "sha256:" + "B" * 64}, 10, sha), "replace")

    def test_resolve_notes(self):
        notes_file = self.dir / "notes.md"
        notes_file.write_text("第一行\n第二行\n", encoding="utf-8")
        args = argparse.Namespace(notes="", notes_file=str(notes_file))
        self.assertEqual(publish.resolve_notes(args), "第一行\n第二行")
        args2 = argparse.Namespace(notes="inline", notes_file=None)
        self.assertEqual(publish.resolve_notes(args2), "inline")


class PushManifestTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        self.repo = self.dir / "repo"
        self.repo.mkdir()
        git(self.repo, "init")
        git(self.repo, "config", "user.name", "test")
        git(self.repo, "config", "user.email", "test@example.com")
        (self.repo / "latest.json").write_text('{"version":"1.0.0"}', encoding="utf-8")
        git(self.repo, "add", "latest.json")
        git(self.repo, "commit", "-m", "init")

    def test_push_failure_raises(self):
        (self.repo / "latest.json").write_text('{"version":"1.1.0"}', encoding="utf-8")
        with self.assertRaises(RuntimeError) as cm:
            publish.push_manifest_to_repo("1.1.0", str(self.repo))
        self.assertIn("git push", str(cm.exception))

    def test_push_success(self):
        bare = self.dir / "remote.git"
        git(self.dir, "init", "--bare", str(bare))
        git(self.repo, "remote", "add", "origin", str(bare))
        git(self.repo, "push", "-u", "origin", "HEAD")
        (self.repo / "latest.json").write_text('{"version":"1.1.0"}', encoding="utf-8")
        publish.push_manifest_to_repo("1.1.0", str(self.repo))
        log = git(bare, "log", "--oneline", "-1").stdout
        self.assertIn("latest.json -> 1.1.0", log)

    def test_main_push_failure_is_fatal(self):
        build = self.dir / "build"
        build.mkdir()
        (build / "app.zip").write_bytes(b"zip-data")
        cfg_path = self.dir / "update.json"
        cfg_path.write_text(json.dumps({"app": "demo", "repo": "o/r"}), encoding="utf-8")

        def fake_call(method, url, tok, body=None, timeout=120):
            if method == "POST":
                return 201, {"id": 99, "body": body}
            if method == "GET" and "/assets" in url:
                return 200, []
            return 200, {}

        with mock.patch.object(publish, "token", return_value="t"), \
                mock.patch.object(publish, "call", side_effect=fake_call), \
                mock.patch.object(publish, "upload_asset",
                                  return_value=(201, {"browser_download_url": "https://example.com/app.zip"})), \
                mock.patch.object(publish, "ROOT", str(self.repo)):
            with self.assertRaises(SystemExit) as cm:
                publish.main(["--version", "1.1.0", "--files", str(build / "*.zip"),
                              "--config", str(cfg_path), "--push-manifest"])
        self.assertIn("同步根目录 latest.json 失败", str(cm.exception))
        # 根目录 latest.json 已写入
        data = json.loads((self.repo / "latest.json").read_text(encoding="utf-8"))
        self.assertEqual(data["version"], "1.1.0")
        self.assertRegex(data["assets"][0]["sha256"], r"^[0-9A-F]{64}$")


class ManifestValidationTests(unittest.TestCase):
    def _good(self):
        return {
            "app": "demo", "version": "1.2.3", "assets": [
                {"name": "demo.zip", "platform": "win-x64", "variant": "zh-dir", "size": 10,
                 "sha256": "A" * 64,
                 "url": "https://github.com/o/r/releases/download/v1.2.3/demo.zip"}
            ],
        }

    def test_good_manifest(self):
        self.assertEqual(validate_manifest.validate_manifest(self._good()), [])

    def test_bad_sha_and_fields(self):
        m = self._good()
        m["assets"][0]["sha256"] = "xyz"
        self.assertTrue(any("sha256" in e for e in validate_manifest.validate_manifest(m)))

        m = self._good()
        m["assets"][0].pop("sha256")
        self.assertTrue(any("sha256" in e for e in validate_manifest.validate_manifest(m)))

        m = self._good()
        m["assets"][0]["size"] = 0
        self.assertTrue(any("size" in e for e in validate_manifest.validate_manifest(m)))

        m = self._good()
        m["version"] = "not-a-version"
        self.assertTrue(any("version" in e for e in validate_manifest.validate_manifest(m)))

        m = self._good()
        m.pop("app")
        self.assertTrue(any("app" in e for e in validate_manifest.validate_manifest(m)))

    def test_repo_sample_manifests_validate(self):
        files = [str(ROOT / "latest.json")] + sorted(str(p) for p in (ROOT / "test").glob("manifest-*.json"))
        for f in files:
            with open(f, encoding="utf-8") as fh:
                data = json.load(fh)
            self.assertEqual(validate_manifest.validate_manifest(data), [], f)


if __name__ == "__main__":
    unittest.main()