# -*- coding: utf-8 -*-
"""授权服务 · SQLite 存储层"""
import os
import sqlite3

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.environ.get("DGV_LICENSE_DATA") or os.path.join(BASE_DIR, "data")
DB_PATH = os.path.join(DATA_DIR, "license.db")

SCHEMA = """
CREATE TABLE IF NOT EXISTS trials (
  machine_id TEXT PRIMARY KEY,
  first_seen_ts INTEGER NOT NULL,
  local_start_ts INTEGER DEFAULT 0,
  last_seen_ts INTEGER NOT NULL,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS licenses (
  id TEXT PRIMARY KEY,
  license_key TEXT NOT NULL UNIQUE,
  edition TEXT NOT NULL,
  plan TEXT NOT NULL,
  max_machines INTEGER NOT NULL,
  expire_ts INTEGER NOT NULL DEFAULT 0,
  voice_clone_until INTEGER NOT NULL DEFAULT 0,
  status TEXT NOT NULL DEFAULT 'active',
  order_no TEXT DEFAULT '',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS license_machines (
  license_id TEXT NOT NULL,
  machine_id TEXT NOT NULL,
  first_seen_ts INTEGER NOT NULL,
  last_seen_ts INTEGER NOT NULL,
  PRIMARY KEY (license_id, machine_id)
);
CREATE TABLE IF NOT EXISTS orders (
  order_no TEXT PRIMARY KEY,
  license_id TEXT NOT NULL,
  license_key TEXT NOT NULL,
  machine_id TEXT NOT NULL,
  edition TEXT NOT NULL,
  plan TEXT NOT NULL,
  amount_fen INTEGER NOT NULL,
  credit_fen INTEGER NOT NULL DEFAULT 0,
  kind TEXT DEFAULT '',
  status TEXT NOT NULL DEFAULT 'pending',
  provider TEXT DEFAULT 'manual',
  provider_trade_no TEXT DEFAULT '',
  qr_payload TEXT DEFAULT '',
  buyer_note TEXT DEFAULT '',
  raw_notify TEXT DEFAULT '',
  created_at TEXT NOT NULL,
  paid_at TEXT DEFAULT '',
  updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_orders_status ON orders(status);
CREATE INDEX IF NOT EXISTS idx_orders_created ON orders(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_orders_machine ON orders(machine_id);
CREATE INDEX IF NOT EXISTS idx_orders_license_key ON orders(license_key);
CREATE TABLE IF NOT EXISTS audit_log (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  action TEXT NOT NULL,
  ref TEXT DEFAULT '',
  detail TEXT DEFAULT '',
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS feedback (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  machine_id TEXT DEFAULT '',
  edition TEXT DEFAULT '',
  plan TEXT DEFAULT '',
  content TEXT NOT NULL,
  contact TEXT DEFAULT '',
  page TEXT DEFAULT '',
  status TEXT NOT NULL DEFAULT 'new',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_feedback_status ON feedback(status);
CREATE INDEX IF NOT EXISTS idx_feedback_created ON feedback(created_at DESC);

-- ---------- 使用数据（用户端自动上报） ----------
CREATE TABLE IF NOT EXISTS tm_machines (
  machine_id TEXT PRIMARY KEY,
  role TEXT DEFAULT 'user',
  license_key TEXT DEFAULT '',
  edition TEXT DEFAULT '',
  plan TEXT DEFAULT '',
  app_version TEXT DEFAULT '',
  os TEXT DEFAULT '',
  host TEXT DEFAULT '',
  first_seen_ts INTEGER NOT NULL DEFAULT 0,
  last_seen_ts INTEGER NOT NULL DEFAULT 0,
  first_day TEXT DEFAULT '',
  last_day TEXT DEFAULT '',
  active_sec INTEGER NOT NULL DEFAULT 0,
  opens INTEGER NOT NULL DEFAULT 0,
  sessions INTEGER NOT NULL DEFAULT 0,
  session_sec INTEGER NOT NULL DEFAULT 0,
  mix_tasks INTEGER NOT NULL DEFAULT 0,
  mix_done INTEGER NOT NULL DEFAULT 0,
  publish_tasks INTEGER NOT NULL DEFAULT 0,
  publish_ok INTEGER NOT NULL DEFAULT 0,
  tts_calls INTEGER NOT NULL DEFAULT 0,
  tts_chars INTEGER NOT NULL DEFAULT 0,
  video_gen INTEGER NOT NULL DEFAULT 0,
  asr_calls INTEGER NOT NULL DEFAULT 0,
  viral_calls INTEGER NOT NULL DEFAULT 0,
  api_calls INTEGER NOT NULL DEFAULT 0,
  errors INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS tm_daily (
  machine_id TEXT NOT NULL,
  day TEXT NOT NULL,
  active_sec INTEGER NOT NULL DEFAULT 0,
  opens INTEGER NOT NULL DEFAULT 0,
  sessions INTEGER NOT NULL DEFAULT 0,
  session_sec INTEGER NOT NULL DEFAULT 0,
  mix_tasks INTEGER NOT NULL DEFAULT 0,
  mix_done INTEGER NOT NULL DEFAULT 0,
  publish_tasks INTEGER NOT NULL DEFAULT 0,
  publish_ok INTEGER NOT NULL DEFAULT 0,
  tts_calls INTEGER NOT NULL DEFAULT 0,
  tts_chars INTEGER NOT NULL DEFAULT 0,
  video_gen INTEGER NOT NULL DEFAULT 0,
  asr_calls INTEGER NOT NULL DEFAULT 0,
  viral_calls INTEGER NOT NULL DEFAULT 0,
  api_calls INTEGER NOT NULL DEFAULT 0,
  errors INTEGER NOT NULL DEFAULT 0,
  first_ts INTEGER NOT NULL DEFAULT 0,
  last_ts INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY (machine_id, day)
);
CREATE INDEX IF NOT EXISTS idx_tm_daily_day ON tm_daily(day);
CREATE TABLE IF NOT EXISTS tm_events (
  event_id TEXT PRIMARY KEY,
  machine_id TEXT NOT NULL,
  kind TEXT NOT NULL,
  day TEXT NOT NULL,
  ts INTEGER NOT NULL,
  value INTEGER NOT NULL DEFAULT 1,
  meta TEXT DEFAULT '',
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_tm_events_day ON tm_events(day);
CREATE INDEX IF NOT EXISTS idx_tm_events_kind ON tm_events(kind, day);
"""


