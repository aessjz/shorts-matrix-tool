# -*- coding: utf-8 -*-
"""爆款链接文案提取 + 改写（原创化）

最基础版本，只走一条链路：
  1. detect_platform(url)  识别平台
  2. _video_url(...)       拿到视频文件地址
  3. extract(cfg, url)     下载视频 -> ffmpeg 抽音轨切片 -> 云端 ASR（qwen3-asr-flash）-> 完整口播文案
  4. rewrite(...)          云端 LLM（qwen-plus）按规则改写 + 8 字重合自检

不做"简介当文案"、不做长度阈值判断：识别结果一律来自整段音频的语音识别。

依赖：requests、项目根目录的 ffmpeg.exe、百炼 API Key（config.api_key）
"""
import base64
import json
import os
import re
import subprocess
import sys
import tempfile

import requests

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _bin(name):
    """与 mix.py 一致：打包版优先 exe 同目录 / tools 下的外部二进制。"""
    if getattr(sys, "frozen", False):
        exe_dir = os.path.dirname(sys.executable)
        for p in (os.path.join(exe_dir, name), os.path.join(exe_dir, "tools", name)):
            if os.path.exists(p):
                return p
        base = getattr(sys, "_MEIPASS", exe_dir)
    else:
        base = BASE_DIR
    for p in (os.path.join(base, name), os.path.join(base, "tools", name)):
        if os.path.exists(p):
            return p
    return os.path.join(base, name)


FFMPEG = _bin("ffmpeg.exe")
_NO_WIN = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0

UA_MOBILE = ("Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) "
             "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1")
UA_DESKTOP = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/124.0 Safari/537.36")

ASR_MODEL = "qwen3-asr-flash"
CHAT_MODEL = "qwen-plus"


class ViralError(Exception):
    pass


# ---------------- 平台识别 ----------------
def detect_platform(url):
    u = (url or "").strip()
    if not u:
        return "unknown"
    if re.search(r"(v\.douyin\.com|douyin\.com|iesdouyin\.com)", u):
        return "douyin"
    if re.search(r"(xhslink\.com|xiaohongshu\.com)", u):
        return "xiaohongshu"
    if re.search(r"(b23\.tv|bilibili\.com|bili2233\.cn)", u):
        return "bilibili"
    if re.search(r"(channels\.weixin\.qq\.com|finder\.video\.qq\.com|weixin\.qq\.com/sph)", u):
        return "channels"
    return "unknown"


PLATFORM_NAMES = {
    "douyin": "抖音", "xiaohongshu": "小红书", "bilibili": "B站",
    "channels": "视频号", "unknown": "未知平台",
}


def _get(url, headers=None, timeout=20, allow_redirects=True):
    h = {"User-Agent": UA_MOBILE, "Accept-Language": "zh-CN,zh;q=0.9"}
    if headers:
        h.update(headers)
    return requests.get(url, headers=h, timeout=timeout, allow_redirects=allow_redirects)


def _clean(s):
    s = (s or "").strip()
    return re.sub(r"\s+", " ", s).strip()


# ---------------- 各平台：拿视频地址 ----------------
def _xiaohongshu(url):
    """小红书笔记页里直接抠 masterUrl；拿不到时由调用方走浏览器渲染。"""
    r = _get(url, timeout=20)
    t = r.text or ""
    video = ""
    mv = re.search(r'"masterUrl"\s*:\s*"([^"]+)"', t) or re.search(r'"url"\s*:\s*"([^"]+\.mp4)"', t)
    if mv:
        video = mv.group(1).replace("\\u002F", "/")
    title = ""
    m2 = re.search(r"<title>([^<]+)</title>", t)
    if m2:
        title = _clean(m2.group(1)).replace(" - 小红书", "")
    return {"video_url": video, "page": r.url or url, "title": title}


