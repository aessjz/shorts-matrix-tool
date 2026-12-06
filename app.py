# -*- coding: utf-8 -*-
"""数字人视频生成器 - 主服务
本地客户端：管理数字人形象 → 输入文案 → 阿里云百炼 TTS 语音合成 → 万相 wan2.5 图生视频（声画同步对口型）→ 下载视频到本地。
"""
import hashlib
import json
import math
import os
import random
import struct
import subprocess
import sys
import threading
import time
import wave
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import quote

# ---------- 全局强制后台：任何子进程（ffmpeg/ffprobe/wmic…）一律隐藏窗口 ----------
# 无论后续代码以何种方式调用 subprocess，未显式指定窗口参数时都默认
# CREATE_NO_WINDOW(0x08000000) + STARTF_USESHOWWINDOW/SW_HIDE，杜绝任何 CMD 闪屏。
if os.name == "nt":
    _orig_popen = subprocess.Popen
    class _NoWindowPopen(_orig_popen):
        def __init__(self, *args, **kwargs):
            kwargs.setdefault("creationflags", 0x08000000)
            if "startupinfo" not in kwargs:
                si = subprocess.STARTUPINFO()
                si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
                si.wShowWindow = subprocess.SW_HIDE
                kwargs["startupinfo"] = si
            super().__init__(*args, **kwargs)
    subprocess.Popen = _NoWindowPopen

from flask import Flask, Response, jsonify, render_template, request, send_file

if sys.stdout is not None:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

from core import ali_api, config as cfgmod, stores
from core import local_asr
from core import video_providers as providers
from core import license as license_mod
from core import license_cloud as licloud
from core import mix as mixmod
from core import bgm as bgmmod
from core import telemetry as tele_mod
from core import viral as viralmod
from core import update as upd
from core.publisher import get_manager as get_publish_manager, PLATFORMS as PUB_PLATFORMS
from core.publisher.manager import STAGE_TEXT as PUB_STAGE_TEXT

# 启动即后台清理上次异常退出残留的发布专用 Edge 进程（不阻塞界面）
try:
    from core.publisher.manager import PublishManager as _PM
    threading.Thread(target=_PM.kill_profile_edges, daemon=True).start()
except Exception:
    pass

BASE_DIR = cfgmod.BASE_DIR
DESKTOP_MODE = bool(getattr(sys, "frozen", False)) or os.environ.get("DVR_DESKTOP") == "1"
WINDOW_TITLE = "短视频矩阵工具-奇异点AI实验室"

app = Flask(__name__,
            static_folder=os.path.join(BASE_DIR, "static"),
            template_folder=os.path.join(BASE_DIR, "templates"))


@app.after_request
def _no_cache(resp):
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.after_request
def _telemetry_observe(resp):
    """采集功能调用（只统计成功的写操作），由后台线程批量上报管理端"""
    try:
        if request.path.startswith("/api/") and request.path not in (
                "/api/telemetry/ping", "/api/telemetry/status"):
            body = request.get_json(silent=True) if request.method == "POST" else None
            tele_mod.observe(request.path, request.method, resp.status_code, body)
    except Exception:
        pass
    return resp


# ================= 全局授权闸门（到期软锁） =================
# 视频库/设置/授权/订单等只读与管理入口始终可用；到期只暂停“新建/生成/发布”等写操作。
GATE_OPEN_PREFIX = ("/api/license/", "/api/subscription/", "/api/admin/", "/api/update/", "/api/config",
                    "/api/telemetry/")
GATE_OPEN_EXACT = ("/api/state", "/api/version")
# 到期后仍允许的写操作：删除、取消任务、保存设置、登录账号等
GATE_ALLOW_MUTATION_PREFIX = (
    "/api/config", "/api/publish/login/", "/api/publish/logout",
    "/api/publish/common", "/api/publish/clear-done",
    "/api/mix/cover-template-del",
    "/api/library/set-root", "/api/library/delete", "/api/library/open-folder", "/api/library/mkdir",
)
GATE_ALLOW_MUTATION_EXACT = ("/api/videos/delete", "/api/publish/tasks/delete", "/api/feedback")


@app.before_request
def _license_gate():
    p = request.path or ""
    if not p.startswith("/api/"):
        return None
    if p in GATE_OPEN_EXACT or p.startswith(GATE_OPEN_PREFIX):
        return None
    c = _cfg()
    if c.get("admin_mode"):
        return None
    st = license_mod.trial_state(c)
    if st.get("status") in ("licensed", "trial", "first_run"):
        return None
    # 到期后只读接口全部放行：视频库、形象/音色列表、混剪素材、发布账号与任务列表
    if request.method in ("GET", "HEAD", "OPTIONS"):
        return None
    # 删除/取消等管理动作放行，避免用户无法清理已有内容
    if request.method == "DELETE" or p in GATE_ALLOW_MUTATION_EXACT:
        return None
    if p.startswith(GATE_ALLOW_MUTATION_PREFIX) or p.endswith("/cancel"):
        return None
    feature = "create"
    if p.startswith("/api/publish/"):
        feature = "publish"
    elif p.startswith("/api/mix/"):
        feature = "mix"
    elif p.startswith("/api/voices"):
        feature = "voice"
    elif p.startswith("/api/avatars"):
        feature = "avatar"
    elif p.startswith("/api/videos/generate") or p.startswith("/api/upload-audio"):
        feature = "video"
    elif p.startswith("/api/text/"):
        feature = "text"
    return jsonify({
        "ok": False,
        "code": "FeatureLocked",
        "feature": feature,
        "error": "试用/授权已到期，该功能已暂停。视频库仍可查看，续费后自动恢复。",
        "message": "试用/授权已到期，该功能已暂停。视频库仍可查看，续费后自动恢复。",
        "license": st,
    }), 403

ALLOWED_IMG_EXT = {"jpg", "jpeg", "png", "webp", "bmp"}
MAX_IMG_MB = 20
ALLOWED_AUDIO_EXT = {"wav", "mp3", "m4a", "aac", "ogg", "flac", "amr", "pcm"}
MAX_AUDIO_MB = 50

VOICES = [
    {"id": "longanyang", "name": "龙安洋 · 阳光大男孩", "preview": "/static/voices/previews/longanyang.mp3"},
    {"id": "longxiaochun_v3", "name": "龙小淳 · 知性积极女", "preview": "/static/voices/previews/longxiaochun_v3.mp3"},
    {"id": "longxiaoxia_v3", "name": "龙小夏 · 沉稳权威女", "preview": "/static/voices/previews/longxiaoxia_v3.mp3"},
    {"id": "longanwen_v3", "name": "龙安温 · 高雅气质女", "preview": "/static/voices/previews/longanwen_v3.mp3"},
    {"id": "longanqin_v3", "name": "龙安亲 · 亲和活泼女", "preview": "/static/voices/previews/longanqin_v3.mp3"},
    {"id": "longanhuan_v3", "name": "龙安欢 · 欢脱元气女", "preview": "/static/voices/previews/longanhuan_v3.mp3"},
    {"id": "longfei_v3", "name": "龙飞 · 热血磁性男", "preview": "/static/voices/previews/longfei_v3.mp3"},
    {"id": "longcheng_v3", "name": "龙橙 · 睿智青年男", "preview": "/static/voices/previews/longcheng_v3.mp3"},
    {"id": "longshu_v3", "name": "龙书 · 沉稳青年男", "preview": "/static/voices/previews/longshu_v3.mp3"},
    {"id": "longanxuan_v3", "name": "龙安宣 · 经典直播女", "preview": "/static/voices/previews/longanxuan_v3.mp3"},
    {"id": "longhuhu_v3", "name": "龙呼呼 · 天真烂漫女童", "preview": "/static/voices/previews/longhuhu_v3.mp3"},
    {"id": "longdaiyu_v3", "name": "龙黛玉 · 娇率才女音", "preview": "/static/voices/previews/longdaiyu_v3.mp3"},
]
VOICE_LIST_URL = "https://help.aliyun.com/zh/model-studio/cosyvoice-voice-list"


def _voice_options(c):
    """系统音色列表：本地引擎用 12 个 ZipVoice 内置音色，云端引擎保留原 CosyVoice 列表。"""
    if str((c or {}).get("voice_clone_engine") or "zipvoice").lower() != "zipvoice":
        return VOICES
    try:
        from core import local_tts
        items = local_tts.builtin_voices()
        if items:
            return [{"id": "zipvoice:" + v["id"], "name": v["name"],
                     "preview": v.get("preview", "")} for v in items]
    except Exception:
        pass
    return VOICES

AVATAR_JOBS = {}  # AI 生成形象任务（进程内）


def _cfg():
    return cfgmod.load()


def _err(msg, code=400):
    return jsonify({"ok": False, "error": msg}), code


def _mask(key):
    if not key:
        return ""
    return f"sk-****{key[-4:]}" if len(key) > 4 else "****"


def duration_options(model):
    m = model or ""
    if "wan2.6" in m:
        return [5, 10, 15]
    if "wan2.5" in m:
        return [5, 10]
    return [5]


# ================= 基础 =================
@app.get("/")
def index():
    return render_template("index.html")


@app.get("/api/state")
def api_state():
    c = _cfg()
    before = dict(c)
    # 首次启动：本地配置 + 注册表双写；云端可用时再以服务器首见时间兜底
    start = license_mod.ensure_trial_start(c)
    # 免费版权益快照：首次运行登记当时的免费版功能集，之后只增不减（不可回退条款）
    license_mod.ensure_free_grant(c)
    now_eff, rollback = license_mod.touch_clock(c)
    if c != before:
        cfgmod.save(c)
    if licloud.enabled(c) and start:
        # 不阻塞首屏：后台登记一次；之后每分钟刷新时会用云端首见时间校准
        try:
            licloud.register_trial_bg(license_mod.get_machine_id(), start,
                                      grant_ver=license_mod.free_grant_version(c))
        except Exception:
            pass
    lic = license_mod.trial_state(c, now_eff)
    if rollback:
        lic["clock_rollback"] = True
    return jsonify({
        "ok": True,
        "config": {
            "has_key": bool(c.get("api_key")),
            "key_masked": _mask(c.get("api_key", "")),
            "demo_mode": bool(c.get("demo_mode")),
            "region": c.get("region"),
            "use_workspace_domain": bool(c.get("use_workspace_domain")),
            "workspace_id": c.get("workspace_id", ""),
            "tts_model": c.get("tts_model"),
            "tts_voice": c.get("tts_voice"),
            "tts_rate": c.get("tts_rate"),
            "video_model": c.get("video_model"),
            "video_provider": c.get("video_provider", "aliyun"),
            "kling_configured": bool((c.get("kling_api_key") or "").strip() and (c.get("kling_api_secret") or "").strip()),
            "kling_model": c.get("kling_model"),
            "video_resolution": c.get("video_resolution"),
            "video_duration": c.get("video_duration"),
            "image_model": c.get("image_model"),
            "image_size": c.get("image_size"),
            "video_save_dir": c.get("video_save_dir", ""),
            "video_library_dir": c.get("video_library_dir", ""),
            "subtitle_industry": c.get("subtitle_industry", "general"),
            "port": c.get("port"),
            "admin_mode": bool(c.get("admin_mode")),
            "update_url": c.get("update_url", ""),
            "update_auto": c.get("update_auto", True),
            "license_server_url": c.get("license_server_url", ""),
            "license_server_configured": licloud.enabled(c),
            "last_order_no": c.get("last_order_no", ""),
        },
        "license": lic,
        "avatar_limit": stores.AVATAR_LIMIT,
        "voice_limit": stores.VOICE_LIMIT,
        "duration_options": duration_options(c.get("video_model", "")),
        "voices": _voice_options(c),
        "custom_voices": stores.get_voices(),
        "voice_list_url": VOICE_LIST_URL,
    })


# ================= 授权 / 软件订购 =================
def _save_license_token(c, token, lic=None):
    if not token:
        return c
    c["license_token"] = token
    if lic:
        c["license_key"] = lic.get("license_key", c.get("license_key", ""))
        c["license_plan"] = lic.get("plan", "")
        c["license_edition"] = lic.get("edition", "")
        if lic.get("seats_used") is not None:
            c["license_seats_used"] = int(lic.get("seats_used") or 0)
        if lic.get("max_machines") is not None:
            c["license_max_machines"] = int(lic.get("max_machines") or 0)
    cfgmod.save(c)
    return c


@app.post("/api/license/activate")
def api_license_activate():
    data = request.get_json(silent=True) or {}
    key = (data.get("license_key") or data.get("code") or "").strip().upper()
    if not key:
        return jsonify({"ok": False, "code": "LicenseInvalid", "message": "请输入授权码"})
    c = _cfg()
    if not licloud.enabled(c):
        return jsonify({"ok": False, "code": "ServerNotConfigured",
                        "message": "授权服务未配置，暂时无法激活。请联系管理员配置授权服务。"})
    machine_id = license_mod.get_machine_id()
    try:
        d = licloud.activate(key, machine_id, cfg=c)
    except Exception as e:
        return jsonify({"ok": False, "code": "LicenseInvalid", "message": str(e)})
    _save_license_token(c, d.get("license_token"), d.get("license"))
    lic = license_mod.trial_state(c)
    return jsonify({"ok": True,
                    "message": "激活成功：%s" % (lic.get("tier_name") or "已授权"),
                    "license": lic})


@app.post("/api/license/sync")
def api_license_sync():
    c = _cfg()
    if not licloud.enabled(c):
        return jsonify({"ok": False, "code": "ServerNotConfigured", "message": "授权服务未配置"})
    key = (c.get("license_key") or "").strip().upper()
    if not key:
        return jsonify({"ok": False, "code": "NoLicenseKey", "message": "本机尚未激活授权码"})
    try:
        d = licloud.request("GET", "/api/license/status?license_key=%s&machine_id=%s" %
                            (key, license_mod.get_machine_id()), cfg=c)
    except Exception as e:
        return jsonify({"ok": False, "code": "LicenseInvalid", "message": str(e)})
    _save_license_token(c, d.get("license_token"), d.get("license"))
    return jsonify({"ok": True, "license": license_mod.trial_state(c)})


@app.get("/api/subscription/plans")
def api_subscription_plans():
    c = _cfg()
    if not licloud.enabled(c):
        return jsonify({"ok": False, "configured": False, "error": "授权服务未配置，请联系管理员。",
                        "machine_id": license_mod.get_machine_id()})
    try:
        d = licloud.plans(cfg=c)
        d["configured"] = True
        d["machine_id"] = license_mod.get_machine_id()
        d["license"] = license_mod.trial_state(c)
        return jsonify(d)
    except Exception as e:
        return jsonify({"ok": False, "configured": True, "error": str(e)})


@app.get("/api/subscription/upgrade-options")
def api_subscription_upgrade_options():
    """升级报价（代理云端）：当前实付、剩余天数、各档位补差金额"""
    c = _cfg()
    key = (request.args.get("license_key") or c.get("license_key") or "").strip().upper()
    if not licloud.enabled(c):
        return jsonify({"ok": False, "configured": False, "options": [],
                        "error": "授权服务未配置，请联系管理员。"})
    try:
        d = licloud.upgrade_options(key, cfg=c)
        d["configured"] = True
        return jsonify(d)
    except Exception as e:
        return jsonify({"ok": False, "configured": True, "options": [], "error": str(e)})


@app.post("/api/subscription/order")
def api_subscription_order():
    data = request.get_json(silent=True) or {}
    c = _cfg()
    if not licloud.enabled(c):
        return jsonify({"ok": False, "code": "ServerNotConfigured",
                        "message": "授权服务未配置，暂时无法下单。请联系管理员配置授权服务。"})
    plan = (data.get("plan") or "").strip()
    edition = (data.get("edition") or "").strip()
    license_key = (data.get("license_key") or c.get("license_key") or "").strip().upper()
    try:
        d = licloud.create_order(license_mod.get_machine_id(), plan, edition,
                                 license_key=license_key, buyer_note=data.get("buyer_note", ""),
                                 upgrade=bool(data.get("upgrade", False)), cfg=c)
        order = d.get("order") or {}
        c["last_order_no"] = order.get("order_no", "")
        cfgmod.save(c)
        return jsonify({"ok": True, "order": order,
                        "payment_message": order.get("payment_message", ""),
                        "qr_url": "/api/subscription/qr/%s.png" % order.get("order_no", "")})
    except Exception as e:
        return jsonify({"ok": False, "code": "OrderCreateFailed", "message": str(e)})


def _apply_order_result(c, d):
    order = d.get("order") or {}
    if order.get("voice_clone_until") is not None:
        c["license_voice_clone_until"] = int(order.get("voice_clone_until") or 0)
        cfgmod.save(c)
    if order.get("license_token"):
        _save_license_token(c, order["license_token"], {
            "license_key": order.get("license_key", ""),
            "plan": order.get("plan", ""),
            "edition": order.get("edition", ""),
            "seats_used": order.get("seats_used", 0),
            "max_machines": order.get("max_machines", 0),
            "voice_clone_until": order.get("voice_clone_until", 0),
        })
    return order


@app.get("/api/subscription/order/<order_no>")
def api_subscription_order_status(order_no):
    c = _cfg()
    if not licloud.enabled(c):
        return jsonify({"ok": False, "code": "ServerNotConfigured", "message": "授权服务未配置"})
    try:
        d = licloud.order_status(order_no, license_mod.get_machine_id(), cfg=c)
        order = _apply_order_result(c, d)
        return jsonify({"ok": True, "order": order, "license": license_mod.trial_state(c),
                        "qr_url": "/api/subscription/qr/%s.png" % order_no})
    except Exception as e:
        return jsonify({"ok": False, "code": "OrderQueryFailed", "message": str(e)})


