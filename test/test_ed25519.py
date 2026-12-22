#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Ed25519 实现与清单签名/验签测试。"""
import base64
import json
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "client"))

import ed25519  # noqa: E402
import signing  # noqa: E402


# RFC 8032 测试向量 1（空消息）
RFC8032_SEED = bytes.fromhex("9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60")
RFC8032_PUB = "d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a"
RFC8032_SIG = ("e5564300c360ac729086e2cc806e828a84877f1eb8e5d974d873e065224901555"
               "fb8821590a33bacc61e39701cf9b46bd25bf5f0595bbe24655141438e7a100b")


class Ed25519Tests(unittest.TestCase):
    def test_rfc8032_vector(self):
        self.assertEqual(ed25519.public_key(RFC8032_SEED).hex(), RFC8032_PUB)
        sig = ed25519.sign(b"", RFC8032_SEED)
        self.assertEqual(sig.hex(), RFC8032_SIG)
        self.assertTrue(ed25519.verify(sig, b"", bytes.fromhex(RFC8032_PUB)))
        self.assertFalse(ed25519.verify(sig, b"tampered", bytes.fromhex(RFC8032_PUB)))

    def test_sign_manifest_roundtrip(self):
        seed_b64 = base64.b64encode(RFC8032_SEED).decode()
        pub_b64 = signing.public_key_b64(RFC8032_SEED)
        manifest = {
            "app": "demo", "version": "1.2.3", "assets": [
                {"name": "demo.zip", "size": 3, "sha256": "A" * 64,
                 "url": "https://github.com/o/r/releases/download/v1.2.3/demo.zip"}
            ],
        }
        signed = signing.sign_manifest(manifest, seed_b64)
        self.assertIn("signature", signed)
        self.assertTrue(signing.verify_manifest(signed, pub_b64))
        # 字段顺序无关：规范化按 sort_keys
        reordered = dict(reversed(list(signed.items())))
        self.assertTrue(signing.verify_manifest(reordered, pub_b64))
        # 篡改任一字段后验签失败
        tampered = dict(signed)
        tampered["version"] = "9.9.9"
        self.assertFalse(signing.verify_manifest(tampered, pub_b64))
        # 去掉 signature 后验签失败
        unsigned = {k: v for k, v in signed.items() if k != "signature"}
        self.assertFalse(signing.verify_manifest(unsigned, pub_b64))

    def test_canonical_bytes_excludes_signature(self):
        base = {"app": "a", "version": "1.0.0", "assets": []}
        a = signing.canonical_bytes(base)
        b = signing.canonical_bytes({**base, "signature": "xxx"})
        self.assertEqual(a, b)
        self.assertEqual(json.loads(a.decode("utf-8"))["version"], "1.0.0")

    def test_decode_seed_accepts_64_byte_libsodium(self):
        raw = RFC8032_SEED + bytes.fromhex(RFC8032_PUB)
        self.assertEqual(signing.decode_seed(base64.b64encode(raw).decode()), RFC8032_SEED)
        with self.assertRaises(ValueError):
            signing.decode_seed(base64.b64encode(b"short").decode())


if __name__ == "__main__":
    unittest.main()