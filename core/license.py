# -*- coding: utf-8 -*-
"""客户端授权状态：免费版（1 台机器，功能受限）+ 进阶版 / 企业版票据离线验签

档位：
  免费版  free  1 台机器，不含声音克隆、不含归类循环发布
  进阶版  pro   1 台机器，含声音克隆 + 视频归类与循环自动发布
  企业版  ent   6 台机器，含进阶版全部能力

新授权不再使用客户端内置 HMAC 密钥。授权由云端服务签发：
  DGV2.<payload>.<signature>
客户端只内置公钥，私钥只存在授权服务端，客户端无法自行伪造授权。
"""
import hashlib
import os
import time

from core import license_token

TRIAL_DAYS = 90              # 保留兼容字段，免费版已不再按天数到期
TRIAL_QUOTA_SEC = 0          # 0 = 不做任何生成时长/数量限制

PLAN_NAMES = {"free": "免费版", "1y": "1年版", "3y": "3年版", "life": "永久版"}
PLAN_DAYS = {"1y": 365, "3y": 1095, "life": None}

# 新三档；personal / team 为历史别名，旧票据仍可验签并按新档位解释
EDITION_NAMES = {
    "free": "免费版",
    "pro": "进阶版",
    "ent": "企业版",
    "personal": "进阶版",
    "team": "企业版",
}
SEAT_LIMITS = {"free": 1, "pro": 1, "ent": 6, "personal": 1, "team": 6}
EDITION_ALIAS = {"free": "free", "pro": "pro", "ent": "ent", "personal": "pro", "team": "ent"}
EDITION_RANK = {"free": 0, "pro": 1, "ent": 2}

# 需要付费档位才开放的功能
FEATURE_MIN_EDITION = {"voice_clone": "pro", "classify": "pro"}

# ---------------------------------------------------------------------------
# 免费版永久权益快照（grandfather / entitlement snapshot）
#
# 【不可回退条款 · 请勿删除】
#   1. 免费版永不到期，永不锁生成。can_generate() 对 status="trial" 永远返回 True。
#   2. 用户首次运行本软件时，当时的免费版功能集会以 free_grant 写入本地 config；
#      此后无论软件升级、功能增减、收费模式回滚（含回滚到旧「个人版/团队版」体系），
#      该用户的免费版权益只增不减，取「快照 ∪ 当前免费集」。
#   3. 将来若把某项功能从免费版移出（例如 voice_clone / classify），老用户凭快照仍可使用。
#   4. 绝不允许恢复旧版「90 天试用到期 → TrialExpired 锁生成」的逻辑：
#      那会把所有没买付费版的老用户直接锁死，违反本条承诺。
# ---------------------------------------------------------------------------
FREE_GRANT_VERSION = "free-2026.12"

# 各授权版本的免费版功能集（版本化登记：历史条目永久保留，不得删除或改写）
FREE_GRANT_TABLE = {
    "free-2026.12": ["mix", "digital_human", "subtitle", "cover", "publish", "library"],
}

FREE_PROMISE = ("免费版永不到期、永不锁生成；后续版本与收费模式变更不得收回其下载时的功能")


def free_features_for(ver):
    """按授权版本取免费版功能集；未知版本按当前版本处理"""
    key = str(ver or "")
    return list(FREE_GRANT_TABLE.get(key) or FREE_GRANT_TABLE[FREE_GRANT_VERSION])


def free_features_now():
    """当前这一版软件给免费版开放的功能集（单一真源）"""
    return free_features_for(FREE_GRANT_VERSION)


def ensure_free_grant(cfg):
    """首次运行登记免费版权益快照；之后只做并集合并，永不缩减。

    - 本地无快照时：若云端留存了更早的首见版本（同机重装场景），按云端版本建快照，
      否则按当前版本建快照。
    - 已有快照时：只会把新功能并进去，绝不移除；若快照是本地自动生成且云端版本更早，
      则以云端为准（老用户重装后不会被当成新用户）。
    调用方负责把 cfg 写回 config.json；本函数每次变更都会换新 dict，便于上层比对保存。
    """
    grant = cfg.get("free_grant")
    cur = free_features_now()
    server_ver = str(cfg.get("free_grant_server_ver") or "")
    if not isinstance(grant, dict) or not grant.get("ver"):
        ver = server_ver if server_ver in FREE_GRANT_TABLE else FREE_GRANT_VERSION
        cfg["free_grant"] = {
            "ver": ver,
            "features": free_features_for(ver),
            "since_ts": int(cfg.get("first_run_ts") or time.time()),
            "auto": True,
            "promise": FREE_PROMISE,
        }
        return cfg["free_grant"]
    old = grant.get("features") if isinstance(grant.get("features"), list) else []
    ver = str(grant.get("ver") or FREE_GRANT_VERSION)
    if grant.get("auto") and server_ver in FREE_GRANT_TABLE and server_ver != ver:
        ver = server_ver
    merged = sorted(set(old) | set(free_features_for(ver)) | set(cur))
    if merged != sorted(old) or ver != str(grant.get("ver") or ""):
        cfg["free_grant"] = dict(grant, ver=ver, features=merged)
        return cfg["free_grant"]
    return grant


