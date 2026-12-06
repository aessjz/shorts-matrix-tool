# -*- coding: utf-8 -*-
"""授权服务 · 业务层"""
import json
import os
import secrets
import sys
import time

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(BASE_DIR)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from core import ed25519, license_token

from . import config, db, payments

PRIVATE_SEED_PATH = os.environ.get("DGV_PRIVATE_SEED_PATH") or os.path.join(BASE_DIR, "keys", "private_seed.hex")
PUBLIC_KEY_PATH = os.path.join(BASE_DIR, "keys", "public_key.hex")
TRIAL_DAYS = 90


def _now():
    return int(time.time())


def _date(ts=None):
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(int(ts or time.time())))


def _private_seed():
    with open(PRIVATE_SEED_PATH, "r", encoding="utf-8") as f:
        return f.read().strip()


def _public_key():
    try:
        with open(PUBLIC_KEY_PATH, "r", encoding="utf-8") as f:
            return f.read().strip()
    except Exception:
        return None


def _id(prefix="L"):
    return prefix + secrets.token_hex(10).upper()


def _license_key():
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    raw = "".join(secrets.choice(alphabet) for _ in range(12))
    return "DGV-%s-%s-%s" % (raw[:4], raw[4:8], raw[8:12])


def _row_dict(row):
    return dict(row) if row else None


def _row_get(row, key, default=0):
    try:
        return row[key]
    except Exception:
        return default


def _license_expired(lic):
    return bool(lic and int(lic["expire_ts"] or 0) and _now() >= int(lic["expire_ts"]))


def _seat_count(license_id):
    with db.conn() as c:
        return c.execute("SELECT COUNT(*) AS n FROM license_machines WHERE license_id=?", (license_id,)).fetchone()["n"]


def _machine_authorized(license_id, machine_id):
    with db.conn() as c:
        row = c.execute("SELECT 1 FROM license_machines WHERE license_id=? AND machine_id=?",
                        (license_id, machine_id)).fetchone()
        return bool(row)


def _bind_machine(license_id, machine_id):
    now = _now()
    with db.conn() as c:
        row = c.execute("SELECT 1 FROM license_machines WHERE license_id=? AND machine_id=?",
                        (license_id, machine_id)).fetchone()
        if row:
            c.execute("UPDATE license_machines SET last_seen_ts=? WHERE license_id=? AND machine_id=?",
                      (now, license_id, machine_id))
        else:
            c.execute("INSERT INTO license_machines(license_id,machine_id,first_seen_ts,last_seen_ts) VALUES(?,?,?,?)",
                      (license_id, machine_id, now, now))
        c.commit()


def issue_token(license_id, machine_id, order_no=""):
    with db.conn() as c:
        lic = c.execute("SELECT * FROM licenses WHERE id=?", (license_id,)).fetchone()
    if not lic:
        raise ValueError("授权不存在")
    if lic["status"] != "active":
        raise ValueError("授权尚未生效")
    if int(lic["expire_ts"] or 0) and _now() >= int(lic["expire_ts"]):
        raise ValueError("授权已到期")
    if not _machine_authorized(license_id, machine_id):
        raise ValueError("当前设备未绑定该授权")
    payload = {
        "v": 2,
        "license_id": lic["id"],
        "license_key": lic["license_key"],
        "edition": lic["edition"],
        "plan": lic["plan"],
        "max_machines": int(lic["max_machines"]),
        "expire_ts": int(lic["expire_ts"] or 0),
        "machine_id": machine_id,
        "order_no": order_no or lic["order_no"] or "",
        "issued_at": _now(),
    }
    token = license_token.sign_token(payload, _private_seed(), _public_key())
    return token, payload


def trial_register(machine_id, local_start_ts=0, grant_ver=""):
    machine_id = (machine_id or "").strip().upper()
    if len(machine_id) < 6:
        raise ValueError("设备码无效")
    grant_ver = (grant_ver or "").strip()[:40]
    now = _now()
    try:
        local_start_ts = int(local_start_ts or 0)
    except Exception:
        local_start_ts = 0
    # 只接受 30 天内、且不晚于服务器时间的本地首次启动时间
    if local_start_ts > now + 86400 or local_start_ts < now - 30 * 86400:
        local_start_ts = 0
    with db.conn() as c:
        row = c.execute("SELECT * FROM trials WHERE machine_id=?", (machine_id,)).fetchone()
        if row:
            first = min(int(row["first_seen_ts"]), local_start_ts) if local_start_ts else int(row["first_seen_ts"])
            # 快照版本只在首次登记时写入，之后不覆盖：老用户永远按最早的那套权益
            gv = (row["grant_ver"] if "grant_ver" in row.keys() else "") or grant_ver
            c.execute("UPDATE trials SET first_seen_ts=?, last_seen_ts=?, grant_ver=? WHERE machine_id=?",
                      (first, now, gv, machine_id))
        else:
            first = min(now, local_start_ts) if local_start_ts else now
            c.execute("INSERT INTO trials(machine_id,first_seen_ts,local_start_ts,last_seen_ts,created_at,grant_ver) VALUES(?,?,?,?,?,?)",
                      (machine_id, first, local_start_ts, now, _date(now), grant_ver))
        c.commit()
        row = c.execute("SELECT * FROM trials WHERE machine_id=?", (machine_id,)).fetchone()
    first = int(row["first_seen_ts"])
    end = first + TRIAL_DAYS * 86400
    return {
        "machine_id": machine_id,
        "first_seen_ts": first,
        "trial_end_ts": end,
        "trial_days": TRIAL_DAYS,
        "remaining_days": max(0.0, (end - now) / 86400.0),
        "expired": now >= end,
        "grant_ver": (row["grant_ver"] if "grant_ver" in row.keys() else "") or "",
    }


