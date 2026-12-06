# 奇异点AI多维剪辑工具 - 抖音发布器（流程沉淀自历次实战验证）
import os

from ... import config as cfgmod
from .base import PlatformPublisher, click_by_text, wait_text, tags_text, title_with_name, UPLOAD_URLS


class DouyinPublisher(PlatformPublisher):
    PLATFORM = "douyin"
    NAME = "抖音"
    UPLOAD_URL = UPLOAD_URLS["douyin"]

    # ---------- 登录检测 ----------
    def _detect_login(self):
        self.page.wait_for_timeout(3000)
        try:
            body = self.page.locator("body").inner_text(timeout=4000)
        except Exception:
            body = ""
        if not body or len(body) < 40:
            # 页面未渲染完整时保守判未登录，避免误判已登录
            return False, None
        # 二维码 / 扫码登录 出现 = 未登录
        for kw in ("扫码登录", "登录抖音", "二维码"):
            if kw in body:
                return False, None
        # 已登录：读右上角账号昵称（多选择器尝试）
        account = self._read_account()
        return True, account

    def _read_account(self):
        try:
            txt = self.page.evaluate("""() => {
                const pick = (sels) => {
                    for (const s of sels) {
                        const el = document.querySelector(s);
                        if (el && el.textContent.trim()) return el.textContent.trim();
                    }
                    return '';
                };
                const a = pick([
                    '.nickname', '.account-name', '.user-name', '.dy-account', '[class*="nickname"] span',
                    '[class*="account"] [class*="name"]', 'header [class*="name"]'
                ]);
                return a;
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
        self._upload(video_abs)
        # 2. 等待进入编辑页（信号：出现"填写作品标题"输入框）
        if not wait_text(page, "填写作品标题", timeout=240):
            raise RuntimeError("上传后未进入编辑页（可能是转码失败或文件过大）")
        page.wait_for_timeout(2000)

        # 3. 标题（≤30 字，必须用 fill，JS 设 value 不触发 React 渲染）
        title = title_with_name(self.task, 30)
        page.locator('input[placeholder*="填写作品标题"]').fill(title)
        page.wait_for_timeout(500)

        # 4. 正文/话题：简介文字 + #话题串（抖音以简介作为文字展示）
        desc = (self.task.get("desc") or "").strip()
        tstr = tags_text(self.task.get("tags"), " ")
        body = desc
        if body and tstr:
            body += " "
        body += tstr
        if body:
            page.evaluate(
                """([t]) => {
                    const el = document.querySelector('div[contenteditable="true"], [contenteditable="plaintext-only"]');
                    if (!el) return 'NO_EDITABLE';
                    el.focus();
                    document.execCommand('insertText', false, t);
                    return 'OK';
                }""",
                [body],
            )
            page.wait_for_timeout(800)
            page.evaluate("""() => { document.dispatchEvent(new KeyboardEvent('keydown', {key:'Escape', code:'Escape', bubbles: true})); return 1; }""")

        # 5. 封面（必做，勿等 AI 封面、勿上传图片）
        self._set_cover()
        # 6. 发布
        self._click_publish()
        # 7. 验证
        page.wait_for_timeout(6000)
        url = page.url
        body = ""
        try:
            body = page.locator("body").inner_text(timeout=3000)
        except Exception:
            pass
        if "community_security" in url or "成功" in body or "已发布" in body:
            return url
        # 再等一轮
        page.wait_for_timeout(6000)
        url = page.url
        return url

    def _upload(self, video_abs):
        page = self.page
        page.set_input_files('input[type="file"]', video_abs, timeout=120000)

    def _set_cover(self):
        page = self.page
        # 点击"选择封面"（竖封面 3:4 旁）
        click_by_text(page, "选择封面", timeout=20)
        page.wait_for_timeout(2500)
        # 弹窗默认显示视频第一帧 → 直接点"完成"
        click_by_text(page, "完成", timeout=20)
        page.wait_for_timeout(2500)

    def _click_publish(self):
        page = self.page
        page.evaluate("window.scrollTo(0, document.body.scrollHeight);")
        page.wait_for_timeout(800)
        clicked = page.evaluate("""() => {
            const all = document.querySelectorAll('*');
            for (const el of all) {
                if (el.children.length === 0 && el.textContent.trim() === '发布' && el.offsetParent !== null) {
                    const r = el.getBoundingClientRect();
                    if (r.y > 400) { el.click(); return true; }
                }
            }
            return false;
        }""")
        if not clicked:
            click_by_text(page, "发布", timeout=15)