def free_feature_allowed(cfg, feature):
    """免费版是否可用的功能：快照 ∪ 当前免费集，只增不减"""
    grant = cfg.get("free_grant") if isinstance(cfg.get("free_grant"), dict) else {}
    feats = set(grant.get("features") or []) | set(free_features_for(grant.get("ver"))) | set(free_features_now())
    return feature in feats


def free_grant_version(cfg):
    grant = cfg.get("free_grant") if isinstance(cfg.get("free_grant"), dict) else {}
    return str(grant.get("ver") or "")

# 兼容旧界面字段
TIER_NAMES = PLAN_NAMES
TIER_DURATION_DAYS = PLAN_DAYS

REG_PATH = r"Software\SuperAILab\License"
REG_VALUE = "trial_start"


def _machine_raw():
    """本机设备指纹：Windows MachineGuid（稳定）+ 磁盘序列号"""
    parts = []
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Cryptography") as k:
            guid, _ = winreg.QueryValueEx(k, "MachineGuid")
            if guid:
                parts.append(guid.strip().lower())
    except Exception:
        pass
    try:
        import subprocess
        si = None
        if os.name == "nt":
            si = subprocess.STARTUPINFO()
            si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            si.wShowWindow = subprocess.SW_HIDE
        out = subprocess.run(
            ["wmic", "diskdrive", "get", "serialnumber"],
            capture_output=True, timeout=8, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            startupinfo=si)
        sn = (out.stdout or b"").decode("utf-8", "ignore").strip()
        if sn:
            parts.append(sn.splitlines()[-1].strip().lower())
    except Exception:
        pass
    if not parts:
        parts.append(os.environ.get("COMPUTERNAME", "unknown").lower())
    return "|".join(parts)


def get_machine_id():
    """12 位设备码（大写字母数字）"""
    raw = _machine_raw()
    h = hashlib.sha256(raw.encode("utf-8")).hexdigest()
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    val = int(h[:14], 16)
    out = []
    for _ in range(12):
        out.append(alphabet[val % len(alphabet)])
        val //= len(alphabet)
    return "".join(out)


def _registry_get():
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, REG_PATH) as k:
            v, _ = winreg.QueryValueEx(k, REG_VALUE)
            return int(v or 0)
    except Exception:
        return 0


def _registry_set(ts):
    try:
        import winreg
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, REG_PATH) as k:
            winreg.SetValueEx(k, REG_VALUE, 0, winreg.REG_QWORD, int(ts))
    except Exception:
        pass


def ensure_trial_start(cfg):
    """首次启动时间：本地配置 + HKCU 注册表双写。

    云端启用后，还会用服务器首见时间做最终兜底（见 record_server_trial_start）。
    调用方负责把返回后的 cfg 写回 config.json。
    """
    local = int(cfg.get("first_run_ts") or 0)
    reg = _registry_get()
    candidates = [x for x in (local, reg) if x > 0]
    start = min(candidates) if candidates else int(time.time())
    if not local or local != start:
        cfg["first_run_ts"] = start
    if not reg or reg != start:
        _registry_set(start)
    return start


def record_server_trial_start(cfg, server_ts):
    """云端返回的 trial 首见时间，取最早，避免删配置/重装重置试用"""
    try:
        server_ts = int(server_ts or 0)
    except Exception:
        server_ts = 0
    if server_ts <= 0:
        return
    old = int(cfg.get("trial_server_start_ts") or 0)
    cfg["trial_server_start_ts"] = min(x for x in (old, server_ts) if x > 0) if (old or server_ts) else server_ts