def trial_query(machine_id):
    machine_id = (machine_id or "").strip().upper()
    with db.conn() as c:
        row = c.execute("SELECT * FROM trials WHERE machine_id=?", (machine_id,)).fetchone()
    if not row:
        return {"registered": False, "machine_id": machine_id}
    first = int(row["first_seen_ts"])
    end = first + TRIAL_DAYS * 86400
    return {"registered": True, "first_seen_ts": first, "trial_end_ts": end,
            "remaining_days": max(0.0, (end - _now()) / 86400.0), "expired": _now() >= end}


def _plan_amount(plan, edition):
    data = config.plans()
    try:
        return int(data["plans"][plan][edition])
    except Exception:
        return 0


def plan_list():
    """三档并列套餐：免费版 / 进阶版 399 元一年 / 企业版 1299 元一年"""
    data = config.plans()
    # 循环发布条目较长：主句单独一行，说明作为副行呈现
    loop_feat = {
        "main": "含视频循环发布功能，完全解放双手",
        "sub": ("对生成的海量视频自动分类，每天自动发布不同分类的内容；"
                "所有分类都发布过一遍后，自动回到第一个分类继续循环。"
                "极大降低账号话题重复度，让每天发布的内容看起来都不一样。"),
    }
    feats = {
        "free": ["一台电脑视频多维混剪，数字人、音乐、字幕、封面全部可用", "批量发布，支持 15 个主流平台",
                 "不含声音克隆", "不含自定义音色", "不含视频循环发布"],
        "pro": ["一台电脑视频多维混剪，数字人、音乐、字幕、封面全部可用", "批量发布，支持 15 个主流平台",
                "含声音克隆", "含自定义音色，不限数量", dict(loop_feat)],
        "ent": ["6 台电脑视频多维混剪，数字人、音乐、字幕、封面全部可用", "批量发布，支持 15 个主流平台",
                "含声音克隆", "含自定义音色，不限数量", dict(loop_feat)],
    }
    desc = {
        "free": "先把工具用起来，核心生成不设期限",
        "pro": "完整自动化：克隆自己的声音，批量出片后自动分类循环发布",
        "ent": "多机位协作，6 台电脑共用一套授权",
    }
    out = []
    for edition in config.SELL_EDITIONS:
        plan = "free" if edition == "free" else "1y"
        amount = _plan_amount(plan, edition)
        out.append({
            "plan": plan,
            "plan_name": "免费" if edition == "free" else "1 年",
            "edition": edition,
            "edition_name": config.EDITION_NAMES[edition],
            "desc": desc.get(edition, ""),
            "features": feats.get(edition, []),
            "amount_fen": amount,
            "amount_text": ("¥%.2f" % (amount / 100.0)) if amount else "免费",
            "price_text": ("%d" % round(amount / 100.0)) if amount else "0",
            "price_unit": "元 / 年" if amount else "元",
            "max_machines": config.SEAT_LIMITS[edition],
            "duration_days": 0 if edition == "free" else 365,
            "voice_clone": edition != "free",
            "classify": edition != "free",
        })
    return {"ok": True, "currency": data.get("currency", "CNY"), "plans": out, "addons": []}


_PLAN_RANK = config.PLAN_RANK
_EDITION_RANK = config.EDITION_RANK
_PLAN_DAYS = {"1y": 365, "3y": 1095}

# 可售组合（免费版 0 元，不发订单）
SELL_COMBOS = (("pro", "1y"), ("ent", "1y"))


def _rank(edition, plan):
    """(版本等级, 年限等级)，用于判定新购/续费/升级/降级"""
    return (_EDITION_RANK.get(edition or "", 0), _PLAN_RANK.get(plan or "", 0))


def _paid_total_fen(license_id):
    """该授权累计真实支付金额（不含声音克隆月包）"""
    with db.conn() as c:
        row = c.execute("""SELECT COALESCE(SUM(amount_fen),0) AS n FROM orders
                           WHERE license_id=? AND status='paid' AND plan!='voice_month'""",
                        (license_id,)).fetchone()
    return int(row["n"] or 0)