def _bilibili(url):
    bvid, aid = "", ""
    m = re.search(r"BV[0-9A-Za-z]{10}", url)
    if m:
        bvid = m.group(0)
    m = re.search(r"/av(\d+)", url)
    if m:
        aid = m.group(1)
    if not bvid and not aid:
        r = _get(url, timeout=20)
        m = re.search(r"BV[0-9A-Za-z]{10}", r.url)
        if m:
            bvid = m.group(0)
    params = {"bvid": bvid} if bvid else {"aid": aid}
    h = {"User-Agent": UA_DESKTOP, "Referer": "https://www.bilibili.com/"}
    r = requests.get("https://api.bilibili.com/x/web-interface/view", params=params, headers=h, timeout=20)
    d = r.json()
    if d.get("code") != 0:
        raise ViralError("B站接口返回异常：%s" % d.get("message"))
    data = d.get("data") or {}
    bvid = bvid or data.get("bvid") or ""
    title = _clean(data.get("title") or "")
    cid = (data.get("pages") or [{}])[0].get("cid")
    video = ""
    if cid:
        pr = requests.get("https://api.bilibili.com/x/player/playurl",
                          params={"bvid": bvid, "cid": cid, "qn": 32, "fnval": 0, "fourk": 1},
                          headers=h, timeout=20).json()
        durl = ((pr.get("data") or {}).get("durl") or [{}])[0]
        video = durl.get("url") or ""
    return {"video_url": video,
            "page": f"https://www.bilibili.com/video/{bvid}" if bvid else url,
            "title": title}


def _is_detail_url(u):
    return bool(re.search(r"(/video/|/note/|/explore/|/discovery/item/|modal_id=)", u or ""))


def _render_page(url, wait_ms=5000):
    """用系统 Edge 无头渲染页面，取视频地址。
    抖音网页端对普通请求返回空 SSR，只有真实浏览器渲染后才拿得到 mp4 地址。"""
    try:
        from playwright.sync_api import sync_playwright
    except Exception:
        raise ViralError("本机缺少浏览器组件（playwright），无法渲染页面")
    with sync_playwright() as p:
        browser = None
        try:
            browser = p.chromium.launch(channel="msedge", headless=True,
                                        args=["--disable-blink-features=AutomationControlled", "--mute-audio"])
        except Exception:
            try:
                browser = p.chromium.launch(headless=True, args=["--mute-audio"])
            except Exception as e:
                raise ViralError("浏览器启动失败：%s" % e)
        ctx = None
        try:
            ctx = browser.new_context(user_agent=UA_DESKTOP, locale="zh-CN",
                                      viewport={"width": 1280, "height": 900})
            page = ctx.new_page()
            try:
                page.goto(url, wait_until="domcontentloaded", timeout=30000)
            except Exception:
                pass
            page.wait_for_timeout(wait_ms)
            video = ""
            try:
                srcs = page.eval_on_selector_all("video", "els=>els.map(e=>e.currentSrc||e.src||'')")
                for s in srcs:
                    if s and "douyinstatic" in s:
                        continue
                    if "douyinvod" in s or "/tos/" in s:
                        video = s
                        break
                if not video:
                    for s in srcs:
                        if s and "douyinstatic" not in s:
                            video = s
                            break
            except Exception:
                pass
            title = ""
            try:
                title = (page.title() or "").replace(" - 抖音", "").replace(" - 小红书", "").strip()
            except Exception:
                pass
            final_url = ""
            try:
                final_url = page.url or ""
            except Exception:
                pass
            return {"video_url": video, "title": _clean(title),
                    "final_url": final_url, "has_video": bool(video)}
        finally:
            try:
                if ctx is not None:
                    ctx.close()
                browser.close()
            except Exception:
                pass


# ---------------- 下载与 ASR ----------------
def _download(url, out_path, referer=""):
    h = {"User-Agent": UA_DESKTOP, "Referer": referer or url}
    with requests.get(url, headers=h, stream=True, timeout=60) as r:
        r.raise_for_status()
        with open(out_path, "wb") as f:
            for chunk in r.iter_content(1024 * 256):
                if chunk:
                    f.write(chunk)
    return out_path


def _probe_dur(path):
    try:
        out = subprocess.run([FFMPEG, "-i", path], capture_output=True, text=True, timeout=60,
                             encoding="utf-8", errors="ignore", creationflags=_NO_WIN).stderr
        m = re.search(r"Duration:\s*(\d+):(\d+):(\d+\.?\d*)", out)
        if m:
            return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))
    except Exception:
        pass
    return 0.0


