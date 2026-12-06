# -*- coding: utf-8 -*-
"""纯 Python Ed25519（RFC 8032）

用途：授权服务端用私钥签名授权票据，客户端只内置公钥做离线验签。
不依赖 cryptography / PyNaCl，方便 PyInstaller 打包。
本实现只用于签名与验签，签名在服务端完成。
"""
import hashlib
import os

P = 2 ** 255 - 19
Q = 2 ** 252 + 27742317777372353535851937790883648493


def _sha512(data):
    return hashlib.sha512(data).digest()


def _inv(x):
    return pow(x, P - 2, P)


D = (-121665 * _inv(121666)) % P
I = pow(2, (P - 1) // 4, P)


def _xrecover(y):
    xx = (y * y - 1) * _inv(D * y * y + 1)
    x = pow(xx, (P + 3) // 8, P)
    if (x * x - xx) % P != 0:
        x = (x * I) % P
    if x % 2 != 0:
        x = P - x
    return x


BY = 4 * _inv(5) % P
BX = _xrecover(BY)
B = (BX % P, BY % P, 1, (BX * BY) % P)


def _edwards_add(P1, P2):
    x1, y1, z1, t1 = P1
    x2, y2, z2, t2 = P2
    a = ((y1 - x1) * (y2 - x2)) % P
    b = ((y1 + x1) * (y2 + x2)) % P
    c = (t1 * 2 * D * t2) % P
    d = (z1 * 2 * z2) % P
    e = (b - a) % P
    f = (d - c) % P
    g = (d + c) % P
    h = (b + a) % P
    return ((e * f) % P, (g * h) % P, (f * g) % P, (e * h) % P)


def _edwards_sub(P1, P2):
    x2, y2, z2, t2 = P2
    return _edwards_add(P1, ((-x2) % P, y2, z2, (-t2) % P))


def _scalarmult(P1, e):
    if e == 0:
        return (0, 1, 1, 0)
    q = _scalarmult(P1, e // 2)
    q = _edwards_add(q, q)
    if e & 1:
        q = _edwards_add(q, P1)
    return q


def _scalarbase(e):
    return _scalarmult(B, e)


def _encodeint(y):
    return int(y).to_bytes(32, "little")


def _encodepoint(P1):
    x, y, z, _t = P1
    zi = _inv(z)
    x = (x * zi) % P
    y = (y * zi) % P
    return _encodeint((y & ((1 << 255) - 1)) | ((x & 1) << 255))


def _decodeint(s):
    return int.from_bytes(s, "little")


def _decodepoint(s):
    if len(s) != 32:
        raise ValueError("point length")
    y = _decodeint(s) & ((1 << 255) - 1)
    x = _xrecover(y)
    if x & 1 != (_decodeint(s) >> 255) & 1:
        x = (P - x) % P
    P1 = (x, y, 1, (x * y) % P)
    # 点在曲线上的校验
    if (y * y - x * x - 1 - D * x * x * y * y) % P != 0:
        raise ValueError("point not on curve")
    return P1


def _Hint(m):
    return _decodeint(_sha512(m)) % Q


def publickey(seed):
    if len(seed) != 32:
        raise ValueError("seed length")
    h = _sha512(seed)
    a = _decodeint(h[:32])
    a &= (1 << 254) - 8
    a |= (1 << 254)
    return _encodepoint(_scalarbase(a))


def sign(message, seed, public=None):
    if len(seed) != 32:
        raise ValueError("seed length")
    h = _sha512(seed)
    a = _decodeint(h[:32])
    a &= (1 << 254) - 8
    a |= (1 << 254)
    prefix = h[32:]
    r = _Hint(prefix + message)
    R = _encodepoint(_scalarbase(r))
    A = public or publickey(seed)
    S = (r + _Hint(R + A + message) * a) % Q
    return R + _encodeint(S)


def checkvalid(signature, message, public):
    if len(signature) != 64 or len(public) != 32:
        return False
    try:
        R = _decodepoint(signature[:32])
        A = _decodepoint(public)
        S = _decodeint(signature[32:])
        if S >= Q:
            return False
        h = _Hint(signature[:32] + public + message)
        return _encodepoint(_scalarbase(S)) == _encodepoint(_edwards_add(R, _scalarmult(A, h)))
    except Exception:
        return False


def generate_seed():
    return os.urandom(32)
