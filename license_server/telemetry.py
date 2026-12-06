# -*- coding: utf-8 -*-
"""使用数据：用户端上报入库 + 管理端看板聚合

数据链路：
  用户端 core/telemetry.py 采集（开机、前台活跃时长、会话、功能调用）
    -> POST /api/telemetry/ingest（公开接口，事件带唯一 ID，重复上报只入一次）
    -> tm_events / tm_daily / tm_machines 三张表
    -> GET /api/admin/dashboard（管理员令牌）聚合出商家侧指标
"""
import json
import re
import time

from license_server import db

# 事件类型 -> 聚合字段（calls 为自增次数，value 为数值累加）
KIND_RULES = {
    "app_open": (("opens", 1),),
    "heartbeat": (("active_sec", "v"),),
    "session": (("sessions", 1), ("session_sec", "v")),
    "mix_task": (("mix_tasks", 1),),
    "mix_done": (("mix_done", 1),),
    "publish_task": (("publish_tasks", 1),),
    "publish_ok": (("publish_ok", 1),),
    "tts": (("tts_calls", 1), ("tts_chars", "v")),
    "video_gen": (("video_gen", 1),),
    "asr": (("asr_calls", 1),),
    "viral": (("viral_calls", 1),),
    "api_calls": (("api_calls", "v"),),
    "error": (("errors", 1),),
}
MAX_EVENTS = 200
VALUE_CAP = {
    "heartbeat": 3600,
    "session": 86400,
    "tts": 200000,
    "api_calls": 100000,
}
COUNTER_COLS = ("active_sec", "opens", "sessions", "session_sec", "mix_tasks", "mix_done",
                "publish_tasks", "publish_ok", "tts_calls", "tts_chars", "video_gen",
                "asr_calls", "viral_calls", "api_calls", "errors")

_MID_RE = re.compile(r"^[A-Z0-9]{4,32}$")


def _day(ts):
    return time.strftime("%Y-%m-%d", time.localtime(int(ts)))


def _shift_day(day, delta):
    t = time.mktime(time.strptime(day, "%Y-%m-%d")) + delta * 86400
    return time.strftime("%Y-%m-%d", time.localtime(t))


def _cap(kind, value):
    try:
        v = int(value)
    except Exception:
        v = 1
    cap = VALUE_CAP.get(kind)
    if cap:
        v = max(0, min(cap, v))
    else:
        v = 1 if v <= 0 else min(v, 1000)
    return v


def _clean_text(v, limit=64):
    return str(v or "").strip()[:limit]


