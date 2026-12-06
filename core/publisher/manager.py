# 奇异点AI多维剪辑工具 - 多平台视频批量发布管理器
"""发布逻辑参考主流批量发布工具（蚁小二/一枚助手等）：
用户选视频 + 勾平台 + 填标题/标签 → 排队 → 串行自动发布。
人工安全节点（平台要求 + 用户硬性规则）：
  1. 扫码登录：平台未登录时任务挂起 waiting_scan，用户扫码后点"已完成登录"
  2. 账号审核：每次发布前读取当前登录账号并挂起 waiting_confirm，用户确认后才发布
浏览器：复用系统 Edge，每个平台独立持久 profile（扫码一次长期有效）。
"""
import json
import os
import re
import shutil
import threading
import time

from .. import config as cfgmod

BASE_DIR = cfgmod.BASE_DIR
TASKS_FILE = os.path.join(BASE_DIR, "data", "publish_tasks.json")
COMMON_FILE = os.path.join(BASE_DIR, "data", "publish_common.json")
PROFILE_DIR = os.path.join(BASE_DIR, ".publish_profile")


def clean_batch_title(name):
    """发布标题：只保留第一个等号之前的内容；兼容旧版“_日期_编号”后缀。"""
    s = str(name or "").strip()
    if not s:
        return s
    s = re.sub(r"\.[A-Za-z0-9]{2,5}$", "", s).strip()
    # 成片默认命名：标题=日期_编号；客户手动填写的标题也按同一规则截断
    s = re.split(r"[=＝]", s, maxsplit=1)[0].strip()
    cleaned = re.sub(r"[_\-](?:20\d{6}|20\d{2}[-_.]\d{2}[-_.]\d{2})[_\-]\d+$", "", s)
    cleaned = re.sub(r"[_\-]20\d{6}$", "", cleaned)
    cleaned = re.sub(r"[_\-]\d+$", "", cleaned)
    cleaned = cleaned.strip()
    return cleaned


def profile_root(platform):
    """平台 profile 根目录（pywebview/WebView2 的 storage_path 指向这里）。"""
    return os.path.join(PROFILE_DIR, platform)


def profile_dir(platform):
    """真正被浏览器使用的用户数据目录：WebView2 的 EBWebView。
    老版本是 Playwright 直接铺在根目录（Default/Local State），首次升级时整体搬进 EBWebView，
    这样内嵌登录窗口（WebView2）和发布（Playwright）共用同一份登录态，不用再搬 cookie。"""
    root = profile_root(platform)
    os.makedirs(root, exist_ok=True)
    eb = os.path.join(root, "EBWebView")
    legacy_default = os.path.join(root, "Default")
    if not os.path.isdir(eb) and os.path.isdir(legacy_default):
        try:
            os.makedirs(eb, exist_ok=True)
            for name in os.listdir(root):
                if name == "EBWebView":
                    continue
                try:
                    shutil.move(os.path.join(root, name), os.path.join(eb, name))
                except Exception:
                    pass
        except Exception:
            pass
    os.makedirs(eb, exist_ok=True)
    return eb

# 平台独立登录页（优先直连登录页，避免"发布页 401 跳转"带上一串可疑参数被风控）
LOGIN_URLS = {
    "xhs": "https://creator.xiaohongshu.com/login",
    "douyin": "https://creator.douyin.com/",
    "bilibili": "https://passport.bilibili.com/login",
}

# 反自动化指纹：无头 Edge 默认带 navigator.webdriver=true、空 plugins，平台风控会直接拦
STEALTH_JS = """
Object.defineProperty(navigator, 'webdriver', {get: () => undefined});
Object.defineProperty(navigator, 'languages', {get: () => ['zh-CN', 'zh', 'en']});
Object.defineProperty(navigator, 'plugins', {get: () => [1, 2, 3, 4, 5]});
Object.defineProperty(navigator, 'platform', {get: () => 'Win32'});
window.chrome = window.chrome || {runtime: {}};
try {
  const q = navigator.permissions.query.bind(navigator.permissions);
  navigator.permissions.query = (p) => (p && p.name === 'notifications')
    ? Promise.resolve({state: Notification.permission}) : q(p);
} catch (e) {}
"""

REAL_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
           "(KHTML, like Gecko) Chrome/138.0.0.0 Safari/537.36 Edg/138.0.0.0")

# 直接从登录页里取二维码图片（data URI / canvas），不再整页截图回传：
# 单张二维码只有几 KB、静态不变，弹窗零重绘压力；页面渲染留在后台无头浏览器里。
QR_JS = """
() => {
  const cands = [];
  for (const el of document.querySelectorAll('img,canvas')) {
    const r = el.getBoundingClientRect();
    if (r.width < 90 || r.height < 90) continue;
    if (Math.abs(r.width - r.height) > 20) continue;
    const tag = el.tagName.toLowerCase();
    let src = '';
    if (tag === 'img') src = el.currentSrc || el.src || '';
    else { try { src = el.toDataURL('image/png'); } catch (e) { continue; } }
    if (!src) continue;
    if (tag === 'img' && !/^data:image/.test(src) && !/qr|code|login|sso/i.test(src + ' ' + (el.className || ''))) continue;
    cands.push({src: src, w: Math.round(r.width), h: Math.round(r.height)});
  }
  cands.sort((a, b) => b.w * b.h - a.w * a.h);
  return cands;
}
"""

# 平台元信息：标题/标签上限（各平台规则）
# 前 5 个为成熟流程；后 10 个为基础通用流程（beta，首次实测后打磨细节）
PLATFORMS = {
    "douyin": {"name": "抖音", "title_limit": 30, "tag_limit": 5, "beta": False},
    "xhs": {"name": "小红书", "title_limit": 20, "tag_limit": 10, "beta": False},
    "bilibili": {"name": "B站", "title_limit": 80, "tag_limit": 10, "beta": False},
    "shipinhao": {"name": "视频号", "title_limit": 100, "tag_limit": 10, "beta": True},
    "toutiao": {"name": "头条号", "title_limit": 30, "tag_limit": 5, "beta": True},
    "kuaishou": {"name": "快手", "title_limit": 30, "tag_limit": 5, "beta": True},
    "weibo": {"name": "微博", "title_limit": 120, "tag_limit": 5, "beta": True},
    "zhihu": {"name": "知乎", "title_limit": 64, "tag_limit": 5, "beta": True},
    "baijiahao": {"name": "百家号", "title_limit": 30, "tag_limit": 5, "beta": True},
    "qiehao": {"name": "企鹅号", "title_limit": 30, "tag_limit": 5, "beta": True},
    "dayu": {"name": "大鱼号", "title_limit": 30, "tag_limit": 5, "beta": True},
    "sohu": {"name": "搜狐号", "title_limit": 30, "tag_limit": 5, "beta": True},
    "wangyi": {"name": "网易号", "title_limit": 30, "tag_limit": 5, "beta": True},
    "youtube": {"name": "YouTube", "title_limit": 100, "tag_limit": 15, "beta": True},
    "tiktok": {"name": "TikTok", "title_limit": 100, "tag_limit": 5, "beta": True},
}