def _paid_span_days(license_id):
    """该授权累计购买的有期限天数（永久订单不计入）"""
    with db.conn() as c:
        rows = c.execute("""SELECT plan FROM orders
                            WHERE license_id=? AND status='paid' AND plan!='voice_month'""",
                         (license_id,)).fetchall()
    return sum(_PLAN_DAYS.get(r["plan"], 0) for r in rows)


def _upgrade_credit(lic, now=None):
    """升级抵扣：按用户真实支付金额 × 剩余天数 / 已购总天数折算。

    - 永久授权直接全额抵扣（没有剩余天数概念）；
    - 多次续费的累计实付 / 累计天数为基数，避免按挂牌价虚增抵扣；
    - 管理端直接签发的授权没有订单，回退用当前挂牌价做基数。
    """
    now = int(now or _now())
    if not lic:
        return 0
    paid = _paid_total_fen(lic["id"])
    base = paid if paid > 0 else _plan_amount(lic["plan"], lic["edition"])
    if base <= 0:
        return 0
    expire_ts = int(lic["expire_ts"] or 0)
    if expire_ts <= 0:
        return base
    total_days = _paid_span_days(lic["id"]) or _PLAN_DAYS.get(lic["plan"], 365)
    remain_days = max(0.0, (expire_ts - now) / 86400.0)
    remain_days = min(remain_days, float(total_days))
    return max(0, min(base, int(round(base * remain_days / float(total_days)))))


def upgrade_options(license_key, now=None):
    """返回当前授权的升级/续费报价：原价、抵扣、应付补差。"""
    now = int(now or _now())
    license_key = (license_key or "").strip().upper()
    out = {"ok": True, "has_license": False, "options": [], "paid_fen": 0,
           "credit_fen": 0, "credit_text": "¥0.00", "paid_text": "¥0.00"}
    if not license_key:
        return out
    with db.conn() as c:
        lic = c.execute("SELECT * FROM licenses WHERE license_key=?", (license_key,)).fetchone()
    if not lic:
        raise ValueError("授权码不存在")
    credit = _upgrade_credit(lic, now)
    paid = _paid_total_fen(lic["id"])
    expire_ts = int(lic["expire_ts"] or 0)
    remain_days = 0.0 if expire_ts <= 0 else max(0.0, (expire_ts - now) / 86400.0)
    cur_rank = _rank(lic["edition"], lic["plan"])
    options = []
    for edition, plan in SELL_COMBOS:
            amount = _plan_amount(plan, edition)
            if amount <= 0:
                continue
            r = _rank(edition, plan)
            is_upgrade = r > cur_rank
            is_renew = (r == cur_rank)
            plan_ok = _PLAN_RANK.get(plan, 0) >= _PLAN_RANK.get(lic["plan"], 0)
            use_credit = credit if is_upgrade else 0
            allowed = bool((is_upgrade or is_renew) and plan_ok)
            reason = ""
            if not plan_ok:
                reason = "不支持降年限：请选择不低于当前年限的套餐"
            elif not allowed:
                reason = "已高于当前套餐，无需变更"
            options.append({
                "plan": plan,
                "edition": edition,
                "plan_name": config.PLAN_NAMES.get(plan, plan),
                "edition_name": config.EDITION_NAMES.get(edition, edition),
                "amount_fen": amount,
                "amount_text": "¥%.2f" % (amount / 100.0),
                "credit_fen": use_credit,
                "credit_text": "¥%.2f" % (use_credit / 100.0),
                "pay_fen": max(0, amount - use_credit) if is_upgrade else amount,
                "kind": "upgrade" if is_upgrade else ("renew" if is_renew else "downgrade"),
                "allowed": allowed,
                "reason": reason,
                "max_machines": config.SEAT_LIMITS.get(edition, 0),
            })
    out.update({
        "has_license": True,
        "current": {
            "license_key": lic["license_key"],
            "edition": lic["edition"],
            "plan": lic["plan"],
            "edition_name": config.EDITION_NAMES.get(lic["edition"], ""),
            "plan_name": config.PLAN_NAMES.get(lic["plan"], ""),
            "expire_ts": expire_ts,
            "expire_at": time.strftime("%Y-%m-%d", time.localtime(expire_ts)) if expire_ts else None,
            "remain_days": int(remain_days),
            "permanent": expire_ts <= 0,
        },
        "paid_fen": paid,
        "paid_text": "¥%.2f" % (paid / 100.0),
        "credit_fen": credit,
        "credit_text": "¥%.2f" % (credit / 100.0),
        "options": options,
    })
    return out