def ingest(payload):
    """接收一批事件。返回 {accepted, duplicated, machine_id}"""
    if not isinstance(payload, dict):
        raise ValueError("payload 格式错误")
    machine_id = _clean_text(payload.get("machine_id"), 32).upper()
    if not _MID_RE.match(machine_id):
        raise ValueError("设备码格式错误")
    events = payload.get("events")
    if not isinstance(events, list) or not events:
        raise ValueError("没有可入库的事件")
    if len(events) > MAX_EVENTS:
        events = events[-MAX_EVENTS:]

    now = int(time.time())
    role = "admin" if str(payload.get("role") or "") == "admin" else "user"
    profile = {
        "license_key": _clean_text(payload.get("license_key"), 40),
        "edition": _clean_text(payload.get("edition"), 16),
        "plan": _clean_text(payload.get("plan"), 16),
        "app_version": _clean_text(payload.get("app_version"), 24),
        "os": _clean_text(payload.get("os"), 24),
        "host": _clean_text(payload.get("host"), 40),
    }
    created = time.strftime("%Y-%m-%d %H:%M:%S")
    accepted = dup = 0

    with db.conn() as c:
        for ev in events:
            if not isinstance(ev, dict):
                continue
            kind = str(ev.get("kind") or "").strip()
            if kind not in KIND_RULES:
                continue
            eid = _clean_text(ev.get("id"), 40)
            if not eid:
                continue
            try:
                ts = int(ev.get("ts") or now)
            except Exception:
                ts = now
            if ts > now + 300:
                ts = now
            if ts < 1500000000:
                ts = now
            value = _cap(kind, ev.get("value", 1))
            day = _day(ts)
            meta = _clean_text(ev.get("meta"), 120)
            cur = c.execute(
                "INSERT OR IGNORE INTO tm_events(event_id,machine_id,kind,day,ts,value,meta,created_at)"
                " VALUES(?,?,?,?,?,?,?,?)",
                (eid, machine_id, kind, day, ts, value, meta, created))
            if cur.rowcount != 1:
                dup += 1
                continue
            accepted += 1
            # 当日明细
            c.execute("INSERT OR IGNORE INTO tm_daily(machine_id,day,first_ts,last_ts) VALUES(?,?,?,?)",
                      (machine_id, day, ts, ts))
            for field, src in KIND_RULES[kind]:
                delta = value if src == "v" else 1
                c.execute("UPDATE tm_daily SET %s=%s+?, first_ts=CASE WHEN first_ts=0 THEN ? ELSE MIN(first_ts,?) END,"
                          " last_ts=MAX(last_ts,?) WHERE machine_id=? AND day=?" % (field, field),
                          (delta, ts, ts, ts, machine_id, day))
            # 累计
            c.execute("INSERT OR IGNORE INTO tm_machines(machine_id,role,first_seen_ts,last_seen_ts,first_day,last_day)"
                      " VALUES(?,?,?,?,?,?)", (machine_id, role, ts, ts, day, day))
            for field, src in KIND_RULES[kind]:
                delta = value if src == "v" else 1
                c.execute("UPDATE tm_machines SET %s=%s+? WHERE machine_id=?" % (field, field),
                          (delta, machine_id))
            c.execute(
                "UPDATE tm_machines SET last_seen_ts=MAX(last_seen_ts,?),"
                " first_seen_ts=CASE WHEN first_seen_ts=0 THEN ? ELSE MIN(first_seen_ts,?) END,"
                " first_day=CASE WHEN first_day='' THEN ? ELSE first_day END,"
                " last_day=MAX(last_day,?),"
                " license_key=CASE WHEN ?<>'' THEN ? ELSE license_key END,"
                " edition=CASE WHEN ?<>'' THEN ? ELSE edition END,"
                " plan=CASE WHEN ?<>'' THEN ? ELSE plan END,"
                " app_version=CASE WHEN ?<>'' THEN ? ELSE app_version END,"
                " os=CASE WHEN ?<>'' THEN ? ELSE os END,"
                " host=CASE WHEN ?<>'' THEN ? ELSE host END"
                " WHERE machine_id=?",
                (ts, ts, ts, day, day,
                 profile["license_key"], profile["license_key"],
                 profile["edition"], profile["edition"],
                 profile["plan"], profile["plan"],
                 profile["app_version"], profile["app_version"],
                 profile["os"], profile["os"],
                 profile["host"], profile["host"],
                 machine_id))
        c.commit()
    return {"machine_id": machine_id, "accepted": accepted, "duplicated": dup}


def _pct(part, total):
    return round(100.0 * part / total, 1) if total else 0.0


def _hours(sec):
    return round(float(sec or 0) / 3600.0, 1)


def _money(fen):
    return round(float(fen or 0) / 100.0, 2)