def _slice_wav(video_path, tmpdir, seg=55):
    """抽音轨并按 seg 秒切片，返回 wav 路径列表。"""
    wav = os.path.join(tmpdir, "full.wav")
    cmd = [FFMPEG, "-y", "-i", video_path, "-vn", "-ac", "1", "-ar", "16000", "-f", "wav", wav]
    subprocess.run(cmd, capture_output=True, timeout=600, creationflags=_NO_WIN)
    if not os.path.exists(wav):
        raise ViralError("音频抽取失败（视频可能无音轨或格式不支持）")
    dur = _probe_dur(wav) or 0
    if dur <= seg:
        return [wav]
    outs = []
    idx = 0
    t = 0
    while t < dur:
        out = os.path.join(tmpdir, f"seg{idx:02d}.wav")
        subprocess.run([FFMPEG, "-y", "-i", wav, "-ss", str(t), "-t", str(seg), out],
                       capture_output=True, timeout=300, creationflags=_NO_WIN)
        if os.path.exists(out) and os.path.getsize(out) > 2000:
            outs.append(out)
        idx += 1
        t += seg
    return outs or [wav]


def _dashscope_headers(cfg):
    return {"Authorization": "Bearer %s" % cfg.get("api_key", ""), "Content-Type": "application/json"}


def _need_key(cfg):
    if not (cfg.get("api_key") or "").strip():
        raise ViralError("没有配置 API Key：请先在「设置」里填写百炼 API Key 再试")


def _asr_one(cfg, wav_path):
    _need_key(cfg)
    data = open(wav_path, "rb").read()
    if len(data) > 7_000_000:
        raise ViralError("音频片段过大（超过 7MB），无法识别")
    b64 = base64.b64encode(data).decode()
    payload = {
        "model": ASR_MODEL,
        "input": {"messages": [{"role": "user", "content": [
            {"audio": "data:audio/wav;base64," + b64}]}]},
        "parameters": {"asr_options": {"language": "zh", "enable_itn": False}},
    }
    url = "https://dashscope.aliyuncs.com/api/v1/services/aigc/multimodal-generation/generation"
    try:
        r = requests.post(url, headers=_dashscope_headers(cfg), json=payload, timeout=180)
    except requests.RequestException as e:
        raise ViralError("语音识别网络请求失败（%s），请检查网络或代理后重试" % type(e).__name__)
    try:
        d = r.json()
    except Exception:
        raise ViralError("语音识别返回异常：HTTP %s" % r.status_code)
    if r.status_code != 200:
        code = d.get("code") or "HTTP %s" % r.status_code
        msg = d.get("message") or str(d)[:200]
        raise ViralError("语音识别失败：%s %s" % (code, msg))
    out = d.get("output") or {}
    try:
        content = out["choices"][0]["message"]["content"]
        if isinstance(content, list):
            text = "".join(c.get("text", "") for c in content if isinstance(c, dict))
        else:
            text = str(content or "")
    except Exception:
        text = ""
    return text.strip()


def _transcribe(cfg, video_url, referer=""):
    if not video_url:
        raise ViralError("拿不到视频地址（平台可能限制了外链播放）")
    tmpdir = tempfile.mkdtemp(prefix="viral_")
    try:
        vpath = os.path.join(tmpdir, "src.mp4")
        _download(video_url, vpath, referer=referer)
        parts = _slice_wav(vpath, tmpdir)
        texts = []
        for p in parts:
            try:
                t = _asr_one(cfg, p)
                if t:
                    texts.append(t)
            except ViralError:
                if not texts:
                    raise
        return "".join(texts)
    finally:
        try:
            import shutil
            shutil.rmtree(tmpdir, ignore_errors=True)
        except Exception:
            pass