def _create_voice_order(machine_id, license_key, buyer_note=""):
    # 声音克隆已并入进阶版 / 企业版，不再单独售卖，免费版也不支持加购
    raise ValueError("声音克隆已包含在进阶版与企业版中，免费版不支持单独加购")
    license_key = (license_key or "").strip().upper()
    if not license_key:
        raise ValueError("请先购买软件授权，再单独加购声音克隆")
    with db.conn() as c:
        lic = c.execute("SELECT * FROM licenses WHERE license_key=?", (license_key,)).fetchone()
    if not lic:
        raise ValueError("软件授权码不存在")
    if lic["status"] != "active":
        raise ValueError("软件授权尚未生效")
    if _license_expired(lic):
        raise ValueError("软件授权已到期，请先续费软件授权")
    amount = config.voice_month_amount()
    if amount <= 0:
        raise ValueError("声音克隆价格尚未设置，请联系管理员")
    now = _now()
    order_no = "DGV" + time.strftime("%y%m%d%H%M%S") + secrets.token_hex(3).upper()
    order = {
        "order_no": order_no, "license_id": lic["id"], "license_key": lic["license_key"],
        "machine_id": machine_id, "edition": lic["edition"], "plan": "voice_month",
        "amount_fen": amount, "created_at": _date(now),
    }
    pay = payments.create_payment(order)
    note = (buyer_note or "声音克隆月包").strip()[:200]
    with db.conn() as c:
        c.execute("""INSERT INTO orders(order_no,license_id,license_key,machine_id,edition,plan,amount_fen,status,
                     provider,provider_trade_no,qr_payload,buyer_note,created_at,updated_at)
                     VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                  (order_no, lic["id"], lic["license_key"], machine_id, lic["edition"], "voice_month", amount,
                   "pending", pay.get("provider", "manual"), pay.get("provider_trade_no", ""),
                   pay.get("qr_payload", ""), note, _date(now), _date(now)))
        c.commit()
    db.audit("order_create", order_no, "voice_month/%s" % lic["edition"])
    return get_order(order_no, machine_id=machine_id, include_token=False) | {
        "payment_message": pay.get("message", ""), "qr_image": "/api/qr/%s.png" % order_no}


def create_order(machine_id, plan, edition, license_key="", buyer_note="", upgrade=False):
    machine_id = (machine_id or "").strip().upper()
    plan = (plan or "").strip()
    edition = (edition or "").strip()
    license_key = (license_key or "").strip().upper()
    if len(machine_id) < 6:
        raise ValueError("设备码无效")
    if plan == "voice_month":
        return _create_voice_order(machine_id, license_key, buyer_note)
    if plan not in config.PLAN_NAMES:
        raise ValueError("套餐类型无效")
    if edition not in config.EDITION_NAMES:
        raise ValueError("版本类型无效")
    amount = _plan_amount(plan, edition)
    if amount <= 0:
        raise ValueError("该套餐价格尚未设置，请联系管理员")
    now = _now()
    order_no = "DGV" + time.strftime("%y%m%d%H%M%S") + secrets.token_hex(3).upper()
    lic = None
    kind = "new"
    credit = 0
    buyer_note = (buyer_note or "").strip()
    if license_key:
        with db.conn() as c:
            lic = c.execute("SELECT * FROM licenses WHERE license_key=?", (license_key,)).fetchone()
        if not lic:
            raise ValueError("续费授权码不存在")
        if lic["status"] != "active":
            raise ValueError("该授权当前不可续费")
        cur_rank = _rank(lic["edition"], lic["plan"])
        tgt_rank = _rank(edition, plan)
        if tgt_rank == cur_rank:
            # 同版本同年限＝续费
            if int(lic["expire_ts"] or 0) == 0:
                raise ValueError("永久版无需续费，可直接继续使用")
            kind = "renew"
        elif tgt_rank > cur_rank:
            # 任意升档（1年→3年→永久、个人→团队、个人→团队永久）
            if not upgrade:
                raise ValueError("升级套餐请走升级入口")
            if _PLAN_RANK.get(plan, 0) < _PLAN_RANK.get(lic["plan"], 0):
                raise ValueError("不支持降年限：请选择不低于当前年限的套餐")
            kind = "upgrade"
            credit = _upgrade_credit(lic, now)
            amount = max(0, amount - credit)
            buyer_note = ("升级补差：已购实付按剩余天数抵扣 %.2f 元；%s" % (credit / 100.0, buyer_note))[:200]
        else:
            if _EDITION_RANK.get(lic["edition"], 0) > _EDITION_RANK.get(edition, 0):
                raise ValueError("企业版暂不支持降级为进阶版")
            raise ValueError("暂不支持降级或平级变更，请选择更高版本")
        license_id = lic["id"]
    else:
        license_id = _id("LIC")
        max_machines = config.SEAT_LIMITS[edition]
        with db.conn() as c:
            c.execute("""INSERT INTO licenses(id,license_key,edition,plan,max_machines,expire_ts,status,order_no,created_at,updated_at)
                         VALUES(?,?,?,?,?,?,?,?,?,?)""",
                      (license_id, license_key or _license_key(), edition, plan, max_machines,
                       0, "pending", order_no, _date(now), _date(now)))
            c.commit()
        with db.conn() as c:
            lic = c.execute("SELECT * FROM licenses WHERE id=?", (license_id,)).fetchone()
    order = {
        "order_no": order_no, "license_id": license_id, "license_key": lic["license_key"],
        "machine_id": machine_id, "edition": edition, "plan": plan,
        "amount_fen": amount, "credit_fen": credit, "kind": kind, "created_at": _date(now),
    }
    # 抵扣后 0 元：不用走支付，直接落单并立即生效
    if amount <= 0:
        pay = {"provider": "free", "provider_trade_no": "", "qr_payload": "",
               "message": "已按剩余价值抵扣完成升级，无需支付"}
    else:
        pay = payments.create_payment(order)
    with db.conn() as c:
        c.execute("""INSERT INTO orders(order_no,license_id,license_key,machine_id,edition,plan,amount_fen,
                     credit_fen,kind,status,provider,provider_trade_no,qr_payload,buyer_note,created_at,updated_at)
                     VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                  (order_no, license_id, lic["license_key"], machine_id, edition, plan, amount,
                   credit, kind, "pending", pay.get("provider", "manual"), pay.get("provider_trade_no", ""),
                   pay.get("qr_payload", ""), buyer_note[:200], _date(now), _date(now)))
        c.commit()
    db.audit("order_create", order_no, "%s/%s %s credit=%d pay=%d" % (plan, edition, kind, credit, amount))
    if amount <= 0:
        mark_paid(order_no, "FREE-UPGRADE", 0, "upgrade_free")
    return get_order(order_no, machine_id=machine_id, include_token=True) | {
        "payment_message": pay.get("message", ""), "qr_image": ("/api/qr/%s.png" % order_no) if amount > 0 else ""}


