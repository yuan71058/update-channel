#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
生成 Ed25519 清单签名密钥（Base64 文本）。

用法:
  python tools/gen-signing-key.py              # 打印私钥/公钥，不写文件
  python tools/gen-signing-key.py signing.key  # 把私钥种子写入文件（请勿提交到仓库）

生成后：
  1. 把公钥(publicKey) 填进客户端配置 config/update.json
  2. 发布时加 --sign-key signing.key
"""
import base64
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "client"))

import ed25519  # noqa: E402


def main():
    seed = os.urandom(32)
    seed_b64 = base64.b64encode(seed).decode("ascii")
    pub_b64 = base64.b64encode(ed25519.public_key(seed)).decode("ascii")
    if len(sys.argv) > 1:
        path = sys.argv[1]
        with open(path, "w", encoding="utf-8") as f:
            f.write(seed_b64 + "\n")
        print(f"私钥已写入: {path}（务必保密，不要提交到仓库）", file=sys.stderr)
    print("privateKey(Base64):", seed_b64)
    print("publicKey(Base64):", pub_b64)


if __name__ == "__main__":
    main()