def dashboard(days=30, include_admin=False):
    days = max(7, min(365, int(days or 30)))
    today = time.strftime("%Y-%m-%d")
    from_day = _shift_day(today, -(days - 1))
    month_key = today[:7]
    week_from = _shift_day(today, -6)
    role_sql = "" if include_admin else " AND m.role<>'admin'"
    now = int(time.time())

    day_list = [_shift_day(from_day, i) for i in range(days)]

    with db.conn() as c:
        # ---------------- 营收 -----------------------------
        total_fen = c.execute("SELECT COALESCE(SUM(amount_fen),0) AS n FROM orders WHERE status='paid'").fetchone()["n"]
        month_fen = c.execute("SELECT COALESCE(SUM(amount_fen),0) AS n FROM orders WHERE status='paid' AND paid_at LIKE ?",
                              (month_key + "%",)).fetchone()["n"]
        today_fen = c.execute("SELECT COALESCE(SUM(amount_fen),0) AS n FROM orders WHERE status='paid' AND paid_at LIKE ?",
                              (today + "%",)).fetchone()["n"]
        paid_orders = c.execute("SELECT COUNT(*) AS n FROM orders WHERE status='paid'").fetchone()["n"]
        pending_orders = c.execute("SELECT COUNT(*) AS n FROM orders WHERE status='pending'").fetchone()["n"]
        refund_orders = c.execute("SELECT COUNT(*) AS n FROM orders WHERE status='refunded'").fetchone()["n"]
        rev_rows = c.execute(
            "SELECT substr(paid_at,1,10) AS day, COALESCE(SUM(amount_fen),0) AS fen, COUNT(*) AS n"
            " FROM orders WHERE status='paid' AND substr(paid_at,1,10)>=? GROUP BY day",
            (from_day,)).fetchall()
        rev_map = {r["day"]: r for r in rev_rows}
        by_edition = c.execute(
            "SELECT edition, COUNT(*) AS n, COALESCE(SUM(amount_fen),0) AS fen FROM orders"
            " WHERE status='paid' GROUP BY edition").fetchall()
        by_plan = c.execute(
            "SELECT plan, COUNT(*) AS n, COALESCE(SUM(amount_fen),0) AS fen FROM orders"
            " WHERE status='paid' GROUP BY plan").fetchall()

        # ---------------- 用户 -----------------------------
        total_users = c.execute("SELECT COUNT(*) AS n FROM tm_machines m WHERE 1=1" + role_sql).fetchone()["n"]
        paid_users = c.execute("SELECT COUNT(DISTINCT machine_id) AS n FROM orders WHERE status='paid'").fetchone()["n"]
        new_today = c.execute("SELECT COUNT(*) AS n FROM tm_machines m WHERE m.first_day=?" + role_sql,
                              (today,)).fetchone()["n"]
        new_range = c.execute("SELECT COUNT(*) AS n FROM tm_machines m WHERE m.first_day>=?" + role_sql,
                              (from_day,)).fetchone()["n"]
        active_today = c.execute("SELECT COUNT(*) AS n FROM tm_daily d JOIN tm_machines m ON m.machine_id=d.machine_id"
                                 " WHERE d.day=? AND d.active_sec>0" + role_sql, (today,)).fetchone()["n"]
        active_7 = c.execute("SELECT COUNT(DISTINCT d.machine_id) AS n FROM tm_daily d JOIN tm_machines m"
                             " ON m.machine_id=d.machine_id WHERE d.day>=? AND d.active_sec>0" + role_sql,
                             (week_from,)).fetchone()["n"]
        active_range = c.execute("SELECT COUNT(DISTINCT d.machine_id) AS n FROM tm_daily d JOIN tm_machines m"
                                 " ON m.machine_id=d.machine_id WHERE d.day>=? AND d.active_sec>0" + role_sql,
                                 (from_day,)).fetchone()["n"]
        # 留存（首访日 → 之后是否仍活跃）
        def _retention(offset):
            cohort_day = _shift_day(today, -offset)
            cohort = c.execute("SELECT COUNT(*) AS n FROM tm_machines m WHERE m.first_day=?" + role_sql,
                               (cohort_day,)).fetchone()["n"]
            back = c.execute(
                "SELECT COUNT(*) AS n FROM tm_daily d JOIN tm_machines m ON m.machine_id=d.machine_id"
                " WHERE m.first_day=? AND d.day=? AND d.active_sec>0" + role_sql,
                (cohort_day, today)).fetchone()["n"]
            return (_pct(back, cohort), cohort)
        ret_d1, c1 = _retention(1)
        ret_d7, c7 = _retention(7)
        ret_d30, c30 = _retention(30)

        # ---------------- 使用时长 -----------------------------
        base = " FROM tm_daily d JOIN tm_machines m ON m.machine_id=d.machine_id WHERE 1=1" + role_sql
        all_sec = c.execute("SELECT COALESCE(SUM(d.active_sec),0) AS s, COALESCE(SUM(d.sessions),0) AS ss,"
                            " COALESCE(SUM(d.session_sec),0) AS ssec FROM tm_daily d JOIN tm_machines m"
                            " ON m.machine_id=d.machine_id WHERE 1=1" + role_sql).fetchone()
        today_sec = c.execute("SELECT COALESCE(SUM(d.active_sec),0) AS s" + base + " AND d.day=?", (today,)).fetchone()["s"]
        week_sec = c.execute("SELECT COALESCE(SUM(d.active_sec),0) AS s" + base + " AND d.day>=?", (week_from,)).fetchone()["s"]
        month_sec = c.execute("SELECT COALESCE(SUM(d.active_sec),0) AS s" + base + " AND d.day>=?",
                              (today[:7] + "-01",)).fetchone()["s"]
        range_sec = c.execute("SELECT COALESCE(SUM(d.active_sec),0) AS s" + base + " AND d.day>=?",
                              (from_day,)).fetchone()["s"]
        usage_rows = c.execute(
            "SELECT d.day, COALESCE(SUM(d.active_sec),0) AS sec, COALESCE(SUM(d.mix_tasks),0) AS mix,"
            " COALESCE(SUM(d.publish_tasks),0) AS pub FROM tm_daily d JOIN tm_machines m"
            " ON m.machine_id=d.machine_id WHERE d.day>=? " + ("" if include_admin else " AND m.role<>'admin'") +
            " GROUP BY d.day", (from_day,)).fetchall()
        usage_map = {r["day"]: r for r in usage_rows}

        sums = c.execute(
            "SELECT COALESCE(SUM(d.mix_tasks),0) mix_tasks, COALESCE(SUM(d.mix_done),0) mix_done,"
            " COALESCE(SUM(d.publish_tasks),0) publish_tasks, COALESCE(SUM(d.publish_ok),0) publish_ok,"
            " COALESCE(SUM(d.tts_calls),0) tts_calls, COALESCE(SUM(d.tts_chars),0) tts_chars,"
            " COALESCE(SUM(d.video_gen),0) video_gen, COALESCE(SUM(d.asr_calls),0) asr_calls,"
            " COALESCE(SUM(d.viral_calls),0) viral_calls, COALESCE(SUM(d.api_calls),0) api_calls,"
            " COALESCE(SUM(d.errors),0) errors, COALESCE(SUM(d.opens),0) opens"
            + base + " AND d.day>=?", (from_day,)).fetchone()

        top_users = c.execute(
            "SELECT m.machine_id, m.license_key, m.edition, m.app_version, m.last_day, m.active_sec,"
            " m.mix_tasks, m.publish_tasks, m.sessions FROM tm_machines m WHERE 1=1" + role_sql +
            " ORDER BY m.active_sec DESC LIMIT 12").fetchall()

        vers = c.execute("SELECT app_version AS v, COUNT(*) AS n FROM tm_machines m WHERE m.app_version<>''"
                         + role_sql + " GROUP BY v ORDER BY n DESC").fetchall()

        # ---------------- 活跃时段 -----------------------------
        hour_rows = c.execute(
            "SELECT CAST(strftime('%H', e.ts, 'unixepoch', 'localtime') AS INTEGER) AS h,"
            " COALESCE(SUM(e.value),0) AS sec FROM tm_events e JOIN tm_machines m"
            " ON m.machine_id=e.machine_id WHERE e.kind='heartbeat' AND e.day>=?" +
            ("" if include_admin else " AND m.role<>'admin'") + " GROUP BY h", (from_day,)).fetchall()
        hour_map = {int(r["h"]): int(r["sec"]) for r in hour_rows}

        # ---------------- 授权 -----------------------------
        active_lic = c.execute("SELECT COUNT(*) AS n FROM licenses WHERE status='active'").fetchone()["n"]
        open_lic = c.execute("SELECT COUNT(*) AS n FROM licenses WHERE status='active'"
                             " AND (expire_ts=0 OR expire_ts>?)", (now,)).fetchone()["n"]
        expiring = c.execute("SELECT COUNT(*) AS n FROM licenses WHERE status='active'"
                             " AND expire_ts>0 AND expire_ts<=?", (now + 30 * 86400,)).fetchone()["n"]
        expired = c.execute("SELECT COUNT(*) AS n FROM licenses WHERE expire_ts>0 AND expire_ts<=?",
                            (now,)).fetchone()["n"]
        bound = c.execute("SELECT COUNT(DISTINCT license_id) AS n FROM license_machines").fetchone()["n"]
        new_lic_range = c.execute("SELECT COUNT(*) AS n FROM licenses WHERE substr(created_at,1,10)>=?",
                                  (from_day,)).fetchone()["n"]
        feedback_new = c.execute("SELECT COUNT(*) AS n FROM feedback WHERE status='new'").fetchone()["n"]

    total_users = int(total_users or 0)
    paid_users = int(paid_users or 0)
    sessions = int(all_sec["ss"] or 0)
    session_sec = int(all_sec["ssec"] or 0)

    revenue_series = []
    for d in day_list:
        row = rev_map.get(d)
        revenue_series.append({"day": d, "fen": _money(row["fen"]) if row else 0.0,
                               "orders": int(row["n"]) if row else 0})

    usage_series = []
    for d in day_list:
        row = usage_map.get(d)
        usage_series.append({
            "day": d,
            "hours": _hours(row["sec"] if row else 0),
            "mix": int(row["mix"] if row else 0),
            "publish": int(row["pub"] if row else 0),
        })

    feature_items = [
        ("mix", "批量混剪任务", int(sums["mix_tasks"] or 0)),
        ("publish", "多平台发布", int(sums["publish_tasks"] or 0)),
        ("tts", "语音合成", int(sums["tts_calls"] or 0)),
        ("video", "数字人生成", int(sums["video_gen"] or 0)),
        ("asr", "口播转写 / 识别", int(sums["asr_calls"] or 0)),
        ("viral", "爆款文案改写", int(sums["viral_calls"] or 0)),
    ]
    feat_total = sum(x[2] for x in feature_items) or 0

    return {
        "ok": True,
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "range": {"days": days, "from_day": from_day, "to_day": today,
                  "include_admin": bool(include_admin)},
        "revenue": {
            "total": _money(total_fen),
            "month": _money(month_fen),
            "today": _money(today_fen),
            "paid_orders": int(paid_orders or 0),
            "pending_orders": int(pending_orders or 0),
            "refund_orders": int(refund_orders or 0),
            "avg_price": _money(total_fen / paid_orders) if paid_orders else 0.0,
            "by_edition": [{"key": r["edition"], "orders": int(r["n"]), "amount": _money(r["fen"])} for r in by_edition],
            "by_plan": [{"key": r["plan"], "orders": int(r["n"]), "amount": _money(r["fen"])} for r in by_plan],
            "series": revenue_series,
        },
        "users": {
            "total": total_users,
            "paid": paid_users,
            "free": max(0, total_users - paid_users),
            "pay_rate": _pct(paid_users, total_users),
            "new_today": int(new_today or 0),
            "new_range": int(new_range or 0),
            "active_today": int(active_today or 0),
            "active_7d": int(active_7 or 0),
            "active_range": int(active_range or 0),
            "active_rate_today": _pct(active_today, total_users),
            "retention_d1": ret_d1,
            "retention_d7": ret_d7,
            "retention_d30": ret_d30,
            "cohort_d1": c1,
            "cohort_d7": c7,
            "cohort_d30": c30,
        },
        "usage": {
            "total_hours": _hours(all_sec["s"]),
            "today_hours": _hours(today_sec),
            "week_hours": _hours(week_sec),
            "month_hours": _hours(month_sec),
            "range_hours": _hours(range_sec),
            "avg_hour_per_user": round(_hours(range_sec) / max(1, int(active_range)) / days, 2),
            "avg_session_min": round(session_sec / sessions / 60.0, 1) if sessions else 0.0,
            "sessions": sessions,
            "opens": int(sums["opens"] or 0),
            "mix_tasks": int(sums["mix_tasks"] or 0),
            "mix_done": int(sums["mix_done"] or 0),
            "publish_tasks": int(sums["publish_tasks"] or 0),
            "publish_ok": int(sums["publish_ok"] or 0),
            "publish_rate": _pct(int(sums["publish_ok"] or 0), int(sums["publish_tasks"] or 0)),
            "tts_chars": int(sums["tts_chars"] or 0),
            "video_gen": int(sums["video_gen"] or 0),
            "asr_calls": int(sums["asr_calls"] or 0),
            "viral_calls": int(sums["viral_calls"] or 0),
            "api_calls": int(sums["api_calls"] or 0),
            "errors": int(sums["errors"] or 0),
            "series": usage_series,
        },
        "features": [{"key": k, "name": n, "calls": v, "share": _pct(v, feat_total)} for k, n, v in feature_items],
        "hourly": [{"hour": h, "minutes": round(hour_map.get(h, 0) / 60.0, 1)} for h in range(24)],
        "licenses": {
            "active": int(active_lic or 0),
            "valid": int(open_lic or 0),
            "expiring_30d": int(expiring or 0),
            "expired": int(expired or 0),
            "bound_licenses": int(bound or 0),
            "activate_rate": _pct(bound, active_lic),
            "new_range": int(new_lic_range or 0),
        },
        "ops": {
            "feedback_new": int(feedback_new or 0),
            "errors": int(sums["errors"] or 0),
            "versions": [{"version": r["v"], "count": int(r["n"])} for r in vers],
        },
        "top_users": [{
            "machine_id": r["machine_id"], "license_key": r["license_key"], "edition": r["edition"],
            "version": r["app_version"], "last_day": r["last_day"],
            "hours": _hours(r["active_sec"]), "mix": int(r["mix_tasks"] or 0),
            "publish": int(r["publish_tasks"] or 0), "sessions": int(r["sessions"] or 0),
        } for r in top_users],
    }