def _order_public(row, machine_id=None, include_token=False):
    if not row:
        return None
    d = {
        "order_no": row["order_no"], "license_id": row["license_id"], "license_key": row["license_key"],
        "machine_id": row["machine_id"], "edition": row["edition"], "plan": row["plan"],
        "plan_name": config.PLAN_NAMES.get(row["plan"], row["plan"]),
        "edition_name": config.EDITION_NAMES.get(row["edition"], row["edition"]),
        "amount_fen": int(row["amount_fen"]),
        "amount_text": "¥%.2f" % (int(row["amount_fen"]) / 100.0),
        "credit_fen": int(_row_get(row, "credit_fen", 0) or 0),
        "credit_text": "¥%.2f" % (int(_row_get(row, "credit_fen", 0) or 0) / 100.0),
        "kind": (_row_get(row, "kind", "") or ""),
        "status": row["status"], "provider": row["provider"],
        "provider_trade_no": row["provider_trade_no"],
        "qr_payload": row["qr_payload"],
        "created_at": row["created_at"], "paid_at": row["paid_at"],
        "buyer_note": row["buyer_note"],
    }
    # 授权码对应的设备席位：团队版 15 台、个人版 2 台；当前机器支付成功后会占用 1 台。
    with db.conn() as c:
        lic = c.execute("SELECT * FROM licenses WHERE id=?", (row["license_id"],)).fetchone()
    if lic:
        d["max_machines"] = int(lic["max_machines"])
        d["seats_used"] = _seat_count(row["license_id"])
        d["remaining_machines"] = max(0, d["max_machines"] - d["seats_used"])
        vc_until = int(_row_get(lic, "voice_clone_until", 0) or 0)
        d["voice_clone_until"] = vc_until
        d["voice_clone_active"] = bool(vc_until > _now())
        d["voice_clone_expire_at"] = time.strftime("%Y-%m-%d", time.localtime(vc_until)) if vc_until else None
    else:
        d["max_machines"] = 0
        d["seats_used"] = 0
        d["remaining_machines"] = 0
    if include_token and row["status"] == "paid" and machine_id:
        with db.conn() as c:
            lic = c.execute("SELECT * FROM licenses WHERE id=?", (row["license_id"],)).fetchone()
        if lic and lic["status"] == "active" and _machine_authorized(row["license_id"], machine_id):
            try:
                d["license_token"], d["license_payload"] = issue_token(row["license_id"], machine_id, row["order_no"])
            except Exception as e:
                d["license_error"] = str(e)
    return d


def get_order(order_no, machine_id=None, include_token=False):
    with db.conn() as c:
        row = c.execute("SELECT * FROM orders WHERE order_no=?", (order_no,)).fetchone()
    return _order_public(row, machine_id, include_token)


def refresh_order(order_no, machine_id=None):
    with db.conn() as c:
        row = c.execute("SELECT * FROM orders WHERE order_no=?", (order_no,)).fetchone()
    if not row:
        raise ValueError("订单不存在")
    if row["status"] == "pending":
        q = payments.query_payment(dict(row))
        if q.get("paid"):
            mark_paid(order_no, q.get("trade_no", ""), int(q.get("amount_fen") or 0), "query")
    return get_order(order_no, machine_id=machine_id, include_token=True)


