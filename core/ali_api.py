# -*- coding: utf-8 -*-
"""阿里云百炼 API 封装：文生图 / 语音合成 / 图生视频(声画同步) / 任务轮询"""
import base64
import os
import time

import requests

from . import config


class ApiError(Exception):
    def __init__(self, code, message):
        self.code = code
        self.message = message
        super().__init__(f"{code}: {message}")


REGION_DOMAINS = {
    "cn-beijing": "cn-beijing",
    "ap-southeast-1": "ap-southeast-1",
    "us-east-1": "us-east-1",
    "eu-central-1": "eu-central-1",
}
LEGACY_BASE = "https://dashscope.aliyuncs.com"          # 北京通用域名
LEGACY_INTL = "https://dashscope-intl.aliyuncs.com"     # 海外通用域名


def base_url(cfg):
    """解析 API 根地址：优先业务空间专属域名，否则使用通用域名。"""
    if cfg.get("use_workspace_domain") and cfg.get("workspace_id"):
        region = REGION_DOMAINS.get(cfg.get("region", "cn-beijing"), "cn-beijing")
        return f"https://{cfg['workspace_id']}.{region}.maas.aliyuncs.com"
    if cfg.get("region", "cn-beijing") == "cn-beijing":
        return LEGACY_BASE
    return LEGACY_INTL


def _headers(cfg, async_header=False):
    h = {
        "Authorization": f"Bearer {cfg.get('api_key', '')}",
        "Content-Type": "application/json",
    }
    if async_header:
        h["X-DashScope-Async"] = "enable"
    return h


def _handle(r):
    try:
        data = r.json()
    except Exception:
        data = {}
    if r.status_code == 200:
        return data
    if isinstance(data, dict):
        code = data.get("code") or (data.get("error") or {}).get("code") or f"HTTP {r.status_code}"
        message = data.get("message") or (data.get("error") or {}).get("message") or r.text[:300]
    else:
        code = f"HTTP {r.status_code}"
        message = r.text[:300]
    raise ApiError(code, message)


def _post(url, payload, cfg, async_header=False):
    try:
        r = requests.post(url, headers=_headers(cfg, async_header), json=payload, timeout=90)
    except requests.RequestException as e:
        raise ApiError("NetworkError", f"网络请求失败：{e}")
    return _handle(r)


def _get(url, cfg):
    try:
        r = requests.get(url, headers=_headers(cfg), timeout=60)
    except requests.RequestException as e:
        raise ApiError("NetworkError", f"网络请求失败：{e}")
    return _handle(r)


# ---------- 文生图（形象生成 / 重新生成） ----------
def submit_text2image(cfg, prompt):
    url = base_url(cfg) + "/api/v1/services/aigc/text2image/image-synthesis"
    payload = {
        "model": cfg.get("image_model", "wan2.5-t2i-preview"),
        "input": {"prompt": prompt},
        "parameters": {"size": cfg.get("image_size", "1024*1024"), "n": 1},
    }
    r = _post(url, payload, cfg, async_header=True)
    out = r.get("output") or {}
    task_id = out.get("task_id")
    if not task_id:
        raise ApiError("NoTaskId", "文生图任务创建失败，未返回 task_id")
    return task_id


# ---------- 语音合成 TTS（CosyVoice 非实时） ----------
def _voice_clone_guard(cfg, voice=None):
    """声音克隆改用本地 ZipVoice 后不再单独收费，任何授权状态都直接放行。"""
    return


def _local_tts_data_url(cfg, text, voice, rate=None):
    """本地 ZipVoice 音色：返回 data URL，数字人与混剪都能直接复用现有链路。"""
    from . import local_tts, stores
    vid = str(voice).split(":", 1)[1]
    rec = stores.find_voice(vid)
    if not rec:
        rec = local_tts.builtin_voice(vid)
    if not rec:
        raise ApiError("NoVoice", "本地音色不存在，请重新创建")
    ref_audio = rec.get("ref_audio") or ""
    if ref_audio:
        ref_audio = os.path.join(config.BASE_DIR, ref_audio)
        if not os.path.isfile(ref_audio):
            ref_audio = os.path.join(config.RES_DIR, rec.get("ref_audio") or "")
    ref_text = rec.get("ref_text") or ""
    if not os.path.isfile(ref_audio):
        raise ApiError("NoRefAudio", "本地音色参考录音缺失，请重新创建音色")
    out_wav = os.path.join(os.path.dirname(ref_audio), "_tts_%d.wav" % int(time.time() * 1000))
    try:
        path, meta = local_tts.synthesize(text, ref_audio, ref_text, cfg=cfg, out_path=out_wav)
        with open(path, "rb") as f:
            data = base64.b64encode(f.read()).decode("utf-8")
        return "data:audio/wav;base64," + data, len(text or ""), meta
    finally:
        try:
            os.remove(out_wav)
        except Exception:
            pass


