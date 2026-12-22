#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""最小 Ed25519 实现（RFC 8032），零第三方依赖，仅用于清单可选签名的签名/验签。"""
import hashlib

_P = 2 ** 255 - 19
_L = 2 ** 252 + 27742317777372353535851937790883648493
_D = -121665 * pow(121666, _P - 2, _P) % _P
_I = pow(2, (_P - 1) // 4, _P)


def _sha512(data):
    return hashlib.sha512(data).digest()


def _inv(x):
    return pow(x, _P - 2, _P)


def _xrecover(y):
    xx = (y * y - 1) * _inv(_D * y * y + 1) % _P
    x = pow(xx, (_P + 3) // 8, _P)
    if (x * x - xx) % _P != 0:
        x = x * _I % _P
    if x % 2 != 0:
        x = _P - x
    return x


_BY = 4 * _inv(5) % _P
_BX = _xrecover(_BY)
_B = (_BX % _P, _BY % _P)


def _is_on_curve(pt):
    x, y = pt
    return (-x * x + y * y - 1 - _D * x * x * y * y) % _P == 0


def _point_add(p, q):
    x1, y1 = p
    x2, y2 = q
    dxy = _D * x1 * x2 * y1 * y2
    x3 = (x1 * y2 + x2 * y1) * _inv(1 + dxy) % _P
    y3 = (y1 * y2 + x1 * x2) * _inv(1 - dxy) % _P
    return x3, y3


def _scalarmult(pt, e):
    result = (0, 1)
    addend = pt
    while e > 0:
        if e & 1:
            result = _point_add(result, addend)
        addend = _point_add(addend, addend)
        e >>= 1
    return result


def _encode_point(pt):
    x, y = pt
    return (y | ((x & 1) << 255)).to_bytes(32, "little")


def _decode_point(data):
    if len(data) != 32:
        raise ValueError("Ed25519 点长度必须为 32 字节")
    y = int.from_bytes(data, "little") & ((1 << 255) - 1)
    if y >= _P:
        raise ValueError("Ed25519 点坐标非法")
    x = _xrecover(y)
    if (x & 1) != (data[31] >> 7):
        x = _P - x
    pt = (x, y)
    if not _is_on_curve(pt):
        raise ValueError("Ed25519 点不在曲线上")
    return pt


def _clamp(h):
    a = int.from_bytes(h[:32], "little")
    a &= (1 << 254) - 8
    a |= 1 << 254
    return a


def public_key(seed: bytes) -> bytes:
    """由 32 字节私钥种子派生 32 字节公钥。"""
    if len(seed) != 32:
        raise ValueError("Ed25519 私钥种子必须是 32 字节")
    return _encode_point(_scalarmult(_B, _clamp(_sha512(seed))))


def sign(message: bytes, seed: bytes) -> bytes:
    """用 32 字节私钥种子对 message 签名，返回 64 字节签名。"""
    if len(seed) != 32:
        raise ValueError("Ed25519 私钥种子必须是 32 字节")
    h = _sha512(seed)
    a = _clamp(h)
    pk = _encode_point(_scalarmult(_B, a))
    r = int.from_bytes(_sha512(h[32:] + message), "little") % _L
    r_enc = _encode_point(_scalarmult(_B, r))
    k = int.from_bytes(_sha512(r_enc + pk + message), "little") % _L
    s = (r + k * a) % _L
    return r_enc + s.to_bytes(32, "little")


def verify(signature: bytes, message: bytes, public_key_bytes: bytes) -> bool:
    """校验 64 字节签名；任何格式问题都返回 False。"""
    if len(signature) != 64 or len(public_key_bytes) != 32:
        return False
    try:
        r_pt = _decode_point(signature[:32])
        a_pt = _decode_point(public_key_bytes)
    except ValueError:
        return False
    s = int.from_bytes(signature[32:], "little")
    if s >= _L:
        return False
    k = int.from_bytes(_sha512(signature[:32] + public_key_bytes + message), "little") % _L
    left = _scalarmult(_B, s)
    right = _point_add(r_pt, _scalarmult(a_pt, k))
    return left == right