def mark_paid(order_no, provider_trade_no="", paid_amount_fen=0, source="notify"):
    now = _now()
    with db.conn() as c:
        order = c.execute("SELECT * FROM orders WHERE order_no=?", (order_no,)).fetchone()
        if not order:
            raise ValueError("订单不存在")
        if order["status"] == "paid":
            return _order_public(order)
        if order["status"] != "pending":
            raise ValueError("订单状态不可支付：%s" % order["status"])
        if paid_amount_fen and int(paid_amount_fen) != int(order["amount_fen"]):
            raise ValueError("支付金额与订单金额不一致")
        license = c.execute("SELECT * FROM licenses WHERE id=?", (order["license_id"],)).fetchone()
        if not license:
            raise ValueError("授权不存在")
        # 声音克隆月包：只顺延声音克隆权益，不改软件授权本身
        if order["plan"] == "voice_month":
            base = int(_row_get(license, "voice_clone_until", 0) or 0)
            until = max(now, base) + config.VOICE_MONTH_DAYS * 86400
            c.execute("UPDATE licenses SET voice_clone_until=?,updated_at=? WHERE id=?",
                      (until, _date(now), order["license_id"]))
            c.execute("UPDATE orders SET status='paid',provider_trade_no=?,paid_at=?,updated_at=? WHERE order_no=?",
                      (provider_trade_no or order["provider_trade_no"], _date(now), _date(now), order["order_no"]))
            c.commit()
            _bind_machine(order["license_id"], order["machine_id"])
            db.audit(source, order_no, "voice_month paid %d" % int(order["amount_fen"]))
            return get_order(order_no, machine_id=order["machine_id"], include_token=True)
        cur_rank = _rank(license["edition"], license["plan"])
        tgt_rank = _rank(order["edition"], order["plan"])
        if tgt_rank < cur_rank:
            raise ValueError("暂不支持降级")
        is_upgrade = tgt_rank > cur_rank
        # 升级：已购剩余价值已按实付抵扣，新周期从支付日重新起算
        if is_upgrade:
            if order["plan"] == "life":
                expire_ts = 0
            else:
                days = _PLAN_DAYS.get(order["plan"], 365)
                expire_ts = now + days * 86400
            c.execute("""UPDATE licenses SET edition=?,plan=?,max_machines=?,expire_ts=?,status='active',
                         order_no=?,updated_at=? WHERE id=?""",
                      (order["edition"], order["plan"], config.SEAT_LIMITS[order["edition"]],
                       expire_ts, order["order_no"], _date(now), order["license_id"]))
        # 续费：从原到期日顺延，不吞剩余天数；永久版直接永久
        elif order["plan"] == "life" or license["plan"] == "life":
            expire_ts = 0
            c.execute("UPDATE licenses SET plan=?,expire_ts=?,status='active',order_no=?,updated_at=? WHERE id=?",
                      (order["plan"], expire_ts, order["order_no"], _date(now), order["license_id"]))
        else:
            days = _PLAN_DAYS.get(order["plan"], 365)
            base = int(license["expire_ts"] or 0)
            start = max(now, base) if base else now
            expire_ts = start + days * 86400
            c.execute("UPDATE licenses SET plan=?,expire_ts=?,status='active',order_no=?,updated_at=? WHERE id=?",
                      (order["plan"], expire_ts, order["order_no"], _date(now), order["license_id"]))
        c.execute("UPDATE orders SET status='paid',provider_trade_no=?,paid_at=?,updated_at=? WHERE order_no=?",
                  (provider_trade_no or order["provider_trade_no"], _date(now), _date(now), order["order_no"]))
        c.commit()
    _bind_machine(order["license_id"], order["machine_id"])
    db.audit(source, order_no, "paid %d" % int(order["amount_fen"]))
    return get_order(order_no, machine_id=order["machine_id"], include_token=True)


def activate_license(license_key, machine_id):
    license_key = (license_key or "").strip().upper()
    machine_id = (machine_id or "").strip().upper()
    with db.conn() as c:
        lic = c.execute("SELECT * FROM licenses WHERE license_key=?", (license_key,)).fetchone()
    if not lic:
        raise ValueError("授权码不存在")
    if lic["status"] != "active":
        raise ValueError("授权码尚未生效，请先完成支付")
    if _license_expired(lic):
        raise ValueError("授权已到期，请续费")
    if not _machine_authorized(lic["id"], machine_id):
        if _seat_count(lic["id"]) >= int(lic["max_machines"]):
            raise ValueError("该授权已绑定 %d 台设备，席位已满" % int(lic["max_machines"]))
        _bind_machine(lic["id"], machine_id)
    token, payload = issue_token(lic["id"], machine_id)
    return token, payload, license_public(lic, machine_id)


