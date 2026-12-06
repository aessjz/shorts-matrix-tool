# 奇异点AI多维剪辑工具 - 通用基础发布器（beta 平台共用）
"""快手/微博/知乎/百家号/企鹅号/大鱼号/搜狐号/网易号/YouTube/TikTok 共用的探索式发布流程。
各平台页面结构差异大，这里只做"上传→等表单→填标题→标签尽力→点发布"的通用链路；
首次在真实页面实测后，再按平台沉淀专用发布器。
"""
import os

from ... import config as cfgmod
from .base import PlatformPublisher, wait_text, title_with_name, UPLOAD_URLS


class GenericPublisher(PlatformPublisher):
    def __init__(self, ctx, task):
        super().__init__(ctx, task)
        self.UPLOAD_URL = UPLOAD_URLS.get(task["platform"], "")

    # ---------- 登录检测 ----------
    def _detect_login(self):
        self.page.wait_for_timeout(3500)
        try:
            body = self.page.locator("body").inner_text(timeout=4000)
        except Exception:
            body = ""
        if not body or len(body) < 40:
            # 页面未渲染完整时保守判未登录，避免误判已登录
            return False, None
        for kw in ("扫码登录", "登录", "二维码", "Sign in", "Log in"):
            if kw in body and "上传" not in body[:200]:
                # 页面出现登录文案且无上传区 → 判定未登录（尽量保守：再看是否有文件输入框）
                if self.page.locator('input[type="file"]').count() == 0:
                    return False, None
        account = self._read_account()
        return True, account

    def _read_account(self):
        try:
            txt = self.page.evaluate("""() => {
                const sels = ['[class*="nickname"]', '[class*="user-name"]', '[class*="username"]',
                              'header [class*="name"]', '[class*="account"] [class*="name"]',
                              '[class*="avatar-name"]', '[class*="channel-name"]'];
                for (const s of sels) {
                    const el = document.querySelector(s);
                    if (el && el.textContent.trim()) return el.textContent.trim().slice(0, 30);
                }
                return '';
            }""")
            return txt or None
        except Exception:
            return None

    # ---------- 发布 ----------
    def publish(self):
        page = self.page or self._open_upload()
        video = self.task["video_rel"]
        video_abs = video if os.path.isabs(video) else os.path.join(cfgmod.BASE_DIR, video)
        page.wait_for_timeout(2500)

        # 1. 上传视频（页面通常有 file input；多个则取可见的第一个）
        self._upload(video_abs)
        # 2. 等待编辑表单出现（标题/描述输入框）
        if not wait_text(page, "标题", timeout=240, contains=True):
            raise RuntimeError("上传后未出现编辑表单（页面结构可能不同，需人工实测校准）")
        page.wait_for_timeout(2000)

        # 3. 标题
        title = title_with_name(self.task, self._title_limit())
        self._fill_title(title)

        # 4. 描述/标签（尽力而为）
        tstr = self._tags_or_empty()
        if tstr:
            self._fill_desc(tstr)

        # 5. 发布
        return self._publish_click()

    def _title_limit(self):
        try:
            from ..manager import PLATFORMS
            return PLATFORMS.get(self.task["platform"], {}).get("title_limit", 30)
        except Exception:
            return 30

    def _upload(self, video_abs):
        page = self.page
        inputs = page.locator('input[type="file"]')
        if inputs.count() == 0:
            raise RuntimeError("页面没有文件上传入口")
        # 优先选可见的 video 类 input
        target = None
        for i in range(inputs.count()):
            el = inputs.nth(i)
            if el.is_visible():
                target = el
                break
        if target is None:
            target = inputs.first
        target.set_input_files(video_abs, timeout=120000)

    def _fill_title(self, title):
        page = self.page
        for sel in ('input[placeholder*="标题"]', 'textarea[placeholder*="标题"]',
                    'input[placeholder*="描述"]', 'textarea[placeholder*="描述"]',
                    'input[placeholder*="title"]', 'textarea[placeholder*="title"]'):
            try:
                loc = page.locator(sel)
                if loc.count() > 0:
                    loc.first.fill(title, timeout=5000)
                    return
            except Exception:
                continue
        try:
            page.locator('input[type="text"]:visible').first.fill(title, timeout=5000)
        except Exception:
            pass

    def _tags_or_empty(self):
        tags = self.task.get("tags") or []
        seen, out = set(), []
        for t in tags:
            t = str(t).strip().lstrip("#").strip()
            if t and t not in seen:
                seen.add(t)
                out.append("#" + t)
        return " ".join(out)

    def _fill_desc(self, text):
        page = self.page
        try:
            editable = page.locator('[contenteditable="true"]:visible').first
            editable.click(timeout=5000)
            page.keyboard.type(text, delay=20)
        except Exception:
            try:
                ta = page.locator("textarea:visible").first
                ta.fill(text, timeout=5000)
            except Exception:
                pass

    def _publish_click(self):
        page = self.page
        for label in ("发布", "发表", "提交", "投稿", "Publish", "Post", "Upload"):
            try:
                loc = page.locator(f"text={label}")
                if loc.count() > 0:
                    loc.first.click(timeout=4000)
                    page.wait_for_timeout(6000)
                    return page.url
            except Exception:
                continue
        raise RuntimeError("未找到发布按钮（该平台页面结构待人工实测校准）")
