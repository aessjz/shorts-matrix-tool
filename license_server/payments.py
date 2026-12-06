# -*- coding: utf-8 -*-
"""支付适配器

- manual：只生成待支付订单，由管理员后台“手动确认到账”。
- generic：对接自己的聚合支付服务商（HMAC-SHA256 回调）。
- wechat_native：微信支付 APIv3 Native 扫码支付，桌面端展示二维码，支付成功后微信回调自动开通。

微信支付配置字段（payment.json）：
  provider=wechat_native
  app_id / mch_id
  merchant_serial_no        商户 API 证书序列号
  private_key_path          商户私钥 apiclient_key.pem 的绝对路径
  api_v3_key                APIv3 密钥（32 字节）
  platform_cert_path        微信支付平台证书 wechatpay_platform_cert.pem 的绝对路径
  notify_url                https://你的域名/api/payments/notify/wechat_native
"""
import base64
import hashlib
import hmac
import json
import os
import secrets
import time

import requests

from . import config

WECHAT_API_BASE = "https://api.mch.weixin.qq.com"


def _sign(raw, key):
    return hmac.new(str(key or "").encode("utf-8"), raw.encode("utf-8"), hashlib.sha256).hexdigest()


def _headers(cfg, raw=""):
    h = {"Content-Type": "application/json"}
    if cfg.get("api_key"):
        h[cfg.get("sign_header") or "X-DGV-Signature"] = _sign(raw, cfg.get("api_key"))
    return h


# ---------------- 微信支付 APIv3 ----------------

def _load_private_key(path):
    from cryptography.hazmat.primitives import serialization
    with open(path, "rb") as f:
        return serialization.load_pem_private_key(f.read(), password=None)


def _load_platform_cert(path):
    from cryptography import x509
    with open(path, "rb") as f:
        return x509.load_pem_x509_certificate(f.read())


def _wechat_auth(cfg, method, url_path, body=""):
    """生成微信支付 APIv3 的 Authorization 头。"""
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import padding

    mch_id = str(cfg.get("mch_id") or "").strip()
    serial_no = str(cfg.get("merchant_serial_no") or "").strip().upper()
    key_path = str(cfg.get("private_key_path") or "").strip()
    if not mch_id or not serial_no or not key_path:
        raise ValueError("微信支付配置不完整：缺少 mch_id / merchant_serial_no / private_key_path")
    if not os.path.exists(key_path):
        raise ValueError("商户私钥文件不存在：%s" % key_path)

    nonce = secrets.token_hex(16)
    timestamp = str(int(time.time()))
    sign_text = "%s\n%s\n%s\n%s\n%s\n" % (method.upper(), url_path, timestamp, nonce, body)
    signature = _load_private_key(key_path).sign(
        sign_text.encode("utf-8"),
        padding.PKCS1v15(),
        hashes.SHA256(),
    )
    sig_b64 = base64.b64encode(signature).decode("ascii")
    return (
        'WECHATPAY2-SHA256-RSA2048 mchid="%s",nonce_str="%s",signature="%s",'
        'timestamp="%s",serial_no="%s"'
        % (mch_id, nonce, sig_b64, timestamp, serial_no)
    )


def _wechat_error(data, status_code=0):
    if isinstance(data, dict):
        return data.get("message") or data.get("detail") or data.get("code") or ("HTTP %s" % status_code)
    return "HTTP %s" % status_code


def _wechat_create(order):
    cfg = config.payment()
    app_id = str(cfg.get("app_id") or "").strip()
    mch_id = str(cfg.get("mch_id") or "").strip()
    notify_url = str(cfg.get("notify_url") or "").strip()
    if not app_id or not mch_id:
        return {"provider": "wechat_native", "qr_payload": "", "provider_trade_no": "",
                "message": "微信支付未配置 app_id / mch_id"}
    if not notify_url.startswith("https://"):
        return {"provider": "wechat_native", "qr_payload": "", "provider_trade_no": "",
                "message": "微信支付回调地址必须是公网 HTTPS"}

    body = {
        "appid": app_id,
        "mchid": mch_id,
        "description": "短视频矩阵工具 · %s" % order.get("plan", ""),
        "out_trade_no": order["order_no"],
        "notify_url": notify_url,
        "amount": {"total": int(order["amount_fen"]), "currency": "CNY"},
        "attach": json.dumps({"license_key": order.get("license_key", "")}, ensure_ascii=False),
    }
    raw = json.dumps(body, ensure_ascii=False, separators=(",", ":"))
    path = "/v3/pay/transactions/native"
    try:
        headers = {
            "Accept": "application/json",
            "Content-Type": "application/json",
            "Authorization": _wechat_auth(cfg, "POST", path, raw),
        }
        r = requests.post(WECHAT_API_BASE + path, data=raw.encode("utf-8"),
                          headers=headers, timeout=12)
        data = r.json()
        if r.status_code != 200 or not data.get("code_url"):
            return {"provider": "wechat_native", "qr_payload": "", "provider_trade_no": "",
                    "message": "微信下单失败：%s" % _wechat_error(data, r.status_code)}
        return {
            "provider": "wechat_native",
            "qr_payload": data["code_url"],
            "provider_trade_no": "",
            "message": "ok",
        }
    except Exception as e:
        return {"provider": "wechat_native", "qr_payload": "", "provider_trade_no": "",
                "message": "微信下单异常：%s" % e}