def license_public(lic, machine_id=""):
    expired = _license_expired(lic)
    return {
        "license_key": lic["license_key"], "license_id": lic["id"],
        "edition": lic["edition"], "edition_name": config.EDITION_NAMES.get(lic["edition"], ""),
        "plan": lic["plan"], "plan_name": config.PLAN_NAMES.get(lic["plan"], ""),
        "status": "expired" if expired else lic["status"],
        "expire_ts": int(lic["expire_ts"] or 0),
        "expire_at": time.strftime("%Y-%m-%d", time.localtime(int(lic["expire_ts"]))) if int(lic["expire_ts"] or 0) else None,
        "max_machines": int(lic["max_machines"]), "seats_used": _seat_count(lic["id"]),
        "voice_clone_until": int(_row_get(lic, "voice_clone_until", 0) or 0),
        "voice_clone_active": bool(int(_row_get(lic, "voice_clone_until", 0) or 0) > _now()),
        "voice_clone_expire_at": time.strftime("%Y-%m-%d", time.localtime(int(_row_get(lic, "voice_clone_until", 0)))) if int(_row_get(lic, "voice_clone_until", 0) or 0) else None,
        "machine_id": machine_id,
    }


def license_status(license_key, machine_id=""):
    license_key = (license_key or "").strip().upper()
    with db.conn() as c:
        lic = c.execute("SELECT * FROM licenses WHERE license_key=?", (license_key,)).fetchone()
    if not lic:
        raise ValueError("授权码不存在")
    if lic["status"] != "active":
        raise ValueError("授权尚未生效")
    if _license_expired(lic):
        raise ValueError("授权已到期")
    info = license_public(lic, machine_id)
    token = None
    if machine_id and _machine_authorized(lic["id"], machine_id):
        token, _payload = issue_token(lic["id"], machine_id)
    return {"license": info, "license_token": token}


