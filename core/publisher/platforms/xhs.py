# 奇异点AI多维剪辑工具 - 小红书发布器（流程沉淀自历次实战验证）
import os
import re
import time

from ... import config as cfgmod
from .base import PlatformPublisher, wait_text, tags_text, title_with_name, UPLOAD_URLS


class XhsPublisher(PlatformPublisher):
    PLATFORM = "xhs"
    NAME = "小红书"
    UPLOAD_URL = UPLOAD_URLS["xhs"]

    # ---------- 登录检测 ----------
    def _detect_login(self):
        self.page.wait_for_timeout(1200)
        try:
            if "/login" in (self.page.url or ""):
                return False, None
            body = self.page.locator("body").inner_text(timeout=4000)
        except Exception:
            body = ""
        if not body or len(body) < 40:
            # 页面未渲染完整时保守判未登录，避免误判已登录
            return False, None
        for kw in ("扫码登录", "扫一扫", "登录小红书", "二维码", "手机号登录", "短信登录"):
            if kw in body:
                return False, None
        account = self._read_account()
        return True, account

    def _read_account(self):
        try:
            txt = self.page.evaluate("""() => {
                const sels = ['.user-name', '[class*="nickname"]', '[class*="username"]',
                              'header [class*="name"]', '.account-name'];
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
        page.wait_for_timeout(2000)

        # 1. 上传视频
        page.set_input_files('input[type="file"]', video_abs, timeout=120000)
        # 2. 等待上传完成（"上传中"消失；最长 240s）
        deadline = time.time() + 240
        while time.time() < deadline:
            page.wait_for_timeout(3000)
            try:
                body = page.locator("body").inner_text(timeout=3000)
            except Exception:
                body = ""
            if "上传中" not in body and ("标题" in body or "描述" in body or "发布" in body):
                break
        page.wait_for_timeout(2000)

        # 3. 标题（小红书标题限 20 字）
        title = title_with_name(self.task, 20)
        page.locator('input[placeholder*="标题"]').fill(title)
        page.wait_for_timeout(500)

        # 4. 正文 + 话题标签（.ProseMirror 必须 execCommand，勿设 innerText）
        desc = (self.task.get("desc") or "").strip()
        tstr = tags_text(self.task.get("tags"), " ")
        text = desc if desc else title
        if tstr:
            text = text + "\n" + tstr
        self._fill_body(text)

        # 5. 发布（xhs-publish-btn._onPublish 最可靠）
        page.evaluate("""() => {
            const el = document.querySelector('xhs-publish-btn');
            if (!el) return 'NO_BTN';
            el._onPublish();
            return 'OK';
        }""")
        # 6. 验证：URL 含 published=true
        deadline = time.time() + 60
        while time.time() < deadline:
            page.wait_for_timeout(2000)
            url = page.url
            if "published=true" in url or "publish-success" in url:
                return url
            try:
                body = page.locator("body").inner_text(timeout=2000)
                if "发布成功" in body or "已发布" in body:
                    return url
            except Exception:
                pass
        return page.url

    def _fill_body(self, text):
        page = self.page
        page.wait_for_selector(".ProseMirror", timeout=15000)
        page.evaluate(
            """([t]) => {
                const el = document.querySelector('.ProseMirror');
                el.focus();
                document.execCommand('selectAll');
                document.execCommand('delete');
                document.execCommand('insertText', false, t);
                return 'OK';
            }""",
            [text],
        )
        time.sleep(0.5)