def tts(cfg, text, voice=None, rate=None):
    v = str(voice or cfg.get("tts_voice") or "longanyang")
    if str(cfg.get("voice_clone_engine") or "zipvoice").lower() == "zipvoice":
        from . import local_tts
        # 旧配置/旧视频里保存的是 CosyVoice 系统音色 ID，本地引擎下自动映射到同名内置音色。
        if v and not v.startswith(("zipvoice:", "cosyvoice-")):
            if local_tts.builtin_voice("builtin_" + v):
                v = "zipvoice:builtin_" + v
    if v.startswith("zipvoice:"):
        _voice_clone_guard(cfg, v)
        return _local_tts_data_url(cfg, text, v, rate=rate)[:2]
    _voice_clone_guard(cfg, v)
    url = base_url(cfg) + "/api/v1/services/audio/tts/SpeechSynthesizer"
    inp = {
        "text": text,
        "voice": v,
        "format": "wav",
        "sample_rate": 24000,
    }
    rv = cfg.get("tts_rate", 1.0)
    if rate is not None:
        rv = rate
    if rv:
        inp["rate"] = float(rv)
    payload = {"model": cfg.get("tts_model", "cosyvoice-v3-flash"), "input": inp}
    r = _post(url, payload, cfg)
    out = r.get("output") or {}
    audio = out.get("audio") or {}
    audio_url = audio.get("url")
    if not audio_url:
        raise ApiError("NoAudio", "语音合成未返回音频 URL")
    return audio_url, (r.get("usage") or {}).get("characters", 0)


# ---------- 图生视频（数字人对口型 / 声画同步） ----------
def submit_i2v(cfg, img_url, audio_url, prompt, duration, resolution):
    url = base_url(cfg) + "/api/v1/services/aigc/video-generation/video-synthesis"
    inp = {"prompt": prompt or "", "img_url": img_url}
    if audio_url:
        inp["audio_url"] = audio_url
    params = {
        "resolution": resolution or "720P",
        "duration": int(duration),
        "prompt_extend": bool(cfg.get("prompt_extend", True)),
        "watermark": bool(cfg.get("watermark", False)),
    }
    # 口型/动作自然度：降低 cfg（引导强度）让生成更平稳克制；固定 seed 可保持同一条稳定
    try:
        vcfg = float(cfg.get("video_cfg") or 0)
        if 0 < vcfg <= 10:
            params["cfg"] = vcfg
    except (TypeError, ValueError):
        pass
    try:
        vseed = int(cfg.get("video_seed") or 0)
        if vseed:
            params["seed"] = vseed
    except (TypeError, ValueError):
        pass
    payload = {
        "model": cfg.get("video_model", "wan2.5-i2v-preview"),
        "input": inp,
        "parameters": params,
    }
    r = _post(url, payload, cfg, async_header=True)
    out = r.get("output") or {}
    task_id = out.get("task_id")
    if not task_id:
        raise ApiError("NoTaskId", "视频任务创建失败，未返回 task_id")
    return task_id


# ---------- 任务轮询 ----------
def poll_task(cfg, task_id, on_status=None, interval=8.0, timeout=1800.0):
    url = base_url(cfg) + f"/api/v1/tasks/{task_id}"
    start = time.time()
    while True:
        if time.time() - start > timeout:
            raise ApiError("Timeout", "任务轮询超时，请稍后重试")
        r = _get(url, cfg)
        out = r.get("output") or {}
        status = out.get("task_status", "UNKNOWN")
        if on_status:
            on_status(status, out)
        if status == "SUCCEEDED":
            return out
        if status in ("FAILED", "CANCELED", "UNKNOWN"):
            raise ApiError(out.get("code", status), out.get("message", "任务失败"))
        time.sleep(interval)


# ---------- 声音复刻（创建自定义音色） ----------
def create_voice(cfg, audio_paths, prefix_text=""):
    """上传录音创建 CosyVoice 复刻音色，返回 voice_id。"""
    _voice_clone_guard(cfg)
    url = base_url(cfg) + "/api/v1/voices"
    handles = []
    try:
        for p in audio_paths:
            if os.path.exists(p):
                handles.append(("files", (os.path.basename(p), open(p, "rb"), "audio/wav")))
        if not handles:
            raise ApiError("NoFile", "没有可上传的音频文件")
        data = {"voice_prefix_text": prefix_text} if prefix_text else {}
        headers = {"Authorization": f"Bearer {cfg.get('api_key', '')}"}
        try:
            r = requests.post(url, headers=headers, files=handles, data=data, timeout=180)
        except requests.RequestException as e:
            raise ApiError("NetworkError", f"网络请求失败：{e}")
        out = _handle(r)
        info = out.get("data") if isinstance(out.get("data"), dict) else out
        voice_id = info.get("voice_id") or info.get("id") or (out.get("output") or {}).get("voice_id")
        if not voice_id:
            raise ApiError("NoVoice", "声音复刻未返回 voice_id：" + str(out)[:200])
        return voice_id
    finally:
        for _, fh in handles:
            try:
                fh[1].close()
            except Exception:
                pass


