# -*- coding: utf-8 -*-
"""授权票据：Ed25519 签名 / 客户端离线验签

票据格式：DGV2.<base64url(payload-json)>.<base64url(signature)>
payload 使用 UTF-8 JSON，键排序后序列化，保证签名稳定。
"""
import base64
import json

from core import ed25519

# 客户端只内置公钥；私钥只放在授权服务端，绝不随客户端分发。
PUBLIC_KEY_HEX = "d03db2bca59f584fc74fdd105d8777254216879455e196f45610d0f883238816"
PREFIX = "DGV2"


def _b64e(raw):
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _b64d(s):
    s = str(s or "")
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def canonical(payload):
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def sign_token(payload, private_seed, public_key_hex=None):
    seed = bytes.fromhex(private_seed) if isinstance(private_seed, str) else private_seed
    if len(seed) != 32:
        raise ValueError("私钥种子必须为 32 字节")
    pub = bytes.fromhex(public_key_hex) if public_key_hex else ed25519.publickey(seed)
    body = canonical(payload)
    sig = ed25519.sign(body, seed, pub)
    return "%s.%s.%s" % (PREFIX, _b64e(body), _b64e(sig))


def parse_token(token, public_key_hex=None):
    """只验签并解析，不校验设备/有效期。返回 (ok, payload, message)"""
    try:
        parts = str(token or "").strip().split(".")
        if len(parts) != 3 or parts[0] != PREFIX:
            return False, None, "授权票据格式不正确"
        raw = _b64d(parts[1])
        sig = _b64d(parts[2])
        pub = bytes.fromhex(public_key_hex or PUBLIC_KEY_HEX)
        if not ed25519.checkvalid(sig, raw, pub):
            return False, None, "授权票据签名校验失败"
        payload = json.loads(raw.decode("utf-8"))
        if not isinstance(payload, dict):
            return False, None, "授权票据内容无效"
        return True, payload, "ok"
    except Exception:
        return False, None, "授权票据无法解析"
