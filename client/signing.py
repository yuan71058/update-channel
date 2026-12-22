#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""清单签名工具：对 latest.json（去掉 signature 字段后的规范化 JSON）做 Ed25519 签名/验签。

规范化规则：json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
"""
import base64
import binascii
import json

import ed25519


def canonical_bytes(manifest: dict) -> bytes:
    payload = {k: v for k, v in manifest.items() if k != "signature"}
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _b64decode(value, field):
    try:
        return base64.b64decode(str(value).strip(), validate=True)
    except (binascii.Error, ValueError):
        raise ValueError(f"{field} 不是合法的 Base64") from None


def decode_seed(value) -> bytes:
    """接受 Base64 的 32 字节种子，或 64 字节（种子+公钥，libsodium 格式）只取前 32 字节。"""
    raw = _b64decode(value, "signing key")
    if len(raw) == 64:
        raw = raw[:32]
    if len(raw) != 32:
        raise ValueError("Ed25519 私钥必须是 Base64 编码的 32 字节种子")
    return raw


def public_key_b64(seed: bytes) -> str:
    return base64.b64encode(ed25519.public_key(seed)).decode("ascii")


def sign_manifest(manifest: dict, seed_b64: str) -> dict:
    seed = decode_seed(seed_b64)
    sig = ed25519.sign(canonical_bytes(manifest), seed)
    signed = dict(manifest)
    signed["signature"] = base64.b64encode(sig).decode("ascii")
    return signed


def verify_manifest(manifest: dict, public_key_b64_text: str) -> bool:
    pub = _b64decode(public_key_b64_text, "publicKey")
    if len(pub) != 32:
        raise ValueError("publicKey 必须是 Base64 编码的 32 字节 Ed25519 公钥")
    sig_text = manifest.get("signature")
    if not sig_text:
        return False
    sig = _b64decode(sig_text, "signature")
    return ed25519.verify(sig, canonical_bytes(manifest), pub)