def trial_start_ts(cfg):
    vals = [
        int(cfg.get("first_run_ts") or 0),
        int(cfg.get("trial_server_start_ts") or 0),
        _registry_get(),
    ]
    vals = [x for x in vals if x > 0]
    return min(vals) if vals else 0


def touch_clock(cfg, now=None):
    """记录可信时间；系统时钟回拨时不允许剩余时间变多。返回 (effective_now, rollback)"""
    now = int(now if now is not None else time.time())
    last = int(cfg.get("last_trusted_ts") or 0)
    rollback = bool(last and now < last - 3600)
    effective = max(now, last) if rollback else now
    if effective > last:
        cfg["last_trusted_ts"] = effective
    return effective, rollback


def _fmt(ts):
    return time.strftime("%Y-%m-%d", time.localtime(int(ts))) if ts else None


def plan_duration_days(plan):
    return PLAN_DAYS.get(plan)


def plan_name(plan, edition=""):
    if plan == "free":
        return "免费版"
    p = PLAN_NAMES.get(plan, "授权版")
    e = EDITION_NAMES.get(edition, "")
    return (e + " · " + p) if e else p


def edition_key(edition):
    """把历史别名归一化成新三档 key"""
    return EDITION_ALIAS.get(str(edition or "").strip().lower(), "free")


def edition_rank(edition):
    return EDITION_RANK.get(edition_key(edition), 0)


def state_edition(st):
    """当前生效档位：只有已授权票据才算付费档位，其余一律免费版"""
    if st and st.get("status") == "licensed":
        return edition_key(st.get("edition"))
    if st and st.get("status") == "license_expired":
        return edition_key(st.get("edition"))
    return "free"


def edition_feature_allowed(st, feature):
    """按档位判断功能，免费版不含 voice_clone / classify"""
    need = FEATURE_MIN_EDITION.get(feature)
    if not need:
        return True
    return edition_rank(state_edition(st)) >= edition_rank(need)


def _token_state(cfg, machine_id, now):
    token = (cfg.get("license_token") or "").strip()
    if not token:
        return None
    ok, payload, msg = license_token.parse_token(token)
    if not ok:
        return {"invalid": msg}
    if str(payload.get("machine_id") or "") != str(machine_id):
        return {"invalid": "授权票据与当前设备不匹配"}
    if payload.get("v") != 2:
        return {"invalid": "授权票据版本不支持"}
    expire_ts = int(payload.get("expire_ts") or 0)
    plan = str(payload.get("plan") or "")
    edition = str(payload.get("edition") or "")
    if plan not in PLAN_NAMES or edition not in EDITION_NAMES:
        return {"invalid": "授权套餐类型无效"}
    permanent = plan == "life" or expire_ts <= 0
    expired = (not permanent) and now >= expire_ts
    remaining = None if permanent else max(0.0, (expire_ts - now) / 86400.0)
    return {
        "payload": payload,
        "expired": expired,
        "permanent": permanent,
        "expire_ts": expire_ts,
        "remaining_days": remaining,
        "tier_name": plan_name(plan, edition),
        "plan": plan,
        "edition": edition,
        "license_key": str(payload.get("license_key") or ""),
        "license_id": str(payload.get("license_id") or ""),
        "max_machines": int(payload.get("max_machines") or SEAT_LIMITS.get(edition, 1)),
        "order_no": str(payload.get("order_no") or ""),
    }