# ---------------- 对外：提取（只走云端语音识别） ----------------
def _video_info(platform, url):
    """返回 (video_url, page, title)；拿不到视频地址时抛 ViralError。"""
    if platform == "douyin":
        rr = _render_page(url)
        if not (rr.get("has_video") or _is_detail_url(rr.get("final_url"))):
            raise ViralError("这条链接没打开到视频页，可能链接失效或没复制完整；"
                             "请在抖音里点「分享 → 复制链接」再试")
        if not rr.get("video_url"):
            raise ViralError("没取到抖音视频地址，换一条链接再试")
        return rr["video_url"], rr.get("final_url") or url, rr.get("title") or ""

    if platform == "xiaohongshu":
        info = _xiaohongshu(url)
        if info.get("video_url"):
            return info["video_url"], info.get("page") or url, info.get("title") or ""
        rr = _render_page(url)
        if rr.get("video_url"):
            return rr["video_url"], rr.get("final_url") or url, rr.get("title") or ""
        if _is_detail_url(rr.get("final_url")):
            raise ViralError("这个是图文笔记，没有视频音轨，无法识别文案")
        raise ViralError("没取到小红书视频地址，链接可能失效或没复制完整")

    info = _bilibili(url)
    if info.get("video_url"):
        return info["video_url"], info.get("page") or url, info.get("title") or ""
    raise ViralError("没取到 B 站视频地址，这条视频可能限制了外链播放")


def extract(cfg, url):
    platform = detect_platform(url)
    name = PLATFORM_NAMES[platform]
    if platform == "channels":
        return {"ok": False, "platform": platform, "platform_name": name, "supported": False,
                "message": "视频号暂不支持识别：视频号链接只能在微信内打开，外部无法读取，请换抖音/小红书/B站链接。"}
    if platform == "unknown":
        return {"ok": False, "platform": platform, "platform_name": name, "supported": False,
                "message": "没识别出平台，请粘贴抖音、小红书或 B 站的视频链接。"}

    try:
        _need_key(cfg)
    except ViralError as e:
        return {"ok": False, "platform": platform, "platform_name": name, "supported": True,
                "message": str(e)}

    try:
        video_url, page, title = _video_info(platform, url)
        text = _transcribe(cfg, video_url, referer=page)
    except requests.RequestException as e:
        return {"ok": False, "platform": platform, "platform_name": name, "supported": True,
                "message": "网络请求失败：%s" % e}
    except ViralError as e:
        return {"ok": False, "platform": platform, "platform_name": name, "supported": True,
                "message": str(e)}
    except Exception as e:
        return {"ok": False, "platform": platform, "platform_name": name, "supported": True,
                "message": "识别出错：%s" % e}

    text = _clean(text)
    if not text:
        return {"ok": False, "platform": platform, "platform_name": name, "supported": True,
                "message": "语音识别没有返回内容，可能是纯音乐/无人声视频，换一条试试"}
    return {"ok": True, "platform": platform, "platform_name": name, "supported": True,
            "title": title, "text": text, "source": "语音识别",
            "chars": len(text), "page": page}


# ---------------- 改写 ----------------
STRENGTH_HINT = {
    "light": "轻度：尽量保留原句式和句子顺序，只做同义替换与局部语序调整，读起来仍是同一篇的另一种说法。",
    "normal": "标准：逐句重写，句子结构和措辞全部换掉，段落顺序与信息点保持一一对应。",
    "deep": "深度：逐句重写并允许段内重组句群，用不同的叙述角度表达同样的信息点，段落顺序不变。",
}

REWRITE_SYSTEM = """你是资深短视频编导，专门把别人的爆款口播稿改写成结构相同、表达完全不同的原创稿。
硬性规则：
1. 保留原文的骨架：开场钩子 → 冲突/痛点 → 展开/论证 → 反转或结论，段落数量与信息点数量不变，不新增未经证实的事实。
2. 每一句都要重写：换句式、换语序、换动词和比喻，口语化、短句为主，适合直接朗读。
3. 严禁与原文出现连续 8 个字相同的片段；原文的金句、独特比喻、作者自称、账号名、地域标签全部去掉或替换。
4. 案例、数字、举例换成本行业里同类但不同的说法；原文没有数据时用定性表达，不编造具体数字。
5. 长度与原文相当（上下浮动 15% 以内）。
6. 只输出改写后的口播文案正文：不要解释、不要分析、不要标题、不要 Markdown、不要引号包裹。
"""