# ---------- 通用文件上传（两步式：getPolicy 凭证 + OSS 直传，返回 oss:// 临时 URL） ----------
def upload_audio_for_public(cfg, path, model=None):
    """按官方「上传本地文件获取临时URL」流程上传音频，返回 oss:// 临时 URL（48h 有效）。
    该 URL 可直接作为 wan 图生视频的 audio_url。"""
    model = model or cfg.get("video_model", "wan2.5-i2v-preview")
    auth = {"Authorization": f"Bearer {cfg.get('api_key', '')}"}
    policy_url = base_url(cfg) + "/api/v1/uploads?action=getPolicy&model=" + model
    try:
        r = requests.get(policy_url, headers=dict(auth, **{"Content-Type": "application/json"}), timeout=60)
    except requests.RequestException as e:
        raise ApiError("NetworkError", f"获取上传凭证失败：{e}")
    out = _handle(r)
    d = out.get("data") or {}
    upload_dir = d.get("upload_dir")
    upload_host = d.get("upload_host")
    for k in ("policy", "signature", "oss_access_key_id", "x_oss_object_acl", "x_oss_forbid_overwrite"):
        if k not in d:
            raise ApiError("NoPolicy", "上传凭证返回不完整：" + str(d)[:200])
    key = upload_dir + "/" + os.path.basename(path)
    fields = {
        "OSSAccessKeyId": d["oss_access_key_id"],
        "Signature": d["signature"],
        "policy": d["policy"],
        "x-oss-object-acl": d["x_oss_object_acl"],
        "x-oss-forbid-overwrite": d["x_oss_forbid_overwrite"],
        "key": key,
        "success_action_status": "200",
    }
    try:
        with open(path, "rb") as fh:
            r2 = requests.post(upload_host, data=fields,
                               files={"file": (os.path.basename(path), fh, "audio/wav")},
                               timeout=180)
    except requests.RequestException as e:
        raise ApiError("NetworkError", f"音频上传 OSS 失败：{e}")
    if r2.status_code != 200:
        raise ApiError("UploadFail", f"音频上传 OSS 失败（HTTP {r2.status_code}）：{r2.text[:200]}")
    return "oss://" + key


# ---------- 工具函数 ----------
def image_to_data_url(path):
    ext = os.path.splitext(path)[1].lstrip(".").lower()
    mime = {
        "jpg": "image/jpeg", "jpeg": "image/jpeg",
        "png": "image/png", "webp": "image/webp", "bmp": "image/bmp",
    }.get(ext, "application/octet-stream")
    with open(path, "rb") as f:
        b64 = base64.b64encode(f.read()).decode("utf-8")
    return f"data:{mime};base64,{b64}"


def download_file(url, dest):
    if str(url).startswith("data:"):
        try:
            header, b64 = url.split(",", 1)
            raw = base64.b64decode(b64.encode("utf-8"))
        except Exception as e:
            raise ApiError("DownloadFailed", f"解析本地音频失败：{e}")
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        with open(dest, "wb") as f:
            f.write(raw)
        return dest
    r = requests.get(url, timeout=180, stream=True)
    if r.status_code != 200:
        raise ApiError("DownloadFailed", f"下载失败（HTTP {r.status_code}）")
    with open(dest, "wb") as f:
        for chunk in r.iter_content(65536):
            if chunk:
                f.write(chunk)
    return dest
