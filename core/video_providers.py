# -*- coding: utf-8 -*-
"""
数字人视频生成引擎适配层
- aliyun : 阿里云百炼万相 wan2.6-i2v-flash（图生视频·对口型）—— 默认，稳定可用
- kling  : 可灵 AI Avatar（图片+音频对口型，口型自然度业界领先）—— 需在可灵开发者平台开通
"""
import time
import json
import hmac
import hashlib
import base64
import requests

from core import ali_api


class ApiError(Exception):
    """带错误码的异常，message 展示给用户"""

    def __init__(self, code, message):
        super().__init__(message)
        self.code = code
        self.message = message


PROVIDERS = {
    "aliyun": {
        "name": "阿里万相（wan2.6-i2v-flash）",
        "desc": "图生视频·音频对口型，当前默认引擎，稳定可用",
        "note": "无需额外配置，使用上方阿里云 API Key。",
    },
    "kling": {
        "name": "可灵 Avatar",
        "desc": "图片+音频对口型，口型自然度、表情表现业界领先（评测第一梯队）",
        "note": "需在可灵开发者平台（app.klingai.com）开通「数字人」能力，填写下方 app_id / api_secret。",
    },
}


def submit(cfg, provider, img_url, audio_url, prompt, duration, resolution):
    """创建视频生成任务，返回 task_id（字符串）。"""
    provider = (provider or "aliyun") if (provider or "") in PROVIDERS else "aliyun"
    if provider == "kling":
        return _kling_submit(cfg, img_url, audio_url, prompt, duration, resolution)
    return ali_api.submit_i2v(cfg, img_url, audio_url, prompt, duration, resolution)


def poll(cfg, provider, task_id, on_status=None, interval=8.0, timeout=1800.0):
    """轮询任务直至完成，返回 dict（含 video_url）。"""
    provider = (provider or "aliyun") if (provider or "") in PROVIDERS else "aliyun"
    if provider == "kling":
        return _kling_poll(cfg, task_id, on_status=on_status, interval=interval, timeout=timeout)
    return ali_api.poll_task(cfg, task_id, on_status=on_status, interval=interval, timeout=timeout)


# ================= 可灵 Kling =================
def _kling_jwt(app_id, api_secret):
    """HS256 JWT（可灵要求 iss=app_id, exp/nbf 时间戳）"""
    header = {"alg": "HS256", "typ": "JWT"}
    now = int(time.time())
    payload = {"iss": app_id, "exp": now + 1800, "nbf": now - 5}

    def b64(obj):
        raw = json.dumps(obj, separators=(",", ":")).encode("utf-8")
        return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("utf-8")

    signing_input = b64(header) + "." + b64(payload)
    sig = hmac.new(api_secret.encode("utf-8"), signing_input.encode("utf-8"), hashlib.sha256).digest()
    return signing_input + "." + base64.urlsafe_b64encode(sig).rstrip(b"=").decode("utf-8")


def _kling_headers(cfg):
    app_id = (cfg.get("kling_api_key") or "").strip()
    api_secret = (cfg.get("kling_api_secret") or "").strip()
    if not app_id or not api_secret:
        raise ApiError("KlingNoCredential", "请先在「设置-数字人视频」中填写可灵的 app_id 与 api_secret。")
    return {"Authorization": "Bearer " + _kling_jwt(app_id, api_secret), "Content-Type": "application/json"}


def _kling_base(cfg):
    return (cfg.get("kling_base_url") or "https://api.klingai.com").rstrip("/")


def _kling_upload(cfg, headers, data_url_or_url):
    """图片/音频素材转成可灵可用的 URL：公网 URL 直接用；data URL 上传 /v1/files"""
    if isinstance(data_url_or_url, str) and data_url_or_url.startswith(("http://", "https://")):
        return data_url_or_url
    if isinstance(data_url_or_url, str) and data_url_or_url.startswith("data:"):
        meta, _, b64 = data_url_or_url.partition(",")
        mime = meta[5:].split(";")[0] or "application/octet-stream"
        raw = base64.b64decode(b64)
        ext = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp",
               "audio/wav": "wav", "audio/mpeg": "mp3", "audio/mp4": "m4a",
               "audio/x-m4a": "m4a", "audio/aac": "aac"}.get(mime, "bin")
        files = {"file": (f"upload.{ext}", raw, mime)}
        try:
            r = requests.post(_kling_base(cfg) + "/v1/files", headers=headers, files=files, timeout=120)
        except requests.RequestException as e:
            raise ApiError("KlingUploadNet", f"上传素材到可灵失败：{e}")
        j = r.json()
        if j.get("code") != 0:
            raise ApiError("KlingUploadFail", f"可灵素材上传失败：{j.get('message') or j}")
        return (j.get("data") or {}).get("url") or ""
    raise ApiError("KlingBadInput", "素材格式无法上传到可灵（需要公网 URL 或 data URL）。")


def _kling_submit(cfg, img_url, audio_url, prompt, duration, resolution):
    headers = _kling_headers(cfg)
    image = _kling_upload(cfg, headers, img_url)
    audio = _kling_upload(cfg, headers, audio_url)
    model = (cfg.get("kling_model") or "kling-v1-avatar").strip() or "kling-v1-avatar"
    body = {
        "model_name": model,
        "image_url": image,
        "audio_url": audio,
        "prompt": (prompt or "").strip(),
    }
    # 部分模型版本接受 duration；不接受的版本忽略该字段
    try:
        r = requests.post(_kling_base(cfg) + "/v1/videos/avatar", json=body, headers=headers, timeout=120)
    except requests.RequestException as e:
        raise ApiError("KlingNet", f"可灵创建任务失败（网络）：{e}")
    j = r.json()
    if j.get("code") != 0:
        raise ApiError("KlingTaskFail", f"可灵创建任务失败：{j.get('message') or j}")
    task_id = (j.get("data") or {}).get("task_id")
    if not task_id:
        raise ApiError("KlingNoTaskId", "可灵未返回 task_id。")
    return task_id


def _kling_poll(cfg, task_id, on_status=None, interval=8.0, timeout=1800.0):
    headers = _kling_headers(cfg)
    url = _kling_base(cfg) + "/v1/videos/" + str(task_id)
    start = time.time()
    status_map = {"created": "已创建", "submitted": "排队中", "processing": "生成中", "succeed": "成功", "failed": "失败", "canceled": "已取消"}
    while time.time() - start < timeout:
        try:
            r = requests.get(url, headers=headers, timeout=60)
        except requests.RequestException:
            time.sleep(interval)
            continue
        j = r.json()
        if j.get("code") != 0:
            time.sleep(interval)
            continue
        data = j.get("data") or {}
        st = data.get("task_status") or ""
        if on_status:
            on_status(status_map.get(st, st), None)
        if st == "succeed":
            videos = ((data.get("task_result") or {}).get("videos") or [])
            if not videos:
                raise ApiError("KlingNoVideo", "可灵任务成功但未返回视频链接。")
            return {"video_url": videos[0].get("url")}
        if st in ("failed", "canceled"):
            msg = ((data.get("task_result") or {}).get("failure_reason")) or f"任务状态：{st}"
            raise ApiError("KlingFailed", f"可灵生成失败：{msg}")
        time.sleep(interval)
    raise ApiError("KlingTimeout", "可灵任务超时。")