def _chat(cfg, messages, temperature=0.8):
    _need_key(cfg)
    url = "https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions"
    payload = {"model": CHAT_MODEL, "messages": messages, "temperature": temperature}
    try:
        r = requests.post(url, headers=_dashscope_headers(cfg), json=payload, timeout=180)
    except requests.RequestException as e:
        raise ViralError("改写网络请求失败（%s），请检查网络或代理后重试" % type(e).__name__)
    try:
        d = r.json()
    except Exception:
        raise ViralError("改写接口返回异常：HTTP %s" % r.status_code)
    if r.status_code != 200:
        code = (d.get("error") or {}).get("code") or d.get("code") or "HTTP %s" % r.status_code
        msg = (d.get("error") or {}).get("message") or d.get("message") or str(d)[:200]
        raise ViralError("改写失败：%s %s" % (code, msg))
    try:
        return (d["choices"][0]["message"]["content"] or "").strip()
    except Exception:
        raise ViralError("改写结果解析失败")


def _ngrams(text, n=8):
    s = re.sub(r"[\s，。！？、；：“”‘’（）()【】,.!?;:~\-—_…]+", "", text or "")
    return {s[i:i + n] for i in range(0, max(0, len(s) - n + 1))}


def similarity(original, rewritten, n=8):
    a = _ngrams(original, n)
    b = _ngrams(rewritten, n)
    if not a or not b:
        return {"overlap": 0, "rate": 0.0, "samples": []}
    inter = a & b
    samples = sorted(inter)[:8]
    return {"overlap": len(inter), "rate": round(len(inter) / max(1, len(a)) * 100, 1), "samples": samples}


def rewrite(cfg, text, strength="normal", industry="", platform="", title="", retry=True):
    text = (text or "").strip()
    # 口播稿不需要话题标签与账号 @：先清掉，避免改写稿带一堆 #话题
    text = re.sub(r"[#＃][^\s#＃]+", " ", text)
    text = re.sub(r"@[^\s@]+", " ", text)
    text = re.sub(r"[ \t]+", " ", text).strip()
    if len(text) < 20:
        raise ViralError("原文太短，至少 20 字才能改写")
    if len(text) > 4000:
        text = text[:4000]
    strength = strength if strength in STRENGTH_HINT else "normal"
    ind = (industry or "").strip()
    sys_msg = REWRITE_SYSTEM + "\n7. 改写风格按「%s」执行。%s" % (
        STRENGTH_HINT[strength], ("内容属于「%s」行业，案例与用词要贴这个行业。" % ind) if ind else "")
    user = "原文（来源：%s）：\n%s\n\n请按规则改写成一篇可直接朗读的口播文案。" % (
        platform or "爆款视频", text)
    out = _chat(cfg, [{"role": "system", "content": sys_msg}, {"role": "user", "content": user}])
    out = _strip_wrap(out)
    rep = similarity(text, out)
    if retry and (rep["rate"] > 5 or rep["overlap"] > 2):
        fix = ("下面这版改写和原文还有连续 8 字重合：%s。请整篇重新改写，"
               "这些片段必须换掉，继续保留原来的结构和信息点。上一版：\n%s") % (
            "、".join(rep["samples"]) or "多处", out)
        out2 = _strip_wrap(_chat(cfg, [
            {"role": "system", "content": sys_msg},
            {"role": "user", "content": user + "\n\n" + fix}], temperature=0.9))
        rep2 = similarity(text, out2)
        if rep2["rate"] <= rep["rate"]:
            out, rep = out2, rep2
    return {"ok": True, "text": out, "chars": len(out), "similarity": rep,
            "original_chars": len(text), "strength": strength, "industry": ind}


def _strip_wrap(s):
    s = (s or "").strip()
    s = re.sub(r"^```[a-zA-Z]*\s*", "", s)
    s = re.sub(r"\s*```$", "", s)
    s = s.strip().strip("“”\"'")
    return s.strip()