def _wechat_query(order):
    cfg = config.payment()
    mch_id = str(cfg.get("mch_id") or "").strip()
    if not mch_id:
        return {"paid": False, "message": "微信支付未配置 mch_id"}
    path = "/v3/pay/transactions/out-trade-no/%s?mchid=%s" % (order["order_no"], mch_id)
    try:
        headers = {
            "Accept": "application/json",
            "Authorization": _wechat_auth(cfg, "GET", path, ""),
        }
        r = requests.get(WECHAT_API_BASE + path, headers=headers, timeout=12)
        data = r.json()
        if r.status_code != 200:
            return {"paid": False, "message": "微信查单失败：%s" % _wechat_error(data, r.status_code)}
        state = str(data.get("trade_state") or "").upper()
        amount = int((data.get("amount") or {}).get("total") or 0)
        return {
            "paid": state == "SUCCESS",
            "trade_no": data.get("transaction_id") or "",
            "amount_fen": amount,
            "message": state,
        }
    except Exception as e:
        return {"paid": False, "message": "微信查单异常：%s" % e}


def _wechat_parse_notify(req):
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import padding
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    cfg = config.payment()
    api_v3_key = str(cfg.get("api_v3_key") or "").strip()
    cert_path = str(cfg.get("platform_cert_path") or "").strip()
    if not api_v3_key or len(api_v3_key) != 32:
        return False, {}, "APIv3 密钥未配置或长度不是 32 字节"
    if not cert_path or not os.path.exists(cert_path):
        return False, {}, "微信支付平台证书未配置或不存在"

    raw = req.get_data(as_text=True) or ""
    timestamp = str(req.headers.get("Wechatpay-Timestamp") or "").strip()
    nonce = str(req.headers.get("Wechatpay-Nonce") or "").strip()
    signature = str(req.headers.get("Wechatpay-Signature") or "").strip()
    if not timestamp or not nonce or not signature:
        return False, {}, "微信回调缺少签名头"
    try:
        if abs(int(time.time()) - int(timestamp)) > 600:
            return False, {}, "微信回调时间戳过期"
    except Exception:
        return False, {}, "微信回调时间戳无效"

    cert = _load_platform_cert(cert_path)
    sign_text = "%s\n%s\n%s\n" % (timestamp, nonce, raw)
    try:
        cert.public_key().verify(
            base64.b64decode(signature),
            sign_text.encode("utf-8"),
            padding.PKCS1v15(),
            hashes.SHA256(),
        )
    except Exception:
        return False, {}, "微信回调签名校验失败"

    try:
        data = json.loads(raw)
    except Exception:
        return False, {}, "微信回调 JSON 解析失败"
    if str(data.get("event_type") or "").upper() != "TRANSACTION.SUCCESS":
        return False, {"order_no": "", "paid": False}, "非支付成功事件"

    resource = data.get("resource") or {}
    try:
        ciphertext = base64.b64decode(resource["ciphertext"])
        nonce2 = str(resource["nonce"]).encode("utf-8")
        associated_data = str(resource.get("associated_data") or "").encode("utf-8")
        plain = AESGCM(api_v3_key.encode("utf-8")).decrypt(nonce2, ciphertext, associated_data)
        tx = json.loads(plain.decode("utf-8"))
    except Exception as e:
        return False, {}, "微信回调解密失败：%s" % e

    order_no = tx.get("out_trade_no") or ""
    trade_no = tx.get("transaction_id") or ""
    state = str(tx.get("trade_state") or "").upper()
    amount = int((tx.get("amount") or {}).get("total") or 0)
    if not order_no:
        return False, {}, "微信回调缺少订单号"
    if state != "SUCCESS":
        return False, {"order_no": order_no, "paid": False}, "支付状态不是 SUCCESS"
    return True, {"order_no": order_no, "trade_no": trade_no, "amount_fen": amount}, "ok"


# ---------------- 对外接口 ----------------

