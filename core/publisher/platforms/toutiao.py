# 奇异点AI多维剪辑工具 - 头条号发布器（基础版：通用流程，首次实测后打磨细节）
import os
import re
import time

from ... import config as cfgmod
from .base import PlatformPublisher, click_by_text, wait_text, title_with_name, UPLOAD_URLS


class ToutiaoPublisher(PlatformPublisher):
    PLATFORM = "toutiao"
    NAME = "头条号"
    UPLOAD_URL = UPLOAD_URLS["toutiao"]

    def _detect_login(self):
        self.page.wait_for_timeout(3000)
        try:
            body = self.page.locator("body").inner_text(timeout=4000)
        except Exception:
            body = ""
        if not body or len(body) < 40:
            # 页面未渲染完整时保守判未登录，避免误判已登录
            return False, None
        for kw in ("扫码登录", "登录今日头条", "二维码", "手机号登录"):
            if kw in body:
                return False, None
        account = self._read_account()
        return True, account

    def _read_account(self):
        try:
            txt = self.page.evaluate("""() => {
                const sels = ['[class*="nickname"]', '[class*="user-name"]', 'header [class*="name"]'];
                for (const s of sels) {
                    const el = document.querySelector(s);
                    if (el && el.textContent.trim()) return el.textContent.trim().slice(0, 30);
                }
                return '';
            }""")
            return txt or None
        except Exception:
            return None

    def publish(self):
        page = self.page or self._open_upload()
        video = self.task["video_rel"]
        video_abs = video if os.path.isabs(video) else os.path.join(cfgmod.BASE_DIR, video)
        page.wait_for_timeout(2000)

        # 1. 上传视频
        page.set_input_files('input[type="file"]', video_abs, timeout=120000)
        # 2. 等待编辑表单
        if not wait_text(page, "标题", timeout=240, contains=True):
            raise RuntimeError("上传后未出现编辑表单")
        page.wait_for_timeout(2000)

        # 3. 标题（头条限 30 字左右）
        title = title_with_name(self.task, 30)
        self._fill_title(title)

        # 4. 简介（如填写，尽力填入描述区）
        desc = (self.task.get("desc") or "").strip()
        if desc:
            self._fill_desc(desc)

        # 5. 话题标签（尽力而为）
        tstr = self._tags_or_empty()
        if tstr:
            self._fill_tags(tstr)

        # 6. 发布
        return self._publish_click()

    def _fill_title(self, title):
        page = self.page
        for sel in ('input[placeholder*="标题"]', 'textarea[placeholder*="标题"]',
                    'input[placeholder*="描述"]', 'textarea[placeholder*="描述"]'):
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

    def _fill_desc(self, text):
        page = self.page
        try:
            el = page.locator('[contenteditable="true"]:visible').first
            el.click(timeout=4000)
            page.keyboard.type(text, delay=20)
        except Exception:
            try:
                page.locator("textarea:visible").first.fill(text, timeout=4000)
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

    def _fill_tags(self, text):
        page = self.page
        for sel in ('input[placeholder*="话题"]', 'input[placeholder*="标签"]',
                    'input[placeholder*="添加"]'):
            try:
                loc = page.locator(sel)
                if loc.count() > 0:
                    for tag in text.split():
                        loc.first.fill(tag, timeout=3000)
                        page.keyboard.press("Enter")
                        page.wait_for_timeout(600)
                    return
            except Exception:
                continue

    def _publish_click(self):
        page = self.page
        for label in ("发布", "发表", "提交"):
            try:
                loc = page.locator(f"text={label}")
                if loc.count() > 0:
                    loc.first.click(timeout=4000)
                    page.wait_for_timeout(5000)
                    return page.url
            except Exception:
                continue
        raise RuntimeError("未找到发布按钮（头条页面可能改版，需人工探索）")