# ---------- 字幕：语音识别（fun-asr-realtime，支持本地音频 base64） ----------
def fun_asr_transcribe(cfg, audio_path, fmt="wav"):
    """非实时语音识别：本地音频 base64 直传，返回按语义分句的 [(text, begin_ms, end_ms), ...]"""
    import json as _json
    with open(audio_path, "rb") as f:
        b64 = base64.b64encode(f.read()).decode("utf-8")
    data_uri = f"data:audio/{fmt};base64,{b64}"
    url = base_url(cfg) + "/api/v1/services/aigc/multimodal-generation/generation"
    payload = {
        "model": "fun-asr-realtime",
        "input": {"messages": [{"role": "user", "content": [{"type": "audio", "audio": data_uri}]}]},
        "parameters": {"format": fmt},
        "resources": [],
    }
    headers = _headers(cfg)
    headers["X-DashScope-SSE"] = "enable"
    try:
        r = requests.post(url, headers=headers, json=payload, timeout=180, stream=True)
    except requests.RequestException as e:
        raise ApiError("NetworkError", f"语音识别网络请求失败：{e}")
    if r.status_code != 200:
        _handle(r)
    sentences = []
    try:
        for raw in r.iter_lines(decode_unicode=True):
            if not raw:
                continue
            raw = raw.strip()
            if not raw.startswith("data:"):
                continue
            try:
                ev = _json.loads(raw[5:].strip())
            except Exception:
                continue
            sent = ((ev.get("output") or {}).get("sentence")) or {}
            if sent.get("sentence_end") and sent.get("text"):
                sentences.append((sent["text"], sent.get("begin_time", 0), sent.get("end_time", 0)))
    except Exception as e:
        raise ApiError("AsrFailed", f"语音识别响应解析失败：{e}")
    if not sentences:
        raise ApiError("NoAsr", "语音识别未返回有效分句，无法生成字幕")
    return sentences


def _srt_ts(ms):
    ms = max(0, int(ms))
    h, rem = divmod(ms, 3600000)
    m, rem = divmod(rem, 60000)
    s, ms2 = divmod(rem, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms2:03d}"


def build_srt(sentences, srt_path):
    """按语义分句生成 SRT：一句话一条字幕"""
    lines = []
    for i, (text, begin, end) in enumerate(sentences, 1):
        if end <= begin:
            end = begin + 1200
        lines.append(f"{i}\n{_srt_ts(begin)} --> {_srt_ts(end)}\n{text}\n")
    with open(srt_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))


# ---------- ffmpeg：格式转码 + 字幕烧录 ----------
def ffmpeg_to_wav(ffmpeg_exe, src, dst, sample_rate=24000):
    """任意音频（m4a/mp3 等）转 wav（pcm_s16le），供万相/识别使用"""
    import subprocess
    cmd = [ffmpeg_exe, "-y", "-i", src, "-vn", "-ar", str(sample_rate), "-ac", "1",
           "-c:a", "pcm_s16le", dst]
    try:
        si = None
        if os.name == "nt":
            si = subprocess.STARTUPINFO()
            si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            si.wShowWindow = subprocess.SW_HIDE
        r = subprocess.run(cmd, capture_output=True, timeout=120,
                           creationflags=0x08000000 if os.name == "nt" else 0,
                           startupinfo=si)
    except Exception as e:
        raise ApiError("FfmpegError", f"音频转码失败：{e}")
    if r.returncode != 0 or not os.path.exists(dst):
        raise ApiError("FfmpegError", "音频转码失败：" + (r.stderr or b"").decode("utf-8", "ignore")[-300:])
    return dst


def ffmpeg_burn_subtitles(ffmpeg_exe, video_path, srt_path, out_path, resolution="720P"):
    """用 libass 把 SRT 字幕烧录进视频（中文字体：微软雅黑）"""
    import subprocess
    font_size = 30 if resolution == "1080P" else (22 if resolution == "720P" else 20)
    style = (f"FontName=Microsoft YaHei,FontSize={font_size},MarginV=34,"
             f"Outline=2,Shadow=0,PrimaryColour=&H00FFFFFF,OutlineColour=&H00000000")
    # 在 srt 所在目录执行，字幕用相对文件名，避免 Windows 冒号转义问题
    srt_dir = os.path.dirname(srt_path) or "."
    srt_name = os.path.basename(srt_path)
    vfilter = f"subtitles={srt_name}:fontsdir=C\\:/Windows/Fonts:force_style='{style}'"
    cmd = [ffmpeg_exe, "-y", "-i", video_path, "-vf", vfilter, "-c:a", "copy", "-c:v", "libx264",
           "-pix_fmt", "yuv420p", "-movflags", "+faststart", out_path]
    try:
        si = None
        if os.name == "nt":
            si = subprocess.STARTUPINFO()
            si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            si.wShowWindow = subprocess.SW_HIDE
        r = subprocess.run(cmd, capture_output=True, timeout=600, cwd=srt_dir,
                           creationflags=0x08000000 if os.name == "nt" else 0,
                           startupinfo=si)
    except Exception as e:
        raise ApiError("FfmpegError", f"字幕烧录失败：{e}")
    if r.returncode != 0 or not os.path.exists(out_path):
        raise ApiError("FfmpegError", "字幕烧录失败：" + (r.stderr or b"").decode("utf-8", "ignore")[-400:])
    return out_path