def admin_orders(q="", status="", edition="", plan="", page=1, page_size=20):
    q = (q or "").strip()
    where = []
    args = []
    if q:
        where.append("(order_no LIKE ? OR license_key LIKE ? OR machine_id LIKE ? OR provider_trade_no LIKE ? OR buyer_note LIKE ?)")
        like = "%" + q + "%"
        args += [like, like, like, like, like]
    for field, val in (("status", status), ("edition", edition), ("plan", plan)):
        if val:
            where.append("%s=?" % field)
            args.append(val)
    sql_where = (" WHERE " + " AND ".join(where)) if where else ""
    page = max(1, int(page or 1))
    page_size = min(100, max(5, int(page_size or 20)))
    with db.conn() as c:
        total = c.execute("SELECT COUNT(*) AS n FROM orders" + sql_where, args).fetchone()["n"]
        rows = c.execute("SELECT * FROM orders" + sql_where + " ORDER BY created_at DESC LIMIT ? OFFSET ?",
                         args + [page_size, (page - 1) * page_size]).fetchall()
    items = []
    for r in rows:
        d = _order_public(r)
        d["machine_count"] = _seat_count(r["license_id"])
        items.append(d)
    return {"ok": True, "total": total, "page": page, "page_size": page_size,
            "pages": max(1, (total + page_size - 1) // page_size), "items": items}


def admin_order_detail(order_no):
    d = get_order(order_no)
    if not d:
        raise ValueError("订单不存在")
    with db.conn() as c:
        lic = c.execute("SELECT * FROM licenses WHERE id=?", (d.get("license_id") or "",)).fetchone() if d.get("license_id") else None
        order = c.execute("SELECT * FROM orders WHERE order_no=?", (order_no,)).fetchone()
    d["license"] = license_public(lic) if lic else None
    d["raw_notify"] = order["raw_notify"] if order else ""
    return d


def admin_stats():
    with db.conn() as c:
        total = c.execute("SELECT COUNT(*) AS n FROM orders").fetchone()["n"]
        paid = c.execute("SELECT COUNT(*) AS n FROM orders WHERE status='paid'").fetchone()["n"]
        pending = c.execute("SELECT COUNT(*) AS n FROM orders WHERE status='pending'").fetchone()["n"]
        revenue = c.execute("SELECT COALESCE(SUM(amount_fen),0) AS n FROM orders WHERE status='paid'").fetchone()["n"]
        licenses = c.execute("SELECT COUNT(*) AS n FROM licenses WHERE status='active'").fetchone()["n"]
        feedback_new = c.execute("SELECT COUNT(*) AS n FROM feedback WHERE status='new'").fetchone()["n"]
    return {"total_orders": total, "paid_orders": paid, "pending_orders": pending,
            "revenue_fen": int(revenue), "active_licenses": licenses,
            "feedback_new": int(feedback_new)}


def issue_license(edition, plan, machine_id="", note=""):
    """管理端直接签发一个已激活的授权码（不经订单/支付）。"""
    edition = (edition or "").strip()
    plan = (plan or "").strip()
    machine_id = (machine_id or "").strip().upper()
    if edition not in config.EDITION_NAMES:
        raise ValueError("版本类型无效")
    if plan not in config.PLAN_NAMES:
        raise ValueError("套餐类型无效")
    if machine_id and len(machine_id) < 6:
        raise ValueError("客户设备码无效")

    now = _now()
    if edition == "free" or plan == "free":
        edition, plan = "free", "free"
        max_machines = int(config.SEAT_LIMITS["free"])
        expire_ts = 0
    else:
        days = {"1y": 365, "3y": 1095, "life": 0}.get(plan, 365)
        expire_ts = 0 if plan == "life" else now + days * 86400
        max_machines = int(config.SEAT_LIMITS[edition])
    order_no = "ISSUE" + time.strftime("%y%m%d%H%M%S") + secrets.token_hex(2).upper()
    lic_id = _id("LIC")
    key = ""
    for _ in range(5):
        key = _license_key()
        try:
            with db.conn() as c:
                c.execute("""INSERT INTO licenses(id,license_key,edition,plan,max_machines,expire_ts,status,order_no,created_at,updated_at)
                             VALUES(?,?,?,?,?,?,?,?,?,?)""",
                          (lic_id, key, edition, plan, max_machines, expire_ts, "active",
                           order_no, _date(now), _date(now)))
                c.commit()
            break
        except Exception:
            key = ""
    if not key:
        raise ValueError("授权码生成失败，请重试")

    if machine_id:
        _bind_machine(lic_id, machine_id)
    with db.conn() as c:
        lic = c.execute("SELECT * FROM licenses WHERE id=?", (lic_id,)).fetchone()
    db.audit("license_issue", key, "%s/%s/%s/%s" % (edition, plan, machine_id, (note or "")[:80]))
    out = license_public(lic, machine_id)
    out["license_id"] = lic_id
    out["order_no"] = order_no
    out["note"] = (note or "")[:120]
    out["issued_at"] = _date(now)
    out["duration_text"] = {"free": "永久免费", "1y": "1 年", "3y": "3 年", "life": "永久"}.get(plan, "1 年")
    return out


def submit_feedback(content, machine_id="", edition="", plan="", contact="", page=""):
    content = (content or "").strip()
    if not content:
        raise ValueError("建议内容不能为空")
    if len(content) > 1000:
        content = content[:1000]
    machine_id = (machine_id or "").strip().upper()[:64]
    edition = (edition or "").strip()[:24]
    plan = (plan or "").strip()[:24]
    contact = (contact or "").strip()[:80]
    page = (page or "").strip()[:40]
    now = _date()
    with db.conn() as c:
        cur = c.execute("""INSERT INTO feedback(machine_id,edition,plan,content,contact,page,status,created_at,updated_at)
                           VALUES(?,?,?,?,?,?,?,?,?)""",
                        (machine_id, edition, plan, content, contact, page, "new", now, now))
        c.commit()
        fid = int(cur.lastrowid)
    db.audit("feedback_new", str(fid), machine_id)
    return {"id": fid, "created_at": now}


def admin_feedback(status="", q="", page=1, page_size=20):
    status = (status or "").strip()
    q = (q or "").strip()
    where = []
    args = []
    if status:
        where.append("status=?")
        args.append(status)
    if q:
        where.append("(content LIKE ? OR machine_id LIKE ? OR contact LIKE ?)")
        like = "%" + q + "%"
        args += [like, like, like]
    sql_where = (" WHERE " + " AND ".join(where)) if where else ""
    page = max(1, int(page or 1))
    page_size = min(100, max(5, int(page_size or 20)))
    with db.conn() as c:
        total = c.execute("SELECT COUNT(*) AS n FROM feedback" + sql_where, args).fetchone()["n"]
        rows = c.execute("SELECT * FROM feedback" + sql_where + " ORDER BY id DESC LIMIT ? OFFSET ?",
                         args + [page_size, (page - 1) * page_size]).fetchall()
    items = []
    for r in rows:
        items.append({
            "id": int(r["id"]), "machine_id": r["machine_id"] or "",
            "edition": r["edition"] or "", "plan": r["plan"] or "",
            "edition_name": config.EDITION_NAMES.get(r["edition"], r["edition"] or ""),
            "plan_name": config.PLAN_NAMES.get(r["plan"], r["plan"] or ""),
            "content": r["content"] or "", "contact": r["contact"] or "",
            "page": r["page"] or "", "status": r["status"] or "new",
            "created_at": r["created_at"] or "",
        })
    return {"ok": True, "total": total, "page": page, "page_size": page_size,
            "pages": max(1, (total + page_size - 1) // page_size), "items": items}


def admin_feedback_set_status(fid, status):
    status = (status or "").strip()
    if status not in ("new", "read", "done"):
        raise ValueError("状态无效")
    with db.conn() as c:
        row = c.execute("SELECT 1 FROM feedback WHERE id=?", (int(fid),)).fetchone()
        if not row:
            raise ValueError("建议不存在")
        c.execute("UPDATE feedback SET status=?,updated_at=? WHERE id=?", (status, _date(), int(fid)))
        c.commit()
    return {"ok": True, "id": int(fid), "status": status}


def admin_feedback_delete(fid):
    with db.conn() as c:
        row = c.execute("SELECT 1 FROM feedback WHERE id=?", (int(fid),)).fetchone()
        if not row:
            raise ValueError("建议不存在")
        c.execute("DELETE FROM feedback WHERE id=?", (int(fid),))
        c.commit()
    return {"ok": True, "id": int(fid)}