def create_payment(order):
    cfg = config.payment()
    provider = (cfg.get("provider") or "manual").lower()
    if provider == "wechat_native":
        return _wechat_create(order)
    if provider == "manual" or not cfg.get("create_url"):
        return {
            "provider": "manual",
            "qr_payload": "DGV-PAY:%s" % order["order_no"],
            "provider_trade_no": "",
            "message": "支付通道未配置：管理员可在订单管理里手动确认到账",
        }
    payload = {
        "app_id": cfg.get("app_id", ""),
        "mch_id": cfg.get("mch_id", ""),
        "out_trade_no": order["order_no"],
        "amount_fen": int(order["amount_fen"]),
        "subject": "短视频矩阵工具 · %s" % order["plan"],
        "notify_url": cfg.get("notify_url", ""),
        "attach": json.dumps({"license_key": order["license_key"]}, ensure_ascii=False),
    }
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    try:
        r = requests.post(cfg["create_url"], data=raw.encode("utf-8"),
                          headers=_headers(cfg, raw), timeout=8)
        data = r.json()
        if not isinstance(data, dict):
            raise RuntimeError("支付服务返回格式错误")
        if data.get("code") not in (0, "0", 200, "200", "SUCCESS", "success", None):
            raise RuntimeError(data.get("message") or data.get("msg") or "创建支付订单失败")
        qr = data.get("qr_payload") or data.get("code_url") or data.get("qr_code") or data.get("pay_url") or ""
        return {
            "provider": provider,
            "qr_payload": qr,
            "provider_trade_no": data.get("trade_no") or data.get("transaction_id") or "",
            "message": "ok",
        }
    except Exception as e:
        return {"provider": provider, "qr_payload": "", "provider_trade_no": "",
                "message": "支付通道调用失败：%s" % e}


def query_payment(order):
    cfg = config.payment()
    provider = (cfg.get("provider") or "manual").lower()
    if provider == "wechat_native":
        return _wechat_query(order)
    if provider == "manual" or not cfg.get("query_url"):
        return {"paid": False, "message": "manual"}
    params = {"out_trade_no": order["order_no"], "app_id": cfg.get("app_id", ""), "mch_id": cfg.get("mch_id", "")}
    raw = json.dumps(params, ensure_ascii=False, separators=(",", ":"))
    try:
        r = requests.post(cfg["query_url"], data=raw.encode("utf-8"),
                          headers=_headers(cfg, raw), timeout=8)
        data = r.json()
        status = str(data.get("trade_status") or data.get("status") or data.get("code") or "").lower()
        paid = status in ("success", "paid", "trade_success", "0", "200")
        return {"paid": paid, "trade_no": data.get("trade_no") or data.get("transaction_id") or "",
                "amount_fen": int(data.get("amount_fen") or data.get("total_fee") or 0), "message": data.get("message", "")}
    except Exception as e:
        return {"paid": False, "message": str(e)}


def parse_notify(req):
    """解析异步通知；返回 (ok, data, message)。"""
    cfg = config.payment()
    provider = (cfg.get("provider") or "manual").lower()
    if provider == "wechat_native":
        return _wechat_parse_notify(req)
    if provider == "manual":
        return False, {}, "手动支付通道不接收回调，请在管理后台确认到账"
    if not cfg.get("api_key"):
        return False, {}, "支付签名密钥未配置，拒绝接收回调"
    raw = req.get_data(as_text=True) or ""
    data = req.get_json(silent=True)
    if not isinstance(data, dict):
        data = {k: req.form.get(k) for k in req.form.keys()}
    # 通用签名校验：HMAC-SHA256(raw body)。如果服务商签名不同，在这里替换。
    if cfg.get("api_key"):
        header_key = cfg.get("sign_header") or "X-DGV-Signature"
        got = req.headers.get(header_key) or data.get("sign") or data.get("signature") or ""
        if not got or not hmac.compare_digest(str(got), _sign(raw, cfg.get("api_key"))):
            return False, {}, "通知签名校验失败"
    order_no = data.get("out_trade_no") or data.get("order_no") or data.get("orderNo") or ""
    trade_no = data.get("trade_no") or data.get("transaction_id") or data.get("transactionId") or ""
    status = str(data.get("trade_status") or data.get("status") or data.get("result") or "").lower()
    amount = int(data.get("amount_fen") or data.get("total_fee") or data.get("amount") or 0)
    paid = status in ("success", "paid", "trade_success", "1", "true")
    if not order_no:
        return False, {}, "缺少订单号"
    if not paid:
        return False, {"order_no": order_no, "paid": False}, "支付未成功"
    return True, {"order_no": order_no, "trade_no": trade_no, "amount_fen": amount}, "ok"