@app.post("/api/subscription/order/<order_no>/refresh")
def api_subscription_order_refresh(order_no):
    c = _cfg()
    if not licloud.enabled(c):
        return jsonify({"ok": False, "code": "ServerNotConfigured", "message": "授权服务未配置"})
    try:
        d = licloud.refresh_order(order_no, license_mod.get_machine_id(), cfg=c)
        order = _apply_order_result(c, d)
        return jsonify({"ok": True, "order": order, "license": license_mod.trial_state(c),
                        "qr_url": "/api/subscription/qr/%s.png" % order_no})
    except Exception as e:
        return jsonify({"ok": False, "code": "OrderQueryFailed", "message": str(e)})


@app.get("/api/subscription/qr/<order_no>.png")
def api_subscription_qr(order_no):
    c = _cfg()
    if not licloud.enabled(c):
        return _err("授权服务未配置", 404)
    try:
        body, ctype = licloud.qr_bytes(order_no, cfg=c)
        return Response(body, mimetype=ctype or "image/png")
    except Exception as e:
        return _err("二维码获取失败：%s" % e, 404)


# ================= 管理员订单（客户端代理到授权服务） =================
@app.get("/api/admin/orders")
def api_admin_orders():
    c = _cfg()
    if not c.get("admin_mode"):
        return _err("需要管理员模式", 403)
    try:
        d = licloud.admin_orders(request.args.get("q", ""), request.args.get("status", ""),
                                 request.args.get("edition", ""), request.args.get("plan", ""),
                                 request.args.get("page", 1), request.args.get("page_size", 20), cfg=c)
        return jsonify(d)
    except Exception as e:
        return _err(str(e), 502)


@app.get("/api/admin/orders/<order_no>")
def api_admin_order_detail(order_no):
    c = _cfg()
    if not c.get("admin_mode"):
        return _err("需要管理员模式", 403)
    try:
        d = licloud.admin_order_detail(order_no, cfg=c)
        return jsonify(d)
    except Exception as e:
        return _err(str(e), 502)


@app.post("/api/admin/orders/<order_no>/confirm")
def api_admin_order_confirm(order_no):
    c = _cfg()
    if not c.get("admin_mode"):
        return _err("需要管理员模式", 403)
    try:
        d = licloud.admin_confirm(order_no, cfg=c)
        return jsonify({"ok": True, "order": d.get("order"), "message": "已确认到账，授权已生效"})
    except Exception as e:
        return _err(str(e), 502)


@app.post("/api/admin/orders/<order_no>/close")
def api_admin_order_close(order_no):
    c = _cfg()
    if not c.get("admin_mode"):
        return _err("需要管理员模式", 403)
    try:
        licloud.admin_close(order_no, cfg=c)
        return jsonify({"ok": True})
    except Exception as e:
        return _err(str(e), 502)


@app.get("/api/admin/orders-stats")
def api_admin_orders_stats():
    c = _cfg()
    if not c.get("admin_mode"):
        return _err("需要管理员模式", 403)
    try:
        return jsonify(licloud.admin_stats(cfg=c))
    except Exception as e:
        return _err(str(e), 502)


@app.get("/api/admin/dashboard")
def api_admin_dashboard():
    """管理端数据看板：营收 / 用户 / 使用时长 / 功能 / 授权 / 运营"""
    c = _cfg()
    if not c.get("admin_mode"):
        return _err("需要管理员模式", 403)
    try:
        days = int(request.args.get("days", 30) or 30)
    except Exception:
        days = 30
    include_admin = str(request.args.get("include_admin", "0")) in ("1", "true", "yes")
    try:
        return jsonify(licloud.admin_dashboard(days=days, include_admin=include_admin, cfg=c))
    except Exception as e:
        return _err("看板数据读取失败：%s" % e, 502)


@app.get("/api/telemetry/ping")
def api_telemetry_ping():
    """前端前台心跳：页面可见时每 30 秒一次，用来判定真实使用时长"""
    tele_mod.ping()
    return jsonify({"ok": True})


@app.get("/api/telemetry/status")
def api_telemetry_status():
    """本机采集状态（排查“为什么看板没有我的数据”）"""
    return jsonify({"ok": True, **tele_mod.status()})


@app.get("/api/admin/order-plans")
def api_admin_order_plans():
    c = _cfg()
    if not c.get("admin_mode"):
        return _err("需要管理员模式", 403)
    try:
        return jsonify(licloud.admin_plans(cfg=c))
    except Exception as e:
        return _err(str(e), 502)


@app.put("/api/admin/order-plans")
def api_admin_order_plans_save():
    c = _cfg()
    if not c.get("admin_mode"):
        return _err("需要管理员模式", 403)
    data = request.get_json(silent=True) or {}
    try:
        return jsonify(licloud.admin_save_plans(data.get("plans") or {}, cfg=c))
    except Exception as e:
        return _err(str(e), 502)


@app.get("/api/admin/order-payment")
def api_admin_order_payment():
    c = _cfg()
    if not c.get("admin_mode"):
        return _err("需要管理员模式", 403)
    try:
        return jsonify(licloud.admin_payment(cfg=c))
    except Exception as e:
        return _err(str(e), 502)


@app.put("/api/admin/order-payment")
def api_admin_order_payment_save():
    c = _cfg()
    if not c.get("admin_mode"):
        return _err("需要管理员模式", 403)
    data = request.get_json(silent=True) or {}
    try:
        licloud.admin_save_payment(data, cfg=c)
        return jsonify({"ok": True})
    except Exception as e:
        return _err(str(e), 502)


@app.post("/api/admin/licenses/issue")
def api_admin_license_issue():
    c = _cfg()
    if not c.get("admin_mode"):
        return _err("需要管理员模式", 403)
    data = request.get_json(silent=True) or {}
    try:
        d = licloud.admin_issue_license(data.get("edition"), data.get("plan"),
                                        data.get("machine_id", ""), data.get("note", ""), cfg=c)
        return jsonify(d)
    except Exception as e:
        return _err(str(e), 502)


# ================= 用户建议 / 需求 =================
@app.post("/api/feedback")
def api_feedback_submit():
    c = _cfg()
    data = request.get_json(silent=True) or {}
    content = (data.get("content") or "").strip()
    if not content:
        return _err("请先写下你的建议或需求", 400)
    if not licloud.enabled(c):
        return _err("建议通道尚未连接，请联系管理员配置授权服务", 400)
    st = license_mod.trial_state(c)
    try:
        d = licloud.submit_feedback(
            content, machine_id=license_mod.get_machine_id(),
            edition=st.get("edition", ""), plan=st.get("plan", ""),
            page=data.get("page", ""), cfg=c)
        return jsonify({"ok": True, "id": d.get("id"), "message": "已发送，感谢你的建议"})
    except Exception as e:
        return _err("发送失败：%s" % e, 502)


@app.get("/api/admin/feedback")
def api_admin_feedback():
    c = _cfg()
    if not c.get("admin_mode"):
        return _err("需要管理员模式", 403)
    try:
        return jsonify(licloud.admin_feedback(
            request.args.get("status", ""), request.args.get("q", ""),
            request.args.get("page", 1), request.args.get("page_size", 20), cfg=c))
    except Exception as e:
        return _err(str(e), 502)


@app.post("/api/admin/feedback/<int:fid>/status")
def api_admin_feedback_status(fid):
    c = _cfg()
    if not c.get("admin_mode"):
        return _err("需要管理员模式", 403)
    data = request.get_json(silent=True) or {}
    try:
        return jsonify(licloud.admin_feedback_status(fid, data.get("status"), cfg=c))
    except Exception as e:
        return _err(str(e), 502)


@app.delete("/api/admin/feedback/<int:fid>")
def api_admin_feedback_delete(fid):
    c = _cfg()
    if not c.get("admin_mode"):
        return _err("需要管理员模式", 403)
    try:
        return jsonify(licloud.admin_feedback_delete(fid, cfg=c))
    except Exception as e:
        return _err(str(e), 502)


# ================= 管理员模式（仅管理方本机）=================
@app.post("/api/admin/login")
def api_admin_login():
    data = request.get_json(silent=True) or {}
    c = _cfg()
    bound = (c.get("admin_machine_id") or "").strip().upper()
    if not bound or bound != license_mod.get_machine_id():
        return jsonify({"ok": False, "error": "当前设备不是管理员设备"}), 403
    pwd = (data.get("pwd") or "").strip()
    if not pwd or pwd != cfgmod.ADMIN_PWD:
        return jsonify({"ok": False, "error": "口令不正确"})
    cfgmod.update({"admin_mode": True})
    return jsonify({"ok": True})


@app.post("/api/admin/logout")
def api_admin_logout():
    cfgmod.update({"admin_mode": False})
    return jsonify({"ok": True})


@app.post("/api/admin/export-factory")
def api_admin_export():
    if not _cfg().get("admin_mode"):
        return _err("需要管理员模式", 403)
    try:
        path = cfgmod.export_factory()
    except Exception as e:
        return _err("导出失败：%s" % e)
    return jsonify({"ok": True, "path": path})


# ================= 配置 =================
@app.post("/api/config")
def api_save_config():
    data = request.get_json(silent=True) or {}
    allowed = {
        "api_key", "workspace_id", "region", "use_workspace_domain",
        "tts_model", "tts_voice", "tts_rate",
        "video_model", "video_resolution", "video_duration",
        "video_provider", "kling_api_key", "kling_api_secret",
        "kling_base_url", "kling_model",
        "prompt_extend", "watermark", "video_prompt",
        "image_model", "image_size", "demo_mode", "port",
        "asr_mode", "local_asr_threads", "local_asr_model_dir",
        "subtitle_industry",
        "video_save_dir", "video_library_dir",
        # 在线更新
        "update_url", "update_channel", "update_auto",
        # 授权服务（仅管理员可改，避免用户把授权源指向别处）
        "license_server_url", "license_admin_token", "license_server_timeout",
    }
    patch = {k: data[k] for k in allowed if k in data}
    if not _cfg().get("admin_mode"):
        for k in ("license_server_url", "license_admin_token", "license_server_timeout"):
            patch.pop(k, None)
    cfgmod.update(patch)
    c = _cfg()
    return jsonify({"ok": True, "masked": _mask(c.get("api_key", ""))})


@app.post("/api/config/test")
def api_test_config():
    c = _cfg()
    if c.get("demo_mode"):
        return jsonify({"ok": True, "message": "当前为模拟模式，未调用真实 API。"})
    if not c.get("api_key"):
        return _err("尚未配置 API Key，请先在设置中填写。")
    t0 = time.time()
    try:
        ali_api.tts(c, "好", voice="longanyang", rate=1.0)
        dt = round(time.time() - t0, 2)
        return jsonify({"ok": True, "message": f"连接成功！耗时 {dt}s（语音合成接口正常）。"})
    except ali_api.ApiError as e:
        return _err(f"连接失败：{e.code} - {e.message}", 502)


@app.get("/api/asr/status")
def api_asr_status():
    return jsonify({"ok": True, "asr": local_asr.status(_cfg())})


@app.post("/api/asr/test")
def api_asr_test():
    sample = local_asr.sample_path()
    if not sample:
        return _err("本地字幕测试音频不存在，请检查 models/asr 目录。")
    try:
        segs = local_asr.transcribe(sample, _cfg())
        return jsonify({
            "ok": True,
            "text": "".join(s[0] for s in segs),
            "count": len(segs),
            "segments": [{"text": s[0], "begin": s[1], "end": s[2]} for s in segs],
        })
    except Exception as e:
        return _err("本地字幕测试失败：%s" % str(e)[:240], 500)


# ================= 形象管理 =================
@app.get("/api/avatars")
def api_list_avatars():
    return jsonify({"ok": True, "avatars": stores.get_avatars()})


