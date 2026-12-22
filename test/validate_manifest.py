#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""校验 latest.json 清单是否符合 test/manifest.schema.json。

用法:
  python test/validate_manifest.py                 # 校验仓库内置样例：latest.json、test/manifest-*.json
  python test/validate_manifest.py path/to/latest.json ...
  python test/validate_manifest.py dist/latest.json

优先使用 jsonschema（如果已安装）；未安装时使用内置校验，规则与 schema 保持一致。
"""
import glob
import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCHEMA_PATH = os.path.join(ROOT, "test", "manifest.schema.json")

VERSION_RE = re.compile(r"^v?\d+(\.\d+){0,3}([-+][0-9A-Za-z.-]+)?$")
REPO_RE = re.compile(r"^[^/\s]+/[^/\s]+$")
SHA_RE = re.compile(r"^[0-9a-fA-F]{64}$")
URL_RE = re.compile(r"^https?://")
SIG_RE = re.compile(r"^[A-Za-z0-9+/]{86}==$")


def validate_builtin(data):
    errors = []
    if not isinstance(data, dict):
        return ["根节点必须是对象"]
    for key in ("app", "version", "assets"):
        if key not in data:
            errors.append(f"缺少必填字段: {key}")
    if "app" in data and (not isinstance(data["app"], str) or not data["app"]):
        errors.append("app 必须是非空字符串")
    if "version" in data and (not isinstance(data["version"], str) or not VERSION_RE.match(data["version"])):
        errors.append(f"version 格式非法: {data.get('version')!r}")
    if "channel" in data and data["channel"] not in ("stable", "beta"):
        errors.append("channel 只能是 stable 或 beta")
    if "repo" in data and (not isinstance(data["repo"], str) or not REPO_RE.match(data["repo"])):
        errors.append(f"repo 格式非法: {data.get('repo')!r}")
    if "notes" in data and not isinstance(data["notes"], str):
        errors.append("notes 必须是字符串")
    if "published_at" in data and not isinstance(data["published_at"], str):
        errors.append("published_at 必须是字符串")
    if "allowDowngrade" in data and not isinstance(data["allowDowngrade"], bool):
        errors.append("allowDowngrade 必须是布尔值")
    if "signature" in data and (not isinstance(data["signature"], str) or not SIG_RE.match(data["signature"])):
        errors.append("signature 必须是 Ed25519 签名的 Base64（88 字符，以 == 结尾）")
    assets = data.get("assets")
    if not isinstance(assets, list):
        errors.append("assets 必须是数组")
        return errors
    for i, a in enumerate(assets):
        prefix = f"assets[{i}]"
        if not isinstance(a, dict):
            errors.append(f"{prefix} 必须是对象")
            continue
        for key in ("name", "size", "sha256", "url"):
            if key not in a:
                errors.append(f"{prefix} 缺少必填字段: {key}")
        name = a.get("name")
        if "name" in a and (not isinstance(name, str) or not name):
            errors.append(f"{prefix}.name 必须是非空字符串")
        if "size" in a:
            size = a.get("size")
            if isinstance(size, bool) or not isinstance(size, int) or size < 1:
                errors.append(f"{prefix}.size 必须是正整数")
        if "sha256" in a:
            sha = a.get("sha256")
            if not isinstance(sha, str) or not SHA_RE.match(sha):
                errors.append(f"{prefix}.sha256 必须是 64 位十六进制字符串")
        if "url" in a:
            u = a.get("url")
            if not isinstance(u, str) or not URL_RE.match(u):
                errors.append(f"{prefix}.url 必须是 http(s) 地址")
        for key in ("platform", "variant"):
            if key in a and not isinstance(a[key], str):
                errors.append(f"{prefix}.{key} 必须是字符串")
    return errors


def validate_manifest(data, use_jsonschema=True):
    if use_jsonschema:
        try:
            import jsonschema  # type: ignore
        except ImportError:
            pass
        else:
            with open(SCHEMA_PATH, "r", encoding="utf-8") as f:
                schema = json.load(f)
            validator = jsonschema.Draft202012Validator(schema)
            return [f"{'/'.join(str(p) for p in e.absolute_path) or '<root>'}: {e.message}"
                    for e in validator.iter_errors(data)]
    return validate_builtin(data)


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv:
        files = argv
    else:
        files = [os.path.join(ROOT, "latest.json")]
        files += sorted(glob.glob(os.path.join(ROOT, "test", "manifest-*.json")))
    failed = False
    for path in files:
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except Exception as e:  # noqa: BLE001
            print(f"[FAIL] {path}: 读取/解析失败: {e}")
            failed = True
            continue
        errors = validate_manifest(data)
        if errors:
            failed = True
            print(f"[FAIL] {path}")
            for err in errors:
                print(f"  - {err}")
        else:
            print(f"[OK] {path}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())