# 任务状态
S_QUEUED, S_SCANNING, S_WAIT_SCAN, S_WAIT_CONFIRM, S_PUBLISHING, S_DONE, S_ERROR, S_CANCELLED, S_SCHEDULED, S_MISSED = (
    "queued", "scanning", "waiting_scan", "waiting_confirm", "publishing", "done", "error", "cancelled", "scheduled", "missed")

STAGE_TEXT = {
    S_QUEUED: "排队中",
    S_SCANNING: "正在检查登录…",
    S_WAIT_SCAN: "等待登录",
    S_WAIT_CONFIRM: "等待账号确认",
    S_PUBLISHING: "发布中…",
    S_DONE: "已发布",
    S_ERROR: "失败",
    S_CANCELLED: "已取消",
    S_SCHEDULED: "定时发布",
    S_MISSED: "已错过定时",
}

SCHEDULE_GRACE = 180  # 应用重启后允许迟到的宽限（秒），超过则标记“已错过定时”


class PublishManager:
    """全局发布管理器（单例）：任务持久化 + 串行执行线程 + 平台浏览器缓存"""

    def __init__(self):
        self._lock = threading.Lock()
        self._tasks = {}        # id -> task dict
        self._order = []        # 保持创建顺序
        self._contexts = {}     # platform -> playwright sync context（持久复用）
        self._pw = None         # 全局唯一 playwright 实例（sync API 同一进程只能 start 一次）
        self._login_cache = {}  # platform -> {logged_in, name, ts}（账号状态缓存，内存 + 落盘）
        self._login_sessions = {}  # platform -> {"thread", "req": Queue, "snap": dict, "stop": Event}（内置浏览器登录会话）
        self._closing = {}      # platform -> 正在关闭旧会话的后台线程
        self._worker = None
        self._wake = threading.Event()
        self._stop = False
        self._load()
        self._login_file = os.path.join(cfgmod.BASE_DIR, "data", "publish_accounts.json")
        self._load_login_cache()

    # ================= 持久化 =================
    def _load(self):
        try:
            if os.path.exists(TASKS_FILE):
                with open(TASKS_FILE, "r", encoding="utf-8") as f:
                    data = json.load(f)
                self._tasks = data.get("tasks", {})
                self._order = data.get("order", [])
                # 重启后恢复未完成任务；未到时间的定时任务保留 scheduled，等调度器处理
                for tid in self._order:
                    t = self._tasks.get(tid)
                    if not t:
                        continue
                    if t.get("status") in (S_DONE, S_ERROR, S_CANCELLED, S_MISSED):
                        continue
                    if t.get("status") == S_SCHEDULED and t.get("scheduled_at"):
                        continue
                    t["status"] = S_QUEUED
                    t["stage"] = STAGE_TEXT[S_QUEUED]
        except Exception:
            self._tasks, self._order = {}, []
        self._prune_old_tasks()

    def _save(self):
        try:
            os.makedirs(os.path.dirname(TASKS_FILE), exist_ok=True)
            with open(TASKS_FILE, "w", encoding="utf-8") as f:
                json.dump({"tasks": self._tasks, "order": self._order}, f,
                          ensure_ascii=False, indent=1)
        except Exception:
            pass

    # ================= 账号状态缓存持久化（服务重启后仍可秒显状态） =================
    def _load_login_cache(self):
        try:
            if os.path.exists(self._login_file):
                with open(self._login_file, "r", encoding="utf-8") as f:
                    data = json.load(f)
                for k, v in data.items():
                    if k in PLATFORMS and isinstance(v, dict) and v.get("logged_in"):
                        v.setdefault("ts", 0)
                        self._login_cache[k] = v
        except Exception:
            pass

    def _save_login_cache(self):
        try:
            os.makedirs(os.path.dirname(self._login_file), exist_ok=True)
            with open(self._login_file, "w", encoding="utf-8") as f:
                json.dump(self._login_cache, f, ensure_ascii=False, indent=1)
        except Exception:
            pass

    # ================= 当天任务自动清理（每天只保留当天创建的任务） =================
    def _prune_old_tasks(self):
        """删除非当天创建的任务；当天 = 任务 created_at 的本地日期与今天一致。
        未到时间的定时任务跨天保留，避免用户提前一天安排后被清掉。"""
        try:
            today = time.strftime("%Y-%m-%d")
            drop = [tid for tid in self._order
                    if self._tasks.get(tid, {}).get("created_at")
                    and self._tasks[tid].get("status") != S_SCHEDULED
                    and time.strftime("%Y-%m-%d", time.localtime(self._tasks[tid]["created_at"])) != today]
            for tid in drop:
                self._tasks.pop(tid, None)
                if tid in self._order:
                    self._order.remove(tid)
            if drop:
                self._save()
        except Exception:
            pass

    # ================= 常用话题 / 常用标签（记忆） =================
    def get_common(self):
        try:
            if os.path.exists(COMMON_FILE):
                with open(COMMON_FILE, "r", encoding="utf-8") as f:
                    d = json.load(f)
                return {"topics": [str(x) for x in d.get("topics", [])][:40],
                        "tags": [str(x) for x in d.get("tags", [])][:40]}
        except Exception:
            pass
        return {"topics": [], "tags": []}

    def update_common(self, action, value):
        """action: add_topic / add_tag / del_topic / del_tag。返回最新常用列表"""
        cur = self.get_common()
        key = "topics" if action in ("add_topic", "del_topic") else "tags"
        v = str(value or "").strip().lstrip("#").strip()
        if not v:
            return cur
        if action.startswith("add"):
            if v not in cur[key]:
                cur[key].insert(0, v)
                cur[key] = cur[key][:40]
        else:
            if v in cur[key]:
                cur[key].remove(v)
        try:
            os.makedirs(os.path.dirname(COMMON_FILE), exist_ok=True)
            with open(COMMON_FILE, "w", encoding="utf-8") as f:
                json.dump(cur, f, ensure_ascii=False, indent=1)
        except Exception:
            pass
        return cur

    # ================= 任务查询 =================
    def list_tasks(self):
        with self._lock:
            return [self._tasks[tid] for tid in self._order if tid in self._tasks]

    def get_task(self, tid):
        with self._lock:
            return self._tasks.get(tid)

    def _set(self, tid, **kw):
        with self._lock:
            t = self._tasks.get(tid)
            if not t:
                return
            t.update(kw)
            t["updated_at"] = time.time()
            self._save()

    # ================= 任务创建 =================
    def add_tasks(self, video_ids, platform_keys, title, desc, tags, local_files=None, scheduled_at=None):
        """展开 video×platform 创建排队任务。
        video_ids：视频库记录 id 列表；local_files：本地文件 [{rel, name}]（不经视频库）。
        scheduled_at：Unix 秒；传入则任务进入定时状态，未到时间不执行。
        返回 (ok, count, errors)"""
        if (not video_ids and not local_files) or not platform_keys:
            return False, 0, "请选择视频和平台"
        for k in platform_keys:
            if k not in PLATFORMS:
                return False, 0, f"未知平台: {k}"
        schedule_ts = None
        if scheduled_at not in (None, ""):
            try:
                schedule_ts = float(scheduled_at)
            except Exception:
                return False, 0, "定时发布时间格式不正确"
            if schedule_ts <= time.time():
                return False, 0, "定时发布时间已经过去，请选择未来的时间"
        created = []
        errors = []
        items = []  # (name, video_rel)
        raw_title = clean_batch_title(title)
        for vid in video_ids or []:
            v = self._find_video(vid)
            if not v:
                errors.append(f"视频不存在: {vid}")
                continue
            video_rel = v.get("video_local") or v.get("video_url_remote", "").lstrip("/")
            video_abs = os.path.abspath(video_rel) if os.path.isabs(video_rel) else os.path.join(BASE_DIR, video_rel)
            if not video_rel or not os.path.exists(video_abs):
                errors.append(f"视频文件缺失: {v.get('avatar_name', vid)}")
                continue
            name = clean_batch_title(v.get("avatar_name") or os.path.splitext(os.path.basename(video_abs))[0])
            items.append((name, video_abs))
        for lf in local_files or []:
            rel = (lf.get("rel") or "").strip()
            nm = (lf.get("name") or "").strip()
            if not rel:
                errors.append(f"本地文件缺失: {nm or rel}")
                continue
            p = os.path.abspath(rel) if os.path.isabs(rel) else os.path.join(BASE_DIR, rel.lstrip("/"))
            if not os.path.exists(p):
                errors.append(f"本地文件缺失: {nm or rel}")
                continue
            items.append((clean_batch_title(nm or os.path.splitext(os.path.basename(p))[0]), p))
        if not items:
            return False, 0, "; ".join(errors) or "没有可发布的视频"
        # 多视频共用同一个 batch_id：任务队列按批次汇总成一条批量任务
        batch_id = None
        if len(items) > 1:
            try:
                from .. import stores
                batch_id = "b" + stores.new_id()
            except Exception:
                batch_id = "b_" + str(int(time.time() * 1000))
        self._prune_old_tasks()
        with self._lock:
            for name, video_rel in items:
                for pk in platform_keys:
                    try:
                        from .. import stores
                        tid = "p" + stores.new_id()
                    except Exception:
                        tid = "p_" + str(int(time.time() * 1000)) + "_" + str(len(self._order))
                    task = {
                        "id": tid,
                        "video_id": None,
                        "video_name": name,
                        "video_rel": video_rel,
                        "platform": pk,
                        "platform_name": PLATFORMS[pk]["name"],
                        "title": (raw_title.replace("{name}", name) if raw_title else name) or name,
                        "desc": desc,
                        "tags": [str(x).strip() for x in (tags or []) if str(x).strip()],
                        "status": S_SCHEDULED if schedule_ts else S_QUEUED,
                        "stage": STAGE_TEXT[S_SCHEDULED if schedule_ts else S_QUEUED],
                        "scheduled_at": schedule_ts,
                        "batch_id": batch_id,
                        "batch_size": len(items) if batch_id else 1,
                        "account": None,
                        "error": None,
                        "created_at": time.time(),
                        "updated_at": time.time(),
                        "result_url": None,
                    }
                    self._tasks[tid] = task
                    self._order.append(tid)
                    created.append(tid)
            self._save()
        return True, len(created), ("; ".join(errors) if errors else None)

    def _find_video(self, vid):
        try:
            from .. import stores
            for v in stores.get_videos():
                if v["id"] == vid:
                    return v
        except Exception:
            return None
        return None

    # ================= 控制 =================
    def start(self):
        """启动串行发布线程（幂等）"""
        with self._lock:
            if self._worker and self._worker.is_alive():
                return True
            self._stop = False
            self._worker = threading.Thread(target=self._worker_loop, daemon=True)
            self._worker.start()
        return True

    def resume_schedules(self):
        """应用启动时恢复定时任务：未到点的保留；已过点但还在宽限期内则马上执行；
        超过宽限期标记为“已错过定时”，避免关着软件时错过时间却偷偷补发。"""
        now = time.time()
        future = False
        due = False
        missed = []
        with self._lock:
            for tid in self._order:
                t = self._tasks.get(tid)
                if not t or t.get("status") != S_SCHEDULED:
                    continue
                at = t.get("scheduled_at") or 0
                if at > now:
                    future = True
                elif at and now - at > SCHEDULE_GRACE:
                    missed.append(tid)
                else:
                    due = True
        for tid in missed:
            self._set(tid, status=S_MISSED, stage=STAGE_TEXT[S_MISSED],
                      error="软件未保持打开，已错过定时发布时间，请重新创建定时任务")
        if future or due or missed:
            self.start()
        return True

    def confirm(self, tid):
        """用户确认账号后继续发布"""
        t = self._get_unlocked(tid)
        if t and t.get("status") == S_WAIT_CONFIRM:
            self._set(tid, status=S_PUBLISHING, stage=STAGE_TEXT[S_PUBLISHING], error=None)
            self._wake.set()
            return True
        return False

    def rescanned(self, tid):
        """用户扫码完成后，重新检测登录"""
        t = self._get_unlocked(tid)
        if t and t.get("status") == S_WAIT_SCAN:
            self._set(tid, status=S_SCANNING, stage=STAGE_TEXT[S_SCANNING], error=None)
            self._wake.set()
            return True
        return False

    def cancel(self, tid):
        t = self._get_unlocked(tid)
        if t and t.get("status") not in (S_DONE, S_ERROR, S_CANCELLED):
            self._set(tid, status=S_CANCELLED, stage=STAGE_TEXT[S_CANCELLED])
            return True
        return False

    def delete_tasks(self, group_id):
        """删除单条任务，传入批次 id 时删除整批。任意状态都可删，便于重新创建。"""
        gid = str(group_id or "").strip()
        if not gid:
            return 0
        removed = 0
        with self._lock:
            tids = list(dict.fromkeys(self._order + list(self._tasks.keys())))
            drop = [tid for tid in tids
                    if tid == gid or self._tasks.get(tid, {}).get("batch_id") == gid]
            for tid in drop:
                self._tasks.pop(tid, None)
                if tid in self._order:
                    self._order.remove(tid)
                removed += 1
            if removed:
                self._save()
        return removed

    def clear_done(self):
        with self._lock:
            keep = [tid for tid in self._order
                    if self._tasks.get(tid, {}).get("status") in (S_QUEUED, S_SCHEDULED, S_WAIT_SCAN,
                                                                   S_WAIT_CONFIRM, S_PUBLISHING)]
            self._order = keep
            self._save()
        return True

    def _get_unlocked(self, tid):
        with self._lock:
            return self._tasks.get(tid)

    # ================= 执行线程 =================
    def _worker_loop(self):
        while not self._stop:
            # 取第一个可执行任务（queued / scanning / publishing 续跑）
            tid = None
            now = time.time()
            due_scheduled = None
            with self._lock:
                for i in self._order:
                    t = self._tasks.get(i, {})
                    s = t.get("status")
                    if s in (S_QUEUED, S_SCANNING, S_PUBLISHING):
                        tid = i
                        break
                    if s == S_SCHEDULED and (t.get("scheduled_at") or 0) <= now:
                        due_scheduled = i
                        break
            if due_scheduled:
                # 到点：从定时状态切入排队，下一轮按正常发布流程执行
                self._set(due_scheduled, status=S_QUEUED, stage=STAGE_TEXT[S_QUEUED], error=None)
                tid = due_scheduled
            if not tid:
                self._wake.wait(timeout=3)
                self._wake.clear()
                continue
            self._process(tid)
        # 停止时清理浏览器
        self._close_contexts()

    def _process(self, tid):
        task = self._get_unlocked(tid)
        if not task:
            return
        status = task.get("status")
        try:
            if status == S_QUEUED:
                # 打开发布页 → 检测登录
                self._set(tid, status=S_SCANNING, stage=STAGE_TEXT[S_SCANNING])
                pub = self._publisher(task)
                ok, account = pub.check_login()
                if not ok:
                    # 登录校验只走后台：不弹窗口、不挂起，直接在任务上给出原因
                    self._set(tid, status=S_ERROR, stage=STAGE_TEXT[S_ERROR],
                              error="内部校验未通过：该平台未登录或登录已失效，请先在发布页登录后再发布")
                    return
                self._set(tid, account=account)
                # 已登录即视为账号确认完成（平台卡片已显示账号/登录状态），直接进入发布
                self._set(tid, status=S_PUBLISHING, stage=STAGE_TEXT[S_PUBLISHING],
                          error=None)
                return
            if status in (S_SCANNING, S_PUBLISHING):
                # 扫码/确认后继续：执行实际发布
                pub = self._publisher(task)
                url = pub.publish()
                self._set(tid, status=S_DONE, stage=STAGE_TEXT[S_DONE], error=None,
                          result_url=url)
                return
        except Exception as e:
            self._set(tid, status=S_ERROR, stage=STAGE_TEXT[S_ERROR],
                      error=f"{type(e).__name__}: {e}")
        finally:
            self._wake.set()

    # ================= 平台浏览器 =================
    def _publisher(self, task):
        """按平台创建发布器（复用持久浏览器上下文）"""
        from .platforms.base import build_publisher
        return build_publisher(self, task)

    def get_context(self, platform, visible=False):
        """获取平台持久浏览器上下文（Edge + 独立 profile，登录态长期有效）。
        visible=False：无头模式（发布后台化，任务栏里不出现任何浏览器窗口）；
        visible=True：正常可见窗口（仅遗留的可见登录流程使用）。"""
        if platform in self._contexts and self._contexts[platform] is not None:
            return self._contexts[platform]
        try:
            from playwright.sync_api import sync_playwright
        except Exception:
            raise RuntimeError("发布功能需要 playwright，请先执行: pip install playwright")
        # 同一进程只启动一个 playwright 实例（sync API 多次 start 会与 asyncio loop 冲突）
        if self._pw is None:
            self._pw = sync_playwright().start()
        profile = profile_dir(platform)
        args = (["--start-maximized"] if visible
                else ["--mute-audio", "--disable-blink-features=AutomationControlled"])
        def _launch(pw):
            return pw.chromium.launch_persistent_context(
                user_data_dir=profile,
                channel="msedge",
                headless=(not visible),
                viewport={"width": 1280, "height": 800},
                user_agent=REAL_UA,
                locale="zh-CN",
                timezone_id="Asia/Shanghai",
                args=args,
            )
        try:
            ctx = _launch(self._pw)
        except Exception:
            # 首次 launch 失败可能使 playwright 连接失效：重置实例后重试一次
            try:
                if self._pw is not None:
                    self._pw.stop()
            except Exception:
                pass
            self._pw = sync_playwright().start()
            ctx = _launch(self._pw)
        for p in ctx.pages:
            try:
                p.add_init_script(STEALTH_JS)
            except Exception:
                pass
        try:
            ctx.add_init_script(STEALTH_JS)
        except Exception:
            pass
        self._apply_login_cookies(platform, ctx)
        self._contexts[platform] = ctx
        return ctx

    def _show_window(self, platform):
        """把平台浏览器窗口移到屏幕内并置前（登录/扫码/风控时调用）"""
        ctx = self._contexts.get(platform)
        if not ctx:
            return False
        try:
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            sess = ctx.new_cdp_session(page)
            info = sess.send("Browser.getWindowForTarget")
            wid = info.get("windowId")
            if wid:
                sess.send("Browser.setWindowBounds", {
                    "windowId": wid,
                    "bounds": {"left": 120, "top": 100, "width": 1280, "height": 820,
                               "windowState": "normal"},
                })
            try:
                page.bring_to_front()
            except Exception:
                pass
            return True
        except Exception:
            return False

    # ================= 账号托管 =================
    def _status_ctx(self, platform, visible, viewport=(1280, 800)):
        """独立 playwright 实例 + 临时持久 context（检测/登录用，用完即关）。
        发布线程（worker）用 self._pw/_contexts；这里另起实例避免跨线程复用 playwright 连接。
        visible=False 走无头模式：截图由软件内弹窗展示，任务栏不出现任何浏览器窗口。
        viewport 可单独调小（登录页用 1024×720，截图更小、回传更快，弹窗里再等比放大）。"""
        try:
            from playwright.sync_api import sync_playwright
        except Exception:
            raise RuntimeError("发布功能需要 playwright，请先执行: pip install playwright")
        profile = profile_dir(platform)
        args = ["--start-maximized"] if visible else [
            "--mute-audio", "--disable-blink-features=AutomationControlled",
        ]
        pw = sync_playwright().start()
        try:
            ctx = pw.chromium.launch_persistent_context(
                user_data_dir=profile, channel="msedge", headless=(not visible),
                viewport={"width": viewport[0], "height": viewport[1]}, args=args,
                user_agent=REAL_UA, locale="zh-CN", timezone_id="Asia/Shanghai")
        except Exception:
            try:
                pw.stop()
            except Exception:
                pass
            raise
        try:
            ctx.add_init_script(STEALTH_JS)
            for p in ctx.pages:
                p.add_init_script(STEALTH_JS)
        except Exception:
            pass
        self._apply_login_cookies(platform, ctx)
        return pw, ctx

    @staticmethod
    def _show_ctx_window(ctx, page=None):
        """把平台浏览器窗口移到屏幕内并置前（登录/扫码/风控时调用）"""
        if not ctx:
            return False
        try:
            page = page or (ctx.pages[0] if ctx.pages else ctx.new_page())
            sess = ctx.new_cdp_session(page)
            info = sess.send("Browser.getWindowForTarget")
            wid = info.get("windowId")
            if wid:
                sess.send("Browser.setWindowBounds", {
                    "windowId": wid,
                    "bounds": {"left": 120, "top": 100, "width": 1280, "height": 820,
                               "windowState": "normal"},
                })
            try:
                page.bring_to_front()
            except Exception:
                pass
            return True
        except Exception:
            return False

    def _show_window(self, platform):
        """发布线程内的窗口显示（worker 持有的 context）"""
        return self._show_ctx_window(self._contexts.get(platform))

    def account_status(self, platforms, refresh=False):
        """检测指定平台登录态（独立 playwright 实例 + 临时 context，用完即关）。
        返回 {platform: {logged_in, name, ts}}；默认复用 5 分钟缓存；refresh=True 强制实检。"""
        out = {}
        now = time.time()
        for pk in platforms or []:
            if pk not in PLATFORMS:
                out[pk] = {"logged_in": False, "name": None, "error": "未知平台"}
                continue
            cached = self._login_cache.get(pk)
            if cached and not refresh:
                out[pk] = cached
                continue
            if not refresh:
                # 轻量模式：无缓存不触发真实检测，返回"未检测"（前端显示灰点）
                out[pk] = {"logged_in": False, "name": None, "checked": False}
                continue
            from .platforms.base import build_publisher
            pw = ctx = None
            try:
                pw, ctx = self._status_ctx(pk, visible=False)
                pub = build_publisher(self, self._probe_task(pk), ctx=ctx)
                ok, name = pub.check_login()
                res = {"logged_in": ok, "name": name, "ts": now}
                # 明确检测结果（已登录/未登录）都落盘；仅检测异常时不覆盖旧状态
                if ok:
                    self._login_cache[pk] = res
                    self._save_login_cache()
                else:
                    res["checked"] = True
                    self._login_cache[pk] = res
                    self._save_login_cache()
            except Exception as e:
                res = {"logged_in": False, "name": None,
                       "error": f"{type(e).__name__}: {e}"}
            finally:
                if ctx is not None:
                    try:
                        ctx.close()
                    except Exception:
                        pass
                if pw is not None:
                    try:
                        pw.stop()
                    except Exception:
                        pass
            out[pk] = res
        return out

    def login(self, platform, timeout=180):
        """账号登录：独立实例 + 可见窗口，轮询等待扫码。成功后缓存并返回 {ok, name}。"""
        from .platforms.base import build_publisher
        pw = ctx = None
        try:
            pw, ctx = self._status_ctx(platform, visible=True)
            self._show_ctx_window(ctx)
            deadline = time.time() + timeout
            last = None
            while time.time() < deadline:
                try:
                    pub = build_publisher(self, self._probe_task(platform), ctx=ctx)
                    ok, name = pub.check_login()
                    if ok:
                        self._login_cache[platform] = {"logged_in": True, "name": name,
                                                       "ts": time.time()}
                        self._save_login_cache()
                        return {"ok": True, "name": name}
                except Exception as e:
                    last = f"{type(e).__name__}: {e}"
                time.sleep(3)
            return {"ok": False, "name": None, "message": last or "登录超时，请在浏览器窗口完成登录"}
        except Exception as e:
            return {"ok": False, "name": None, "message": f"{type(e).__name__}: {e}"}
        finally:
            if ctx is not None:
                try:
                    ctx.close()
                except Exception:
                    pass
            if pw is not None:
                try:
                    pw.stop()
                except Exception:
                    pass

    # ---------- 内置浏览器登录（软件内画面，无桌面弹窗） ----------
    # playwright 实例禁止跨 Flask 请求线程复用（历史定论：二次调用即断连），
    # 因此每个登录会话由专用线程全程持有实例：截图/检测/点击都在该线程内完成，
    # 接口线程只读写快照与指令队列。
    def login_start(self, platform):
        """启动内置登录会话：隐藏 Edge 打开发布页（未登录自动显示登录/二维码页）。"""
        try:
            self.login_stop(platform)  # 清理旧会话
            ct = self._closing.get(platform)
            if ct is not None:
                # 等旧浏览器真正退出、profile 锁释放，否则新会话会打不开
                ct.join(timeout=9)
            import queue as _queue
            req = _queue.Queue()
            stop = threading.Event()
            snap = {}
            t = threading.Thread(target=self._login_loop,
                                 args=(platform, req, snap, stop),
                                 name=f"pub-login-{platform}", daemon=True)
            self._login_sessions[platform] = {"thread": t, "req": req, "snap": snap, "stop": stop}
            t.start()
            return {"ok": True}
        except Exception as e:
            return {"ok": False, "message": f"{type(e).__name__}: {e}"}

    def _login_loop(self, platform, req, snap, stop):
        import base64
        from .platforms.base import build_publisher
        pw = ctx = None
        try:
            pw, ctx = self._status_ctx(platform, visible=False, viewport=(1280, 800))
            # 登录页只需要二维码：拦掉视频/字体/埋点，少下载少解码，页面更快更省 CPU
            def _lite_route(route):
                try:
                    rt = route.request.resource_type
                    u = route.request.url or ""
                    if rt == "media" or any(k in u for k in (
                            "analytics", "sentry", "umeng", "googletagmanager", "doubleclick")):
                        route.abort()
                    else:
                        route.continue_()
                except Exception:
                    try:
                        route.continue_()
                    except Exception:
                        pass
            try:
                ctx.route("**/*", _lite_route)
            except Exception:
                pass
            # 把动画帧率从 60fps 压到 2fps：页面的粒子/流光背景几乎全由 rAF 驱动，
            # 降频后视觉仍是静态二维码，CPU 却降一个量级，软件窗口不再被拖卡
            try:
                ctx.add_init_script("""() => {
                    const slowRaf = (cb) => setTimeout(() => cb(performance.now()), 500);
                    window.requestAnimationFrame = slowRaf;
                    window.cancelAnimationFrame = (id) => clearTimeout(id);
                }""")
            except Exception:
                pass
            threading.Thread(target=self.lower_profile_edges, args=(platform,), daemon=True).start()
            pub = build_publisher(self, self._probe_task(platform), ctx=ctx)
            # 打开发布页（不等 load 事件，尽快出画面；未登录自动跳登录页/二维码）
            if ctx.pages:
                page = ctx.pages[0]
            else:
                page = ctx.new_page()
            # 只等 TCP/首字节就返回，先把画面还给用户，再边加载边出帧
            page.goto(LOGIN_URLS.get(platform, pub.UPLOAD_URL),
                      wait_until="commit", timeout=60000)
            # 页面一落地就先停掉所有 CSS 动画/视频解码：登录页的粒子、轮播、呼吸灯
            # 每秒都在重绘，是软件窗口卡顿的直接来源（二维码为 DOM 数据，不受影响）
            try:
                page.evaluate("""() => {
                    const st = document.createElement('style');
                    st.id = '__dvr_freeze';
                    st.textContent = '*{animation:none!important;transition:none!important} video{display:none!important}';
                    (document.head || document.documentElement).appendChild(st);
                }""")
            except Exception:
                pass
            snap["ready"] = True
            snap["vw"], snap["vh"] = 1280, 800
            # 保留平台自己的完整登录页（短信/账号/扫码都在），不再强制切到扫码页
            frame = 0
            last_check = 0.0
            last_auto = 0.0
            started_ts = time.time()
            auto_until = started_ts + 14

            def _set_vis(pg, visible):
                # 只做绘制冻结（visibility 切换），不冻结 JS，保证点击/输入/登录轮询都正常
                try:
                    pg.evaluate("(v) => { document.documentElement.style.visibility = v ? 'visible' : 'hidden'; }",
                                bool(visible))
                except Exception:
                    pass

            def _grab(pg):
                try:
                    _set_vis(pg, True)
                    pg.wait_for_timeout(150)
                    raw = pg.screenshot(type="jpeg", quality=72)
                except Exception as e:
                    snap["shot_err"] = f"{type(e).__name__}: {e}"
                    return
                if raw:
                    snap["img"] = base64.b64encode(raw).decode("ascii")
                    snap["mime"] = "image/jpeg"
                    snap["ts"] = time.time()
                    snap.pop("shot_err", None)
                # 截完立刻停绘：用户看到的还是刚才那一帧，页面却不再每秒重绘
                _set_vis(pg, False)

            last_pos = [None]
            # 首帧立刻回传，弹窗一打开就能看到完整的登录页面
            _grab(page)
            while not stop.is_set():
                # 前端操作指令：点击 / 输入 / 回车 / 刷新页面；每次操作后只截一帧
                try:
                    while True:
                        cmd, arg = req.get_nowait()
                        page = ctx.pages[0] if ctx.pages else None
                        if not page or page.is_closed():
                            break
                        _set_vis(page, True)
                        if cmd == "click":
                            last_pos[0] = (arg[0], arg[1])
                            page.mouse.click(arg[0], arg[1])
                            try:
                                page.evaluate("() => { window.__dvrFocus = document.activeElement; }")
                            except Exception:
                                pass
                        elif cmd == "keys":
                            try:
                                page.evaluate("""([text, back]) => {
                                    let inp = window.__dvrFocus;
                                    if (!inp || !inp.isConnected) inp = document.activeElement;
                                    if (!inp || inp.tagName !== 'INPUT' && inp.tagName !== 'TEXTAREA') return false;
                                    const proto = inp.tagName === 'TEXTAREA'
                                        ? window.HTMLTextAreaElement.prototype
                                        : window.HTMLInputElement.prototype;
                                    const d = Object.getOwnPropertyDescriptor(proto, 'value');
                                    let v = d.get.call(inp) || '';
                                    if (back) v = v.slice(0, Math.max(0, v.length - back));
                                    if (text) v = v + text;
                                    d.set.call(inp, v);
                                    inp.focus();
                                    inp.dispatchEvent(new Event('input', {bubbles: true}));
                                    inp.dispatchEvent(new Event('change', {bubbles: true}));
                                    window.__dvrFocus = inp;
                                    return true;
                                }""", [arg.get("text") or "", int(arg.get("backspace") or 0)])
                            except Exception:
                                pass
                        elif cmd == "type":
                            # 直接写进“上次点到位置”的输入框：绕开隐藏页面丢焦点/输入法问题
                            pos = last_pos[0]
                            done = False
                            if pos:
                                try:
                                    done = bool(page.evaluate("""([x, y, text]) => {
                                        const el = document.elementFromPoint(x, y);
                                        if (!el) return false;
                                        const inp = el.tagName === 'INPUT' || el.tagName === 'TEXTAREA'
                                            ? el : el.closest('input,textarea');
                                        if (!inp) return false;
                                        inp.focus();
                                        const d = Object.getOwnPropertyDescriptor(
                                            inp.tagName === 'TEXTAREA'
                                                ? window.HTMLTextAreaElement.prototype
                                                : window.HTMLInputElement.prototype, 'value');
                                        d.set.call(inp, text);
                                        inp.dispatchEvent(new Event('input', {bubbles: true}));
                                        inp.dispatchEvent(new Event('change', {bubbles: true}));
                                        return true;
                                    }""", [pos[0], pos[1], str(arg)]))
                                except Exception:
                                    done = False
                            if not done:
                                if pos:
                                    page.mouse.click(pos[0], pos[1])
                                    page.wait_for_timeout(200)
                                page.keyboard.type(str(arg), delay=60)
                        elif cmd == "press":
                            page.keyboard.press(str(arg))
                        elif cmd == "refresh":
                            page.goto(LOGIN_URLS.get(platform, pub.UPLOAD_URL),
                                      wait_until="domcontentloaded", timeout=60000)
                            try:
                                page.evaluate("""() => {
                                    const st = document.createElement('style');
                                    st.id = '__dvr_freeze';
                                    st.textContent = '*{animation:none!important;transition:none!important} video{display:none!important}';
                                    (document.head || document.documentElement).appendChild(st);
                                }""")
                            except Exception:
                                pass
                        try:
                            page.wait_for_timeout(550)
                        except Exception:
                            pass
                        _grab(page)
                except Exception:
                    pass
                # 页面加载完成前，前 14 秒每 1.2 秒补一帧（能看到"白屏→框架→登录框"逐步出现）
                if time.time() < auto_until and time.time() - last_auto > 1.2:
                    last_auto = time.time()
                    page = ctx.pages[0] if ctx.pages else None
                    if page and not page.is_closed():
                        _grab(page)
                # 风控页识别（不阻塞首帧，放到加载后异步查一次）
                if not snap.get("risk_checked") and time.time() - started_ts > 7:
                    page = ctx.pages[0] if ctx.pages else None
                    if page and not page.is_closed():
                        try:
                            body_txt = page.locator("body").inner_text(timeout=2500)
                        except Exception:
                            body_txt = ""
                        if any(k in body_txt for k in ("安全限制", "网络存在风险", "500012", "访问频繁")):
                            snap["notice"] = ("平台风控提示「当前网络存在风险」：多为代理/VPN 或共享网络被标记。"
                                              "请关闭代理或换网络后点画面里的「返回首页」重试。")
                    snap["risk_checked"] = True
                # 登录检测：每 4 秒一次；检测前唤醒页面，检测后立刻冻结
                if time.time() - last_check > 3.0:
                    last_check = time.time()
                    page = ctx.pages[0] if ctx.pages else None
                    if page and not page.is_closed():
                        try:
                            ok, name = pub._detect_login()
                        except Exception:
                            ok, name = False, None
                    else:
                        ok, name = False, None
                    if ok:
                        snap["logged_in"] = True
                        snap["name"] = name
                        self._login_cache[platform] = {"logged_in": True, "name": name,
                                                       "ts": time.time()}
                        self._save_login_cache()
                        stop.set()
                        break
                frame += 1
                stop.wait(0.3)
        except Exception as e:
            snap["error"] = f"{type(e).__name__}: {e}"
        finally:
            try:
                if ctx is not None:
                    ctx.close()
            except Exception:
                pass
            try:
                if pw is not None:
                    pw.stop()
            except Exception:
                pass
            snap["ended"] = True
            self._login_sessions.pop(platform, None)
            self.kill_profile_edges(platform)

    @staticmethod
    def _read_qr(page):
        """从登录页（含 iframe）里找二维码图片：优先 data URI/canvas，取面积最大的正方形。"""
        best = None
        for f in page.frames:
            try:
                items = f.evaluate(QR_JS) or []
            except Exception:
                continue
            for it in items:
                if not best or (it.get("w", 0) * it.get("h", 0)) > (best.get("w", 0) * best.get("h", 0)):
                    best = it
        if not best or not best.get("src"):
            return None
        src = best["src"]
        mime = "image/png"
        if src.startswith("data:image/"):
            mime = src[5:].split(";", 1)[0]
        return {"src": src, "mime": mime}

    def login_refresh(self, platform):
        sess = self._login_sessions.get(platform)
        if not sess:
            return {"ok": False, "message": "会话不存在"}
        sess["req"].put(("refresh", None))
        return {"ok": True}

    def login_screen(self, platform):
        """读取会话快照：完整登录页画面（按需截帧）+ 登录状态。"""
        sess = self._login_sessions.get(platform)
        if not sess:
            return {"img": None, "qr": None, "logged_in": False, "message": "登录会话不存在"}
        snap = sess["snap"]
        if snap.get("logged_in"):
            return {"img": None, "qr": None, "logged_in": True, "name": snap.get("name")}
        if snap.get("error"):
            return {"img": None, "qr": None, "logged_in": False, "error": snap["error"]}
        if not snap.get("ready"):
            return {"img": None, "qr": None, "logged_in": False, "message": "登录页面加载中"}
        return {"img": snap.get("img"), "img_mime": snap.get("mime") or "image/jpeg",
                "qr": snap.get("qr"), "qr_mime": snap.get("qr_mime") or "image/png",
                "logged_in": False, "notice": snap.get("notice"),
                "ts": snap.get("ts"), "shot_err": snap.get("shot_err"),
                "vw": snap.get("vw") or 1280, "vh": snap.get("vh") or 800}

    def login_click(self, platform, x, y):
        """把前端点击坐标转发给内置浏览器页面（如点击刷新二维码/切换验证码）"""
        sess = self._login_sessions.get(platform)
        if not sess:
            return {"ok": False, "message": "会话不存在"}
        sess["req"].put(("click", (x, y)))
        return {"ok": True}

    def login_type(self, platform, text):
        """把文字输入到当前焦点输入框（手机号/验证码），输入后后端会补一帧新画面。"""
        sess = self._login_sessions.get(platform)
        if not sess:
            return {"ok": False, "message": "会话不存在"}
        sess["req"].put(("type", text))
        return {"ok": True}

    def login_keys(self, platform, text="", backspace=0):
        """把软件窗口里敲的字符/退格注入页面当前输入框（不弹任何输入框，像浏览器一样直接打字）。"""
        sess = self._login_sessions.get(platform)
        if not sess:
            return {"ok": False, "message": "会话不存在"}
        sess["req"].put(("keys", {"text": str(text or ""), "backspace": int(backspace or 0)}))
        return {"ok": True}

    def login_key(self, platform, key):
        sess = self._login_sessions.get(platform)
        if not sess:
            return {"ok": False, "message": "会话不存在"}
        sess["req"].put(("press", key))
        return {"ok": True}

    def login_stop(self, platform):
        sess = self._login_sessions.pop(platform, None)
        if sess:
            try:
                sess["stop"].set()
            except Exception:
                pass
            # 关闭动作放到后台线程，避免关弹窗时界面被拖住
            th = sess.get("thread")
            def _closer():
                try:
                    if th is not None:
                        th.join(timeout=10)
                except Exception:
                    pass
                self.kill_profile_edges(platform)
                self._closing.pop(platform, None)
            closer = threading.Thread(target=_closer, daemon=True)
            self._closing[platform] = closer
            closer.start()
        else:
            self.kill_profile_edges(platform)
        return {"ok": True}

    def logout(self, platform):
        """退出登录：停会话 → 关该平台浏览器 → 删除独立 profile（Cookie/缓存）→ 清状态缓存。
        删完 profile 再登录就是全新账号，可扫码换号。"""
        try:
            self.login_stop(platform)
        except Exception:
            pass
        try:
            os.remove(os.path.join(cfgmod.DATA_DIR, f"publish_cookies_{platform}.json"))
        except Exception:
            pass
        ctx = self._contexts.pop(platform, None)
        if ctx is not None:
            try:
                ctx.close()
            except Exception:
                pass
        self._login_cache.pop(platform, None)
        try:
            self._save_login_cache()
        except Exception:
            pass
        profile = os.path.join(PROFILE_DIR, platform)
        err = None
        # profile 内的 sqlite/锁文件可能滞后释放，重试若干次
        for _ in range(8):
            try:
                if os.path.isdir(profile):
                    shutil.rmtree(profile)
                return {"ok": True, "message": "已退出登录"}
            except Exception as e:
                err = f"{type(e).__name__}: {e}"
                time.sleep(0.5)
        # 兜底：至少把登录态文件清掉
        try:
            for name in ("Default", "Network"):
                p = os.path.join(profile, name)
                if os.path.isdir(p):
                    shutil.rmtree(p, ignore_errors=True)
            return {"ok": True, "message": "已清除登录状态（部分缓存稍后自动清理）"}
        except Exception:
            pass
        return {"ok": False, "message": f"账号数据被占用，请关闭软件重试：{err}"}

    def save_webview_cookies(self, platform, cookies):
        """保存内嵌登录窗口里取到的 cookie（登录成功瞬间调用），发布时再注入浏览器。"""
        path = os.path.join(cfgmod.DATA_DIR, f"publish_cookies_{platform}.json")
        try:
            with open(path, "w", encoding="utf-8") as f:
                json.dump(cookies or [], f, ensure_ascii=False)
            self._login_cache.pop(platform, None)
            return len(cookies or [])
        except Exception as e:
            raise RuntimeError(f"保存登录状态失败：{e}")

    def _apply_login_cookies(self, platform, ctx):
        """启动发布用的浏览器后，把上次登录窗口拿到的 cookie 注入进去。"""
        path = os.path.join(cfgmod.DATA_DIR, f"publish_cookies_{platform}.json")
        if not os.path.isfile(path):
            return 0
        try:
            with open(path, "r", encoding="utf-8") as f:
                cookies = json.load(f)
            if cookies:
                fixed = []
                for c in cookies:
                    d = dict(c)
                    dom = (d.get("domain") or "").strip()
                    p = (d.get("path") or "/").strip() or "/"
                    if not p.startswith("/"):
                        p = "/" + p
                    item = {"name": d.get("name"), "value": d.get("value")}
                    if dom:
                        # 必须带 domain 写入：转成 url 会变成 host-only，creator 子域就读不到登录态
                        item["domain"] = dom
                        item["path"] = p
                    else:
                        item["url"] = f"https://{p}"
                    try:
                        exp = d.get("expires", -1)
                        item["expires"] = float(exp) if exp not in (None, "") else -1
                    except Exception:
                        item["expires"] = -1
                    item["httpOnly"] = bool(d.get("httpOnly", d.get("httponly", False)))
                    item["secure"] = bool(d.get("secure", False))
                    ss = str(d.get("sameSite") or d.get("samesite") or "").strip()
                    if ss.lower() in ("lax", "strict", "none"):
                        item["sameSite"] = ss.capitalize() if ss.lower() != "none" else "None"
                    if item.get("name"):
                        fixed.append(item)
                # 等首个 about:blank 真正加载完再写，否则刚写入的 cookie 会被初始导航冲掉
                try:
                    pg = ctx.pages[0] if ctx.pages else ctx.new_page()
                    pg.wait_for_load_state("domcontentloaded", timeout=1500)
                    pg.goto("about:blank", timeout=2000)
                except Exception:
                    pass
                ctx.add_cookies(fixed)
                time.sleep(0.15)
            return len(cookies)
        except Exception as e:
            self._cookie_err = f"{type(e).__name__}: {e}"
            return 0

    def sync_webview_cookies(self, platform):
        """把内嵌登录窗口（WebView2 共享 profile）里的 cookie 搬到该平台的发布 profile，
        这样登录用的真浏览器和后台发布（Playwright）共用同一份登录态。"""
        src_dir = os.path.join(cfgmod.DATA_DIR, "webview_profile", "EBWebView")
        if not os.path.isdir(src_dir):
            return {"ok": False, "message": "登录窗口 profile 不存在"}
        try:
            from playwright.sync_api import sync_playwright
        except Exception as e:
            return {"ok": False, "message": str(e)}
        cookie_list = []
        try:
            with sync_playwright() as pw:
                src = pw.chromium.launch_persistent_context(
                    user_data_dir=src_dir, channel="msedge", headless=True,
                    args=["--mute-audio"])
                cookie_list = src.cookies()
                src.close()
                dst = pw.chromium.launch_persistent_context(
                    user_data_dir=profile_dir(platform), channel="msedge", headless=True,
                    args=["--mute-audio"])
                if cookie_list:
                    dst.clear_cookies()
                    dst.add_cookies(cookie_list)
                dst.close()
            self._login_cache.pop(platform, None)
            return {"ok": True, "count": len(cookie_list)}
        except Exception as e:
            return {"ok": False, "message": f"{type(e).__name__}: {e}"}

    @staticmethod
    def lower_profile_edges(platform=None):
        """把发布专用 Edge 进程降到“低于正常”优先级：浏览器再忙也优先保证软件界面不卡。"""
        try:
            import subprocess
            if os.name != "nt":
                return
            pat = (os.path.join(PROFILE_DIR, platform) if platform else PROFILE_DIR).replace("'", "''")
            ps = ("$pat='" + pat + "'; "
                  "Get-CimInstance Win32_Process -Filter \"Name='msedge.exe'\" | "
                  "Where-Object { $_.CommandLine -like ('*'+$pat+'*') } | "
                  "ForEach-Object { try { (Get-Process -Id $_.ProcessId -ErrorAction Stop).PriorityClass='BelowNormal' } catch {} }")
            subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
                           creationflags=0x08000000, timeout=20,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except Exception:
            pass

    @staticmethod
    def kill_profile_edges(platform=None):
        """兜底清掉属于本软件发布 profile 的 msedge 进程（含崩溃/关闭后残留的孤儿进程）。
        这些残留进程会在后台持续吃 CPU，是整窗卡顿的主要来源。"""
        try:
            import subprocess, sys
            if os.name != "nt":
                return
            pat = os.path.join(PROFILE_DIR, platform) if platform else PROFILE_DIR
            pat = pat.replace("'", "''")
            ps = ("$pat='" + pat + "'; "
                  "Get-CimInstance Win32_Process -Filter \"Name='msedge.exe'\" | "
                  "Where-Object { $_.CommandLine -like ('*'+$pat+'*') } | "
                  "ForEach-Object { try { Stop-Process -Id $_.ProcessId -Force -ErrorAction Stop } catch {} }")
            flags = 0x08000000 if os.name == "nt" else 0
            subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
                           creationflags=flags, timeout=20,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except Exception:
            pass

    @staticmethod
    def _probe_task(platform):
        return {"platform": platform, "video_name": "", "video_rel": "",
                "title": "", "desc": "", "tags": []}

    def _close_contexts(self):
        for ctx in self._contexts.values():
            try:
                if ctx:
                    ctx.close()
            except Exception:
                pass
        self._contexts = {}
        if self._pw is not None:
            try:
                self._pw.stop()
            except Exception:
                pass
            self._pw = None
        self.kill_profile_edges()


_MANAGER = None
_MANAGER_LOCK = threading.Lock()


def get_manager():
    global _MANAGER
    with _MANAGER_LOCK:
        if _MANAGER is None:
            _MANAGER = PublishManager()
            # 启动即清掉上次异常退出留下的发布专用 Edge 孤儿进程
            _MANAGER.kill_profile_edges()
        return _MANAGER


# 正常退出/异常退出都清掉发布专用 Edge，避免下一次启动整窗卡顿
try:
    import atexit as _atexit
    _atexit.register(PublishManager.kill_profile_edges)
except Exception:
    pass




