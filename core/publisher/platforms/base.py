# 奇异点AI多维剪辑工具 - 发布平台基类与公共工具
"""各平台发布器继承 PlatformPublisher 实现 check_login / publish。
发布细节（选择器、流程、死路）沉淀自历次实战验证：
- 抖音：标题必须 fill_input(placeholder*="填写作品标题")；话题区是 contenteditable div，输入 #标签串 自动识别；
  发布前必须设置封面（选择封面→弹窗直接点"完成"，勿等 AI 封面、勿上传图片）；发布后跳 community_security。
- 小红书：正文 .ProseMirror 必须用 execCommand("insertText")（设 innerText 会断 CDP）；
  发布调 xhs-publish-btn 的 _onPublish() 最可靠；成功 URL 含 published=true。
- B站：封面用 .cover-empty-pill（勿坐标点"添加封面"）；投稿按钮是 .submit-add；
  标签输入框 placeholder="按回车键Enter创建标签"，逐个输入回车；投稿成功提示"稿件投递成功"。
"""

import re
import time

UPLOAD_URLS = {
    "douyin": "https://creator.douyin.com/creator-micro/content/upload",
    "xhs": "https://creator.xiaohongshu.com/publish/publish",
    "bilibili": "https://member.bilibili.com/platform/upload/video/frame",
    "shipinhao": "https://channels.weixin.qq.com/platform/post/create",
    "toutiao": "https://creator.toutiao.com/creator-micro/content/upload",
    # 基础通用流程（beta）：URL 为各平台创作者/发布入口，首次实测后校准
    "kuaishou": "https://cp.kuaishou.com/article/publish/video",
    "weibo": "https://weibo.com/",
    "zhihu": "https://www.zhihu.com/creator",
    "baijiahao": "https://baijiahao.baidu.com/",
    "qiehao": "https://om.qq.com/article/articlePublish",
    "dayu": "https://mp.dayu.com/",
    "sohu": "https://mp.sohu.com/mpfe/v4/contentManagement/video/add",
    "wangyi": "https://mp.163.com/",
    "youtube": "https://studio.youtube.com/",
    "tiktok": "https://www.tiktok.com/upload",
}


def click_by_text(page, text, timeout=15, contains=False, must=True):
    """遍历可见元素按文字点击（平台按钮常为 span/div，不用 button 选择器）"""
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            loc = page.locator(f"text={text}")
            if loc.count() > 0:
                loc.first.click(timeout=4000)
                return True
        except Exception:
            pass
        page.wait_for_timeout(500)
    if must:
        raise RuntimeError(f"未找到可点击的“{text}”按钮")
    return False


def wait_text(page, text, timeout=60, contains=False):
    """等待页面出现目标文字（发布/上传完成的信号）"""
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            body = page.locator("body").inner_text(timeout=3000)
            if contains:
                if text in body:
                    return True
            else:
                if re.search(text, body):
                    return True
        except Exception:
            pass
        page.wait_for_timeout(1000)
    return False


def fill_js_text(page, selector, text, timeout=10):
    """contenteditable / ProseMirror 富文本：focus + execCommand insertText（勿设 innerText）"""
    page.wait_for_selector(selector, timeout=timeout)
    page.evaluate(
        """([sel, txt]) => {
            const el = document.querySelector(sel);
            if (!el) return 'NO_EL';
            el.focus();
            document.execCommand('selectAll');
            document.execCommand('delete');
            document.execCommand('insertText', false, txt);
            return 'OK';
        }""",
        [selector, text],
    )
    time.sleep(0.4)


def tags_text(tags, sep=" "):
    """标签串：#a #b …（去空、去重复、保留顺序）"""
    seen, out = set(), []
    for t in tags or []:
        t = str(t).strip().lstrip("#").strip()
        if t and t not in seen:
            seen.add(t)
            out.append("#" + t)
    return sep.join(out)


def title_with_name(task, max_len):
    """标题模板渲染：{name} 替换为视频名；按平台上限截断"""
    t = (task.get("title") or "").replace("{name}", task.get("video_name") or "")
    t = re.sub(r"\s+", " ", t).strip()
    return t[:max_len] if max_len else t


class PlatformPublisher:
    PLATFORM = None
    NAME = None
    UPLOAD_URL = None

    def __init__(self, ctx, task):
        self.ctx = ctx
        self.task = task
        self.page = None

    def _open_upload(self):
        if self.ctx.pages:
            self.page = self.ctx.pages[0]
        else:
            self.page = self.ctx.new_page()
        self.page.goto(self.UPLOAD_URL, wait_until="domcontentloaded", timeout=60000)
        self.page.wait_for_load_state("load", timeout=60000)
        return self.page

    def check_login(self):
        """打开上传页，返回 (已登录?, 账号昵称或None)。未登录时返回 (False, None)"""
        self._open_upload()
        return self._detect_login()

    def _detect_login(self):
        raise NotImplementedError

    def publish(self):
        """实际发布，返回成功跳转 URL；失败抛异常"""
        raise NotImplementedError


def build_publisher(manager, task, ctx=None):
    from .douyin import DouyinPublisher
    from .xhs import XhsPublisher
    from .bilibili import BilibiliPublisher
    from .shipinhao import ShipinhaoPublisher
    from .toutiao import ToutiaoPublisher
    from .generic import GenericPublisher
    cls = {
        "douyin": DouyinPublisher,
        "xhs": XhsPublisher,
        "bilibili": BilibiliPublisher,
        "shipinhao": ShipinhaoPublisher,
        "toutiao": ToutiaoPublisher,
        "kuaishou": GenericPublisher,
        "weibo": GenericPublisher,
        "zhihu": GenericPublisher,
        "baijiahao": GenericPublisher,
        "qiehao": GenericPublisher,
        "dayu": GenericPublisher,
        "sohu": GenericPublisher,
        "wangyi": GenericPublisher,
        "youtube": GenericPublisher,
        "tiktok": GenericPublisher,
    }.get(task["platform"])
    if not cls:
        raise RuntimeError(f"未实现的发布平台: {task['platform']}")
    if ctx is None:
        ctx = manager.get_context(task["platform"])
    return cls(ctx, task)
