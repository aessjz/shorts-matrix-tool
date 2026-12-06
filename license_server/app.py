# -*- coding: utf-8 -*-
"""短视频矩阵工具 · 授权与订单服务

部署：放到有公网 HTTPS 域名的服务器上，Flask + gunicorn/waitress 运行。
客户端只配置 `license_server_url`，支付回调地址由聚合支付服务商配置到
`/api/payments/notify/<provider>`。

本地调试：
  python license_server/app.py
"""
import io
import os
import sys

from flask import Flask, jsonify, request, send_file

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(BASE_DIR)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from license_server import config, db, payments, service, telemetry

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 1 * 1024 * 1024


@app.after_request
def _headers(resp):
    resp.headers["Cache-Control"] = "no-store"
    return resp


def _json_error(msg, code=400):
    return jsonify({"ok": False, "error": str(msg)}), code


def _admin_ok():
    token = request.headers.get("X-Admin-Token") or request.args.get("admin_token") or ""
    return token and token == config.admin_token()


@app.before_request
def _admin_guard():
    if request.path.startswith("/api/admin/") and not _admin_ok():
        return jsonify({"ok": False, "error": "管理员令牌无效"}), 401


@app.get("/health")
def health():
    return jsonify({"ok": True, "service": "dgv-license", "time": service._date()})


# ---------------- 试用 ----------------
@app.post("/api/trial/register")
def trial_register():
    data = request.get_json(silent=True) or {}
    try:
        return jsonify({"ok": True, **service.trial_register(data.get("machine_id"), data.get("local_start_ts", 0), data.get("grant_ver", ""))})
    except Exception as e:
        return _json_error(e)


@app.get("/api/trial/status")
def trial_status():
    return jsonify({"ok": True, **service.trial_query(request.args.get("machine_id", ""))})


# ---------------- 使用数据上报（用户端自动采集） ----------------
@app.post("/api/telemetry/ingest")
def telemetry_ingest():
    data = request.get_json(silent=True) or {}
    try:
        return jsonify({"ok": True, **telemetry.ingest(data)})
    except ValueError as e:
        return _json_error(e)
    except Exception as e:
        return _json_error("上报失败：%s" % e, 500)


# ---------------- 套餐 / 订单 ----------------
@app.get("/api/plans")
def plans():
    return jsonify(service.plan_list())


@app.get("/api/upgrade/options")
def upgrade_options():
    """升级报价：当前授权的实付金额、剩余天数、可升级目标与补差金额"""
    try:
        return jsonify(service.upgrade_options(request.args.get("license_key", "")))
    except Exception as e:
        return _json_error(e)


@app.post("/api/orders")
def create_order():
    data = request.get_json(silent=True) or {}
    try:
        order = service.create_order(
            data.get("machine_id"), data.get("plan"), data.get("edition"),
            data.get("license_key", ""), data.get("buyer_note", ""),
            upgrade=bool(data.get("upgrade", False)))
        return jsonify({"ok": True, "order": order})
    except Exception as e:
        return _json_error(e)


@app.get("/api/orders/<order_no>")
def order_status(order_no):
    try:
        service.refresh_order(order_no, request.args.get("machine_id", ""))
        order = service.get_order(order_no, request.args.get("machine_id", ""), include_token=True)
        if not order:
            return _json_error("订单不存在", 404)
        return jsonify({"ok": True, "order": order})
    except Exception as e:
        return _json_error(e)


@app.post("/api/orders/<order_no>/refresh")
def order_refresh(order_no):
    data = request.get_json(silent=True) or {}
    try:
        order = service.refresh_order(order_no, data.get("machine_id", ""))
        return jsonify({"ok": True, "order": order})
    except Exception as e:
        return _json_error(e)


@app.get("/api/qr/<order_no>.png")
def order_qr(order_no):
    order = service.get_order(order_no)
    if not order or not order.get("qr_payload"):
        return _json_error("二维码不存在", 404)
    try:
        import qrcode
        img = qrcode.make(order["qr_payload"])
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        buf.seek(0)
        return send_file(buf, mimetype="image/png")
    except Exception as e:
        return _json_error("二维码生成失败：%s" % e, 500)


# ---------------- 授权激活 ----------------
@app.post("/api/license/activate")
def activate():
    data = request.get_json(silent=True) or {}
    try:
        token, payload, lic = service.activate_license(data.get("license_key"), data.get("machine_id"))
        return jsonify({"ok": True, "license_token": token, "license": lic})
    except Exception as e:
        return _json_error(e)


