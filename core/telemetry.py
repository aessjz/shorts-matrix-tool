# -*- coding: utf-8 -*-
"""使用数据采集（用户端）：前台活跃时长、会话、功能调用，自动回报管理端

采集口径：
  1. 活跃时长只算「前台有人的时间」——前端每 30 秒 ping 一次，只有 90 秒内
     有 ping 的时间段才计入使用时长，最小化后不重复计。
  2. 会话：连续活跃，两次 ping 间隔超过 5 分钟即视为一次会话结束，上报时长。
  3. 功能事件：混剪 / 发布 / 文案改写 / 视频生成 / 语音合成字数 / 错误。
  4. 全部事件带唯一 ID，先落本地队列，联网后批量上报；服务端按 ID 去重。

上报地址复用授权服务（license_server_url），不新增服务器、不额外开端口。
"""
import atexit
import json
import os
import platform
import threading
import time
import uuid

from . import config as cfgmod
from . import license_cloud as licloud

try:
    from . import license as licmod
except Exception:  # pragma: no cover - 非 Windows 环境
    licmod = None
try:
    from . import version as ver
except Exception:  # pragma: no cover
    ver = None

PING_WINDOW = 90          # 秒：ping 之后多久内算活跃
TICK_INTERVAL = 30        # 秒：后台统计粒度
SESSION_GAP = 300         # 秒：断档超过 5 分钟算新会话
FLUSH_INTERVAL = 90       # 秒：批量上报间隔
MAX_LOCAL_EVENTS = 600    # 本地队列上限（按时间保留最新的）
SPOOL_NAME = "telemetry_spool.json"

_lock = threading.RLock()
_rt = {
    "started": False,
    "last_ping": 0.0,
    "last_tick": 0.0,
    "active_pending": 0,     # 已累计、未上报的活跃秒数
    "session_start": 0.0,
    "session_active": 0,     # 当前会话累计秒
    "session_counted": 0,    # 已封口未上报的会话时长
    "pending": [],           # 待上报事件
    "last_flush": 0.0,
    "counted_publish": [],   # 已统计过的发布任务 ID
    "machine_id": "",
    "role": "user",
}


def _spool_path():
    return os.path.join(cfgmod.DATA_DIR, SPOOL_NAME)


def _load_spool():
    try:
        with open(_spool_path(), "r", encoding="utf-8") as f:
            data = json.load(f)
    except Exception:
        data = {}
    if not isinstance(data, dict):
        data = {}
    pend = data.get("pending")
    if isinstance(pend, list):
        _rt["pending"] = [e for e in pend if isinstance(e, dict)][-MAX_LOCAL_EVENTS:]
    cp = data.get("counted_publish")
    if isinstance(cp, list):
        _rt["counted_publish"] = [str(x) for x in cp][-300:]


def _save_spool():
    try:
        cfgmod.ensure_data_dir()
        data = {"pending": _rt["pending"][-MAX_LOCAL_EVENTS:],
                "counted_publish": _rt["counted_publish"][-300:],
                "saved_at": int(time.time())}
        tmp = _spool_path() + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
        os.replace(tmp, _spool_path())
    except Exception:
        pass


def _new_event(kind, value=1, meta="", ts=None):
    return {"id": uuid.uuid4().hex, "kind": kind, "value": int(value or 1),
            "ts": int(ts or time.time()), "meta": (meta or "")[:120]}


def bump(kind, value=1, meta=""):
    """记录一次功能事件（线程安全，只入本地队列）"""
    with _lock:
        _rt["pending"].append(_new_event(kind, value, meta))
        if len(_rt["pending"]) > MAX_LOCAL_EVENTS:
            del _rt["pending"][0:len(_rt["pending"]) - MAX_LOCAL_EVENTS]


def ping():
    """前端前台心跳：页面可见时每 30 秒调用一次"""
    now = time.time()
    with _lock:
        prev = _rt["last_ping"]
        _rt["last_ping"] = now
        if not _rt["session_start"] or (prev and now - prev > SESSION_GAP):
            _rt["session_start"] = now
            _rt["session_active"] = 0


def _tick():
    now = time.time()
    with _lock:
        lp = _rt["last_ping"]
        if lp and now - lp <= PING_WINDOW:
            gap = now - (_rt["last_tick"] or now)
            if gap > 0:
                _rt["active_pending"] += int(min(gap, TICK_INTERVAL + 5))
                if _rt["session_start"]:
                    _rt["session_active"] += int(min(gap, TICK_INTERVAL + 5))
        elif _rt["session_start"]:
            # 断档：封口上一段会话
            _rt["session_counted"] += int(_rt["session_active"])
            _rt["session_start"] = 0.0
            _rt["session_active"] = 0
        _rt["last_tick"] = now


