# -*- coding: utf-8 -*-
"""本地数据存储：形象库 avatars.json / 视频库 videos.json / 音色库 voices.json"""
import json
import os
import threading
import uuid

from . import config

AVATAR_LIMIT = 10  # 形象数量上限
VOICE_LIMIT = 0  # 0=不限制自定义音色数量
_locks = {"avatars": threading.RLock(), "videos": threading.RLock(), "voices": threading.RLock()}


def new_id():
    return uuid.uuid4().hex[:12]


def _read(name):
    path = os.path.join(config.DATA_DIR, name)
    if not os.path.exists(path):
        return []
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, list) else []
    except Exception:
        return []


def _write(name, obj):
    config.ensure_data_dir()
    path = os.path.join(config.DATA_DIR, name)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)


def _update(lock_key, file_name, fn):
    """锁内完成 读-改-写，避免并发任务互相覆盖更新"""
    with _locks[lock_key]:
        items = _read(file_name)
        result = fn(items)
        _write(file_name, items)
        return result


def get_avatars():
    return _read("avatars.json")


def update_avatars(fn):
    return _update("avatars", "avatars.json", fn)


def save_avatars(avatars):
    with _locks["avatars"]:
        _write("avatars.json", avatars)


def find_avatar(aid):
    for a in get_avatars():
        if a["id"] == aid:
            return a
    return None


def get_videos():
    return _read("videos.json")


def update_videos(fn):
    return _update("videos", "videos.json", fn)


def save_videos(videos):
    with _locks["videos"]:
        _write("videos.json", videos)


def save_video(record):
    def fn(videos):
        for i, v in enumerate(videos):
            if v["id"] == record["id"]:
                videos[i] = record
                return
        videos.append(record)
    update_videos(fn)


def get_voices():
    return _read("voices.json")


def update_voices(fn):
    return _update("voices", "voices.json", fn)


def save_voices(voices):
    with _locks["voices"]:
        _write("voices.json", voices)


def find_voice(vid):
    for v in get_voices():
        if v["id"] == vid:
            return v
    return None