@app.get("/api/license/status")
def license_status():
    try:
        return jsonify({"ok": True, **service.license_status(
            request.args.get("license_key", ""), request.args.get("machine_id", ""))})
    except Exception as e:
        return _json_error(e)


# ---------------- 支付回调 ----------------
@app.post("/api/payments/notify/<provider>")
def payment_notify(provider):
    cfg_provider = (config.payment().get("provider") or "manual").lower()
    if provider.lower() != cfg_provider:
        if provider.lower() == "wechat_native":
            return jsonify({"code": "FAIL", "message": "支付通道不匹配"}), 403
        return _json_error("支付通道不匹配", 403)
    ok, data, msg = payments.parse_notify(request)
    if not ok:
        if provider.lower() == "wechat_native":
            return jsonify({"code": "FAIL", "message": msg}), 400
        return _json_error(msg, 400)
    try:
        order = service.get_order(data["order_no"])
        if not order:
            if provider.lower() == "wechat_native":
                return jsonify({"code": "FAIL", "message": "订单不存在"}), 404
            return _json_error("订单不存在", 404)
        service.mark_paid(data["order_no"], data.get("trade_no", ""), int(data.get("amount_fen") or 0), "notify:%s" % provider)
        if provider.lower() == "wechat_native":
            return jsonify({"code": "SUCCESS", "message": "成功"}), 200
        return "success", 200
    except Exception as e:
        db.audit("notify_error", data.get("order_no", ""), str(e))
        if provider.lower() == "wechat_native":
            return jsonify({"code": "FAIL", "message": str(e)}), 400
        return _json_error(e, 400)


# ---------------- 管理后台 ----------------
@app.get("/api/admin/stats")
def admin_stats():
    return jsonify({"ok": True, **service.admin_stats()})


@app.get("/api/admin/dashboard")
def admin_dashboard():
    try:
        days = request.args.get("days", 30)
        include_admin = str(request.args.get("include_admin", "0")) in ("1", "true", "yes")
        return jsonify(telemetry.dashboard(days=days, include_admin=include_admin))
    except Exception as e:
        return _json_error("看板读取失败：%s" % e, 500)


@app.post("/api/admin/licenses/issue")
def admin_license_issue():
    data = request.get_json(silent=True) or {}
    try:
        lic = service.issue_license(data.get("edition"), data.get("plan"),
                                    data.get("machine_id", ""), data.get("note", ""))
        return jsonify({"ok": True, "license": lic})
    except Exception as e:
        return _json_error(e)


@app.post("/api/feedback")
def feedback_create():
    data = request.get_json(silent=True) or {}
    try:
        return jsonify({"ok": True, **service.submit_feedback(
            data.get("content"), data.get("machine_id", ""), data.get("edition", ""),
            data.get("plan", ""), data.get("contact", ""), data.get("page", ""))})
    except Exception as e:
        return _json_error(e)


@app.get("/api/admin/feedback")
def admin_feedback():
    return jsonify(service.admin_feedback(
        request.args.get("status", ""), request.args.get("q", ""),
        request.args.get("page", 1), request.args.get("page_size", 20)))


@app.post("/api/admin/feedback/<int:fid>/status")
def admin_feedback_status(fid):
    data = request.get_json(silent=True) or {}
    try:
        return jsonify(service.admin_feedback_set_status(fid, data.get("status")))
    except Exception as e:
        return _json_error(e)


@app.delete("/api/admin/feedback/<int:fid>")
def admin_feedback_delete(fid):
    try:
        return jsonify(service.admin_feedback_delete(fid))
    except Exception as e:
        return _json_error(e)


@app.get("/api/admin/orders")
def admin_orders():
    return jsonify(service.admin_orders(
        request.args.get("q", ""), request.args.get("status", ""),
        request.args.get("edition", ""), request.args.get("plan", ""),
        request.args.get("page", 1), request.args.get("page_size", 20)))


@app.get("/api/admin/orders/<order_no>")
def admin_order_detail(order_no):
    try:
        return jsonify({"ok": True, "order": service.admin_order_detail(order_no)})
    except Exception as e:
        return _json_error(e, 404)


@app.post("/api/admin/orders/<order_no>/confirm")
def admin_order_confirm(order_no):
    try:
        order = service.get_order(order_no)
        if not order:
            return _json_error("订单不存在", 404)
        paid = service.mark_paid(order_no, "MANUAL-%s" % order_no, int(order["amount_fen"]), "admin_manual")
        return jsonify({"ok": True, "order": paid})
    except Exception as e:
        return _json_error(e)