def _collect_publish_results():
    """读本地发布任务，把新完成/失败的结果作为事件上报（同一任务只报一次）"""
    path = os.path.join(cfgmod.DATA_DIR, "publish_tasks.json")
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except Exception:
        return
    tasks = data.get("tasks") if isinstance(data, dict) else None
    if not isinstance(tasks, dict):
        return
    done_new = fail_new = 0
    with _lock:
        counted = set(_rt["counted_publish"])
        for tid, t in tasks.items():
            if tid in counted or not isinstance(t, dict):
                continue
            st = str(t.get("status") or "")
            if st == "done":
                done_new += 1
            elif st in ("error", "failed"):
                fail_new += 1
            else:
                continue
            counted.add(tid)
        if done_new:
            _rt["pending"].append(_new_event("publish_ok", done_new))
        if fail_new:
            _rt["pending"].append(_new_event("error", fail_new, "publish_fail"))
        _rt["counted_publish"] = sorted(counted)[-300:]


def _payload():
    cfg = cfgmod.load()
    with _lock:
        events = list(_rt["pending"])
        active = int(_rt["active_pending"])
        session_sec = int(_rt["session_counted"])
    if active > 0:
        events.append(_new_event("heartbeat", active))
    if session_sec > 0:
        events.append(_new_event("session", session_sec))
    payload = {
        "machine_id": _rt["machine_id"] or "UNKNOWN00000",
        "app_version": getattr(ver, "APP_VERSION", ""),
        "os": (platform.system() + " " + platform.release())[:24],
        "host": (platform.node() or "")[:40],
        "role": _rt["role"],
        "license_key": str(cfg.get("license_key") or ""),
        "edition": str(cfg.get("license_edition") or ""),
        "plan": str(cfg.get("license_plan") or ""),
        "events": events,
    }
    return payload, len(events), active, session_sec


def flush(force=False):
    """把本地队列上报到授权服务；失败则保留在本地，下次继续补报"""
    if not licloud.enabled():
        return False
    now = time.time()
    if not force and now - (_rt["last_flush"] or 0) < 20:
        return False
    _collect_publish_results()
    payload, n, active, session_sec = _payload()
    if n <= 0:
        return False
    try:
        licloud.ingest_telemetry(payload)
    except Exception:
        _save_spool()
        return False
    with _lock:
        # 只移除已确认上报的事件（按 ID）
        sent_ids = {e["id"] for e in payload["events"]}
        _rt["pending"] = [e for e in _rt["pending"] if e.get("id") not in sent_ids]
        _rt["active_pending"] = max(0, _rt["active_pending"] - active)
        if session_sec:
            _rt["session_counted"] = max(0, _rt["session_counted"] - session_sec)
        _rt["last_flush"] = now
    _save_spool()
    return True


def _loop():
    while True:
        try:
            _tick()
            flush()
        except Exception:
            pass
        time.sleep(TICK_INTERVAL)


def observe(path, method, status, body=None):
    """按路由归类功能调用（只在成功的写操作上计数）"""
    if int(status or 0) >= 500:
        bump("error", 1, path[:80])
        return
    if int(status or 0) >= 400 or method != "POST":
        return
    bump("api_calls", 1)
    if path == "/api/mix/generate":
        bump("mix_task", 1)
        chars = 0
        if isinstance(body, dict):
            txt = body.get("text") or body.get("script") or ""
            if isinstance(txt, str):
                chars = len(txt)
        if chars:
            bump("tts", chars)
    elif path == "/api/text/rewrite":
        bump("viral", 1)
    elif path == "/api/videos/generate":
        bump("video_gen", 1)
    elif path == "/api/publish/tasks":
        bump("publish_task", 1)
    elif path == "/api/asr/test":
        bump("asr", 1)


def _close_session():
    with _lock:
        if _rt["session_start"]:
            _rt["session_counted"] += int(_rt["session_active"])
            _rt["session_start"] = 0.0
            _rt["session_active"] = 0


def _shutdown():
    _close_session()
    flush(force=True)


def start(role_admin=False):
    """进程启动时调用一次"""
    with _lock:
        if _rt["started"]:
            return
        _rt["started"] = True
        _rt["role"] = "admin" if role_admin else "user"
    try:
        _rt["machine_id"] = licmod.get_machine_id() if licmod else ""
    except Exception:
        _rt["machine_id"] = ""
    _load_spool()
    bump("app_open", 1)
    _rt["last_tick"] = time.time()
    t = threading.Thread(target=_loop, daemon=True, name="telemetry")
    t.start()
    atexit.register(_shutdown)


def status():
    """给 /api/telemetry/status 用：本机采集状态（便于排查为什么没数据）"""
    with _lock:
        return {
            "enabled": bool(licloud.enabled()),
            "started": _rt["started"],
            "role": _rt["role"],
            "machine_id": _rt["machine_id"],
            "pending": len(_rt["pending"]),
            "active_pending": _rt["active_pending"],
            "last_ping": int(_rt["last_ping"]),
            "last_flush": int(_rt["last_flush"]),
        }
