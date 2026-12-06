# 奇异点AI多维剪辑工具 - 视频号发布器（基础版：通用流程，首次实测后打磨细节）
import os
import re
import time

from ... import config as cfgmod
from .base import PlatformPublisher, click_by_text, wait_text, title_with_name, UPLOAD_URLS


class ShipinhaoPublisher(PlatformPublisher):
    PLATFORM = "shipinhao"
    NAME = "视频号"
    UPLOAD_URL = UPLOAD_URLS["shipinhao"]

    def _detect_login(self):
        self.page.wait_for_timeout(3000)
        try:
            body = self.page.locator("body").inner_text(timeout=4000)
        except Exception:
            body = ""
        if not body or len(body) < 40:
            # 页面未渲染完整时保守判未登录，避免误判已登录
            return False, None
        for kw in ("扫码登录", "微信扫码", "二维码", "请使用微信扫码"):
            if kw in body:
                return False, None
        account = self._read_account()
        return True, account

    def _read_account(self):
        try:
            txt = self.page.evaluate("""() => {
                const sels = ['[class*="nickname"]', '[class*="user-name"]', 'header [class*="name"]',
                              '[class*="account"] [class*="name"]'];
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

        # 1. 上传视频（视频号可能是拖拽区 + file input）
        page.set_input_files('input[type="file"]', video_abs, timeout=120000)
        # 2. 等待上传/转码完成（标题/描述输入出现）
        if not wait_text(page, "标题", timeout=240, contains=True):
            raise RuntimeError("上传后未出现编辑表单")
        page.wait_for_timeout(2000)

        # 3. 标题
        title = title_with_name(self.task, 100)
        self._fill_title(title)

        # 4. 描述/话题（尽力而为）：用户简介 + #话题串
        desc = (self.task.get("desc") or "").strip()
        tstr = self._tags_or_empty()
        body = desc
        if body and tstr:
            body += " "
        body += tstr
        if body:
            self._fill_desc(body)

        # 5. 发布（按钮可能是"发表"）
        url = self._publish_click()
        return url

    def _fill_title(self, title):
        page = self.page
        locs = [
            'input[placeholder*="标题"]',
            'textarea[placeholder*="标题"]',
            'input[placeholder*="描述"]',
            'textarea[placeholder*="描述"]',
        ]
        for sel in locs:
            try:
                loc = page.locator(sel)
                if loc.count() > 0:
                    loc.first.fill(title, timeout=5000)
                    return
            except Exception:
                continue
        # 兜底：第一个可见 text input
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
        for label in ("发表", "发布", "提交"):
            try:
                loc = page.locator(f"text={label}")
                if loc.count() > 0:
                    loc.first.click(timeout=4000)
                    page.wait_for_timeout(5000)
                    return page.url
            except Exception:
                continue
        raise RuntimeError("未找到发布按钮（视频号页面可能改版，需人工探索）")