@app.post("/api/admin/orders/<order_no>/close")
def admin_order_close(order_no):
    try:
        with db.conn() as c:
            row = c.execute("SELECT * FROM orders WHERE order_no=?", (order_no,)).fetchone()
            if not row:
                return _json_error("订单不存在", 404)
            if row["status"] == "paid":
                return _json_error("已支付订单不能关闭")
            c.execute("UPDATE orders SET status='closed',updated_at=? WHERE order_no=?", (service._date(), order_no))
            c.commit()
        db.audit("admin_close", order_no, "")
        return jsonify({"ok": True})
    except Exception as e:
        return _json_error(e)


@app.get("/api/admin/plans")
def admin_plans_get():
    return jsonify({"ok": True, **config.plans()})


@app.put("/api/admin/plans")
def admin_plans_put():
    data = request.get_json(silent=True) or {}
    if not isinstance(data.get("plans"), dict):
        return _json_error("plans 格式错误")
    cfg = config.plans()
    for plan in config.SELL_PLANS:
        for edition in config.SELL_EDITIONS:
            try:
                cfg["plans"][plan][edition] = int(data["plans"][plan][edition])
            except Exception:
                return _json_error("价格必须是整数分")
    config.save_plans(cfg)
    db.audit("plans_update", "", str(data))
    return jsonify({"ok": True, **config.plans()})


@app.get("/api/admin/payment")
def admin_payment_get():
    cfg = config.payment()
    cfg["api_key"] = "******" if cfg.get("api_key") else ""
    cfg["api_v3_key"] = "******" if cfg.get("api_v3_key") else ""
    return jsonify({"ok": True, "payment": cfg})


@app.put("/api/admin/payment")
def admin_payment_put():
    data = request.get_json(silent=True) or {}
    cfg = config.payment()
    for k in ("provider", "notify_url", "create_url", "query_url", "app_id", "mch_id", "api_key",
              "sign_header", "merchant_serial_no", "private_key_path", "platform_cert_path",
              "api_v3_key"):
        if k in data:
            if k in ("api_key", "api_v3_key") and str(data[k] or "") in ("", "******"):
                continue
            cfg[k] = data[k]
    config.save_payment(cfg)
    db.audit("payment_update", "", cfg.get("provider", ""))
    return jsonify({"ok": True})


@app.get("/admin")
def admin_page():
    # 轻量备用后台：真正日常操作用客户端左侧「订单管理」即可。
    return """<!doctype html><html lang="zh"><meta charset="utf-8">
<title>授权服务 · 订单</title>
<style>body{font-family:Microsoft YaHei,sans-serif;background:#f4f7fb;padding:24px;color:#1b2738}
input,button{padding:8px 10px;border:1px solid #dbe3ef;border-radius:8px}table{width:100%;border-collapse:collapse;background:#fff;margin-top:14px}
th,td{padding:10px;border-bottom:1px solid #edf1f7;text-align:left;font-size:13px}th{background:#f8fafc}</style>
<h2>授权服务 · 订单查询</h2>
<p>管理员令牌：<input id=t placeholder="输入 DGV_ADMIN_TOKEN"> <button onclick=load()>查询</button></p>
<input id=q placeholder="订单号/授权码/设备码/交易号">
<div id=out></div>
<script>
async function load(){const q=document.getElementById('q').value;const r=await fetch('/api/admin/orders?q='+encodeURIComponent(q),{headers:{'X-Admin-Token':document.getElementById('t').value}});
const d=await r.json();if(!d.ok){out.textContent=d.error;return}
out.innerHTML='<table><tr><th>订单号</th><th>套餐</th><th>金额</th><th>状态</th><th>授权码</th><th>设备</th><th>时间</th></tr>'+d.items.map(x=>`<tr><td>${x.order_no}</td><td>${x.edition_name} / ${x.plan_name}</td><td>${x.amount_text}</td><td>${x.status}</td><td>${x.license_key}</td><td>${x.machine_id}</td><td>${x.created_at}</td></tr>`).join('')+'</table>';}
load();
</script></html>"""


if __name__ == "__main__":
    db.ensure()
    config.ensure()
    port = int(os.environ.get("DGV_LICENSE_PORT", "8790"))
    app.run(host="0.0.0.0", port=port, threaded=True, debug=False)
