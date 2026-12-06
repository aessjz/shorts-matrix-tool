# -*- coding: utf-8 -*-
"""授权云服务客户端：客户端不直连支付，而是通过本机 Flask 代理到云端。"""
import json
import threading

import requests

from core import config as cfgmod


def server_url(cfg=None):
    c = cfg or cfgmod.load()
    return (c.get("license_server_url") or "").strip().rstrip("/")


def enabled(cfg=None):
    return bool(server_url(cfg))


def _timeout(cfg=None):
    try:
        return max(2, int((cfg or cfgmod.load()).get("license_server_timeout") or 6))
    except Exception:
        return 6


def _headers(cfg=None):
    c = cfg or cfgmod.load()
    h = {"Content-Type": "application/json", "Accept": "application/json"}
    token = (c.get("license_admin_token") or "").strip()
    if token:
        h["X-Admin-Token"] = token
    return h


def request(method, path, payload=None, cfg=None, admin=False, timeout=None, raw=False):
    c = cfg or cfgmod.load()
    base = server_url(c)
    if not base:
        raise RuntimeError("授权服务未配置，请管理员在设置中填写 license_server_url")
    url = base + path
    headers = _headers(c) if admin else {"Content-Type": "application/json", "Accept": "application/json"}
    try:
        r = requests.request(method, url, json=payload, headers=headers,
                             timeout=timeout or _timeout(c))
        if raw:
            if r.status_code >= 400:
                raise RuntimeError("授权服务返回 %s" % r.status_code)
            return r.content, r.headers.get("Content-Type", "application/octet-stream")
        data = r.json() if r.content else {}
        if r.status_code >= 400 or not data.get("ok"):
            raise RuntimeError(data.get("error") or data.get("message") or ("授权服务返回 %s" % r.status_code))
        return data
    except requests.RequestException as e:
        raise RuntimeError("无法连接授权服务：%s" % e)


def register_trial(machine_id, local_start_ts, cfg=None, grant_ver=""):
    d = request("POST", "/api/trial/register",
                {"machine_id": machine_id, "local_start_ts": int(local_start_ts or 0),
                 "grant_ver": str(grant_ver or "")}, cfg=cfg)
    return d


def register_trial_bg(machine_id, local_start_ts, grant_ver=""):
    """后台同步，不阻塞首屏；返回线程对象方便测试。"""
    def _run():
        try:
            d = register_trial(machine_id, local_start_ts, grant_ver=grant_ver)
            first = int(d.get("first_seen_ts") or 0)
            if first:
                c = cfgmod.load()
                old = int(c.get("trial_server_start_ts") or 0)
                c["trial_server_start_ts"] = min(x for x in (old, first) if x > 0) if (old or first) else first
                c["trial_server_sync_ts"] = int(__import__("time").time())
                gv = str(d.get("grant_ver") or "")
                if gv:
                    # 服务器保留的是最早快照版本，本地跟着它走，避免重装后变成新用户权益
                    c["free_grant_server_ver"] = gv
                cfgmod.save(c)
        except Exception:
            pass
    t = threading.Thread(target=_run, daemon=True)
    t.start()
    return t


def plans(cfg=None):
    return request("GET", "/api/plans", cfg=cfg)


def upgrade_options(license_key="", cfg=None):
    """升级报价：实付金额、剩余天数、各目标档位的抵扣与补差"""
    return request("GET", "/api/upgrade/options?license_key=%s" %
                   requests.utils.quote((license_key or "").strip()), cfg=cfg)


def create_order(machine_id, plan, edition, license_key="", buyer_note="", upgrade=False, cfg=None):
    return request("POST", "/api/orders", {
        "machine_id": machine_id, "plan": plan, "edition": edition,
        "license_key": license_key or "", "buyer_note": buyer_note or "",
        "upgrade": bool(upgrade),
    }, cfg=cfg)


def order_status(order_no, machine_id, cfg=None):
    return request("GET", "/api/orders/%s?machine_id=%s" % (order_no, machine_id), cfg=cfg)


def refresh_order(order_no, machine_id, cfg=None):
    return request("POST", "/api/orders/%s/refresh" % order_no, {"machine_id": machine_id}, cfg=cfg)


def activate(license_key, machine_id, cfg=None):
    return request("POST", "/api/license/activate",
                   {"license_key": license_key, "machine_id": machine_id}, cfg=cfg)


def qr_bytes(order_no, cfg=None):
    return request("GET", "/api/qr/%s.png" % order_no, cfg=cfg, raw=True)


def admin_stats(cfg=None):
    return request("GET", "/api/admin/stats", cfg=cfg, admin=True)


def ingest_telemetry(payload, cfg=None):
    """上报使用数据（公开接口，不需要管理员令牌）"""
    return request("POST", "/api/telemetry/ingest", payload, cfg=cfg)


def admin_dashboard(days=30, include_admin=False, cfg=None):
    qs = "?days=%s&include_admin=%s" % (int(days), "1" if include_admin else "0")
    return request("GET", "/api/admin/dashboard" + qs, cfg=cfg, admin=True)


def admin_orders(q="", status="", edition="", plan="", page=1, page_size=20, cfg=None):
    qs = "?q=%s&status=%s&edition=%s&plan=%s&page=%s&page_size=%s" % (
        requests.utils.quote(q or ""), status or "", edition or "", plan or "", int(page), int(page_size))
    return request("GET", "/api/admin/orders" + qs, cfg=cfg, admin=True)


def admin_order_detail(order_no, cfg=None):
    return request("GET", "/api/admin/orders/%s" % order_no, cfg=cfg, admin=True)


def admin_confirm(order_no, cfg=None):
    return request("POST", "/api/admin/orders/%s/confirm" % order_no, {}, cfg=cfg, admin=True)


def admin_close(order_no, cfg=None):
    return request("POST", "/api/admin/orders/%s/close" % order_no, {}, cfg=cfg, admin=True)


def admin_plans(cfg=None):
    return request("GET", "/api/admin/plans", cfg=cfg, admin=True)


def admin_save_plans(plans_data, cfg=None):
    return request("PUT", "/api/admin/plans", {"plans": plans_data}, cfg=cfg, admin=True)


def admin_payment(cfg=None):
    return request("GET", "/api/admin/payment", cfg=cfg, admin=True)


def admin_save_payment(data, cfg=None):
    return request("PUT", "/api/admin/payment", data, cfg=cfg, admin=True)


def admin_issue_license(edition, plan, machine_id="", note="", cfg=None):
    return request("POST", "/api/admin/licenses/issue", {
        "edition": edition, "plan": plan,
        "machine_id": machine_id or "", "note": note or "",
    }, cfg=cfg, admin=True)


def submit_feedback(content, machine_id="", edition="", plan="", page="", contact="", cfg=None):
    return request("POST", "/api/feedback", {
        "content": content, "machine_id": machine_id or "",
        "edition": edition, "plan": plan, "page": page, "contact": contact,
    }, cfg=cfg)


def admin_feedback(status="", q="", page=1, page_size=20, cfg=None):
    qs = "?status=%s&q=%s&page=%s&page_size=%s" % (
        requests.utils.quote(status or ""), requests.utils.quote(q or ""),
        int(page), int(page_size))
    return request("GET", "/api/admin/feedback" + qs, cfg=cfg, admin=True)


def admin_feedback_status(fid, status, cfg=None):
    return request("POST", "/api/admin/feedback/%s/status" % int(fid),
                   {"status": status}, cfg=cfg, admin=True)


def admin_feedback_delete(fid, cfg=None):
    return request("DELETE", "/api/admin/feedback/%s" % int(fid), cfg=cfg, admin=True)
