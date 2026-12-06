# 奇异点AI多维剪辑工具 - B站发布器（流程沉淀自历次实战验证）
import os
import re
import time

from ... import config as cfgmod
from .base import PlatformPublisher, click_by_text, wait_text, title_with_name, UPLOAD_URLS


class BilibiliPublisher(PlatformPublisher):
    PLATFORM = "bilibili"
    NAME = "B站"
    UPLOAD_URL = UPLOAD_URLS["bilibili"]

    # ---------- 登录检测 ----------
    def _detect_login(self):
        self.page.wait_for_timeout(1500)
        try:
            if "passport.bilibili.com" in (self.page.url or "") or "/login" in (self.page.url or ""):
                return False, None
            body = self.page.locator("body").inner_text(timeout=4000)
        except Exception:
            body = ""
        if not body or len(body) < 40:
            # 页面未渲染完整时保守判未登录，避免误判已登录
            return False, None
        for kw in ("扫码登录", "登录哔哩哔哩", "二维码", "请登录", "扫描二维码"):
            if kw in body:
                return False, None
        account = self._read_account()
        return True, account

    def _read_account(self):
        try:
            txt = self.page.evaluate("""() => {
                const sels = ['.nickname', '[class*="nickname"]', '.user-name', 'header [class*="name"]'];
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
        # 2. 等待进入编辑页（信号："基本设置"；大文件转码可能较久）
        if not wait_text(page, "基本设置", timeout=300):
            raise RuntimeError("上传后未进入编辑页（转码失败或文件过大）")
        page.wait_for_timeout(2000)

        # 3. 封面（.cover-empty-pill 打开编辑器 → 弹窗点"完成"）
        self._set_cover()

        # 4. 标题（可长；B站惯例带【关键词】）
        title = title_with_name(self.task, 80)
        if self.task.get("tags"):
            kw = ",".join(str(t).lstrip("#") for t in self.task.get("tags")[:5])
            if kw and "【" not in title:
                title = title + "【" + kw + "】"
        inputs = page.locator('input[type="text"]')
        inputs.first.fill(title[:80])
        page.wait_for_timeout(500)

        # 5. 简介（如填写则填入简介框；B站简介可空）
        desc = (self.task.get("desc") or "").strip()
        if desc:
            try:
                desc_loc = page.locator('textarea[placeholder*="简介"]')
                if desc_loc.count() == 0:
                    desc_loc = page.locator("textarea:visible")
                desc_loc.first.fill(desc[:1000], timeout=6000)
                page.wait_for_timeout(400)
            except Exception:
                pass

        # 6. 标签（逐个输入回车创建）
        self._fill_tags()

        # 7. 立即投稿（.submit-add）
        self._submit()

        # 8. 验证
        if wait_text(page, "稿件投递成功", timeout=90):
            return page.url
        return page.url

    def _set_cover(self):
        page = self.page
        clicked = page.evaluate("""() => {
            const el = document.querySelector('.cover-empty-pill');
            if (el) { el.click(); return true; }
            return false;
        }""")
        if not clicked:
            click_by_text(page, "添加封面", timeout=15)
        page.wait_for_timeout(3000)
        # 封面编辑器"完成"（用 JS，按钮常超出视口）
        done = page.evaluate("""() => {
            const all = document.querySelectorAll('*');
            for (const el of all) {
                if (el.children.length === 0 && el.textContent.trim() === '完成') {
                    el.click(); return true;
                }
            }
            return false;
        }""")
        if not done:
            click_by_text(page, "完成", timeout=10)
        page.wait_for_timeout(3000)

    def _fill_tags(self):
        page = self.page
        tags = self.task.get("tags") or []
        for t in tags[:10]:
            t = str(t).strip().lstrip("#").strip()
            if not t:
                continue
            ok = page.evaluate(
                """([t]) => {
                    const input = document.querySelector('input[placeholder*="按回车键Enter创建标签"], input[placeholder*="创建标签"]');
                    if (!input) return 'NO_INPUT';
                    const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value').set;
                    setter.call(input, t);
                    input.dispatchEvent(new Event('input', {bubbles: true}));
                    return 'OK';
                }""",
                [t],
            )
            page.wait_for_timeout(400)
            if ok == "OK":
                page.keyboard.press("Enter")
                page.wait_for_timeout(900)

    def _submit(self):
        page = self.page
        clicked = page.evaluate("""() => {
            const el = document.querySelector('.submit-add');
            if (el) { el.click(); return true; }
            return false;
        }""")
        if not clicked:
            click_by_text(page, "立即投稿", timeout=15)
        # 可能弹出"加入合集"/"确定要离开"等对话框 → 点"取消"
        page.wait_for_timeout(2500)
        for kw in ("取消", "暂不", "跳过"):
            try:
                loc = page.locator(f"text={kw}")
                if loc.count() > 0:
                    loc.first.click(timeout=2000)
                    break
            except Exception:
                pass