def ensure():
    os.makedirs(DATA_DIR, exist_ok=True)
    with sqlite3.connect(DB_PATH) as conn:
        conn.executescript(SCHEMA)
        # 兼容旧库：新增声音克隆到期字段
        cols = {r[1] for r in conn.execute("PRAGMA table_info(licenses)").fetchall()}
        if "voice_clone_until" not in cols:
            conn.execute("ALTER TABLE licenses ADD COLUMN voice_clone_until INTEGER NOT NULL DEFAULT 0")
            conn.commit()
        # 兼容旧库：订单记录升级抵扣与订单类型（new/renew/upgrade）
        ocols = {r[1] for r in conn.execute("PRAGMA table_info(orders)").fetchall()}
        if "credit_fen" not in ocols:
            conn.execute("ALTER TABLE orders ADD COLUMN credit_fen INTEGER NOT NULL DEFAULT 0")
        if "kind" not in ocols:
            conn.execute("ALTER TABLE orders ADD COLUMN kind TEXT DEFAULT ''")
        # 兼容旧库：免费版权益快照版本（老用户凭证；只写首次，不覆盖）
        tcols = {r[1] for r in conn.execute("PRAGMA table_info(trials)").fetchall()}
        if "grant_ver" not in tcols:
            conn.execute("ALTER TABLE trials ADD COLUMN grant_ver TEXT DEFAULT ''")
        conn.commit()


def conn():
    os.makedirs(DATA_DIR, exist_ok=True)
    c = sqlite3.connect(DB_PATH, timeout=10)
    c.row_factory = sqlite3.Row
    return c


def audit(action, ref="", detail=""):
    import time
    with conn() as c:
        c.execute("INSERT INTO audit_log(action,ref,detail,created_at) VALUES(?,?,?,?)",
                  (action, ref, detail, time.strftime("%Y-%m-%d %H:%M:%S")))
        c.commit()
