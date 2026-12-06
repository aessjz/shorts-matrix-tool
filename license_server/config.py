# -*- coding: utf-8 -*-
"""授权服务配置：套餐价格、支付适配器、管理口令"""
import json
import os

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.environ.get("DGV_LICENSE_DATA") or os.path.join(BASE_DIR, "data")
PLANS_PATH = os.path.join(DATA_DIR, "plans.json")
PAY_PATH = os.path.join(DATA_DIR, "payment.json")

PLAN_NAMES = {"free": "免费版", "1y": "1年版", "3y": "3年版", "life": "永久版", "voice_month": "声音克隆月包"}
VOICE_MONTH_KEY = "voice_clone_month"
VOICE_MONTH_DAYS = 30
VOICE_MONTH_DEFAULT_FEN = 4900

# 三档：免费版 / 进阶版 / 企业版（personal、team 为历史别名，保留以兼容旧订单与旧票据）
EDITION_NAMES = {
    "free": "免费版",
    "pro": "进阶版",
    "ent": "企业版",
    "personal": "进阶版",
    "team": "企业版",
}
SEAT_LIMITS = {"free": 1, "pro": 1, "ent": 6, "personal": 1, "team": 6}
SELL_EDITIONS = ("free", "pro", "ent")
SELL_PLANS = ("free", "1y")
EDITION_RANK = {"free": 0, "pro": 1, "ent": 2, "personal": 1, "team": 2}
PLAN_RANK = {"free": 0, "1y": 1, "3y": 2, "life": 3}

# 默认价格（分）：进阶版 399 元/年，企业版 1299 元/年，免费版 0 元
DEFAULT_PLANS = {
    "currency": "CNY",
    "plans": {
        "free": {"free": 0, "pro": 0, "ent": 0},
        "1y": {"free": 0, "pro": 39900, "ent": 129900},
    },
    "addons": {
        "voice_clone_month": 4900,
    },
}


def ensure():
    os.makedirs(DATA_DIR, exist_ok=True)
    if not os.path.exists(PLANS_PATH):
        with open(PLANS_PATH, "w", encoding="utf-8") as f:
            json.dump(DEFAULT_PLANS, f, ensure_ascii=False, indent=2)
    if not os.path.exists(PAY_PATH):
        with open(PAY_PATH, "w", encoding="utf-8") as f:
            json.dump({
                "provider": "manual",
                "notify_url": "",
                "create_url": "",
                "query_url": "",
                "app_id": "",
                "mch_id": "",
                "api_key": "",
                "sign_header": "X-DGV-Signature",
                "merchant_serial_no": "",
                "private_key_path": "",
                "platform_cert_path": "",
                "api_v3_key": "",
            }, f, ensure_ascii=False, indent=2)


def plans():
    ensure()
    try:
        with open(PLANS_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
    except Exception:
        data = dict(DEFAULT_PLANS)
    if not isinstance(data, dict):
        data = dict(DEFAULT_PLANS)
    data.setdefault("currency", "CNY")
    data.setdefault("plans", {})
    data.setdefault("addons", {})
    data["addons"].setdefault(VOICE_MONTH_KEY, VOICE_MONTH_DEFAULT_FEN)
    # 迁移到三档：补齐缺失组合、清掉已停售的 3y / life 与 personal / team 价格键
    changed = False
    for plan in list(data["plans"].keys()):
        if plan not in SELL_PLANS:
            data["plans"].pop(plan, None)
            changed = True
    for plan in SELL_PLANS:
        row = data["plans"].get(plan)
        if not isinstance(row, dict):
            row = {}
            data["plans"][plan] = row
            changed = True
        for ed in list(row.keys()):
            if ed not in SELL_EDITIONS:
                row.pop(ed, None)
                changed = True
        for ed in SELL_EDITIONS:
            if ed not in row:
                row[ed] = int(DEFAULT_PLANS["plans"].get(plan, {}).get(ed, 0))
                changed = True
    if changed:
        try:
            save_plans(data)
        except Exception:
            pass
    return data


def voice_month_amount():
    data = plans()
    try:
        return int(data.get("addons", {}).get(VOICE_MONTH_KEY, VOICE_MONTH_DEFAULT_FEN))
    except Exception:
        return VOICE_MONTH_DEFAULT_FEN


def save_plans(data):
    ensure()
    with open(PLANS_PATH, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def payment():
    ensure()
    try:
        with open(PAY_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
    except Exception:
        data = {}
    data.setdefault("provider", "manual")
    for k, v in {
        "merchant_serial_no": "",
        "private_key_path": "",
        "platform_cert_path": "",
        "api_v3_key": "",
    }.items():
        data.setdefault(k, v)
    return data


def save_payment(data):
    ensure()
    with open(PAY_PATH, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def admin_token():
    return os.environ.get("DGV_ADMIN_TOKEN", "dev-admin-token")