def trial_state(cfg, now=None):
    """返回当前授权状态。

    status: licensed / license_expired / trial
    trial 即免费版：永久可用，仅功能受限（无声音克隆、无归类循环发布）
    """
    now = int(now if now is not None else time.time())
    machine_id = get_machine_id()
    voice_until = int(cfg.get("license_voice_clone_until") or 0)
    base = {
        "machine_id": machine_id,
        "trial_total_days": TRIAL_DAYS,
        "trial_total_quota": TRIAL_QUOTA_SEC,
        "used_sec": 0,
        "quota_limited": False,
        "seats_used": 0,
        "max_machines": SEAT_LIMITS["free"],
        "voice_clone_until": voice_until,
        "voice_clone_active": bool(voice_until > now),
        "voice_clone_expire_at": _fmt(voice_until),
    }
    ts = _token_state(cfg, machine_id, now)
    if ts and ts.get("payload"):
        ed = edition_key(ts["edition"])
        paid = SEAT_LIMITS.get(ed, 1)
        if ts["expired"]:
            st = {**base, "status": "license_expired", "licensed": False,
                  "tier": ts["plan"], "plan": ts["plan"], "edition": ts["edition"],
                  "edition_key": ed, "tier_name": ts["tier_name"], "expire_at": _fmt(ts["expire_ts"]),
                  "expire_ts": ts["expire_ts"], "remaining_days": 0,
                  "license_key": ts["license_key"], "license_id": ts["license_id"],
                  "seats": ts["max_machines"], "permanent": False,
                  "seats_used": int(cfg.get("license_seats_used") or 0),
                  "max_machines": ts["max_machines"]}
        else:
            st = {**base, "status": "licensed", "licensed": True,
                  "tier": ts["plan"], "plan": ts["plan"], "edition": ts["edition"],
                  "edition_key": ed, "tier_name": ts["tier_name"],
                  "expire_at": None if ts["permanent"] else _fmt(ts["expire_ts"]),
                  "expire_ts": ts["expire_ts"], "remaining_days": ts["remaining_days"],
                  "license_key": ts["license_key"], "license_id": ts["license_id"],
                  "seats": ts["max_machines"], "permanent": ts["permanent"],
                  "seats_used": int(cfg.get("license_seats_used") or 0),
                  "max_machines": ts["max_machines"]}
        st["can_voice_clone"] = edition_feature_allowed(st, "voice_clone") or bool(voice_until > now)
        st["can_classify"] = edition_feature_allowed(st, "classify")
        st["edition_label"] = EDITION_NAMES.get(st.get("edition") or "", "免费版")
        st["seat_limit"] = paid
        return st
    if ts and ts.get("invalid"):
        base["license_invalid"] = ts["invalid"]

    # 免费版：不设到期日、不限生成，靠档位限制功能
    st = {**base, "status": "trial", "tier": "free", "plan": "free", "edition": "free",
          "edition_key": "free", "tier_name": "免费版", "edition_label": "免费版",
          "expire_at": None, "expire_ts": 0, "remaining_days": None,
          "trial_end_at": None, "licensed": False, "permanent": False,
          "free_edition": True, "seat_limit": SEAT_LIMITS["free"],
          "max_machines": SEAT_LIMITS["free"]}
    st["can_voice_clone"] = bool(voice_until > now) or free_feature_allowed(cfg, "voice_clone")
    st["can_classify"] = free_feature_allowed(cfg, "classify")
    st["free_grant_ver"] = free_grant_version(cfg)
    return st


def can_generate(cfg, duration_sec=None, now=None):
    """生成前校验：免费版（含试用）不限时长、不设到期；到期只发生在已购授权过期。"""
    st = trial_state(cfg, now)
    if st["status"] == "licensed":
        return True, "", "", st
    if st["status"] == "license_expired":
        return (False, "LicenseExpired",
                "授权已到期（%s）。请点击左下角「立即续费」完成续费，续费后自动恢复。" % st.get("expire_at", ""), st)
    return True, "", "", st


def consume_trial(cfg, duration_sec):
    """试用期不再累计任何生成额度；保留函数兼容旧调用。"""
    return True


def feature_allowed(cfg, feature, now=None):
    """已购授权过期后的功能级软锁；免费版不设到期，不受此限。"""
    st = trial_state(cfg, now)
    if st["status"] != "license_expired":
        return True, st, ""
    if feature in ("library", "settings", "license", "admin", "browse_avatar", "browse_voice", "browse_mix"):
        return True, st, ""
    return False, st, "授权已到期，该功能已暂停。视频库仍可查看，续费后恢复。"


def compute_expire_ts(plan, now=None, base_expire_ts=None):
    """按套餐计算到期时间；续费时从原到期日顺延（免费版/永久版返回 0）。"""
    if plan == "free":
        return 0
    days = PLAN_DAYS.get(plan)
    if days is None:
        return 0
    now = int(now if now is not None else time.time())
    base = int(base_expire_ts or 0)
    start = max(now, base) if base else now
    return start + int(days) * 86400


def tier_duration_text(plan):
    return {"free": "永久免费", "1y": "有效期 1 年", "3y": "有效期 3 年", "life": "永久有效"}.get(plan, "")


# ---- 旧版 HMAC 授权码兼容占位（防止旧工具导入报错；主程序已不再接受旧码） ----
def generate_license_code(machine_id, tier="1"):
    raise ValueError("旧版 HMAC 授权码已停用，请在授权服务后台生成新的授权码。")


def verify_license_code(code, machine_id):
    return False, "", "旧版 HMAC 授权码已停用，请使用新的授权服务授权码。"