@app.post("/api/avatars/upload")
def api_upload_avatar():
    f = request.files.get("file")
    if not f:
        return _err("请选择要上传的图片。")
    name = (request.form.get("name") or "").strip()[:20] or "我的形象"
    raw = f.read()
    if len(raw) > MAX_IMG_MB * 1024 * 1024:
        return _err(f"图片不能超过 {MAX_IMG_MB}MB。")
    ext = (f.filename or "").rsplit(".", 1)[-1].lower()
    if ext not in ALLOWED_IMG_EXT:
        return _err("仅支持 jpg / jpeg / png / webp / bmp 格式。")
    if len(stores.get_avatars()) >= stores.AVATAR_LIMIT:
        return _err(f"形象数量已达上限（{stores.AVATAR_LIMIT} 个），请先删除部分形象。")
    aid = stores.new_id()
    rel = f"static/avatars/uploads/{aid}.{ext}"
    dest = os.path.join(BASE_DIR, rel)
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    with open(dest, "wb") as fh:
        fh.write(raw)
    rec = {
        "id": aid, "name": name, "image": rel, "voice": "", "source": "upload",
        "prompt": "", "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    def _append(items):
        if len(items) >= stores.AVATAR_LIMIT:
            raise RuntimeError(f"形象数量已达上限（{stores.AVATAR_LIMIT} 个），请先删除部分形象。")
        items.append(rec)
    try:
        stores.update_avatars(_append)
    except RuntimeError as e:
        return _err(str(e))
    return jsonify({"ok": True, "avatar": rec})


@app.post("/api/avatars/generate")
def api_generate_avatar():
    data = request.get_json(silent=True) or {}
    prompt = (data.get("prompt") or "").strip()
    if not prompt:
        return _err("请填写形象描述（提示词）。")
    if len(prompt) > 500:
        return _err("形象描述请控制在 500 字以内。")
    name = (data.get("name") or "").strip()[:20] or "AI形象"
    c = _cfg()
    if c.get("demo_mode"):
        return _err("模拟模式下无法调用 AI 生成形象。请关闭模拟模式并填写 API Key，或改为「上传图片」创建形象。")
    if not c.get("api_key"):
        return _err("尚未配置 API Key，无法调用 AI 生成形象。可先上传图片，或在「设置」中填写 Key。")
    avatars = stores.get_avatars()
    if len(avatars) >= stores.AVATAR_LIMIT:
        return _err(f"形象数量已达上限（{stores.AVATAR_LIMIT} 个），请先删除部分形象。")
    job_id = stores.new_id()
    AVATAR_JOBS[job_id] = {"status": "running", "stage": "正在生成形象图片…", "error": None, "avatar_id": None}
    threading.Thread(target=_avatar_gen_worker, args=(job_id, prompt, name), daemon=True).start()
    return jsonify({"ok": True, "job_id": job_id})


@app.get("/api/avatars/jobs/<job_id>")
def api_avatar_job(job_id):
    j = AVATAR_JOBS.get(job_id)
    if not j:
        return _err("任务不存在", 404)
    return jsonify({"ok": True, "job": j})


@app.patch("/api/avatars/<aid>")
def api_update_avatar(aid):
    data = request.get_json(silent=True) or {}
    avatars = stores.get_avatars()
    for a in avatars:
        if a["id"] == aid:
            if "name" in data:
                nm = (data["name"] or "").strip()[:20]
                if nm:
                    a["name"] = nm
            if "voice" in data:
                a["voice"] = (data["voice"] or "").strip()
            stores.save_avatars(avatars)
            return jsonify({"ok": True, "avatar": a})
    return _err("形象不存在", 404)


@app.post("/api/avatars/<aid>/regenerate")
def api_regenerate_avatar(aid):
    data = request.get_json(silent=True) or {}
    prompt = (data.get("prompt") or "").strip()
    avatars = stores.get_avatars()
    target = next((a for a in avatars if a["id"] == aid), None)
    if not target:
        return _err("形象不存在", 404)
    if not prompt:
        prompt = f"正面半身写真人像，{target.get('name', '一位人物')}，肩膀以上构图，正对镜头，自然微笑，棚拍灯光，纯色浅灰背景，高清写实。"
    c = _cfg()
    if c.get("demo_mode"):
        return _err("模拟模式下无法调用 AI 重新生成形象。请关闭模拟模式并填写 API Key。")
    if not c.get("api_key"):
        return _err("尚未配置 API Key，无法调用 AI 重新生成形象。")
    job_id = stores.new_id()
    AVATAR_JOBS[job_id] = {"status": "running", "stage": "正在重新生成形象…", "error": None, "avatar_id": aid}
    threading.Thread(target=_avatar_regenerate_worker, args=(job_id, aid, prompt), daemon=True).start()
    return jsonify({"ok": True, "job_id": job_id})


@app.delete("/api/avatars/<aid>")
def api_delete_avatar(aid):
    avatars = stores.get_avatars()
    videos = stores.get_videos()
    target = next((a for a in avatars if a["id"] == aid), None)
    if not target:
        return _err("形象不存在", 404)
    def _remove(items):
        for i, a in enumerate(items):
            if a["id"] == aid:
                items.pop(i)
                return
    stores.update_avatars(_remove)
    # 仅当没有视频还在引用该图片时才删除文件
    if not any(v.get("avatar_image") == target["image"] for v in videos):
        try:
            os.remove(os.path.join(BASE_DIR, target["image"]))
        except Exception:
            pass
    return jsonify({"ok": True})


# ================= 音色库（声音复刻） =================
@app.get("/api/voices")
def api_list_voices():
    return jsonify({"ok": True, "voices": stores.get_voices()})


@app.post("/api/voices")
def api_create_voice():
    c = _cfg()
    st = license_mod.trial_state(c)
    if not st.get("can_voice_clone"):
        return _err("声音克隆属于进阶版 / 企业版功能，当前为免费版。升级后即可克隆并无限使用自己的音色。", 403)
    files = request.files.getlist("files")
    if not files:
        f = request.files.get("file")
        if f:
            files = [f]
    if not files:
        return _err("请选择录音音频文件。")
    name = (request.form.get("name") or "").strip()[:20] or "我的音色"
    prefix = (request.form.get("prefix") or "").strip()[:100]
    audios = []
    for ff in files:
        raw = ff.read()
        if len(raw) > MAX_AUDIO_MB * 1024 * 1024:
            return _err(f"单个录音不能超过 {MAX_AUDIO_MB}MB。")
        ext = (ff.filename or "").rsplit(".", 1)[-1].lower()
        if ext not in ALLOWED_AUDIO_EXT:
            return _err("仅支持 wav / mp3 / m4a / aac / ogg / flac / amr / pcm 音频。")
        audios.append((ff, raw, ext))
    c = _cfg()
    # 本地 ZipVoice 克隆（默认）：不需要云端 Key，参考录音原文可手填，留空自动本地识别。
    if str(c.get("voice_clone_engine") or "zipvoice").lower() == "zipvoice":
        voices = stores.get_voices()
        if stores.VOICE_LIMIT and len(voices) >= stores.VOICE_LIMIT:
            return _err(f"音色数量已达上限（{stores.VOICE_LIMIT} 个），请先删除部分音色。")
        vid = stores.new_id()
        saved = []
        try:
            for i, (ff, raw, ext) in enumerate(audios):
                rel = f"static/voices/{vid}_{i}.{ext}"
                dest = os.path.join(BASE_DIR, rel)
                os.makedirs(os.path.dirname(dest), exist_ok=True)
                with open(dest, "wb") as fh:
                    fh.write(raw)
                saved.append(dest)
            ref_rel = f"static/voices/{vid}_ref.wav"
            ref_wav = os.path.join(BASE_DIR, ref_rel)
            _run_hidden([_ffmpeg_path(), "-y", "-v", "error", "-i", saved[0],
                         "-t", "30", "-ac", "1", "-ar", "24000", "-sample_fmt", "s16", ref_wav])
            if not os.path.isfile(ref_wav):
                raise RuntimeError("参考录音转换失败")
            ref_text = (request.form.get("ref_text") or prefix or "").strip()
            if not ref_text:
                from core import local_asr
                segs = local_asr.transcribe(ref_wav, cfg=c, max_chars=120)
                ref_text = "".join(str(x[0]) for x in segs).strip()
            if not ref_text:
                raise RuntimeError("未能识别参考录音原文，请填写“录音原文”后重试")
        except Exception as e:
            for p in saved + ([ref_wav] if 'ref_wav' in locals() else []):
                try:
                    os.remove(p)
                except Exception:
                    pass
            return _err(f"声音克隆失败：{e}", 500)
        rec = {
            "id": vid, "name": name, "voice_id": "zipvoice:" + vid,
            "sample": f"static/voices/{vid}_0.{audios[0][2]}",
            "source": "local", "engine": "zipvoice",
            "ref_audio": ref_rel, "ref_text": ref_text,
            "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        }
        def _append_local(items):
            if stores.VOICE_LIMIT and len(items) >= stores.VOICE_LIMIT:
                raise RuntimeError(f"音色数量已达上限（{stores.VOICE_LIMIT} 个），请先删除部分音色。")
            items.append(rec)
        try:
            stores.update_voices(_append_local)
        except RuntimeError as e:
            return _err(str(e))
        return jsonify({"ok": True, "voice": rec, "engine": "zipvoice"})
    if c.get("demo_mode"):
        return _err("模拟模式无法调用声音复刻接口。请关闭模拟模式并填写 API Key 后创建音色。")
    if not c.get("api_key"):
        return _err("尚未配置 API Key，无法创建克隆音色。请先在「设置」页填写 Key。")
    voices = stores.get_voices()
    if stores.VOICE_LIMIT and len(voices) >= stores.VOICE_LIMIT:
        return _err(f"音色数量已达上限（{stores.VOICE_LIMIT} 个），请先删除部分音色。")
    vid = stores.new_id()
    saved = []
    try:
        for i, (ff, raw, ext) in enumerate(audios):
            rel = f"static/voices/{vid}_{i}.{ext}"
            dest = os.path.join(BASE_DIR, rel)
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            with open(dest, "wb") as fh:
                fh.write(raw)
            saved.append(dest)
        voice_id = ali_api.create_voice(c, saved, prefix)
    except Exception as e:
        for p in saved:
            try:
                os.remove(p)
            except Exception:
                pass
        return _err(f"声音复刻失败：{e}", 502)
    rec = {
        "id": vid, "name": name, "voice_id": voice_id,
        "sample": f"static/voices/{vid}_0.{audios[0][2]}",
        "source": "custom", "prefix": prefix,
        "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    def _append(items):
        if stores.VOICE_LIMIT and len(items) >= stores.VOICE_LIMIT:
            raise RuntimeError(f"音色数量已达上限（{stores.VOICE_LIMIT} 个），请先删除部分音色。")
        items.append(rec)
    try:
        stores.update_voices(_append)
    except RuntimeError as e:
        return _err(str(e))
    return jsonify({"ok": True, "voice": rec})


@app.patch("/api/voices/<vid>")
def api_update_voice(vid):
    data = request.get_json(silent=True) or {}
    result = {}
    def _modify(items):
        for v in items:
            if v["id"] == vid:
                if "name" in data:
                    nm = (data["name"] or "").strip()[:20]
                    if nm:
                        v["name"] = nm
                result["voice"] = v
                return
    stores.update_voices(_modify)
    if "voice" in result:
        return jsonify({"ok": True, "voice": result["voice"]})
    return _err("音色不存在", 404)


@app.delete("/api/voices/<vid>")
def api_delete_voice(vid):
    import glob
    voices = stores.get_voices()
    target = next((v for v in voices if v["id"] == vid), None)
    if not target:
        return _err("音色不存在", 404)
    def _remove(items):
        for i, v in enumerate(items):
            if v["id"] == vid:
                items.pop(i)
                return
    stores.update_voices(_remove)
    for p in glob.glob(os.path.join(BASE_DIR, "static", "voices", vid + "_*")):
        try:
            os.remove(p)
        except Exception:
            pass
    return jsonify({"ok": True})


# ================= 音频上传（上传音频驱动数字人） =================
@app.post("/api/upload-audio")
def api_upload_audio():
    f = request.files.get("file")
    if not f:
        return _err("请选择音频文件。")
    raw = f.read()
    if len(raw) > MAX_AUDIO_MB * 1024 * 1024:
        return _err(f"音频不能超过 {MAX_AUDIO_MB}MB。")
    ext = (f.filename or "").rsplit(".", 1)[-1].lower()
    if ext not in ALLOWED_AUDIO_EXT:
        return _err("仅支持 wav / mp3 / m4a / aac / ogg / flac / amr / pcm 音频。")
    aid = stores.new_id()
    rel = f"static/audio/uploads/{aid}.{ext}"
    dest = os.path.join(BASE_DIR, rel)
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    with open(dest, "wb") as fh:
        fh.write(raw)
    return jsonify({"ok": True, "rel": rel, "url": "/" + rel})


def _avatar_gen_worker(job_id, prompt, name):
    c = _cfg()
    try:
        task_id = ali_api.submit_text2image(c, prompt)
        def on_status(status, out):
            AVATAR_JOBS[job_id]["stage"] = f"生成中…（{status}）"
        out = ali_api.poll_task(c, task_id, on_status=on_status, interval=5, timeout=600)
        results = out.get("results") or []
        url = results[0].get("url") if results else None
        if not url:
            raise ali_api.ApiError("NoImage", "任务成功但未返回图片链接")
        rel = _download_image(url, f"static/avatars/generated/{job_id}")
        rec = {
            "id": stores.new_id(), "name": name, "image": rel, "voice": "", "source": "ai",
            "prompt": prompt, "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        }
        def _append(items):
            if len(items) >= stores.AVATAR_LIMIT:
                raise RuntimeError(f"形象数量已达上限（{stores.AVATAR_LIMIT} 个）")
            items.append(rec)
        stores.update_avatars(_append)
        AVATAR_JOBS[job_id].update({"status": "done", "stage": "完成", "avatar_id": rec["id"]})
    except Exception as e:
        AVATAR_JOBS[job_id].update({"status": "failed", "stage": "失败", "error": str(e)})


def _avatar_regenerate_worker(job_id, aid, prompt):
    c = _cfg()
    try:
        task_id = ali_api.submit_text2image(c, prompt)
        def on_status(status, out):
            AVATAR_JOBS[job_id]["stage"] = f"重新生成中…（{status}）"
        out = ali_api.poll_task(c, task_id, on_status=on_status, interval=5, timeout=600)
        results = out.get("results") or []
        url = results[0].get("url") if results else None
        if not url:
            raise ali_api.ApiError("NoImage", "任务成功但未返回图片链接")
        rel = _download_image(url, f"static/avatars/generated/{job_id}")
        found = {"ok": False}
        def _modify(items):
            for a in items:
                if a["id"] == aid:
                    a["image"] = rel
                    a["source"] = "ai"
                    a["prompt"] = prompt
                    a["created_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
                    found["ok"] = True
                    return
        stores.update_avatars(_modify)
        if found["ok"]:
            AVATAR_JOBS[job_id].update({"status": "done", "stage": "完成", "avatar_id": aid})
            return
        raise ali_api.ApiError("NotFound", "形象不存在")
    except Exception as e:
        AVATAR_JOBS[job_id].update({"status": "failed", "stage": "失败", "error": str(e)})


def _download_image(url, rel_base):
    """下载图片到 static/avatars/generated/<name>.<ext>，返回相对路径"""
    path_part = url.split("?")[0]
    ext = path_part.rsplit(".", 1)[-1].lower() if "." in path_part else ""
    ext = ext if ext in ALLOWED_IMG_EXT else "png"
    rel = f"{rel_base}.{ext}"
    dest = os.path.join(BASE_DIR, rel)
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    ali_api.download_file(url, dest)
    return rel


# ================= 视频生成 =================
@app.post("/api/videos/generate")
@app.post("/api/videos/generate")
def api_generate_video():
    data = request.get_json(silent=True) or {}
    avatar_id = data.get("avatar_id")
    audio_mode = data.get("audio_mode") or "tts"
    if audio_mode not in ("tts", "audio"):
        audio_mode = "tts"
    text = (data.get("text") or "").strip()
    if not avatar_id:
        return _err("请先选择一个形象。")
    if audio_mode == "audio":
        audio_rel = (data.get("audio_rel") or "").strip()
        audio_url = (data.get("audio_url") or "").strip()
        if not audio_rel and not audio_url:
            return _err("请上传音频文件，或填写音频公网 URL（真实模式）。")
        if audio_rel and not os.path.exists(os.path.join(BASE_DIR, audio_rel)):
            return _err("上传的音频文件不存在，请重新上传。")
    else:
        audio_rel, audio_url = "", ""
        if not text:
            return _err("请输入文案。")
        if len(text) > 2000:
            return _err("文案过长（最多 2000 字）。")
    av = stores.find_avatar(avatar_id)
    if not av:
        return _err("所选形象不存在或已被删除。")
    img_path = os.path.join(BASE_DIR, av["image"])
    if not os.path.exists(img_path):
        return _err("形象图片文件缺失，请重新上传或生成该形象。")
    c = _cfg()
    model = data.get("model") or c.get("video_model")
    provider = data.get("provider") or c.get("video_provider") or "aliyun"
    duration = int(data.get("duration") or c.get("video_duration") or 10)
    res = data.get("resolution") or c.get("video_resolution")
    subtitle = bool(data.get("subtitle", c.get("video_subtitle", True)))
    opts = duration_options(model)
    if duration not in opts:
        duration = opts[-1] if opts else 10
    # ---- 授权校验（90 天试用不限时长；到期后暂停生成）----
    ok, lic_code, lic_msg, lic_state = license_mod.can_generate(c, duration)
    if not ok:
        return jsonify({"ok": False, "code": lic_code, "message": lic_msg, "license": lic_state})
    voice = (data.get("voice") or "").strip() or av.get("voice") or c.get("tts_voice")
    vid = stores.new_id()
    est = max(1, round(len(text) / 4.5)) if text else max(1, duration)
    rec = {
        "id": vid,
        "avatar_id": avatar_id,
        "avatar_name": av.get("name", ""),
        "avatar_image": av["image"],
        "text": text or "（使用上传音频驱动）",
        "voice": voice,
        "audio_mode": audio_mode,
        "audio_rel": audio_rel,
        "audio_url_public": audio_url,
        "saved_path": "",
        "model": model,
        "provider": provider,
        "resolution": res,
        "duration": duration,
        "status": "queued",
        "stage": "排队中…",
        "task_id": "",
        "audio_local": "",
        "audio_url_remote": "",
        "video_local": "",
        "video_url_remote": "",
        "error": "",
        "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "mode": "demo" if c.get("demo_mode") else "real",
        "subtitle": subtitle,
        "est_seconds": est,
        "usage_chars": 0,
    }
    stores.save_video(rec)
    threading.Thread(target=_video_worker, args=(rec,), daemon=True).start()
    return jsonify({"ok": True, "video": rec})


@app.get("/api/videos")
def api_list_videos():
    return jsonify({"ok": True, "videos": stores.get_videos()})


@app.get("/api/videos/<vid>")
def api_get_video(vid):
    for v in stores.get_videos():
        if v["id"] == vid:
            return jsonify({"ok": True, "video": v})
    return _err("视频不存在", 404)


def _trash_path(path):
    """把文件移入回收站（可撤销），失败时退回直接删除。"""
    if not path or not os.path.exists(path):
        return True
    try:
        import ctypes
        from ctypes import wintypes

        class SHFILEOPSTRUCTW(ctypes.Structure):
            _fields_ = [("hwnd", wintypes.HWND), ("wFunc", wintypes.UINT),
                        ("pFrom", ctypes.c_wchar_p), ("pTo", ctypes.c_wchar_p),
                        ("fFlags", wintypes.WORD), ("fAnyOperationsAborted", wintypes.BOOL),
                        ("hNameMappings", ctypes.c_void_p), ("lpszProgressTitle", ctypes.c_wchar_p)]

        op = SHFILEOPSTRUCTW()
        op.wFunc = 3  # FO_DELETE
        op.pFrom = os.path.abspath(path) + "\0\0"
        op.fFlags = 0x0040 | 0x0010 | 0x0004 | 0x0400  # 允许撤销 / 不确认 / 静默 / 不报错误 UI
        res = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op))
        if res == 0:
            return True
    except Exception:
        pass
    try:
        os.remove(path)
    except Exception:
        return False
    return True


LIB_VIDEO_EXTS = {".mp4", ".mov", ".avi", ".mkv", ".flv", ".wmv", ".webm", ".m4v"}
LIB_THUMB_DIR = os.path.join(cfgmod.DATA_DIR, "library_thumbs")


def _library_default_root():
    return os.path.join(BASE_DIR, "static", "videos")


def _library_root():
    c = _cfg()
    raw = (c.get("video_library_dir") or "").strip()
    return os.path.abspath(raw) if raw else os.path.abspath(_library_default_root())


def _library_norm(path):
    return os.path.normcase(os.path.abspath(path))


def _library_inside(root, path):
    try:
        rp = os.path.commonpath([_library_norm(root), _library_norm(path)])
        return rp == _library_norm(root)
    except Exception:
        return False


def _library_rel(root, path):
    try:
        rel = os.path.relpath(os.path.abspath(path), os.path.abspath(root))
        if rel == ".":
            return ""
        return rel.replace("\\", "/")
    except Exception:
        return ""


def _library_abs(rel):
    """把库内相对路径转换成绝对路径；拒绝 ../ 和绝对路径。"""
    root = _library_root()
    s = str(rel or "").replace("\\", "/").strip()
    if s.startswith("/") or re_drive_prefix(s):
        raise ValueError("路径不合法")
    parts = [p for p in s.split("/") if p and p != "."]
    if any(p == ".." for p in parts):
        raise ValueError("路径不合法")
    return os.path.abspath(os.path.join(root, *parts)) if parts else os.path.abspath(root)


def re_drive_prefix(s):
    return len(s) >= 3 and s[1] == ":" and s[2] == "/"


def _library_path_info(raw):
    """接受绝对路径或库内相对路径，返回归一化信息。"""
    root = os.path.abspath(_library_root())
    s = str(raw or "").replace("\\", "/").strip()
    if not s:
        abs_path = root
    elif os.path.isabs(s) or re_drive_prefix(s):
        abs_path = os.path.abspath(os.path.normpath(s))
    else:
        abs_path = _library_abs(s)
    return {
        "root": root,
        "abs": abs_path,
        "rel": _library_rel(root, abs_path),
        "inside": _library_inside(root, abs_path),
        "exists": os.path.exists(abs_path),
        "is_dir": os.path.isdir(abs_path),
    }


def _library_url(rel):
    return "/api/library/file?path=" + quote(str(rel or ""), safe="/")


def _library_thumb_url(rel):
    return "/api/library/thumb?path=" + quote(str(rel or ""), safe="/")


def _video_abs_path(v):
    rel = (v or {}).get("video_local") or (v or {}).get("video_url_remote", "").lstrip("/")
    if not rel:
        return ""
    return os.path.abspath(rel) if os.path.isabs(rel) else os.path.abspath(os.path.join(BASE_DIR, rel))


def _library_record_index():
    idx = {}
    try:
        for v in stores.get_videos():
            raw = v.get("video_local") or v.get("video_url_remote", "").lstrip("/")
            if not raw:
                continue
            p = raw if os.path.isabs(raw) else os.path.join(BASE_DIR, raw)
            p = os.path.abspath(p)
            idx[_library_norm(p)] = v
    except Exception:
        pass
    return idx


@app.get("/api/library/config")
def api_library_config():
    root = _library_root()
    default_root = os.path.abspath(_library_default_root())
    try:
        os.makedirs(root, exist_ok=True)
        err = ""
    except Exception as e:
        err = str(e)
    return jsonify({
        "ok": True,
        "root": root,
        "default_root": default_root,
        "is_default": _library_norm(root) == _library_norm(default_root),
        "exists": os.path.isdir(root),
        "error": err,
    })


@app.post("/api/library/set-root")
def api_library_set_root():
    data = request.get_json(silent=True) or {}
    raw = (data.get("path") or "").strip()
    if not raw:
        cfgmod.update({"video_library_dir": ""})
        return jsonify({"ok": True, **_library_config_payload()})
    target = os.path.abspath(os.path.normpath(raw))
    try:
        os.makedirs(target, exist_ok=True)
        if not os.path.isdir(target):
            return _err("选择的路径不是文件夹")
    except Exception as e:
        return _err("无法使用该文件夹：%s" % e)
    cfgmod.update({"video_library_dir": target})
    return jsonify({"ok": True, **_library_config_payload()})


def _library_config_payload():
    root = _library_root()
    default_root = os.path.abspath(_library_default_root())
    return {
        "root": root,
        "default_root": default_root,
        "is_default": _library_norm(root) == _library_norm(default_root),
        "exists": os.path.isdir(root),
    }


@app.get("/api/library/path-info")
def api_library_path_info():
    try:
        info = _library_path_info(request.args.get("path", ""))
        return jsonify({"ok": True, **info})
    except Exception as e:
        return _err("路径不合法：%s" % e)


@app.get("/api/library/list")
def api_library_list():
    root = _library_root()
    try:
        abs_dir = _library_abs(request.args.get("path", ""))
        if not os.path.exists(abs_dir):
            return _err("文件夹不存在")
        if not os.path.isdir(abs_dir):
            return _err("不是文件夹")
        os.makedirs(root, exist_ok=True)
    except Exception as e:
        return _err(str(e) or "路径不合法")
    rel_dir = _library_rel(root, abs_dir)
    try:
        entries = list(os.scandir(abs_dir))
    except Exception as e:
        return _err("无法读取文件夹：%s" % e)

    rec_idx = _library_record_index()
    folders = []
    files = []
    for entry in entries:
        try:
            if entry.name.startswith("."):
                continue
            if entry.is_dir(follow_symlinks=False):
                try:
                    child_count = sum(
                        1 for x in os.scandir(entry.path)
                        if x.is_file(follow_symlinks=False)
                        and os.path.splitext(x.name)[1].lower() in LIB_VIDEO_EXTS
                    )
                except Exception:
                    child_count = 0
                try:
                    mt = os.path.getmtime(entry.path)
                except Exception:
                    mt = 0
                folders.append({
                    "name": entry.name,
                    "rel": _library_rel(root, entry.path),
                    "video_count": child_count,
                    "mtime": time.strftime("%Y-%m-%d %H:%M", time.localtime(mt)) if mt else "",
                })
                continue
            ext = os.path.splitext(entry.name)[1].lower()
            if ext not in LIB_VIDEO_EXTS:
                continue
            try:
                st = entry.stat()
            except Exception:
                continue
            rel = _library_rel(root, entry.path)
            rec = rec_idx.get(_library_norm(entry.path)) or {}
            name = rec.get("avatar_name") or os.path.splitext(entry.name)[0]
            files.append({
                "id": "lib:" + rel,
                "path": rel,
                "abs_path": os.path.abspath(entry.path),
                "name": name,
                "file_name": entry.name,
                "url": _library_url(rel),
                "thumb_url": _library_thumb_url(rel),
                "size_mb": round(st.st_size / 1048576, 1),
                "mtime": time.strftime("%Y-%m-%d %H:%M", time.localtime(st.st_mtime)),
                "created_at": rec.get("created_at") or "",
                "duration": rec.get("est_seconds") or rec.get("duration") or 0,
                "ratio": rec.get("ratio") or "",
                "status": rec.get("status") or "done",
                "record_id": rec.get("id") or "",
            })
        except Exception:
            continue
    folders.sort(key=lambda x: x["name"].lower())
    files.sort(key=lambda x: (x.get("mtime") or "", x.get("file_name") or ""), reverse=True)

    crumbs = [{"name": os.path.basename(root.rstrip("\\/")) or root, "rel": ""}]
    if rel_dir:
        acc = []
        for seg in rel_dir.split("/"):
            acc.append(seg)
            crumbs.append({"name": seg, "rel": "/".join(acc)})
    return jsonify({
        "ok": True,
        "root": root,
        "default_root": os.path.abspath(_library_default_root()),
        "is_default": os.path.normcase(os.path.abspath(root)) == os.path.normcase(os.path.abspath(_library_default_root())),
        "path": rel_dir,
        "absolute": abs_dir,
        "breadcrumbs": crumbs,
        "folders": folders,
        "videos": files,
        "video_count": len(files),
        "folder_count": len(folders),
    })


def _library_thumb_cache(path):
    os.makedirs(LIB_THUMB_DIR, exist_ok=True)
    key = hashlib.sha1(_library_norm(path).encode("utf-8", "ignore")).hexdigest()[:20]
    return os.path.join(LIB_THUMB_DIR, key + ".jpg")


@app.get("/api/library/thumb")
def api_library_thumb():
    try:
        info = _library_path_info(request.args.get("path", ""))
    except Exception as e:
        return _err(str(e), 400)
    if not info["inside"] or not info["exists"] or info["is_dir"]:
        return _err("视频不存在", 404)
    out = _library_thumb_cache(info["abs"])
    if not os.path.exists(out):
        try:
            _make_thumb(info["abs"], out)
        except Exception:
            pass
    if not os.path.exists(out):
        return _err("缩略图生成失败", 404)
    return send_file(out, mimetype="image/jpeg", conditional=True)


@app.get("/api/library/file")
def api_library_file():
    try:
        info = _library_path_info(request.args.get("path", ""))
    except Exception as e:
        return _err(str(e), 400)
    if not info["inside"] or not info["exists"] or info["is_dir"]:
        return _err("视频不存在", 404)
    ext = os.path.splitext(info["abs"])[1].lower()
    mime = "video/mp4" if ext == ".mp4" else "application/octet-stream"
    return send_file(info["abs"], mimetype=mime, conditional=True)


@app.post("/api/library/mkdir")
def api_library_mkdir():
    data = request.get_json(silent=True) or {}
    try:
        base = _library_path_info(data.get("path", ""))
    except Exception as e:
        return _err("路径不合法：%s" % e, 400)
    if not base["inside"]:
        return _err("只能在视频库目录内新建文件夹", 403)
    if not base["exists"] or not base["is_dir"]:
        return _err("当前文件夹不存在", 404)
    name = str(data.get("name") or "").strip()
    if not name:
        return _err("请输入文件夹名称")
    if len(name) > 80:
        return _err("文件夹名称最多 80 个字符")
    if name in (".", "..") or any(ch in name for ch in '\\/:*?"<>|') or name[-1] in (".", " "):
        return _err("文件夹名称不能包含 \\ / : * ? \" < > |，也不能以点或空格结尾")
    target = os.path.join(base["abs"], name)
    if os.path.exists(target):
        return _err("同名文件夹已存在")
    try:
        os.makedirs(target, exist_ok=False)
    except FileExistsError:
        return _err("同名文件夹已存在")
    except Exception as e:
        return _err("新建文件夹失败：%s" % e, 500)
    return jsonify({
        "ok": True,
        "name": name,
        "path": _library_rel(_library_root(), target),
        "absolute": os.path.abspath(target),
    })


@app.post("/api/library/delete")
def api_library_delete():
    data = request.get_json(silent=True) or {}
    paths = [str(x) for x in (data.get("paths") or []) if str(x).strip()]
    if not paths:
        return _err("请选择要删除的视频")
    count = 0
    failed = 0
    for raw in paths:
        try:
            info = _library_path_info(raw)
            if not info["inside"] or not info["exists"] or info["is_dir"]:
                failed += 1
                continue
            p = info["abs"]
            try:
                if not _trash_path(p):
                    failed += 1
                    continue
            except Exception:
                failed += 1
                continue
            count += 1
            # 同步移除 videos.json 中指向该文件的记录
            try:
                vids = stores.get_videos()
                keep = []
                for v in vids:
                    rel = v.get("video_local") or v.get("video_url_remote", "").lstrip("/")
                    if rel:
                        vp = rel if os.path.isabs(rel) else os.path.join(BASE_DIR, rel)
                        if _library_norm(os.path.abspath(vp)) == _library_norm(p):
                            continue
                    keep.append(v)
                stores.save_videos(keep)
            except Exception:
                pass
            try:
                tc = _library_thumb_cache(p)
                if os.path.exists(tc):
                    os.remove(tc)
            except Exception:
                pass
        except Exception:
            failed += 1
    return jsonify({"ok": True, "count": count, "failed": failed})


@app.post("/api/library/open-folder")
def api_library_open_folder():
    data = request.get_json(silent=True) or {}
    try:
        info = _library_path_info(data.get("path", ""))
    except Exception as e:
        return _err(str(e), 400)
    p = info["abs"]
    if not os.path.exists(p):
        return _err("文件夹不存在", 404)
    try:
        if os.path.isdir(p):
            subprocess.Popen('explorer "%s"' % p, shell=True)
        else:
            subprocess.Popen('explorer /select,"%s"' % p, shell=True)
        return jsonify({"ok": True})
    except Exception:
        return _err("打开文件夹失败", 500)


@app.delete("/api/videos/<vid>")
def api_delete_video(vid):
    videos = stores.get_videos()
    target = next((v for v in videos if v["id"] == vid), None)
    if not target:
        return _err("视频不存在", 404)
    rest = [v for v in videos if v["id"] != vid]
    stores.save_videos(rest)
    p = _video_abs_path(target)
    if p:
        _trash_path(p)
    for key in ("audio_local", "thumb"):
        rel = target.get(key)
        if rel:
            path = rel if os.path.isabs(rel) else os.path.join(BASE_DIR, rel)
            _trash_path(path)
    return jsonify({"ok": True})


@app.post("/api/videos/delete")
def api_delete_videos_batch():
    """批量删除视频：列表记录移除，本地文件移入回收站。"""
    data = request.get_json(silent=True) or {}
    ids = [str(x) for x in (data.get("ids") or []) if str(x).strip()]
    if not ids:
        return _err("请选择要删除的视频")
    videos = stores.get_videos()
    targets = [v for v in videos if v.get("id") in set(ids)]
    if not targets:
        return _err("视频不存在", 404)
    keep = [v for v in videos if v.get("id") not in set(ids)]
    stores.save_videos(keep)
    failed = 0
    for v in targets:
        p = _video_abs_path(v)
        if p and not _trash_path(p):
            failed += 1
        for key in ("audio_local", "thumb"):
            rel = v.get(key)
            if rel:
                path = rel if os.path.isabs(rel) else os.path.join(BASE_DIR, rel)
                if not _trash_path(path):
                    failed += 1
    return jsonify({"ok": True, "count": len(targets), "failed": failed})


@app.post("/api/videos/<vid>/open-folder")
def api_video_open_folder(vid):
    videos = stores.get_videos()
    target = next((v for v in videos if v["id"] == vid), None)
    if not target:
        return _err("视频不存在", 404)
    rel = target.get("video_local") or ""
    if not rel:
        return _err("视频文件不存在", 404)
    path = _video_abs_path(target)
    if not os.path.exists(path):
        return _err("视频文件不存在", 404)
    try:
        # explorer /select 打开文件夹并定位选中该视频文件（shell 形式兼容含空格中文路径）
        subprocess.Popen('explorer /select,"%s"' % path, shell=True)
        return jsonify({"ok": True})
    except Exception as e:
        return _err("打开文件夹失败", 500)


# ================= 混剪 =================
@app.get("/api/mix/covers")
def api_mix_covers():
    covers = []
    presets = {}
    preset_path = os.path.join(mixmod.MIX_COVER_DIR, "presets.json")
    if os.path.exists(preset_path):
        try:
            with open(preset_path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            if isinstance(data, dict):
                presets = data
            else:
                presets = {p.get("file"): p.get("title", "") for p in data}
        except Exception:
            presets = {}
    d = mixmod.MIX_COVER_DIR
    if os.path.isdir(d):
        def _scan(sub, prefix):
            base = os.path.join(d, sub) if sub else d
            for name in sorted(os.listdir(base)):
                full = os.path.join(base, name)
                if os.path.isdir(full):
                    continue
                if not name.lower().endswith((".jpg", ".jpeg", ".png", ".webp")):
                    continue
                rel = "static/covers/" + (sub + "/" if sub else "") + name
                prev = "static/covers/previews/" + prefix + os.path.splitext(name)[0] + ".jpg"
                if not os.path.exists(os.path.join(BASE_DIR, prev)):
                    prev = ""
                covers.append({"file": rel, "name": prefix + os.path.splitext(name)[0],
                               "preset_title": presets.get(prefix + name) or presets.get(rel, ""),
                               "preview": prev,
                               "ratio": "16:9" if sub == "h" else "9:16"})
        _scan("", "")
        _scan("h", "h_")
    return jsonify({"ok": True, "covers": covers})


# ---- 分层封面模板：底图 + 文字/标签/装饰层，前端可逐层编辑 ----
LAYERED_COVER_DIR = os.path.join(mixmod.MIX_COVER_DIR, "layered")


def _load_layered_covers():
    path = os.path.join(LAYERED_COVER_DIR, "templates.json")
    try:
        if os.path.exists(path):
            with open(path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            return data if isinstance(data, list) else []
    except Exception:
        pass
    return []


@app.get("/api/mix/layered-covers")
def api_mix_layered_covers():
    """分层模板列表：每个模板带完整图层配置，点选后可改字/移动/删除。"""
    items = _load_layered_covers()
    return jsonify({"ok": True, "covers": items, "total": len(items)})


@app.get("/api/mix/backgrounds")
def api_mix_backgrounds():
    """干净底图库：换底图保留文字/标签/装饰层。"""
    path = os.path.join(LAYERED_COVER_DIR, "backgrounds.json")
    items = []
    try:
        if os.path.exists(path):
            with open(path, "r", encoding="utf-8") as fh:
                items = json.load(fh) or []
    except Exception:
        items = []
    return jsonify({"ok": True, "backgrounds": items, "total": len(items)})


# ---- 我的常用封面（自定义模板）：保存当前封面设计，随时套用 ----
CUSTOM_COVER_FILE = os.path.join(BASE_DIR, "data", "cover_templates.json")
CUSTOM_COVER_DIR = os.path.join(mixmod.MIX_COVER_DIR, "custom")


def _load_custom_covers():
    try:
        if os.path.exists(CUSTOM_COVER_FILE):
            with open(CUSTOM_COVER_FILE, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            return data if isinstance(data, list) else []
    except Exception:
        pass
    return []


def _save_custom_covers(items):
    os.makedirs(os.path.dirname(CUSTOM_COVER_FILE), exist_ok=True)
    with open(CUSTOM_COVER_FILE, "w", encoding="utf-8") as fh:
        json.dump(items, fh, ensure_ascii=False, indent=1)


_LAST_RENDER_ERR = [""]


def _cover_src(data):
    """解析封面底图（优先级：视频帧 > 自定义底图 > 模板图）。
    返回 (abs_path, kind)，kind ∈ {"frame", "bg", "template", ""}；找不到返回 (None, "")。"""
    template = (data.get("template") or "").strip()
    bg = (data.get("bg") or "").strip()
    video = (data.get("video") or "").strip()
    if video:
        v = video if os.path.isabs(video) else os.path.join(BASE_DIR, video.lstrip("/").replace("\\", "/"))
        if os.path.exists(v):
            try:
                frame_t = float(data.get("frame_t") or 0)
            except Exception:
                frame_t = 0.0
            try:
                png = mixmod.frame_cache(v, frame_t)
            except Exception:
                png = ""
            # frame_cache 失败返回空串（不是 None），必须显式判空，否则会把 "" 当底图往下传
            if png and os.path.exists(png):
                return png, "frame"
    if bg:
        cand = bg if os.path.isabs(bg) else os.path.join(BASE_DIR, bg.lstrip("/").replace("\\", "/"))
        if os.path.isfile(cand):
            return cand, "bg"
    if template or data.get("template_id"):
        tid = (data.get("template_id") or "").strip()
        if not tid:
            t = template.replace("\\", "/")
            if t.startswith("static/covers/"):
                rel = t[len("static/covers/"):]
                tid = ("h_" + os.path.splitext(rel[2:])[0]) if rel.startswith("h/") else os.path.splitext(rel)[0]
            else:
                tid = os.path.splitext(os.path.basename(t))[0]
        cands = []
        if tid.startswith("h_"):
            cands += [os.path.join(mixmod.MIX_COVER_DIR, "h", tid[2:] + ext)
                      for ext in (".jpg", ".jpeg", ".png", ".webp")]
        cands += [os.path.join(mixmod.MIX_COVER_DIR, tid + ext)
                  for ext in (".jpg", ".jpeg", ".png", ".webp")]
        cands += [os.path.join(mixmod.MIX_COVER_DIR, os.path.basename(template or ""))]
        for cand in cands:
            if os.path.isfile(cand):
                return cand, "template"
    return None, ""


def _render_cover_design(data, out_path):
    """按封面设计参数渲染成品图（底图优先级：视频帧 > 自定义底图 > 模板图）"""
    title = (data.get("title") or "").strip()
    src, _kind = _cover_src(data)
    if not src:
        _LAST_RENDER_ERR[0] = "未解析到可用底图"
        return None
    ratio = (data.get("ratio") or "").strip()
    size = (1920, 1080) if ratio == "16:9" else ((1080, 1080) if ratio == "1:1" else (1080, 1440))
    layers = data.get("layers") or []
    errs = []
    if isinstance(layers, list) and layers:
        try:
            from core import cover_layers
            cover_layers.render_cover_layers(src, out_path, layers, ratio=ratio, bg_opts=data.get("bg_opts"))
            _LAST_RENDER_ERR[0] = ""
            return out_path
        except Exception as e:
            errs.append("图层渲染失败：%s: %s" % (type(e).__name__, e))
    try:
        from core import cover_styles
        cover_styles.render_cover(src, title, out_path, template_id=(data.get("template_id") or "").strip() or None,
                                  subtitle=(data.get("subtitle") or "").strip(),
                                  subtitle2=(data.get("subtitle2") or "").strip(),
                                  stickers=data.get("stickers") or None,
                                  size=size,
                                  text_opts=data.get("text_opts") or None)
    except Exception as e:
        errs.append("模板合成失败：%s: %s" % (type(e).__name__, e))
        try:
            import shutil as _sh
            _sh.copyfile(src, out_path)
        except Exception as e2:
            errs.append("底图复制失败：%s: %s" % (type(e2).__name__, e2))
            _LAST_RENDER_ERR[0] = "；".join(errs)
            return None
    _LAST_RENDER_ERR[0] = ""
    return out_path


@app.get("/api/mix/custom-covers")
def api_mix_custom_covers():
    """我的常用封面列表（保存过的自定义模板）"""
    return jsonify({"ok": True, "covers": _load_custom_covers()})


@app.post("/api/mix/cover-template-save")
def api_mix_cover_template_save():
    """把当前封面设计保存为自定义模板：生成预览图 + 记录全部设计参数"""
    data = request.get_json(silent=True) or {}
    if not ((data.get("template") or "").strip() or (data.get("bg") or "").strip()
            or (data.get("video") or "").strip()):
        return jsonify({"ok": False, "error": "请先选择模板、上传底图或选帧后再保存"}), 400
    os.makedirs(CUSTOM_COVER_DIR, exist_ok=True)
    cid = "c_" + time.strftime("%Y%m%d%H%M%S") + "_" + str(random.randint(100, 999))
    out = os.path.join(CUSTOM_COVER_DIR, cid + ".png")
    src, src_kind = _cover_src(data)
    if not src:
        return jsonify({"ok": False,
                        "error": "没取到封面底图：请先在右侧点选一帧画面，或上传一张底图，再保存"}), 400
    if src_kind == "frame":
        # 选帧当底图时把帧固化成模板自带底图，套用时不再依赖原视频与抽帧缓存
        try:
            import shutil as _sh
            stable = os.path.join(CUSTOM_COVER_DIR, cid + "_bg.png")
            _sh.copyfile(src, stable)
            data["bg"] = "static/covers/custom/" + cid + "_bg.png"
        except Exception:
            pass
    if not _render_cover_design(data, out):
        detail = _LAST_RENDER_ERR[0]
        msg = "封面渲染失败，请检查底图/模板"
        if detail:
            msg += "（" + detail[:160] + "）"
        return jsonify({"ok": False, "error": msg, "detail": detail}), 500
    items = _load_custom_covers()
    name = (data.get("title") or "").strip()[:20] or ("我的封面 " + str(len(items) + 1))
    item = {
        "id": cid,
        "name": name,
        "ratio": data.get("ratio") or "16:9",
        "template": (data.get("template") or "").strip(),
        "template_id": (data.get("template_id") or "").strip(),
        "bg": (data.get("bg") or "").strip(),
        "video": (data.get("video") or "").strip(),
        "frame_t": data.get("frame_t"),
        "title": (data.get("title") or "").strip(),
        "subtitle": (data.get("subtitle") or "").strip(),
        "subtitle2": (data.get("subtitle2") or "").strip(),
        "stickers": data.get("stickers") or [],
        "text_opts": data.get("text_opts") or {},
        "layers": data.get("layers") or [],
        "bg_opts": data.get("bg_opts") or {},
        "preview": "static/covers/custom/" + cid + ".png",
        "created": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    items.insert(0, item)
    items = items[:80]
    _save_custom_covers(items)
    return jsonify({"ok": True, "item": item, "total": len(items)})


@app.post("/api/mix/cover-template-del")
def api_mix_cover_template_del():
    """删除一条常用封面"""
    data = request.get_json(silent=True) or {}
    cid = (data.get("id") or "").strip()
    items = _load_custom_covers()
    keep = [x for x in items if x.get("id") != cid]
    if len(keep) == len(items):
        return jsonify({"ok": False, "error": "未找到该封面"}), 404
    _save_custom_covers(keep)
    try:
        for p in (os.path.join(CUSTOM_COVER_DIR, cid + ".png"),
                  os.path.join(CUSTOM_COVER_DIR, cid + "_bg.png")):
            if os.path.exists(p):
                os.remove(p)
    except Exception:
        pass
    return jsonify({"ok": True, "total": len(keep)})


@app.get("/api/mix/bgm")
def api_mix_bgm():
    """背景音乐曲库：扫描 static/bgm/（支持分类子目录，用户可自行放歌扩展）"""
    items = []
    style_labels = {
        "知识沉稳": "大气沉稳",
        "轻快vlog": "烟火轻快",
        "古风禅意": "国风禅意",
        "治愈钢琴": "治愈纪实",
        "氛围感": "氛围情绪",
        "卡点": "节奏卡点",
        "示例曲": "示例曲",
    }
    d = os.path.join(BASE_DIR, "static", "bgm")
    exts = (".mp3", ".wav", ".m4a", ".ogg", ".flac", ".aac")
    if os.path.isdir(d):
        for entry in sorted(os.listdir(d)):
            full = os.path.join(d, entry)
            if os.path.isdir(full):
                style = style_labels.get(entry, entry)
                for name in sorted(os.listdir(full)):
                    if name.lower().endswith(exts):
                        stem = os.path.splitext(name)[0]
                        items.append({"file": "static/bgm/" + entry + "/" + name,
                                      "name": f"{stem} - {style}", "cat": style,
                                      "style": style})
            elif entry.lower().endswith(exts):
                stem = os.path.splitext(entry)[0]
                items.append({"file": "static/bgm/" + entry,
                              "name": f"{stem} - 默认", "cat": "默认", "style": "默认"})
    order = ["大气沉稳", "烟火轻快", "国风禅意", "治愈纪实", "氛围情绪", "节奏卡点", "示例曲", "默认"]
    items.sort(key=lambda x: (order.index(x["style"]) if x["style"] in order else len(order), x["name"]))
    return jsonify({"ok": True, "bgm": items})


@app.post("/api/mix/bgm/pick")
def api_mix_bgm_pick():
    """智能配乐：按「行业」在内置曲库里加权随机抽一首（自动避开最近 5 首）"""
    data = request.get_json(silent=True) or {}
    try:
        r = bgmmod.pick(data.get("industry") or "", data.get("style") or "", data.get("avoid") or [])
        return jsonify(dict(ok=True, **r))
    except Exception as e:
        return jsonify({"ok": False, "message": str(e)})


@app.post("/api/mix/cover-render")
def api_mix_cover_render():
    """封面预览：mode=bg → 只返回纯底图稳定 URL（不合成、不重抽帧，文字层由前端 overlay 实时编辑）；
    默认 → 合成成品图（模板文字+贴纸落图，帧底图走缓存不再重复抽帧）。"""
    try:
        from core import cover_styles
    except Exception:
        cover_styles = None
    data = request.get_json(silent=True) or {}
    template = (data.get("template") or "").strip()
    title = (data.get("title") or "").strip()
    subtitle = (data.get("subtitle") or "").strip()
    subtitle2 = (data.get("subtitle2") or "").strip()
    stickers = data.get("stickers") or []  # [{char,x,y,size,color,shadow}]
    bg = (data.get("bg") or "").strip()  # 自定义底图相对路径（可选）
    video = (data.get("video") or "").strip()  # 视频选帧底图（绝对路径或相对）
    frame_t = data.get("frame_t")
    bg_mode = data.get("mode") == "bg"
    duration = None
    # 底图解析优先级：视频帧 > 自定义底图 > 模板图
    src = None
    if video:
        v = video if os.path.isabs(video) else os.path.join(BASE_DIR, video.lstrip("/").replace("\\", "/"))
        if os.path.exists(v):
            duration = mixmod.probe_duration(v)
            if frame_t is None:
                frame_t = 0
            frame_png = mixmod.frame_cache(v, float(frame_t))
            if frame_png:
                src = frame_png
    if src is None and bg:
        cand = bg if os.path.isabs(bg) else os.path.join(BASE_DIR, bg.lstrip("/").replace("\\", "/"))
        if os.path.exists(cand):
            src = cand
    if src is None and template:
        tid = template
        if tid.startswith("h_"):
            cand = os.path.join(mixmod.MIX_COVER_DIR, "h", tid[2:] + ".jpg")
        else:
            cand = os.path.join(mixmod.MIX_COVER_DIR, tid + ".jpg")
        if not os.path.exists(cand):
            cand = os.path.join(mixmod.MIX_COVER_DIR, os.path.basename(template))
        if os.path.exists(cand):
            src = cand
    if src is None:
        return jsonify({"ok": False, "error": "未找到底图（模板或自定义底图）"}), 400
    # 纯底图模式：返回稳定 URL（帧缓存名按视频+时间哈希，同一背景 URL 不变 → 前端不重载）
    if bg_mode:
        rel = os.path.relpath(src, BASE_DIR).replace("\\", "/")
        if not rel.startswith("static/"):
            # 非 static 内文件（如外部上传底图）：稳定副本到 tmp_covers，保证 URL 可访问
            os.makedirs(os.path.join(BASE_DIR, "static", "tmp_covers"), exist_ok=True)
            stable = os.path.join(BASE_DIR, "static", "tmp_covers", os.path.basename(src))
            try:
                if os.path.abspath(stable) != os.path.abspath(src) and os.path.exists(src) and not os.path.exists(stable):
                    import shutil as _sh
                    _sh.copyfile(src, stable)
                src = stable if os.path.exists(stable) else src
                rel = os.path.relpath(src, BASE_DIR).replace("\\", "/")
            except Exception:
                pass
        ret = {"ok": True, "url": "/" + rel}
        if duration is not None:
            ret["duration"] = round(duration, 1)
        return jsonify(ret)
    try:
        os.makedirs(os.path.join(BASE_DIR, "static", "tmp_covers"), exist_ok=True)
        out = os.path.join(BASE_DIR, "static", "tmp_covers",
                           f"prev_{int(time.time()*1000)}.png")
        if cover_styles is None:
            mixmod.make_cover(src, title, out)
        elif template == "direct":
            import shutil
            shutil.copyfile(src, out)
        elif data.get("layers"):
            from core import cover_layers
            cover_layers.render_cover_layers(src, out, data.get("layers") or [],
                                             ratio=(data.get("ratio") or "9:16"),
                                             bg_opts=data.get("bg_opts"))
        else:
            cover_styles.render_cover(src, title, out, template_id=template or None,
                                      subtitle=subtitle, subtitle2=subtitle2,
                                      stickers=stickers or None,
                                      text_opts=data.get("text_opts") or None)
        rel = "static/tmp_covers/" + os.path.basename(out)
        ret = {"ok": True, "url": "/" + rel}
        if duration is not None:
            ret["duration"] = round(duration, 1)
        return jsonify(ret)
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500


@app.post("/api/mix/cover-frames")
def api_mix_cover_frames():
    """B 站式选帧：视频 → 时长 + N 帧缩略图横条（时间轴帧预览）"""
    data = request.get_json(silent=True) or {}
    video = (data.get("video") or "").strip()
    if not video:
        return jsonify({"ok": False, "error": "缺少视频路径"}), 400
    v = video if os.path.isabs(video) else os.path.join(BASE_DIR, video.lstrip("/").replace("\\", "/"))
    if not os.path.exists(v):
        return jsonify({"ok": False, "error": "视频不存在"}), 400
    duration = mixmod.probe_duration(v)
    if not duration or duration <= 0:
        return jsonify({"ok": False, "error": "无法识别视频时长", "duration": 0}), 400
    n = max(2, min(16, int(data.get("n") or 12)))
    # 帧缓存：同一视频同一时间点只抽一次（哈希命名稳定 URL）→ 二次请求零子进程零弹窗
    times = [duration * i / (n - 1) for i in range(n)]
    frames = []
    for t in times:
        p = mixmod.frame_cache(v, t, width=320, dur=duration)
        if not p:
            continue
        rel = "static/mix_tmp/frame_cache/" + os.path.basename(p)
        frames.append({"t": round(t, 2), "url": "/" + rel})
    return jsonify({"ok": True, "duration": round(duration, 1), "frames": frames})


@app.post("/api/mix/cover-frame")
def api_mix_cover_frame():
    """选帧框大图：提取视频指定时刻的原帧（不套模板）"""
    data = request.get_json(silent=True) or {}
    video = (data.get("video") or "").strip()
    if not video:
        return jsonify({"ok": False, "error": "缺少视频路径"}), 400
    v = video if os.path.isabs(video) else os.path.join(BASE_DIR, video.lstrip("/").replace("\\", "/"))
    if not os.path.exists(v):
        return jsonify({"ok": False, "error": "视频不存在"}), 400
    t = 0.0
    try:
        t = float(data.get("t") or 0)
    except Exception:
        t = 0.0
    os.makedirs(os.path.join(BASE_DIR, "static", "tmp_covers"), exist_ok=True)
    png = mixmod.frame_cache(v, t)
    if not png:
        return jsonify({"ok": False, "error": "抽帧失败"}), 500
    return jsonify({"ok": True, "url": "/static/mix_tmp/frame_cache/" + os.path.basename(png)})


@app.post("/api/mix/cover-candidates")
def api_mix_cover_candidates():
    """列出封面选帧候选视频（第一段素材文件夹）：返回目录下视频文件名+时长"""
    data = request.get_json(silent=True) or {}
    d = (data.get("dir") or "").strip()
    if not d or not os.path.isdir(d):
        return jsonify({"ok": False, "error": "请先选择素材文件夹"}), 400
    exts = {".mp4", ".mov", ".avi", ".mkv", ".webm", ".m4v", ".flv", ".wmv"}
    videos = []
    for name in sorted(os.listdir(d)):
        if os.path.splitext(name)[1].lower() in exts and os.path.isfile(os.path.join(d, name)):
            p = os.path.join(d, name)
            try:
                dur = mixmod.probe_duration(p)
            except Exception:
                dur = 0
            videos.append({"name": name, "path": p, "duration": round(dur, 1)})
    return jsonify({"ok": True, "videos": videos})


@app.post("/api/mix/audio-duration")
def api_mix_audio_duration():
    """探测已上传音频时长（秒），用于前端差值提醒"""
    data = request.get_json(silent=True) or {}
    rel = (data.get("rel") or "").strip()
    if not rel:
        return jsonify({"ok": False, "message": "缺少音频文件。"})
    path = os.path.join(BASE_DIR, rel)
    if not os.path.exists(path):
        return jsonify({"ok": False, "message": "音频文件不存在。"})
    sec = mixmod.probe_duration(path)
    if not sec:
        return jsonify({"ok": False, "message": "无法读取音频时长。"})
    return jsonify({"ok": True, "duration": round(sec, 1), "seconds": int(round(sec))})


@app.post("/api/mix/upload-cover")
def api_mix_upload_cover():
    """用户上传自定义封面底图，保持原图比例不裁切"""
    f = request.files.get("file")
    if not f:
        return _err("请选择封面图片。")
    raw = f.read()
    if len(raw) > 20 * 1024 * 1024:
        return _err("封面图片不能超过 20MB。")
    ext = (f.filename or "").rsplit(".", 1)[-1].lower()
    if ext not in ("jpg", "jpeg", "png", "webp", "bmp"):
        return _err("仅支持 jpg / png / webp 图片。")
    aid = stores.new_id()
    rel = f"static/covers/uploads/{aid}.{ext}"
    dest = os.path.join(BASE_DIR, rel)
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    with open(dest, "wb") as fh:
        fh.write(raw)
    return jsonify({"ok": True, "rel": rel, "url": "/" + rel})


@app.post("/api/text/extract")
def api_text_extract():
    """爆款视频链接 → 文案（抖音/小红书/B站；视频号直接提示不支持）"""
    data = request.get_json(silent=True) or {}
    url = (data.get("url") or "").strip()
    if not url:
        return _err("请粘贴视频链接。")
    if len(url) > 500:
        return _err("链接过长，请直接粘贴视频页地址。")
    c = _cfg()
    if not c.get("admin_mode"):
        return jsonify({"ok": False, "need_open": True,
                        "message": "「爆款链接改写」涉及云端算力（视频语音转文字 + AI 改写），需联系客服开通后使用。客服微信：dajing182"})
    try:
        return jsonify(viralmod.extract(c, url))
    except viralmod.ViralError as e:
        return jsonify({"ok": False, "message": str(e)})
    except Exception as e:
        return jsonify({"ok": False, "message": "解析失败：%s" % e})


@app.post("/api/text/rewrite")
def api_text_rewrite():
    """原文 → 改写稿（含 8 字连续片段重合自检，超阈值自动二次改写）"""
    data = request.get_json(silent=True) or {}
    text = (data.get("text") or "").strip()
    if not text:
        return _err("没有可改写的原文。")
    c = _cfg()
    if not c.get("admin_mode"):
        return jsonify({"ok": False, "need_open": True,
                        "message": "「爆款链接改写」涉及云端算力（视频语音转文字 + AI 改写），需联系客服开通后使用。客服微信：dajing182"})
    try:
        res = viralmod.rewrite(
            c, text,
            strength=(data.get("strength") or "normal"),
            industry=(data.get("industry") or "")[:12],
            platform=(data.get("platform") or "")[:12],
            title=(data.get("title") or "")[:60],
        )
        return jsonify(res)
    except viralmod.ViralError as e:
        return jsonify({"ok": False, "message": str(e)})
    except Exception as e:
        return jsonify({"ok": False, "message": "改写失败：%s" % e})


@app.post("/api/mix/generate")
def api_mix_generate():
    data = request.get_json(silent=True) or {}
    mode = data.get("mode") or "lazy"
    if mode not in ("lazy", "pro"):
        mode = "lazy"
    audio_mode = data.get("audio_mode") or "tts"
    if audio_mode not in ("tts", "audio"):
        audio_mode = "tts"
    text = (data.get("text") or "").strip()
    audio_rel = (data.get("audio_rel") or "").strip()
    ratio = data.get("ratio") or "16:9"
    if ratio not in ("16:9", "9:16"):
        ratio = "16:9"
    resolution = mixmod.normalize_resolution(data.get("resolution"))
    if audio_mode == "audio":
        if not audio_rel or not os.path.exists(os.path.join(BASE_DIR, audio_rel)):
            return _err("请上传音频文件。")
        est_sec = max(1, int(round(mixmod.probe_duration(os.path.join(BASE_DIR, audio_rel)) or 1)))
    else:
        if not text:
            return _err("请输入混剪文案。")
        if len(text) > 2000:
            return _err("文案过长（最多 2000 字）。")
        est_sec = max(1, min(120, round(len(text) / 4.5)))
    c = _cfg()
    # 本次成片保存位置：默认=视频库根目录；落在库内（含子文件夹）才进入视频库
    try:
        os.makedirs(_library_root(), exist_ok=True)
        save_info = _library_path_info((data.get("save_dir") or "").strip())
        if not save_info["exists"] or not save_info["is_dir"]:
            return _err("保存位置不存在，请重新选择文件夹。")
        save_dir = save_info["abs"]
        in_library = bool(save_info["inside"])
    except Exception as e:
        return _err("保存位置不合法：%s" % e)
    # 授权校验（90 天试用不限时长；到期后暂停创建混剪任务）
    ok, lic_code, lic_msg, lic_state = license_mod.can_generate(c, est_sec)
    if not ok:
        return jsonify({"ok": False, "code": lic_code, "message": lic_msg, "license": lic_state})
    # 生成数量：只允许整数 1~100（非法回退 1）
    try:
        count = max(1, min(100, int(data.get("count") or 1)))
    except (TypeError, ValueError):
        count = 1
    # 批量标题：最多 30 字（超出截断）；每条视频标题 = 标题=日期_编号（默认规则，非选项）
    title = (data.get("title") or "").strip().replace("＝", "=").split("=", 1)[0].strip()[:30]
    voice = (data.get("voice") or "").strip() or c.get("tts_voice")
    try:
        head_seconds = max(0, min(60, round(float(data.get("head_seconds") or 0))))
    except (TypeError, ValueError):
        head_seconds = 0
    # 懒人混剪每段时长：最小 1 秒（不允许 0），最大 30 秒，默认 3 秒
    try:
        _seg_lo = max(1.0, min(60.0, round(float(data.get("tail_seg_min") or 3), 2)))
    except (TypeError, ValueError):
        _seg_lo = 3.0
    mix_params = {
        "text": text,
        "voice": voice,
        "ratio": ratio,
        "resolution": resolution,
        "cover_src": data.get("cover_src") or "",
        "cover_title": (data.get("cover_title") or "").strip(),
        "cover_style": data.get("cover_style") or "",
        "cover_subtitle": (data.get("cover_subtitle") or "").strip(),
        "cover_subtitle2": (data.get("cover_subtitle2") or "").strip(),
        "cover_stickers": data.get("cover_stickers") or [],
        "cover_text_opts": data.get("cover_text_opts") or None,
        "cover_layers": data.get("cover_layers") or [],
        "cover_bg_opts": data.get("cover_bg_opts") or {},
        "cover_video": (data.get("cover_video") or "").strip(),
        "cover_frame_t": data.get("cover_frame_t"),
        "cover_random": bool(data.get("cover_random", False)),
        # 标题挂载：head=只在成片开头 2 秒烧录；all=全程固定烧录（懒人封面两个模板）
        "title_overlay": (data.get("title_overlay") or "").strip().lower(),
        "subtitle": bool(data.get("subtitle", False)),
        "subtitle_style": data.get("subtitle_style") or {},
        "subtitle_industry": (data.get("subtitle_industry") or c.get("subtitle_industry") or "general").strip(),
        # 默认屏蔽素材原声；只有用户取消勾选时才保留
        "keep_original_audio": bool(data.get("keep_original_audio",
                                             not bool(data.get("mute_original", True)))),
        "head_type": data.get("head_type") or "random",
        "head_dir": (data.get("head_dir") or "").strip(),
        "head_video": (data.get("head_video") or "").strip(),
        "head_seconds": head_seconds,
        "tail_dir": (data.get("tail_dir") or "").strip(),
        # 懒人混剪：多段拼接常开；每段时长默认 3 秒，自定义上限 30 秒
        "tail_multi": True,
        "tail_seg_min": _seg_lo,
        "tail_seg_max": max(_seg_lo, min(60.0, float(data.get("tail_seg_max") or _seg_lo))),
        "tail_seg_count": data.get("tail_seg_count"),
        "tail_mirror": bool(data.get("tail_mirror", False)),
        "tail_zoom": bool(data.get("tail_zoom", False)),
        "groups": data.get("groups") or [],
        # 高级混剪：第 2 段起画面调整
        "pro_tail_mirror": bool(data.get("pro_tail_mirror", False)),
        "pro_tail_zoom": bool(data.get("pro_tail_zoom", False)),
        # 背景音乐：auto=按行业+风格随机匹配（bgm_file 留空时出片时逐条抽）；custom=指定曲目
        "bgm_enabled": bool(data.get("bgm_enabled", False)),
        "bgm_mode": "custom" if (data.get("bgm_mode") == "custom") else "auto",
        "bgm_lock": bool(data.get("bgm_lock", False)),
        "bgm_industry": (data.get("bgm_industry") or "").strip(),
        "bgm_style": (data.get("bgm_style") or "").strip(),
        "bgm_file": (data.get("bgm_file") or "").strip() if (data.get("bgm_file") or "").strip().startswith("static/bgm/") else "",
        "bgm_volume": max(0, min(100, int(data.get("bgm_volume") or 20))),
    }
    recs = []
    batch_date = time.strftime("%Y%m%d")
    for i in range(count):
        vid = stores.new_id()
        rec = {
            "id": vid,
            "type": "mix",
            "kind": mode,
            "avatar_name": (title + "=" + batch_date + "_" + str(i + 1)) if title else ("混剪视频=" + batch_date + "_" + str(i + 1)),
            "audio_mode": audio_mode,
            "text": text or "（使用上传音频驱动）",
            "voice": voice,
            "audio_rel": audio_rel,
            "ratio": ratio,
            "resolution": resolution,
            "mix_params": dict(mix_params),
            "video_local": "",
            "video_url_remote": "",
            "cover_file": "",
            "thumb": "",
            "subtitle_file": "",
            "status": "queued",
            "stage": "排队中…",
            "error": "",
            "est_seconds": est_sec,
            "save_dir": save_dir,
            "in_library": in_library,
            "library_rel": _library_rel(save_info["root"], save_dir) if in_library else "",
            "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        }
        stores.save_video(rec)
        recs.append(rec)
    # 批量串行：同一时间只执行一组混剪，避免并发导致资源占用与宕机
    threading.Thread(target=_mix_batch_worker, args=(recs,), daemon=True).start()
    return jsonify({"ok": True, "ids": [r["id"] for r in recs], "count": count, "est_seconds": est_sec, "in_library": in_library, "save_dir": save_dir, "library_rel": _library_rel(save_info["root"], save_dir) if in_library else ""})


# ================= 多平台发布 =================
PUB_MANAGER = get_publish_manager()
try:
    PUB_MANAGER.resume_schedules()
except Exception:
    pass


@app.get("/api/publish/platforms")
def api_publish_platforms():
    return jsonify({"ok": True, "platforms": [
        {"key": k, "name": v["name"], "title_limit": v["title_limit"],
         "tag_limit": v["tag_limit"], "beta": bool(v.get("beta"))}
        for k, v in PUB_PLATFORMS.items()
    ]})


@app.get("/api/publish/videos")
def api_publish_videos():
    """可发布的视频：视频库中已有成品文件的记录"""
    out = []
    for v in stores.get_videos():
        p = _video_abs_path(v)
        if not p or not os.path.exists(p):
            continue
        out.append({
            "id": v["id"],
            "name": v.get("avatar_name", "") or os.path.basename(p),
            "video_rel": p,
            "thumb": v.get("thumb") or "",
            "status": v.get("status", ""),
            "kind": v.get("kind", ""),
            "size_mb": round(os.path.getsize(p) / 1048576, 1),
        })
    # 与「视频库」一致：最新生成的排在前面
    def _sort_key(item):
        idx, v = item
        ts = str(v.get("created_at") or "")
        mtime = 0
        p = v.get("video_rel") or ""
        if p and os.path.exists(p):
            mtime = os.path.getmtime(p)
        return (ts, mtime, idx)
    out = [v for _, v in sorted(list(enumerate(out)), key=_sort_key, reverse=True)]
    return jsonify({"ok": True, "videos": out})


@app.get("/api/publish/common")
def api_publish_common():
    return jsonify({"ok": True, **PUB_MANAGER.get_common()})


@app.get("/api/publish/accounts")
def api_publish_accounts():
    platforms = request.args.get("platforms", "")
    refresh = request.args.get("refresh", "0") == "1"
    plist = [p for p in platforms.split(",") if p] if platforms else []
    if not plist or "all" in plist:
        plist = list(PUB_PLATFORMS.keys())
    return jsonify({"ok": True, "accounts": PUB_MANAGER.account_status(plist, refresh=refresh)})


_REAL_LOGIN_PLATFORMS = {"xhs", "douyin", "bilibili"}
_CDP_PORT = int(os.environ.get("DVR_CDP_PORT") or 9333)
_LOGIN_WINS = {}
_LOGIN_STATES = {}


def _login_platform_name(pk):
    return (PUB_PLATFORMS.get(pk) or {}).get("name") or pk


def _login_url_ok(pk, href):
    """真浏览器登录成功的判定：平台登录成功后 URL 会离开登录页。"""
    try:
        from urllib.parse import urlparse
        u = urlparse(href or "")
        host = (u.hostname or "").lower()
        path = (u.path or "/").lower()
    except Exception:
        return False
    if not host:
        return False
    if pk == "xhs":
        return "creator.xiaohongshu.com" in host and not path.startswith("/login")
    if pk == "douyin":
        return "creator.douyin.com" in host and ("creator-micro" in path or "creator-center" in path)
    if pk == "bilibili":
        return "passport.bilibili.com" not in host
    return False


def _login_win_geom():
    """把登录窗口放在软件弹窗的位置上（无边框、置顶，看起来就是弹窗里的浏览器）。"""
    try:
        import webview
        mw = webview.windows[0]
        mw_w = int(getattr(mw, "width", 1280) or 1280)
        mw_h = int(getattr(mw, "height", 860) or 860)
        w = min(1200, max(700, mw_w + 20))
        h = min(620, max(460, mw_h - 250))
        x = int(getattr(mw, "x", 0) or 0) + max(0, int((mw_w - w) / 2))
        y = int(getattr(mw, "y", 0) or 0) + 60
        # 保证窗口完整落在屏幕工作区内，避免标题/关闭按钮被挤出屏幕
        try:
            import ctypes
            from ctypes import wintypes
            rect = wintypes.RECT()
            ctypes.windll.user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(rect), 0)
            sw, sh = int(rect.right - rect.left), int(rect.bottom - rect.top)
            x = max(0, min(x, sw - w - 8))
            y = max(0, min(y, sh - h - 8))
        except Exception:
            pass
        return w, h, x, y
    except Exception:
        return 1000, 620, None, None


def _hide_login_taskbar(title):
    """无边框登录窗口不占任务栏（否则任务栏会多一个窗口按钮）。"""
    try:
        import ctypes
        hwnd = ctypes.windll.user32.FindWindowW(None, title)
        if not hwnd:
            return
        style = ctypes.windll.user32.GetWindowLongW(hwnd, -20)
        style = (style | 0x00000080) & ~0x00040000  # WS_EX_TOOLWINDOW
        ctypes.windll.user32.SetWindowLongW(hwnd, -20, int(style))
    except Exception:
        pass


def _close_login_win(pk):
    win = _LOGIN_WINS.pop(pk, None)
    if win is not None:
        try:
            win.destroy()
        except Exception:
            pass


_LOGIN_CLOSE_JS = """(() => {
  if (document.getElementById('__dvr_close')) return;
  const b = document.createElement('button');
  b.id = '__dvr_close';
  b.type = 'button';
  b.title = '关闭登录窗口';
  b.textContent = '×';
  b.style.cssText = 'position:fixed;top:8px;right:8px;width:54px;height:54px;border-radius:50%;'
    + 'border:2px solid rgba(255,255,255,.9);background:rgba(0,0,0,.62);color:#fff;font-size:30px;'
    + 'line-height:54px;text-align:center;cursor:pointer;z-index:2147483647;box-shadow:0 2px 10px rgba(0,0,0,.45);';
  b.onmouseenter = () => { b.style.background = 'rgba(220,38,38,.9)'; };
  b.onmouseleave = () => { b.style.background = 'rgba(0,0,0,.55)'; };
  b.onclick = () => {
    try { window.pywebview.api.close_login(); }
    catch (e) { try { window.close(); } catch (e2) {} }
  };
  (document.body || document.documentElement).appendChild(b);
})()"""


def _cookie_dicts(cookies):
    """pywebview 返回的 SimpleCookie 列表 → Playwright add_cookies 可用格式。"""
    from email.utils import parsedate_to_datetime
    out = []
    for c in cookies or []:
        try:
            items = list(c.items()) if hasattr(c, "items") else []
        except Exception:
            items = []
        for name, m in items:
            exp = -1
            try:
                raw = (m["expires"] or "").strip()
                if raw:
                    exp = int(parsedate_to_datetime(raw).timestamp())
            except Exception:
                exp = -1
            same = (m["samesite"] or "").strip().lower()
            same_map = {"lax": "Lax", "strict": "Strict", "none": "None"}
            d = {
                "name": name,
                "value": m.value,
                "domain": m["domain"] or "",
                "path": m["path"] or "/",
                "expires": exp,
                "httpOnly": str(m["httponly"]).lower() in ("true", "1"),
                "secure": str(m["secure"]).lower() in ("true", "1"),
            }
            if same in same_map:
                d["sameSite"] = same_map[same]
            if d["domain"]:
                out.append(d)
    return out


def _cdp_cookies(platform):
    """通过 WebView2 调试端口读取完整 Cookie（含 HttpOnly），返回 Playwright 可用格式。
    pywebview 的 get_cookies 只按当前 URL 取，登录态关键 Cookie 常常读不到。"""
    from playwright.sync_api import sync_playwright
    key = {"xhs": "xiaohongshu.com", "douyin": "douyin.com",
           "bilibili": "bilibili.com"}.get(platform, "")
    pw = sync_playwright().start()
    try:
        b = pw.chromium.connect_over_cdp(f"http://127.0.0.1:{_CDP_PORT}")
        out = []
        for ctx in b.contexts:
            for c in ctx.cookies():
                dom = (c.get("domain") or "").lstrip(".")
                if key and key not in dom:
                    continue
                out.append({
                    "name": c.get("name"), "value": c.get("value"),
                    "domain": c.get("domain"), "path": c.get("path") or "/",
                    "expires": int(c.get("expires") or -1),
                    "httpOnly": bool(c.get("httpOnly")),
                    "secure": bool(c.get("secure")),
                    "sameSite": c.get("sameSite") or "Lax",
                })
        return out
    finally:
        try:
            pw.stop()
        except Exception:
            pass


def _start_real_login(pk):
    """真·内嵌浏览器登录：直接开一个 WebView2 窗口加载平台登录页，用户就在页面里点/输入。"""
    try:
        import webview
        from core.publisher.manager import LOGIN_URLS
    except Exception as e:
        return {"ok": False, "message": f"{type(e).__name__}: {e}"}
    url = LOGIN_URLS.get(pk)
    if not url:
        return {"ok": False, "message": "该平台暂无登录页"}
    _close_login_win(pk)
    _LOGIN_STATES.pop(pk, None)
    try:
        PUB_MANAGER.kill_profile_edges(pk)
    except Exception:
        pass
    title = f"登录 - {_login_platform_name(pk)}"
    w, h, x, y = _login_win_geom()

    class _LoginApi:
        def close_login(self):
            """页面右上角关闭按钮点下来 → 关窗口（手动关闭必须一直可用）。"""
            _LOGIN_STATES[pk] = {"status": "cancelled"}
            _close_login_win(pk)
            return True

    win = webview.create_window(title, url, width=w, height=h, x=x, y=y,
                                frameless=True, on_top=True, background_color="#ffffff",
                                js_api=_LoginApi())
    _LOGIN_WINS[pk] = win
    _LOGIN_STATES[pk] = {"status": "opening"}
    try:
        win.events.shown += lambda: _hide_login_taskbar(title)
    except Exception:
        pass

    def _watch():
        while _LOGIN_WINS.get(pk) is win:
            try:
                href = win.evaluate_js("location.href")
            except Exception:
                break
            try:
                if pk in ("xhs", "douyin", "bilibili"):
                    # 系统 DPI 放大后页面会超出窗口：用页面缩放把整页缩回窗口内，登录面板完整可见
                    z = {"xhs": "0.57", "douyin": "0.46", "bilibili": "0.66"}.get(pk, "0.7")
                    z = os.environ.get("DVR_LOGIN_ZOOM") or z
                    win.evaluate_js("(() => { const d = document.documentElement; if (d.style.zoom !== '" + z + "') d.style.zoom = '" + z + "'; })()")
                    # 右上角常驻关闭按钮（无边框窗口，必须给用户手动关掉的入口）
                    try:
                        win.evaluate_js(_LOGIN_CLOSE_JS)
                    except Exception:
                        pass
            except Exception:
                break
            if href and _login_url_ok(pk, href):
                _LOGIN_STATES[pk] = {"status": "syncing"}
                # 窗口还活着时直接从 WebView2 CookieManager 取 cookie，再交给发布引擎复用
                count = 0
                try:
                    # 优先走 WebView2 调试端口取全量 Cookie（含 HttpOnly），失败再退回窗口接口
                    cks = []
                    try:
                        cks = _cdp_cookies(pk)
                    except Exception:
                        cks = []
                    if not cks:
                        cks = _cookie_dicts(win.get_cookies())
                    count = PUB_MANAGER.save_webview_cookies(pk, cks)
                except Exception as e:
                    _LOGIN_STATES[pk] = {"status": "sync_failed", "message": f"{type(e).__name__}: {e}"}
                    _LOGIN_WINS.pop(pk, None)
                    try:
                        win.destroy()
                    except Exception:
                        pass
                    return
                _LOGIN_WINS.pop(pk, None)
                try:
                    win.destroy()
                except Exception:
                    pass
                _LOGIN_STATES[pk] = {"status": "ok", "count": count}
                return
            time.sleep(1.2)
        if _LOGIN_STATES.get(pk, {}).get("status") == "opening":
            _LOGIN_STATES[pk] = {"status": "closed"}

    threading.Thread(target=_watch, daemon=True).start()
    return {"ok": True, "real": True, "title": title}


@app.post("/api/publish/login/start")
def api_publish_login_start():
    data = request.get_json(silent=True) or {}
    platform = (data.get("platform") or "").strip()
    if not platform:
        return _err("缺少平台")
    if DESKTOP_MODE and platform in _REAL_LOGIN_PLATFORMS:
        return jsonify(_start_real_login(platform))
    return jsonify(PUB_MANAGER.login_start(platform))


@app.get("/api/publish/login/state")
def api_publish_login_state():
    platform = (request.args.get("platform") or "").strip()
    return jsonify(_LOGIN_STATES.get(platform) or {"status": "idle"})


@app.get("/api/publish/login/screen")
def api_publish_login_screen():
    platform = (request.args.get("platform") or "").strip()
    res = PUB_MANAGER.login_screen(platform)
    return jsonify(res)


@app.post("/api/publish/login/click")
def api_publish_login_click():
    data = request.get_json(silent=True) or {}
    platform = (data.get("platform") or "").strip()
    try:
        x, y = float(data.get("x", 0)), float(data.get("y", 0))
    except Exception:
        return _err("坐标无效")
    return jsonify(PUB_MANAGER.login_click(platform, x, y))


@app.post("/api/publish/login/type")
def api_publish_login_type():
    """把手输的手机号/验证码送进登录页当前焦点输入框。"""
    data = request.get_json(silent=True) or {}
    platform = (data.get("platform") or "").strip()
    text = str(data.get("text") or "")
    if not platform:
        return _err("缺少平台")
    return jsonify(PUB_MANAGER.login_type(platform, text))


@app.post("/api/publish/login/keys")
def api_publish_login_keys():
    """把软件窗口里敲的字符/退格直接写进登录页输入框。"""
    data = request.get_json(silent=True) or {}
    platform = (data.get("platform") or "").strip()
    if not platform:
        return _err("缺少平台")
    return jsonify(PUB_MANAGER.login_keys(platform,
                                          text=data.get("text") or "",
                                          backspace=data.get("backspace") or 0))


@app.post("/api/publish/login/key")
def api_publish_login_key():
    """发送单个按键（回车/退格等）。"""
    data = request.get_json(silent=True) or {}
    platform = (data.get("platform") or "").strip()
    key = str(data.get("key") or "")
    if not platform or not key:
        return _err("参数不完整")
    return jsonify(PUB_MANAGER.login_key(platform, key))


@app.post("/api/publish/login/stop")
def api_publish_login_stop():
    data = request.get_json(silent=True) or {}
    platform = (data.get("platform") or "").strip()
    if platform in _LOGIN_WINS:
        _LOGIN_STATES[platform] = {"status": "cancelled"}
        _close_login_win(platform)
        return jsonify({"ok": True})
    return jsonify(PUB_MANAGER.login_stop(platform))


@app.post("/api/publish/login/refresh")
def api_publish_login_refresh():
    """刷新登录页二维码（重新加载平台登录页）。"""
    data = request.get_json(silent=True) or {}
    platform = (data.get("platform") or "").strip()
    if not platform:
        return _err("缺少平台")
    return jsonify(PUB_MANAGER.login_refresh(platform))


@app.post("/api/publish/logout")
def api_publish_logout():
    """退出登录（清空该平台 Cookie/缓存），退出后可重新扫码换号。"""
    data = request.get_json(silent=True) or {}
    platform = (data.get("platform") or "").strip()
    if not platform:
        return _err("缺少平台")
    res = PUB_MANAGER.logout(platform)
    return jsonify(res)


@app.post("/api/publish/common")
def api_publish_common_update():
    data = request.get_json(silent=True) or {}
    action = (data.get("action") or "").strip()
    value = data.get("value") or ""
    if action not in ("add_topic", "add_tag", "del_topic", "del_tag"):
        return _err("未知操作")
    return jsonify({"ok": True, **PUB_MANAGER.update_common(action, value)})


@app.post("/api/publish/tasks")
def api_publish_create_tasks():
    data = request.get_json(silent=True) or {}
    vids = data.get("video_ids") or []
    plats = data.get("platforms") or []
    title = (data.get("title") or "").strip()
    desc = (data.get("desc") or "").strip()
    tags = [str(x).strip() for x in (data.get("tags") or []) if str(x).strip()]
    local_files = data.get("local_files") or []
    scheduled_at = data.get("scheduled_at")
    ok, n, err = PUB_MANAGER.add_tasks(vids, plats, title, desc, tags, local_files, scheduled_at=scheduled_at)
    if not ok:
        return _err(err or "创建任务失败")
    return jsonify({"ok": True, "count": n})


@app.post("/api/publish/local-upload")
def api_publish_local_upload():
    """上传本地视频文件用于发布（不经视频库），保存到 static/videos/"""
    f = request.files.get("file")
    if not f or not f.filename:
        return _err("请选择视频文件")
    ext = os.path.splitext(f.filename)[1].lower()
    if ext not in (".mp4", ".mov", ".avi", ".mkv", ".flv", ".wmv", ".webm", ".m4v"):
        return _err(f"不支持的视频格式: {ext or '未知'}")
    vid = stores.new_id()
    rel = f"static/videos/{vid}{ext}"
    save_dir = os.path.join(BASE_DIR, "static", "videos")
    os.makedirs(save_dir, exist_ok=True)
    f.save(os.path.join(BASE_DIR, rel))
    name = os.path.splitext(os.path.basename(f.filename))[0]
    size_mb = round(os.path.getsize(os.path.join(BASE_DIR, rel)) / 1048576, 1)
    return jsonify({"ok": True, "rel": rel, "name": name, "size_mb": size_mb,
                    "src": "local"})


@app.get("/api/publish/tasks")
def api_publish_tasks():
    return jsonify({"ok": True, "tasks": PUB_MANAGER.list_tasks(),
                    "stage_map": dict(PUB_STAGE_TEXT)})


@app.post("/api/publish/start")
def api_publish_start():
    PUB_MANAGER.start()
    return jsonify({"ok": True})


@app.post("/api/publish/tasks/<tid>/confirm")
def api_publish_confirm(tid):
    """用户核对账号后确认发布"""
    return jsonify({"ok": PUB_MANAGER.confirm(tid)})


@app.post("/api/publish/tasks/<tid>/rescan")
def api_publish_rescan(tid):
    """用户扫码完成后重新检测登录"""
    return jsonify({"ok": PUB_MANAGER.rescanned(tid)})


@app.post("/api/publish/tasks/<tid>/cancel")
def api_publish_cancel(tid):
    return jsonify({"ok": PUB_MANAGER.cancel(tid)})


@app.post("/api/publish/tasks/delete")
def api_publish_delete_task():
    data = request.get_json(silent=True) or {}
    gid = (data.get("id") or "").strip()
    removed = PUB_MANAGER.delete_tasks(gid)
    return jsonify({"ok": removed > 0, "removed": removed})


@app.post("/api/publish/clear-done")
def api_publish_clear_done():
    PUB_MANAGER.clear_done()
    return jsonify({"ok": True})


_mix_lock = threading.Semaphore(4)


def _mix_batch_worker(recs):
    """批量混剪：720P/480P 默认并行 4 条；1080P 像素量大，降为 2 条避免 GPU/内存打满。"""
    if not recs:
        return
    modes = {str((r.get("mix_params") or {}).get("resolution") or "720P").upper() for r in recs}
    if "1080P" in modes:
        workers = 2 if len(recs) > 1 else 1
    elif (os.cpu_count() or 1) >= 12 and len(recs) > 1:
        workers = 4
    elif (os.cpu_count() or 1) >= 8 and len(recs) > 1:
        workers = 2
    else:
        workers = 1
    if workers == 1:
        for rec in recs:
            _mix_worker(rec)
        return
    with ThreadPoolExecutor(max_workers=workers) as ex:
        list(ex.map(_mix_worker, recs))


def _mix_worker(v):
    c = _cfg()
    with _mix_lock:
        tmp_dir = mixmod.set_tmp_dir(os.path.join(mixmod.MIX_TMP_DIR, "task_" + str(v.get("id") or "tmp")))
        try:
            # ---- 音频准备 ----
            # 上传音频驱动的本地混剪（懒人混剪/固定素材）完全不走云端接口，不需要 API Key。
            # 只有文案转语音（audio_mode != "audio"）才需要 TTS Key。
            if v.get("audio_mode") != "audio" and not c.get("api_key"):
                raise ali_api.ApiError("NoKey", "文案转语音需要 API Key，请在设置中填写 Key。上传音频驱动不需要 Key。")
            v["status"] = "mixing"
            if v.get("audio_mode") == "audio" and v.get("audio_rel"):
                v["audio_local"] = v["audio_rel"]
                audio_path = os.path.join(BASE_DIR, v["audio_rel"])
                v["stage"] = "正在准备音频…"
                stores.save_video(v)
            else:
                v["stage"] = "正在语音合成…"
                stores.save_video(v)
                audio_url, chars = ali_api.tts(c, v["text"], voice=v.get("voice"))
                wav_rel = f"static/audio/{v['id']}_mix.wav"
                ali_api.download_file(audio_url, os.path.join(BASE_DIR, wav_rel))
                v["audio_local"] = wav_rel
                v["usage_chars"] = chars
                audio_path = os.path.join(BASE_DIR, wav_rel)
                stores.save_video(v)
            # ---- 混剪 ----
            v["stage"] = "正在混剪拼接…"
            stores.save_video(v)
            save_dir = (v.get("save_dir") or "").strip() or _library_root()
            os.makedirs(save_dir, exist_ok=True)
            out_mp4 = os.path.join(save_dir, f"{v['id']}.mp4")
            params = dict(v.get("mix_params") or {})
            params["audio_path"] = audio_path
            params["out_video"] = out_mp4
            out_res = mixmod.normalize_resolution(params.get("resolution"))
            v["resolution"] = out_res
            cs_ = (params.get("cover_src") or "").strip()
            if cs_ and not os.path.isabs(cs_):
                cs_cand = os.path.join(BASE_DIR, cs_.lstrip("/").replace("\\", "/"))
                if os.path.exists(cs_cand):
                    params["cover_src"] = cs_cand
            # ---- 背景音乐：智能匹配时每条成片各自随机抽一首（锁定/自定义则用指定曲目）----
            if params.get("bgm_enabled") and (params.get("bgm_mode") or "auto") == "auto" and not params.get("bgm_file"):
                try:
                    picked = bgmmod.pick_avoid_recent(params.get("bgm_industry") or "", params.get("bgm_style") or "")
                    if picked and picked.get("file"):
                        params["bgm_file"] = picked["file"]
                        mp = dict(v.get("mix_params") or {})
                        mp["bgm_file"] = picked["file"]
                        mp["bgm_picked_name"] = picked.get("name") or ""
                        v["mix_params"] = mp
                except Exception:
                    pass
            if v.get("kind") == "lazy":
                result = mixmod.lazy_mix(params, c)
            else:
                result = mixmod.pro_mix(params, c)
            v["video_local"] = out_mp4
            v["saved_path"] = out_mp4
            in_library = bool(v.get("in_library", True))
            if in_library:
                rel = _library_rel(_library_root(), out_mp4)
                v["video_url_remote"] = _library_url(rel)
            else:
                v["video_url_remote"] = ""
            if result.get("srt"):
                v["subtitle_file"] = os.path.basename(result["srt"])
            if result.get("cover"):
                v["cover_file"] = os.path.basename(result["cover"])
            v["status"] = "done"
            sub_note = " · 字幕已烧录" if result.get("srt") else ""
            if in_library:
                v["stage"] = f"混剪完成（{result.get('clips', 0)} 段拼接 · {out_res} · 音频 {result.get('audio_len', 0)}s{sub_note}）"
            else:
                v["stage"] = f"混剪完成 · 已保存到指定文件夹（未进入视频库）"
            stores.save_video(v)
        except ali_api.ApiError as e:
            v["status"] = "error"
            v["stage"] = "生成失败"
            v["error"] = f"{e.code}: {e.message}"
            stores.save_video(v)
        except Exception as e:
            v["status"] = "error"
            v["stage"] = "生成失败"
            v["error"] = f"混剪失败：{e}"
            stores.save_video(v)
        finally:
            mixmod.clear_tmp_dir(tmp_dir)


def _file_to_data_url(path, mime):
    import base64
    with open(path, "rb") as f:
        return "data:%s;base64," % mime + base64.b64encode(f.read()).decode()


def _ffmpeg_path():
    """定位内置 ffmpeg：打包版优先 exe 同目录外部二进制（不弹黑框），其次解压目录，开发版在项目根目录；找不到时回退 PATH"""
    cands = []
    if getattr(sys, "frozen", False):
        exe_dir = os.path.dirname(sys.executable)
        cands += [os.path.join(exe_dir, "ffmpeg.exe")]
    try:
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            cands += [os.path.join(meipass, "ffmpeg.exe"),
                      os.path.join(meipass, "_internal", "ffmpeg.exe")]
    except Exception:
        pass
    cands += [os.path.join(BASE_DIR, "ffmpeg.exe"),
              os.path.join(BASE_DIR, "tools", "ffmpeg.exe")]
    for c in cands:
        if os.path.exists(c):
            return c
    return "ffmpeg"


def _run_hidden(cmd):
    """以隐藏窗口方式运行子进程，返回 (code, stdout)"""
    import subprocess
    si = subprocess.STARTUPINFO()
    try:
        si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        si.wShowWindow = 0  # SW_HIDE
    except Exception:
        pass
    p = subprocess.run(cmd, capture_output=True, startupinfo=si,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return p.returncode, (p.stdout or b"").decode("utf-8", "replace")


def _make_thumb(video_path, out_jpg, width=480):
    """从视频第一帧抽缩略图（库内/隐藏 ffmpeg，无窗口）"""
    ff = _ffmpeg_path()
    code, _ = _run_hidden([ff, "-y", "-i", video_path, "-frames:v", "1",
                           "-vf", f"scale={width}:-2", out_jpg])
    return code == 0 and os.path.exists(out_jpg)


def _wav_duration_sec(path):
    """返回 wav 时长（秒）。基于实际读取的音频字节数计算，
    兼容阿里云返回的 RIFF/data size 字段异常 wav；非 wav 或解析失败返回 None"""
    import wave as _wave
    try:
        with _wave.open(path, "rb") as wf:
            sr = wf.getframerate()
            sw = wf.getsampwidth()
            ch = wf.getnchannels()
            data = wf.readframes(wf.getnframes())
        if not sr or not sw or not ch:
            return None
        return len(data) / float(sr * sw * ch)
    except Exception:
        return None


def _pad_wav_to_min(path, min_sec=3.0, target_sec=3.2):
    """wav 时长不足 min_sec 时在尾部补静音到 target_sec，返回最终时长；非 wav/失败返回 None"""
    import wave as _wave
    try:
        dur = _wav_duration_sec(path)
        if dur is None:
            return None
        if dur >= min_sec:
            return dur
        with _wave.open(path, "rb") as wf:
            params = wf.getparams()
            n = wf.getnframes()
            sr = wf.getframerate()
            data = wf.readframes(n)
        frames = int(sr * (target_sec - dur))
        with _wave.open(path, "wb") as wf:
            wf.setnchannels(params.nchannels)
            wf.setsampwidth(params.sampwidth)
            wf.setframerate(params.framerate)
            wf.writeframes(data + b"\x00" * (frames * params.sampwidth * params.nchannels))
        return target_sec
    except Exception:
        return None


def _video_worker(v):
    c = _cfg()
    try:
        if c.get("demo_mode"):
            v["status"] = "tts"
            v["stage"] = "模拟音频准备…"
            stores.save_video(v)
            time.sleep(0.8)
            if v.get("audio_mode") == "audio" and v.get("audio_rel"):
                v["audio_local"] = v["audio_rel"]
                v["status"] = "demo"
                v["stage"] = "模拟完成（使用上传音频，未调用真实 API）"
                v["mode"] = "demo"
                stores.save_video(v)
                return
            wav_rel = f"static/audio/{v['id']}.wav"
            _make_demo_wav(os.path.join(BASE_DIR, wav_rel), v["duration"])
            v["audio_local"] = wav_rel
            v["status"] = "demo"
            v["stage"] = "模拟完成（未调用真实 API，仅演示完整流程）"
            v["mode"] = "demo"
            stores.save_video(v)
            return

        if not c.get("api_key"):
            raise ali_api.ApiError("NoKey", "尚未配置 API Key，无法调用真实接口。请在设置中填写 Key 或开启模拟模式。")

        # 1) 音频：文案合成 或 上传音频驱动
        v["status"] = "tts"
        if v.get("audio_mode") == "audio":
            v["stage"] = "正在准备音频…"
            stores.save_video(v)
            if v.get("audio_url_public"):
                audio_url = v["audio_url_public"]
                v["audio_url_remote"] = audio_url
                v["audio_local"] = v.get("audio_rel", "")
                stores.save_video(v)
            else:
                local_path = os.path.join(BASE_DIR, v["audio_rel"])
                ext = os.path.splitext(local_path)[1].lower()
                if ext == ".wav":
                    _pad_wav_to_min(local_path)  # wav 不足3秒自动补静音
                    audio_url = _file_to_data_url(local_path, "audio/wav")
                elif ext == ".mp3":
                    audio_url = _file_to_data_url(local_path, "audio/mpeg")
                else:
                    raise ali_api.ApiError(
                        "UnsupportedAudio",
                        "万相视频服务仅支持 wav / mp3 音频（m4a 等格式请先转成 wav 或 mp3，例如用剪映/格式工厂导出）。")
                v["audio_url_remote"] = audio_url
                v["audio_local"] = v.get("audio_rel", "")
                stores.save_video(v)
        else:
            v["stage"] = "正在语音合成…"
            stores.save_video(v)
            audio_url, chars = ali_api.tts(c, v["text"], voice=v["voice"])
            v["audio_url_remote"] = audio_url
            v["usage_chars"] = chars
            wav_rel = f"static/audio/{v['id']}.wav"
            ali_api.download_file(audio_url, os.path.join(BASE_DIR, wav_rel))
            v["audio_local"] = wav_rel
            stores.save_video(v)
            # 万相要求音频 >= 3.0s：不足则用带自然停顿的文本重新合成（返回绝对 HTTP URL）
            local_wav = os.path.join(BASE_DIR, wav_rel)
            if _wav_duration_sec(local_wav) is not None and _wav_duration_sec(local_wav) < 3.0:
                v["stage"] = "音频较短，正在合成带自然停顿的音频…"
                stores.save_video(v)
                audio_url2, chars2 = ali_api.tts(c, v["text"] + '<break time="1500ms"/>', voice=v["voice"])
                ali_api.download_file(audio_url2, local_wav)
                v["audio_url_remote"] = audio_url2
                v["usage_chars"] = (v.get("usage_chars") or 0) + chars2
                v["audio_local"] = wav_rel

        # 2) 提交图生视频（声画同步对口型）
        v["status"] = "video_submitted"
        v["stage"] = "正在提交视频生成任务…"
        stores.save_video(v)
        img_url = ali_api.image_to_data_url(os.path.join(BASE_DIR, v["avatar_image"]))
        prompt = c.get("video_prompt") or "人物面对镜头自然讲话，嘴唇动作与音频同步。"
        task_id = providers.submit(c, provider, img_url, v["audio_url_remote"], prompt, v["duration"], v["resolution"])
        v["task_id"] = task_id
        v["status"] = "video_running"
        v["stage"] = "视频生成中…"
        stores.save_video(v)

        # 3) 轮询直到完成
        def on_status(status, out):
            v["stage"] = f"视频生成中…（{status}）"
            stores.save_video(v)

        out = providers.poll(c, provider, task_id, on_status=on_status, interval=10, timeout=1800)
        video_url = out.get("video_url")
        if not video_url:
            raise ali_api.ApiError("NoVideo", "任务成功但未返回视频链接")
        v["video_url_remote"] = video_url

        # 4) 下载视频到本地 + 按保存位置另存
        mp4_rel = f"static/videos/{v['id']}.mp4"
        ali_api.download_file(video_url, os.path.join(BASE_DIR, mp4_rel))
        v["video_local"] = mp4_rel

        # 4.1) 字幕：按语义分句生成 SRT 字幕文件（fun-asr 识别），失败不阻断成片
        if v.get("subtitle") and v.get("audio_local"):
            v["stage"] = "正在生成字幕…"
            stores.save_video(v)
            try:
                audio_local = os.path.join(BASE_DIR, v["audio_local"])
                sents = local_asr.transcribe_with_fallback(c, audio_local)
                srt_rel = f"static/videos/{v['id']}.srt"
                ali_api.build_srt(sents, os.path.join(BASE_DIR, srt_rel))
                v["subtitle_file"] = srt_rel
            except Exception as e:
                v["subtitle_error"] = str(e)[:300]

        save_dir = (c.get("video_save_dir") or "").strip()
        if save_dir:
            try:
                import shutil
                os.makedirs(save_dir, exist_ok=True)
                saved_path = os.path.join(save_dir, f"{v['id']}.mp4")
                shutil.copy2(os.path.join(BASE_DIR, mp4_rel), saved_path)
                v["saved_path"] = saved_path
                v["stage"] = f"完成 · 已保存到 {saved_path}"
            except Exception as e:
                v["saved_path"] = ""
                v["stage"] = f"完成（另存到 {save_dir} 失败：{e}，视频保留在软件目录）"
        else:
            v["stage"] = "完成"
        # 首帧缩略图：视频库卡片预览用
        out_mp4 = os.path.join(BASE_DIR, mp4_rel)
        if os.path.exists(out_mp4):
            thumb_rel = f"static/videos/{v['id']}_thumb.jpg"
            try:
                _make_thumb(out_mp4, os.path.join(BASE_DIR, thumb_rel))
                if os.path.exists(os.path.join(BASE_DIR, thumb_rel)):
                    v["thumb"] = thumb_rel
            except Exception:
                pass
        v["status"] = "done"
        stores.save_video(v)
    except Exception as e:
        v["status"] = "failed"
        v["error"] = str(e)
        v["stage"] = "失败"
        stores.save_video(v)


def _make_demo_wav(path, seconds):
    seconds = max(1, min(30, int(seconds or 10)))
    sr = 16000
    n = sr * seconds
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with wave.open(path, "w") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        data = bytearray()
        for i in range(n):
            t = i / sr
            env = 0.22 + 0.16 * math.sin(2 * math.pi * 2.2 * t)
            freq = 180 + 60 * math.sin(2 * math.pi * 1.2 * t)
            val = int(12000 * env * math.sin(2 * math.pi * freq * t))
            data += struct.pack("<h", max(-32767, min(32767, val)))
        w.writeframes(bytes(data))


# ================= 在线更新 =================
@app.get("/api/version")
def api_version():
    c = _cfg()
    return jsonify({
        "ok": True,
        "version": upd.APP_VERSION,
        "update_url": c.get("update_url", ""),
        "auto": bool(c.get("update_auto", True)),
        "channel": c.get("update_channel", "stable"),
        "frozen": bool(getattr(sys, "frozen", False)),
        "last_check_ts": int(c.get("update_last_check_ts") or 0),
    })


@app.get("/api/update/probe")
def api_update_probe():
    """静默探测（只用于顶部红点）：检查失败也不打扰用户"""
    try:
        info = upd.check()
        return jsonify({"ok": True, **info})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e), "current": upd.APP_VERSION})


@app.post("/api/update/check")
def api_update_check():
    data = request.get_json(silent=True) or {}
    try:
        info = upd.check(data.get("url") or None)
        try:
            c = cfgmod.load()
            c["update_last_check_ts"] = int(time.time())
            cfgmod.save(c)
        except Exception:
            pass
        return jsonify({"ok": True, **info})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e), "current": upd.APP_VERSION})


@app.post("/api/update/download")
def api_update_download():
    data = request.get_json(silent=True) or {}
    return jsonify(upd.start_download(data.get("url"), data.get("size"),
                                      data.get("sha256"), data.get("latest")))


@app.get("/api/update/progress")
def api_update_progress():
    return jsonify({"ok": True, **upd.state()})


@app.post("/api/update/cancel")
def api_update_cancel():
    return jsonify(upd.cancel())


@app.get("/api/update/last")
def api_update_last():
    return jsonify(upd.last_result())


@app.post("/api/update/apply")
def api_update_apply():
    res = upd.apply_update()
    if res.get("ok"):
        def _quit():
            time.sleep(1.2)
            os._exit(0)
        threading.Thread(target=_quit, daemon=True).start()
    return jsonify(res)


# ================= 启动 =================
# 程序资源白名单：只同步这些目录/文件，用户数据（videos/audio/voices/常用封面/形象/任务/配置）一律不碰
_SEED_MIRROR_DIRS = (
    "templates",
    "static/css",
    "static/js",
    "static/img",
    "static/covers/h",
    "static/covers/layered",
    "static/bgm/示例曲",
    "static/bgm/卡点",
    "static/bgm/古风禅意",
    "static/bgm/氛围感",
    "static/bgm/轻快vlog",
    "static/bgm/知识沉稳",
    "static/bgm/治愈钢琴",
    "static/voices/previews",
    "static/avatars/default",
)
_SEED_MIRROR_FILES = ("static/covers/presets.json", "static/bgm/使用说明.txt", "static/bgm/授权清单.txt")


def _ensure_seed():
    """打包版：把程序资源从只读解压区同步到安装目录。

    仅在版本号变化时执行一次（.seed_version 记录），保证更新 exe 后前端与默认素材立即是新版，
    同时完全不触碰用户数据目录（用户在 covers/custom、videos、voices、data 里的内容不受影响）。
    """
    if cfgmod.RES_DIR == cfgmod.BASE_DIR:
        return
    mark = os.path.join(BASE_DIR, ".seed_version")
    try:
        if os.path.exists(mark):
            with open(mark, "r", encoding="utf-8") as f:
                if f.read().strip() == upd.APP_VERSION:
                    return
    except Exception:
        pass
    import shutil
    for rel in _SEED_MIRROR_DIRS:
        src = os.path.join(cfgmod.RES_DIR, rel)
        dst = os.path.join(BASE_DIR, rel)
        if not os.path.isdir(src):
            continue
        try:
            os.makedirs(dst, exist_ok=True)
            for root, _dirs, files in os.walk(src):
                rel_root = os.path.relpath(root, src)
                target_root = dst if rel_root == "." else os.path.join(dst, rel_root)
                os.makedirs(target_root, exist_ok=True)
                for fn in files:
                    s = os.path.join(root, fn)
                    d = os.path.join(target_root, fn)
                    try:
                        need = True
                        if os.path.exists(d) and os.path.getsize(d) == os.path.getsize(s):
                            # 同样大小也要比内容，避免只改了几个字（字节数不变）时漏同步
                            with open(d, "rb") as fa, open(s, "rb") as fb:
                                need = fa.read() != fb.read()
                    except Exception:
                        need = True
                    if need:
                        shutil.copy2(s, d)
        except Exception:
            pass
    for rel in _SEED_MIRROR_FILES:
        src = os.path.join(cfgmod.RES_DIR, rel)
        dst = os.path.join(BASE_DIR, rel)
        if os.path.isfile(src):
            try:
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                shutil.copy2(src, dst)
            except Exception:
                pass
    # 默认封面模板（static/covers 根目录的 9:16 模板图）
    try:
        seed_covers = os.path.join(cfgmod.RES_DIR, "static", "covers")
        dst_covers = os.path.join(BASE_DIR, "static", "covers")
        os.makedirs(dst_covers, exist_ok=True)
        for fn in os.listdir(seed_covers):
            if fn.lower().endswith((".jpg", ".jpeg", ".png")):
                shutil.copy2(os.path.join(seed_covers, fn), os.path.join(dst_covers, fn))
    except Exception:
        pass
    try:
        with open(mark, "w", encoding="utf-8") as f:
            f.write(upd.APP_VERSION)
    except Exception:
        pass


def _free_port(pref):
    """优先使用配置端口；先探测是否已有进程监听，再尝试独占绑定，避免 Windows 端口复用导致抢端口。"""
    import socket
    for p in range(int(pref), int(pref) + 30):
        # 已有服务监听时，connect 会成功，直接换下一个端口
        try:
            c = socket.socket()
            c.settimeout(0.25)
            c.connect(("127.0.0.1", p))
            c.close()
            continue
        except OSError:
            pass
        # 不使用 SO_REUSEADDR，确保本进程能在该端口独占监听
        try:
            s = socket.socket()
            s.bind(("127.0.0.1", p))
            s.listen(1)
            s.close()
            return p
        except OSError:
            continue
    return int(pref)


class _ServerThread(threading.Thread):
    """Flask 服务线程（桌面模式使用，可干净关闭）"""

    def __init__(self, port):
        super().__init__(daemon=True)
        from werkzeug.serving import make_server
        self._srv = make_server("127.0.0.1", port, app, threaded=True)
        self.port = port

    def run(self):
        self._srv.serve_forever()

    def stop(self):
        try:
            self._srv.shutdown()
        except Exception:
            pass


class _DesktopApi:
    """暴露给桌面窗口 JS 的本地能力"""

    def save_file(self, rel):
        """弹出系统「另存为」对话框，把本地生成的视频/音频另存到用户指定位置"""
        import shutil
        src = os.path.join(BASE_DIR, rel.replace("/", os.sep))
        if not os.path.exists(src):
            return "文件不存在"
        try:
            import webview
            win = webview.windows[0] if getattr(webview, "windows", None) else None
            if win is not None:
                from webview import SAVE_DIALOG
                result = win.create_file_dialog(
                    SAVE_DIALOG,
                    save_filename=os.path.basename(src),
                    file_types=("媒体文件 (*.mp4;*.wav)", "所有文件 (*.*)"),
                )
                if not result:
                    return "已取消保存"
                dest = result[0] if isinstance(result, (list, tuple)) else result
                shutil.copy2(src, dest)
                return f"已保存到 {dest}"
        except Exception:
            pass
        return f"保存对话框暂不可用，文件已保留在软件目录：{rel}"

    def choose_dir(self):
        """弹出系统「选择文件夹」对话框，用于设置视频保存位置"""
        try:
            import webview
            win = webview.windows[0] if getattr(webview, "windows", None) else None
            if win is None:
                return ""
            from webview import FOLDER_DIALOG
            result = win.create_file_dialog(FOLDER_DIALOG)
            if not result:
                return ""
            return result[0] if isinstance(result, (list, tuple)) else result
        except Exception:
            return ""

    def choose_file(self, file_types=("视频文件 (*.mp4;*.mov;*.avi;*.mkv;*.wmv)", "所有文件 (*.*)")):
        """弹出系统「打开文件」对话框，用于混剪固定头部选视频 / 选封面图"""
        try:
            import webview
            win = webview.windows[0] if getattr(webview, "windows", None) else None
            if win is None:
                return ""
            from webview import OPEN_DIALOG
            # 兼容前端传数组/字符串：字符串按 ';' 拆成多个过滤器元组
            if isinstance(file_types, str):
                ft = tuple(x.strip() for x in file_types.split(";") if x.strip())
            elif isinstance(file_types, (list, tuple)):
                ft = tuple(str(x) for x in file_types if str(x).strip())
            else:
                ft = ("所有文件 (*.*)",)
            result = win.create_file_dialog(OPEN_DIALOG, file_types=ft)
            if not result:
                return ""
            return result[0] if isinstance(result, (list, tuple)) else result
        except Exception:
            return ""


def _run_desktop(port):
    """桌面模式：系统 WebView 窗口加载本地页面（不依赖浏览器）"""
    # 给 WebView2 开本机调试端口：登录成功后从这里取全量 Cookie（含 HttpOnly），
    # 发布线程据此注入登录态，避免发布前又弹登录窗口。
    if not (os.environ.get("WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS") or "").strip():
        os.environ["WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS"] = f"--remote-debugging-port={_CDP_PORT}"
    srv = _ServerThread(port)
    srv.start()
    url = f"http://127.0.0.1:{port}/"
    try:
        import webview
        api = _DesktopApi()
        win = webview.create_window(
            WINDOW_TITLE, url,
            width=1280, height=860, min_size=(1024, 720),
            js_api=api, background_color="#0d1b2a",
        )
        webview.start(gui="edgechromium", debug=False, private_mode=False,
                      storage_path=os.path.join(cfgmod.DATA_DIR, "webview_profile"))
        srv.stop()  # 窗口关闭 → 退出服务
    except Exception as e:
        # WebView 不可用（如缺 WebView2 运行时）：回退用系统默认浏览器打开
        try:
            with open(os.path.join(cfgmod.DATA_DIR, "desktop_error.log"), "w", encoding="utf-8") as f:
                f.write(str(e))
        except Exception:
            pass
        import webbrowser
        webbrowser.open(url)
        srv.join()  # 保持服务运行，与源码浏览器模式一致


def main():
    # 更新成功后清理旧版本备份（仅在替换失败回滚时才需要它）
    try:
        if getattr(sys, "frozen", False):
            old_exe = os.path.abspath(sys.executable) + ".old"
            if os.path.exists(old_exe):
                os.remove(old_exe)
    except Exception:
        pass
    c = _cfg()
    env_port = os.environ.get("DVR_PORT")
    port = _free_port(int(env_port)) if env_port else _free_port(c.get("port") or 8787)
    if not env_port and port != int(c.get("port") or 8787):
        c["port"] = port
        cfgmod.save(c)
    cfgmod.ensure_data_dir()
    _ensure_seed()
    tele_mod.start(role_admin=bool(c.get("admin_mode")))
    for rel in ("static/audio", "static/audio/uploads", "static/videos",
                "static/avatars/uploads", "static/avatars/generated", "static/avatars/default",
                "static/voices", "static/covers", "static/covers/custom", "static/bgm",
                "static/mix_tmp"):
        os.makedirs(os.path.join(BASE_DIR, rel), exist_ok=True)
    with open(os.path.join(cfgmod.DATA_DIR, "server.pid"), "w", encoding="utf-8") as f:
        f.write(str(os.getpid()))
    if DESKTOP_MODE:
        _run_desktop(port)
        return
    print("=" * 56)
    print("  短视频矩阵工具-奇异点AI实验室")
    print(f"  服务地址: http://127.0.0.1:{port}")
    print("  首次使用：在「设置」页填写 API Key；无 Key 可开启模拟模式体验流程")
    print("=" * 56)
    app.run(host="127.0.0.1", port=port, threaded=True, use_reloader=False)


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        import traceback
        try:
            with open(os.path.join(cfgmod.DATA_DIR, "desktop_error.log"), "w", encoding="utf-8") as f:
                f.write(traceback.format_exc())
        except Exception:
            pass
        raise










