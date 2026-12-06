# -*- coding: utf-8 -*-
"""
混剪引擎（本地 ffmpeg 内置）
- 懒人混剪 lazy_mix：头部（组1：随机 或 固定视频）+ 尾部（组2：随机截取填满剩余时长，
  默认单段续接 / 可选多段 5~7 秒拼接 + 镜像）
- 高级混剪 pro_mix：1~4 组可勾选，每组 0~120 秒拉条 + 独立镜像
统一规则：音频长度为准绳；比例 16:9 / 4:3 / 9:16；封面（模板/用户图 + 标题文字）；字幕 .srt
"""
import os
import sys
import random
import shutil
import hashlib
import subprocess
import tempfile
import threading
import time

from core import config as cfgmod
from core import ali_api
from core import local_asr
from core import venc

BASE_DIR = cfgmod.BASE_DIR

RATIOS = {"16:9": (1280, 720), "4:3": (960, 720), "9:16": (720, 1280)}
# 输出分辨率：只改变最终画布像素，不改变素材本身；低分辨率向上放大、高分辨率向下压缩。
# 同一任务内所有片段都统一到这里的尺寸和 30fps，再拼接，避免不同素材分辨率/帧率把时间轴拉乱。
RESOLUTIONS = {
    "480P": {"16:9": (854, 480), "4:3": (640, 480), "9:16": (480, 854)},
    "720P": {"16:9": (1280, 720), "4:3": (960, 720), "9:16": (720, 1280)},
    "1080P": {"16:9": (1920, 1080), "4:3": (1440, 1080), "9:16": (1080, 1920)},
}
DEFAULT_RESOLUTION = "720P"
# 尾部多切一点点，避免 30fps 帧边界/容器时基让视频比音频短几十毫秒；
# 最终 _mux_audio 会按音频长度裁齐，所以多出的部分不会留在成片里。
TAIL_SAFETY = 0.35
VIDEO_EXT = {".mp4", ".mov", ".avi", ".mkv", ".webm", ".m4v", ".flv", ".wmv"}
MIX_COVER_DIR = os.path.join(BASE_DIR, "static", "covers")   # 内置封面模板
MIX_TMP_DIR = os.path.join(BASE_DIR, "static", "mix_tmp")    # 混剪临时片段
MIX_PROXY_DIR = os.path.join(cfgmod.DATA_DIR, "mix_proxy")    # 4K/60fps 素材代理缓存
MIX_AUDIO_CACHE = os.path.join(cfgmod.DATA_DIR, "mix_audio_cache")  # 配音 AAC 缓存
_META_CACHE = {}
_DUR_CACHE = {}
_TLS = threading.local()
_PROXY_LOCK = threading.Lock()
_AUDIO_LOCK = threading.Lock()


def _tmp_dir():
    """当前混剪任务的临时目录；批量并行时每个线程独立，避免互相清理文件。"""
    path = getattr(_TLS, "mix_tmp", None) or MIX_TMP_DIR
    os.makedirs(path, exist_ok=True)
    return path


def set_tmp_dir(path):
    _TLS.mix_tmp = path
    os.makedirs(path, exist_ok=True)
    return path


def normalize_resolution(value):
    """只接受 480P / 720P / 1080P，默认 720P。"""
    text = str(value or "").strip().upper().replace(" ", "")
    if text in ("480", "480P"):
        return "480P"
    if text in ("1080", "1080P"):
        return "1080P"
    return DEFAULT_RESOLUTION


def set_output_resolution(value):
    """当前混剪线程的输出画布；批量并发时各线程互不影响。"""
    _TLS.out_res = normalize_resolution(value)
    return _TLS.out_res


def _out_size(ratio):
    res = getattr(_TLS, "out_res", DEFAULT_RESOLUTION)
    mapping = RESOLUTIONS.get(res, RESOLUTIONS[DEFAULT_RESOLUTION])
    return mapping.get(ratio) or mapping["16:9"]


def clear_tmp_dir(path=None):
    explicit = path is not None
    path = path or getattr(_TLS, "mix_tmp", None) or MIX_TMP_DIR
    try:
        if os.path.isdir(path):
            for name in os.listdir(path):
                try:
                    os.remove(os.path.join(path, name))
                except Exception:
                    pass
            if os.path.abspath(path) != os.path.abspath(MIX_TMP_DIR):
                try:
                    os.rmdir(path)
                except Exception:
                    pass
    except Exception:
        pass
    if not explicit:
        _TLS.mix_tmp = None


class MixError(Exception):
    def __init__(self, message):
        super().__init__(message)
        self.message = message


def _bin(name):
    # 1) 打包版优先 exe 同目录的外部二进制（CREATE_NO_WINDOW 生效 → 不弹黑框）
    if getattr(sys, "frozen", False):
        exe_dir = os.path.dirname(sys.executable)
        p = os.path.join(exe_dir, name)
        if os.path.exists(p):
            return p
        p = os.path.join(exe_dir, "tools", name)
        if os.path.exists(p):
            return p
        base = getattr(sys, "_MEIPASS", exe_dir)
    else:
        base = BASE_DIR
    p = os.path.join(base, name)
    if not os.path.exists(p):
        p = os.path.join(base, "tools", name)
    return p


FFMPEG = _bin("ffmpeg.exe")
FFPROBE = _bin("ffprobe.exe")


def _hide_window():
    """Windows 双保险：CREATE_NO_WINDOW + STARTF_USESHOWWINDOW/SW_HIDE，
    确保任何 console 子进程（ffmpeg/ffprobe）都不闪现黑框。"""
    if os.name != "nt":
        return None
    si = subprocess.STARTUPINFO()
    si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    si.wShowWindow = subprocess.SW_HIDE
    return si


def _run(args, cwd=None):
    try:
        p = subprocess.run(args, capture_output=True, text=True, cwd=cwd,
                           encoding="utf-8", errors="replace", timeout=1200,
                           creationflags=0x08000000 if os.name == "nt" else 0,
                           startupinfo=_hide_window())
    except Exception as e:
        raise MixError(f"视频处理进程启动失败：{e}")
    if p.returncode != 0:
        tail = (p.stderr or p.stdout or "")[-600:]
        raise MixError(f"视频处理失败：{tail}")


def probe_duration(path):
    if not path or not os.path.exists(path):
        return 0.0
    try:
        st = os.stat(path)
        key = (os.path.abspath(path), st.st_size, st.st_mtime_ns)
        if key in _DUR_CACHE:
            return _DUR_CACHE[key]
        p = subprocess.run(
            [FFPROBE, "-v", "error", "-show_entries", "format=duration",
             "-of", "csv=p=0", path],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=60, creationflags=0x08000000 if os.name == "nt" else 0,
            startupinfo=_hide_window())
        value = float((p.stdout or "0").strip() or 0)
        if value > 0:
            _DUR_CACHE[key] = value
        return value
    except Exception:
        return 0.0


def _video_meta(path):
    """读取宽、高、帧率；带进程内短缓存，避免每个片段重复 ffprobe。"""
    try:
        st = os.stat(path)
        key = (os.path.abspath(path), st.st_size, st.st_mtime_ns)
        if key in _META_CACHE:
            return _META_CACHE[key]
        p = subprocess.run(
            [FFPROBE, "-v", "error", "-select_streams", "v:0",
             "-show_entries", "stream=width,height,r_frame_rate",
             "-of", "csv=s=x:p=0", path],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=60, creationflags=0x08000000 if os.name == "nt" else 0,
            startupinfo=_hide_window())
        raw = (p.stdout or "").strip().splitlines()[0] if (p.stdout or "").strip() else ""
        parts = raw.split("x")
        w = int(parts[0]) if len(parts) >= 2 else 0
        h = int(parts[1]) if len(parts) >= 2 else 0
        fps_txt = parts[2] if len(parts) >= 3 else "0/1"
        num, den = (fps_txt.split("/") + ["1"])[:2]
        fps = float(num) / max(1.0, float(den))
        meta = (w, h, fps)
        _META_CACHE[key] = meta
        return meta
    except Exception:
        return (0, 0, 0.0)


def _proxy_for(src, keep_audio=False):
    """4K / 60fps 素材首次使用时生成 720p30 代理并缓存，后续裁切直接读代理。

    代理只改变分辨率和帧率，保留完整时长；不改变画面比例，裁切阶段仍按目标比例缩放/裁边。
    """
    if not src or not os.path.exists(src):
        return src
    if os.path.abspath(src).startswith(os.path.abspath(MIX_PROXY_DIR)):
        return src
    try:
        w, h, fps = _video_meta(src)
        if max(w, h) <= 1280 and fps <= 31.0:
            return src
        st = os.stat(src)
        key = hashlib.sha1(
            (os.path.abspath(src) + f"|{st.st_size}|{st.st_mtime_ns}|proxy-v2").encode("utf-8")
        ).hexdigest()[:20]
        os.makedirs(MIX_PROXY_DIR, exist_ok=True)
        out = os.path.join(MIX_PROXY_DIR, key + ".mp4")
        with _PROXY_LOCK:
            if os.path.exists(out) and os.path.getsize(out) > 1024 and probe_duration(out) > 0.1:
                return out
            if os.path.exists(out):
                try:
                    os.remove(out)
                except Exception:
                    pass
            length = probe_duration(src)
            vf = "scale=1280:1280:force_original_aspect_ratio=decrease:force_divisible_by=2,fps=30,setsar=1"
            tmp = out + f".{threading.get_ident()}.tmp.mp4"
            args = [FFMPEG, "-y", "-i", src, "-vf", vf, "-t", f"{length:.3f}"]
            args += venc.video_args(FFMPEG)
            if keep_audio and _has_audio(src):
                args += ["-c:a", "aac", "-b:a", "128k"]
            else:
                args += ["-an"]
            args += ["-movflags", "+faststart", tmp]
            try:
                _run(args)
                os.replace(tmp, out)
            except Exception:
                try:
                    if os.path.exists(tmp):
                        os.remove(tmp)
                except Exception:
                    pass
                return src
            return out if os.path.exists(out) and os.path.getsize(out) > 1024 else src
    except Exception:
        return src


def _aac_cache(audio):
    """把配音转成 AAC 缓存；纯配音轨合成时直接 copy，避免每条视频重复编码 3~8 秒音频。"""
    try:
        ext = os.path.splitext(audio)[1].lower()
        if ext in (".m4a", ".aac"):
            return audio
        st = os.stat(audio)
        key = hashlib.sha1(
            (os.path.abspath(audio) + f"|{st.st_size}|{st.st_mtime_ns}|aac-v1").encode("utf-8")
        ).hexdigest()[:20]
        os.makedirs(MIX_AUDIO_CACHE, exist_ok=True)
        out = os.path.join(MIX_AUDIO_CACHE, key + ".m4a")
        with _AUDIO_LOCK:
            if os.path.exists(out) and os.path.getsize(out) > 1024 and probe_duration(out) > 0.1:
                return out
            if os.path.exists(out):
                try:
                    os.remove(out)
                except Exception:
                    pass
            tmp = out + f".{threading.get_ident()}.tmp.m4a"
            try:
                _run([FFMPEG, "-y", "-i", audio, "-vn", "-c:a", "aac", "-b:a", "192k",
                      "-movflags", "+faststart", tmp])
                os.replace(tmp, out)
            except Exception:
                try:
                    if os.path.exists(tmp):
                        os.remove(tmp)
                except Exception:
                    pass
                return None
        return out if os.path.exists(out) and os.path.getsize(out) > 1024 else None
    except Exception:
        return None


def list_videos(directory):
    if not directory or not os.path.isdir(directory):
        return []
    out = []
    try:
        for name in os.listdir(directory):
            ext = os.path.splitext(name)[1].lower()
            if ext in VIDEO_EXT:
                out.append(os.path.join(directory, name))
    except Exception:
        pass
    return out


def pick_random_video(directory, exclude=None):
    vids = [v for v in list_videos(directory) if v != exclude]
    if not vids:
        raise MixError(f"文件夹中没有可用的视频：{directory}")
    return random.choice(vids)


def _cut(src, start, dur, out, ratio, mirror=False, zoom=0.0, keep_audio=False, silent=False):
    """从 src 的 start 秒起截 dur 秒 → 统一比例 + 可选镜像 / 随机放大。
    keep_audio=True 时保留素材原声（统一转 AAC 44.1k 双声道，便于批量拼接）；
    silent=True 时该片段强制输出静音轨（用于多段拼接时统一音轨结构，但不放素材原声）。"""
    src = _proxy_for(src, keep_audio)
    w, h = _out_size(ratio)
    if zoom:
        zw = max(w, int(round(w * (1.0 + zoom))) // 2 * 2)
        zh = max(h, int(round(h * (1.0 + zoom))) // 2 * 2)
        vf = f"scale={zw}:{zh}:force_original_aspect_ratio=increase:flags=bicubic,crop={w}:{h},setsar=1"
    else:
        vf = f"scale={w}:{h}:force_original_aspect_ratio=increase:flags=bicubic,crop={w}:{h},setsar=1"
    if mirror:
        vf += ",hflip"
    src_has_audio = False if silent else (_has_audio(src) if keep_audio else False)
    args = [FFMPEG, "-y", "-ss", f"{start:.3f}", "-i", src]
    if keep_audio and not src_has_audio:
        args += ["-f", "lavfi", "-i", "anullsrc=r=44100:cl=stereo"]
    args += ["-t", f"{dur:.3f}", "-vf", vf]
    if keep_audio:
        if src_has_audio:
            args += ["-c:a", "aac", "-ar", "44100", "-ac", "2"]
        else:
            args += ["-map", "0:v", "-map", "1:a", "-shortest",
                     "-c:a", "aac", "-ar", "44100", "-ac", "2"]
    else:
        args += ["-an"]
    args += venc.video_args(FFMPEG, fast=True) + ["-r", "30", out]
    _run(args)


def _cut_loop(src, dur, out, ratio, mirror=False, zoom=0.0, keep_audio=False, silent=False):
    """固定/随机素材短于目标时长时，循环同一视频补足为一条完整片段"""
    src = _proxy_for(src, keep_audio)
    w, h = _out_size(ratio)
    if zoom:
        zw = max(w, int(round(w * (1.0 + zoom))) // 2 * 2)
        zh = max(h, int(round(h * (1.0 + zoom))) // 2 * 2)
        vf = f"scale={zw}:{zh}:force_original_aspect_ratio=increase:flags=bicubic,crop={w}:{h},setsar=1"
    else:
        vf = f"scale={w}:{h}:force_original_aspect_ratio=increase:flags=bicubic,crop={w}:{h},setsar=1"
    if mirror:
        vf += ",hflip"
    src_has_audio = False if silent else (_has_audio(src) if keep_audio else False)
    args = [FFMPEG, "-y", "-stream_loop", "-1", "-i", src]
    if keep_audio and not src_has_audio:
        args += ["-f", "lavfi", "-i", "anullsrc=r=44100:cl=stereo"]
    args += ["-t", f"{dur:.3f}", "-vf", vf]
    if keep_audio:
        if src_has_audio:
            args += ["-c:a", "aac", "-ar", "44100", "-ac", "2"]
        else:
            args += ["-map", "0:v", "-map", "1:a", "-shortest",
                     "-c:a", "aac", "-ar", "44100", "-ac", "2"]
    else:
        args += ["-an"]
    args += venc.video_args(FFMPEG, fast=True) + ["-r", "30", out]
    _run(args)


def _cut_one_source(src, secs, out, ratio, mirror=False, from_start=False, keep_audio=False,
                    zoom=False, mirror_prob=0.0, silent=False):
    """一个素材只生成一条片段：够长则截取，不够长则循环补足。"""
    length = probe_duration(src)
    if length <= 0.2:
        raise MixError(f"无法读取视频时长：{src}")
    use_mirror = (random.random() < mirror_prob) if mirror_prob > 0 else mirror
    zoom_pct = random.uniform(0.01, 0.10) if zoom else 0.0
    if length + 0.05 < secs:
        _cut_loop(src, secs, out, ratio, use_mirror, zoom_pct, keep_audio=keep_audio, silent=silent)
        return
    start = 0.0 if from_start else random.uniform(0, max(0.0, length - secs))
    _cut(src, start, secs, out, ratio, use_mirror, zoom_pct, keep_audio=keep_audio, silent=silent)


def _fill_segments_file_sequential(src, total_sec, ratio, seg_min=5, seg_max=7,
                                   mirror=False, mirror_prob=0.0, zoom=False, keep_audio=False):
    """单个视频文件：按时间轴顺序向下逐段截取，段间留随机间隔。

    规则：
    1. 从文件开头附近开始，按顺序向后推进，不在整条时间轴上乱跳；
    2. 每段时长在 seg_min~seg_max 内随机，最后一段按剩余时长收口；
    3. 两段之间留 0~1.5 秒随机间隔，片段本身不重叠；
    4. 一轮走到文件末尾后从头开始；素材比成片短时无法避免重复，
       但会换一个随机起点，避免每次都从同一帧重复。
    """
    if total_sec <= 0.1:
        return []
    length = probe_duration(src)
    if length <= 0.2:
        raise MixError(f"无法读取视频时长：{src}")
    seg_min = max(0.5, float(seg_min or 5))
    seg_max = max(seg_min, float(seg_max or 7))
    remaining = float(total_sec)
    clips = []
    cursor = 0.0
    wrapped = False

    for _ in range(3000):
        if remaining <= 0.2:
            break
        if length - cursor < min(seg_min, remaining):
            if not wrapped:
                wrapped = True
                cursor = 0.0
            else:
                # 源文件比目标时长短：换一个随机起点开始下一轮，降低重复感
                cursor = random.uniform(0, min(max(0.0, length - 0.2), max(0.5, length * 0.15)))
        if length <= 0.2:
            break
        target = remaining if remaining <= seg_min else random.uniform(seg_min, seg_max)
        target = min(target, remaining, length)
        if target <= 0.2:
            break
        # 段前留随机间隔；靠近文件末尾时把间隔收窄，保证本段仍能截到
        max_gap = min(1.5, max(0.0, length - cursor - target))
        gap = random.uniform(0, max_gap) if max_gap > 0.01 else 0.0
        start = min(max(0.0, cursor + gap), max(0.0, length - target))
        use_mirror = (random.random() < mirror_prob) if mirror_prob > 0 else mirror
        zoom_pct = random.uniform(0.01, 0.10) if zoom else 0.0
        clip = os.path.join(_tmp_dir(), f"seg_file_{len(clips)}_{random.randint(1000, 9999)}.mp4")
        _cut(src, start, target, clip, ratio, use_mirror, zoom_pct, keep_audio=keep_audio)
        clips.append(clip)
        remaining -= target
        cursor = start + target
        if cursor >= length - 0.05:
            wrapped = True
            cursor = 0.0
    return clips


def _fill_segments(directory, total_sec, ratio, mirror=False,
                   seg_min=None, seg_max=None, seg_count=None, mirror_prob=0.0, zoom=False,
                   keep_audio=False):
    """从 directory 随机抽视频截取片段填满 total_sec 秒（续接模式）。

    选材规则（多段模式）：
    1. 优先排除「比最小段长还短」的素材，避免把 3 秒素材硬拉成 5~12 秒；
    2. 在合格素材里优先每段用不同文件，所有合格素材都用过一轮后才允许重复；
    3. 重复同一素材时换随机起点，不在同一条时间轴上反复截同一段；
    4. 整个文件夹都没有合格素材时，才退化为用短素材本身长度切段，保证总时长仍能填满。
    """
    if total_sec <= 0.1:
        return []
    clips = []
    remaining = total_sec
    all_vids = list_videos(directory)
    if not all_vids:
        raise MixError(f"文件夹中没有可用的视频：{directory}")

    multi = seg_min is not None and seg_max is not None
    min_len = max(0.25, float(seg_min)) if multi else 0.25
    eligible = [v for v in all_vids if probe_duration(v) >= min_len - 0.01] if multi else all_vids
    pool = eligible or [v for v in all_vids if probe_duration(v) >= 0.25]
    if not pool:
        raise MixError(f"素材都短于 0.25 秒，无法生成有效片段：{directory}")

    used = set()
    last_src = None

    def _pick():
        nonlocal used, last_src
        available = [v for v in pool if v not in used]
        if not available:
            # 一轮用尽后才允许重复；先避开上一段刚用过的素材。
            used = set()
            available = [v for v in pool if v != last_src] or list(pool)
        src = random.choice(available)
        used.add(src)
        last_src = src
        return src

    def _fx():
        use_mirror = (random.random() < mirror_prob) if mirror_prob > 0 else mirror
        zoom_pct = random.uniform(0.01, 0.10) if zoom else 0.0
        return use_mirror, zoom_pct

    if seg_count is not None and seg_count >= 1:
        seg_count = int(seg_count)
        for i in range(seg_count):
            if remaining <= 0.2:
                break
            src = _pick()
            length = probe_duration(src)
            if length < 0.25:
                continue
            if i == seg_count - 1:
                seg = min(length, remaining)          # 最后一段填满剩余
            else:
                seg = min(random.uniform(seg_min, seg_max), length, remaining)
            if seg <= 0.2:
                continue
            start = random.uniform(0, max(0.0, length - seg))
            clip = os.path.join(_tmp_dir(), f"seg_{len(clips)}_{random.randint(1000, 9999)}.mp4")
            use_mirror, zoom_pct = _fx()
            _cut(src, start, seg, clip, ratio, use_mirror, zoom_pct, keep_audio=keep_audio)
            clips.append(clip)
            remaining -= seg
        return clips

    while remaining > 0.2:
        src = _pick()
        length = probe_duration(src)
        if length < 0.25:
            continue
        if multi:
            seg = min(random.uniform(seg_min, seg_max), remaining)
        else:
            seg = min(length, remaining)
        seg = min(seg, length)
        if seg <= 0.2:
            continue
        start = random.uniform(0, max(0.0, length - seg))
        clip = os.path.join(_tmp_dir(), f"seg_{len(clips)}_{random.randint(1000, 9999)}.mp4")
        use_mirror, zoom_pct = _fx()
        _cut(src, start, seg, clip, ratio, use_mirror, zoom_pct, keep_audio=keep_audio)
        clips.append(clip)
        remaining -= seg
    return clips


def _concat(clips, out):
    if not clips:
        raise MixError("没有可拼接的视频片段。")
    if len(clips) == 1:
        shutil.copyfile(clips[0], out)
        return
    # 带原声的片段用 concat 滤镜重编码，避免不同素材帧率/时间基导致时长漂移
    if all(_has_audio(c) for c in clips):
        _concat_with_audio(clips, out)
        return
    list_file = os.path.join(_tmp_dir(), f"concat_{random.randint(10000, 99999)}.txt")
    with open(list_file, "w", encoding="utf-8") as f:
        for c in clips:
            f.write("file '" + c.replace("\\", "/") + "'\n")
    try:
        _run([FFMPEG, "-y", "-f", "concat", "-safe", "0", "-i", list_file, "-c", "copy", out])
    except MixError:
        _concat_reencode_audio(clips, out)


def _concat_with_audio(clips, out):
    """所有片段都带音轨：用 concat 滤镜统一重编码，时间轴准确。"""
    args = [FFMPEG, "-y"]
    for c in clips:
        args += ["-i", c]
    parts = "".join("[%d:v:0][%d:a:0]" % (i, i) for i in range(len(clips)))
    fc = parts + "concat=n=%d:v=1:a=1[v][a]" % len(clips)
    args += ["-filter_complex", fc, "-map", "[v]", "-map", "[a]"]
    args += venc.video_args(FFMPEG) + ["-r", "30", "-pix_fmt", "yuv420p",
             "-c:a", "aac", "-ar", "44100", "-ac", "2", out]
    _run(args)
    return


def _concat_reencode_audio(clips, out):
    """音频参数不一致时兜底：视频流复制、音频统一转 AAC 再拼。"""
    list_file = os.path.join(_tmp_dir(), f"concat_{random.randint(10000, 99999)}.txt")
    with open(list_file, "w", encoding="utf-8") as f:
        for c in clips:
            f.write("file '" + c.replace("\\", "/") + "'\n")
    _run([FFMPEG, "-y", "-f", "concat", "-safe", "0", "-i", list_file,
          "-c:v", "copy", "-c:a", "aac", "-ar", "44100", "-ac", "2", out])


def _has_audio(path):
    """视频是否带音频流。"""
    try:
        p = subprocess.run([FFPROBE, "-v", "error", "-select_streams", "a:0",
                            "-show_entries", "stream=index", "-of", "csv=p=0", path],
                           capture_output=True, text=True, timeout=60,
                           creationflags=0x08000000 if os.name == "nt" else 0,
                           startupinfo=_hide_window())
        return bool((p.stdout or "").strip())
    except Exception:
        return False


def _mux_audio(video, audio, out, bgm=None, bgm_vol=0.2, keep_original=False):
    """音频轨合成：视频短 → 音频截断到视频长；视频长 → 音频播完后续静音。
    bgm：背景音乐绝对路径（可选）；bgm_vol：BGM 音量 0~1（低音量不抢人声）
    keep_original：保留视频素材原声（与上传音频混合，默认关闭=屏蔽原声）"""
    video_len = probe_duration(video)
    audio_len = probe_duration(audio) or 0.0
    # 成片以音频为主：拼接若因时基产生多余尾部，在这里统一裁掉，避免多编码一大段静音。
    target_len = min(video_len, audio_len) if audio_len > 0.1 else video_len
    if video_len <= 0.1:
        shutil.copyfile(video, out)
        return
    has_orig = bool(keep_original and _has_audio(video))
    args = [FFMPEG, "-y", "-i", video, "-i", audio]
    if bgm and os.path.exists(bgm):
        # BGM 无限循环 + 淡入淡出 + 音量压低，与人声 amix（补偿 ×2 保留人声原音量）；
        # BGM 以主音频长度为上限（atrim 截断），主音频结束后 BGM 不再继续响，后续由 apad 静音补齐
        vol = max(0.0, min(1.0, float(bgm_vol)))
        limit = target_len
        fade_out = max(0.5, limit - 1.5)
        args += ["-stream_loop", "-1", "-i", bgm]
        if has_orig:
            fc = (f"[0:a]volume=0.30[orig];"
                  f"[1:a]volume=1.0[voice];"
                  f"[2:a]atrim=0:{limit:.3f},volume={vol:.3f},afade=t=in:st=0:d=1.5,"
                  f"afade=t=out:st={fade_out:.2f}:d=1.5[bg];"
                  f"[orig][voice][bg]amix=inputs=3:duration=first:dropout_transition=0,"
                  f"volume=2.0,alimiter=limit=0.98,apad[aout]")
        else:
            fc = (f"[2:a]atrim=0:{limit:.3f},volume={vol:.3f},afade=t=in:st=0:d=1.5,"
                  f"afade=t=out:st={fade_out:.2f}:d=1.5[bg];"
                  f"[1:a][bg]amix=inputs=2:duration=first:dropout_transition=0,"
                  f"volume=2.0,apad[aout]")
        args += ["-filter_complex", fc, "-map", "0:v", "-map", "[aout]",
                 "-c:v", "copy", "-c:a", "aac", "-b:a", "192k",
                 "-t", f"{target_len:.3f}", out]
    elif has_orig:
        fc = ("[0:a]volume=0.30[orig];"
              "[1:a]volume=1.0[voice];"
              "[orig][voice]amix=inputs=2:duration=first:dropout_transition=0,"
              "volume=1.6,alimiter=limit=0.98,apad[aout]")
        args += ["-filter_complex", fc, "-map", "0:v", "-map", "[aout]",
                 "-c:v", "copy", "-c:a", "aac", "-b:a", "192k",
                 "-t", f"{target_len:.3f}", out]
    else:
        cached_audio = _aac_cache(audio)
        if cached_audio:
            args = [FFMPEG, "-y", "-i", video, "-i", cached_audio,
                    "-map", "0:v", "-map", "1:a", "-c:v", "copy", "-c:a", "copy",
                    "-t", f"{target_len:.3f}", out]
        else:
            args += ["-map", "0:v", "-map", "1:a",
                     "-c:v", "copy", "-c:a", "aac", "-b:a", "192k",
                     "-af", "apad", "-t", f"{target_len:.3f}", out]
    _run(args)


def _audio_for(text, voice, c):
    """文案 → TTS 合成音频（复用百炼 cosyvoice）；返回本地 wav 路径"""
    if not (text or "").strip():
        raise MixError("请输入混剪文案或上传音频。")
    audio_url, chars = ali_api.tts(c, text, voice=voice)
    wav = os.path.join(_tmp_dir(), f"tts_{int(time.time())}_{random.randint(1000, 9999)}.wav")
    ali_api.download_file(audio_url, wav)
    return wav


def make_cover(src_image, title, out_png, style=None, subtitle=None, subtitle2=None, stickers=None, text_opts=None, layers=None, ratio=None, bg_opts=None):
    """封面合成：底图（模板/用户图/视频帧）+ 模板字体样式层渲染。
    style == "direct" 时原图直出（上传封面，不套模板文字）
    text_opts: {font,size,stroke,color,bold} 覆盖主标题文字层
    layers: 分层模板图层（文字/标签/形状/贴纸），优先于 style 渲染"""
    if style == "direct":
        try:
            shutil.copyfile(src_image, out_png)
        except Exception:
            pass
        return out_png
    try:
        if layers:
            from core import cover_layers
            cover_layers.render_cover_layers(src_image, out_png, layers,
                                             ratio=(ratio or "9:16"), bg_opts=bg_opts)
            return out_png
        from core import cover_styles
        cover_styles.render_cover(src_image, title or "", out_png,
                                  template_id=style, subtitle=subtitle,
                                  subtitle2=subtitle2, stickers=stickers,
                                  text_opts=text_opts)
        return out_png
    except Exception:
        try:
            shutil.copyfile(src_image, out_png)
        except Exception:
            pass
        return out_png


def _subtitle_for(c, audio, out_srt, max_chars=14, industry=""):
    """本地 Paraformer 优先识别音频 → .srt；失败按配置回退云端 fun-asr。"""
    try:
        segs = local_asr.transcribe_with_fallback(c, audio, max_chars=max_chars, industry=industry)
        ali_api.build_srt(segs, out_srt)
        return out_srt
    except Exception:
        return None


SUB_FONTS = {
    "msyh": ("Microsoft YaHei", "C\\:/Windows/Fonts"),
    "simhei": ("SimHei", "C\\:/Windows/Fonts"),
    "simsun": ("SimSun", "C\\:/Windows/Fonts"),
    "simkai": ("KaiTi", "C\\:/Windows/Fonts"),
    "dengxian": ("DengXian", "C\\:/Windows/Fonts"),
}

# 字幕内置字体（static/fonts/，免费可商用）：key -> (文件, libass 字体族名)
SUB_FONTS_BUILTIN = {
    "smiley": ("SmileySans-Oblique.ttf", "Smiley Sans Oblique"),
    "sourcehan": ("SourceHanSansSC-Regular.otf", "Source Han Sans SC"),
    "alibaba": ("AlibabaPuHuiTi-3-55-Regular.ttf", "Alibaba PuHuiTi 3.0 55 Regular"),
}


# 字幕字体：key -> libass 字体族名（系统字体由字体引擎自动加载）
ASS_FONTS = {
    "msyh": "Microsoft YaHei",
    "simhei": "SimHei",
    "simsun": "SimSun",
    "simkai": "KaiTi",
    "dengxian": "DengXian",
}
ASS_PUNCT = "，。！？；：、,.!?;:…"


def _probe_wh(video):
    """取视频像素宽高（失败回退 1920x1080）"""
    try:
        p = subprocess.run([FFPROBE, "-v", "error", "-select_streams", "v:0",
                            "-show_entries", "stream=width,height",
                            "-of", "csv=s=x:p=0", video],
                           capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=60,
                           creationflags=0x08000000 if os.name == "nt" else 0,
                           startupinfo=_hide_window())
        wh = (p.stdout or "").strip().split("x")
        return int(wh[0]), int(wh[1])
    except Exception:
        return 1920, 1080


def _srt_sec(t):
    t = t.replace(",", ".")
    parts = t.split(":")
    return int(parts[0]) * 3600 + int(parts[1]) * 60 + float(parts[2])


def _ass_time(t):
    h = int(t // 3600)
    m = int((t % 3600) // 60)
    s = t - h * 3600 - m * 60
    return "%d:%02d:%05.2f" % (h, m, s)


def _srt_entries(path):
    """解析 srt → [(start, end, text)]"""
    import re
    with open(path, "r", encoding="utf-8-sig", errors="ignore") as fh:
        raw = fh.read().replace("\r\n", "\n").replace("\r", "\n")
    out = []
    for block in re.split(r"\n\s*\n", raw.strip()):
        lines = [x.strip() for x in block.split("\n") if x.strip()]
        if len(lines) < 2:
            continue
        ts_i = next((i for i, x in enumerate(lines) if "-->" in x), None)
        if ts_i is None:
            continue
        text = " ".join(lines[ts_i + 1:]).strip()
        if not text:
            continue
        try:
            a, b = lines[ts_i].split("-->")
            start, end = _srt_sec(a.strip()), _srt_sec(b.strip())
        except Exception:
            continue
        if end <= start:
            continue
        out.append((start, end, text))
    return out


def _split_semantic(text, max_chars):
    """按中文语义/标点断句，再按每行上限兜底；不把词从中间劈开。"""
    try:
        return local_asr.smart_split_text(text, max_chars)
    except Exception:
        return [text] if text else []


def _sub_max_chars(w, h, style=None):
    """按画面宽度和字号算每行最多几个汉字，避免字幕超出画面。"""
    try:
        size_ratio = float((style or {}).get("size") if (style or {}).get("size") is not None else 0.07)
    except (TypeError, ValueError):
        size_ratio = 0.07
    size_ratio = max(0.02, min(0.34, size_ratio))
    fsize = max(12, int(round(size_ratio * 0.62 * h)))
    return max(6, min(22, int((w * 0.92) / (fsize * 1.02)) or 6))


def _build_ass(srt, ass_path, style, w, h):
    """生成带精确定位的 ASS：位置(中心比例)、字号(按画面高)、字体、颜色、描边、加粗"""
    st = style or {}
    font = ASS_FONTS.get(str(st.get("font") or "msyh"), "Microsoft YaHei")
    try:
        size_ratio = float(st.get("size") if st.get("size") is not None else 0.07)
    except (TypeError, ValueError):
        size_ratio = 0.07
    size_ratio = max(0.02, min(0.34, size_ratio))
    fsize = max(12, int(round(size_ratio * 0.62 * h)))
    col = str(st.get("color") or "#ffffff").strip()
    primary = "&H00FFFFFF"
    if len(col) == 7 and col.startswith("#"):
        try:
            r, g, b = int(col[1:3], 16), int(col[3:5], 16), int(col[5:7], 16)
            primary = "&H00%02X%02X%02X" % (b, g, r)
        except ValueError:
            pass
    bold = -1 if st.get("bold") else 0
    try:
        stroke = float(st.get("stroke") if st.get("stroke") is not None else 0.015)
    except (TypeError, ValueError):
        stroke = 0.015
    outline = max(0, min(6, int(round(stroke * h * 0.14))))
    try:
        cx = min(0.98, max(0.02, float(st.get("cx") if st.get("cx") is not None else 0.5)))
        cy = min(0.98, max(0.02, float(st.get("cy") if st.get("cy") is not None else 0.86)))
    except (TypeError, ValueError):
        cx, cy = 0.5, 0.86
    max_chars = _sub_max_chars(w, h, style)
    px, py = int(round(cx * w)), int(round(cy * h))
    head = (
        "[Script Info]\n"
        "ScriptType: v4.00+\n"
        "PlayResX: %d\nPlayResY: %d\n"
        "WrapStyle: 2\nScaledBorderAndShadow: yes\n\n"
        "[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
        "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
        "Alignment, MarginL, MarginR, MarginV, Encoding\n"
        "Style: Default,%s,%d,%s,&H000000FF,&H00000000,&H00000000,%d,0,0,0,100,100,0,0,1,%d,1,5,0,0,0,1\n\n"
        "[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    ) % (w, h, font, fsize, primary, bold, outline)
    body = []
    for start, end, text in _srt_entries(srt):
        lines = _split_semantic(text, max_chars)
        total = sum(max(1, len(x)) for x in lines)
        t0 = start
        for ln in lines:
            dur = (end - start) * max(1, len(ln)) / total
            t1 = min(end, t0 + dur)
            body.append("Dialogue: 0,%s,%s,Default,,0,0,0,,{\\an5\\pos(%d,%d)}%s" %
                        (_ass_time(t0), _ass_time(t1), px, py, ln))
            t0 = t1
    with open(ass_path, "w", encoding="utf-8") as fh:
        fh.write(head + "\n".join(body) + "\n")
    return ass_path


def _burn_subtitles(video, srt, out, style=None):
    """把字幕硬烧进画面：生成带精确定位的 ASS 再交给渲染器"""
    w, h = _probe_wh(video)
    ass = os.path.join(_tmp_dir(), "sub_%d.ass" % random.randint(1000, 9999))
    _build_ass(srt, ass, style, w, h)
    rel = os.path.relpath(ass, BASE_DIR).replace("\\", "/").replace(":", "\\:")
    vf = "ass=filename='%s'" % rel.replace("'", "\\'")
    args = [FFMPEG, "-y", "-i", video, "-vf", vf]
    args += venc.video_args(FFMPEG) + ["-r", "30", "-c:a", "copy", out]
    _run(args, cwd=BASE_DIR)
    return out

# 标题挂载：模板 1 只在成片开头显示（沿用老封面停留 2 秒），模板 2 全程固定
TITLE_HEAD_SEC = 2.0


def _title_ass_head(w, h, fsize=None):
    """标题 ASS 头部：微软雅黑加粗、白字黑描边、顶部居中（an8）"""
    if not fsize:
        fsize = max(18, int(round(h * 0.072)))
    outline = max(2, int(round(h * 0.0035)))
    head = (
        "[Script Info]\n"
        "ScriptType: v4.00+\n"
        "PlayResX: %d\nPlayResY: %d\n"
        "WrapStyle: 2\nScaledBorderAndShadow: yes\n\n"
        "[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
        "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
        "Alignment, MarginL, MarginR, MarginV, Encoding\n"
        "Style: Default,Microsoft YaHei,%d,&H00FFFFFF,&H000000FF,&H00101010,&H00000000,-1,0,0,0,100,100,0,0,1,%d,1,8,40,40,0,1\n\n"
        "[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    ) % (w, h, fsize, outline)
    return head


def _burn_title(video, text, mode, out):
    """把封面标题烧进成片画面：mode=head 只开头 2 秒，mode=all 全程固定"""
    txt = (text or "").strip()
    if not txt or mode not in ("head", "all"):
        return None
    w, h = _probe_wh(video)
    dur = probe_duration(video)
    end = min(dur, TITLE_HEAD_SEC) if mode == "head" else dur
    if end <= 0.2:
        return None
    # 字号优先保证「大标题单行居中」：放不下才降字号，最低到画幅 4.5%；
    # 仍放不下才按语义/字数两行
    base = max(18, int(round(h * 0.075)))
    one_line = int((w * 0.86) / max(1, len(txt)))
    if one_line >= max(18, int(round(h * 0.045))):
        fsize = min(base, one_line)
        lines = [txt]
    else:
        fsize = base
        half = max(1, (len(txt) + 1) // 2)
        lines = [txt[:half], txt[half:]] if len(txt) > half else [txt]
    ass = os.path.join(_tmp_dir(), "title_%d.ass" % random.randint(1000, 9999))
    head = _title_ass_head(w, h, fsize)
    body = "Dialogue: 0,0:00:00.00,%s,Default,,0,0,0,,{\\an8\\pos(%d,%d)}%s" % (
        _ass_time(end), int(w * 0.5), int(h * 0.075), "\\N".join(lines))
    with open(ass, "w", encoding="utf-8") as fh:
        fh.write(head + body + "\n")
    rel = os.path.relpath(ass, BASE_DIR).replace("\\", "/").replace(":", "\\:")
    vf = "ass=filename='%s'" % rel.replace("'", "\\'")
    args = [FFMPEG, "-y", "-i", video, "-vf", vf]
    args += venc.video_args(FFMPEG) + ["-r", "30", "-c:a", "copy", out]
    _run(args, cwd=BASE_DIR)
    return out if os.path.exists(out) else None


def _finish_title(video, params):
    """按 title_overlay 把标题烧进画面；失败不阻断出片"""
    mode = (params.get("title_overlay") or "").strip().lower()
    if mode not in ("head", "all"):
        return None
    try:
        burned = os.path.splitext(video)[0] + "_title.mp4"
        if _burn_title(video, params.get("cover_title") or "", mode, burned):
            os.replace(burned, video)
            return mode
    except Exception:
        pass
    return None


def _finish_subtitles(video, c, audio, subtitle_flag, sub_style=None, industry=""):
    """字幕开关 → 识别出 srt → 烧录进画面；失败返回 None 不阻断"""
    if not subtitle_flag:
        return None
    srt_path = os.path.splitext(video)[0] + ".srt"
    try:
        w, h = _probe_wh(video)
        max_chars = _sub_max_chars(w, h, sub_style)
    except Exception:
        max_chars = 14
    srt = _subtitle_for(c, audio, srt_path, max_chars=max_chars, industry=industry)
    if not srt:
        return None
    try:
        burned = os.path.splitext(video)[0] + "_sub.mp4"
        _burn_subtitles(video, srt, burned, style=sub_style)
        os.replace(burned, video)
    except MixError:
        pass
    return srt


def extract_frame(video, t, out_png):
    """从视频指定时间点抽一帧（秒），存 PNG；返回 out_png"""
    dur = probe_duration(video)
    t = max(0.0, min(float(t or 0), max(0.0, dur - 0.1)))
    args = [FFMPEG, "-y", "-ss", f"{t:.2f}", "-i", video, "-frames:v", "1", out_png]
    _run(args, cwd=BASE_DIR)
    return out_png


def extract_frames(video, times, out_pattern, width=180):
    """按时间点列表批量抽帧为 jpg 缩略图（B 站式选帧横条）。
    out_pattern 含 {i} 占位；返回实际生成的文件路径列表（与 times 一一对应，失败项跳过）"""
    outs = []
    for i, t in enumerate(times):
        out = out_pattern.replace("{i}", str(i))
        args = [FFMPEG, "-y", "-ss", f"{t:.3f}", "-i", video,
                "-frames:v", "1", "-vf", f"scale={width}:-2", "-q:v", "5", out]
        try:
            _run(args, cwd=BASE_DIR)
            if os.path.exists(out):
                outs.append(out)
        except MixError:
            continue
    return outs


def frame_cache(video, t, out_dir=None, width=None, dur=None):
    """抽帧缓存：同一视频同一时间点只抽一次，已存在直接复用（零子进程、零弹窗）。
    返回缓存文件绝对路径；失败返回 ""。
    width 给定 → 缩略图 jpg；否则原分辨率 png。out_dir 默认 static/mix_tmp/frame_cache
    dur 可传入已探测时长，避免重复 ffprobe"""
    if out_dir is None:
        out_dir = os.path.join(BASE_DIR, "static", "mix_tmp", "frame_cache")
    os.makedirs(out_dir, exist_ok=True)
    if dur is None:
        dur = probe_duration(video)
    t = max(0.0, min(float(t or 0), max(0.0, dur - 0.1)))
    key = hashlib.sha1((video + "|" + f"{float(t):.2f}" + "|" + str(width or 0)).encode("utf-8")).hexdigest()[:16]
    if width:
        out = os.path.join(out_dir, f"cf_{key}.jpg")
        args = [FFMPEG, "-y", "-ss", f"{t:.3f}", "-i", video,
                "-frames:v", "1", "-vf", f"scale={width}:-2", "-q:v", "5", out]
    else:
        out = os.path.join(out_dir, f"cf_{key}.png")
        args = [FFMPEG, "-y", "-ss", f"{t:.3f}", "-i", video, "-frames:v", "1", out]
    if os.path.exists(out):
        return out
    _run(args, cwd=BASE_DIR)
    return out if os.path.exists(out) else ""


def cover_frame_src(video, frame_t):
    """封面选帧：抽帧存临时文件，返回帧图路径（供 make_cover 当底图）"""
    _tmp_dir()
    out = os.path.join(_tmp_dir(), f"cover_frame_{int(time.time()*1000)}_{random.randint(100, 999)}.png")
    return extract_frame(video, frame_t, out)


def _cover_src_for(params, first_video=None, first_dir=None):
    """封面底图解析：
    1) cover_random=真：从封面视频（或第一段视频/第一组目录）随机位置抽帧（裂变/防重用）
    2) cover_video：手动选帧 → 指定时间点抽帧
    3) 否则 cover_src（模板/用户图）"""
    def _frame(v, t):
        if v and os.path.exists(v):
            return cover_frame_src(v, t)
        return ""
    if params.get("cover_random"):
        v = (params.get("cover_video") or "").strip()
        if not v or not os.path.exists(v):
            v = first_video or ""
            if (not v or not os.path.exists(v)) and first_dir:
                v = pick_random_video(first_dir) or ""
        if v and os.path.exists(v):
            dur = probe_duration(v)
            t = random.uniform(0, max(0.0, dur - 0.1))
            return _frame(v, t)
        return params.get("cover_src") or ""
    video = (params.get("cover_video") or "").strip()
    if video and os.path.exists(video):
        return _frame(video, params.get("cover_frame_t") or 0)
    return params.get("cover_src") or ""


# ================= 懒人混剪 =================
def _cover_clip(png, ratio, sec=2.0, with_audio=False):
    """封面 PNG → 2 秒视频段（方案A：作为成片首帧画面，与音频同时开始）"""
    out = os.path.join(_tmp_dir(), f"cover_{int(time.time()*1000)}_{random.randint(1000, 9999)}.mp4")
    try:
        w, h = _out_size(ratio)
    except KeyError:
        w, h = 1280, 720
    vf = (f"scale={w}:{h}:force_original_aspect_ratio=decrease,"
          f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2,setsar=1")
    args = [FFMPEG, "-y", "-loop", "1", "-i", png]
    if with_audio:
        args += ["-f", "lavfi", "-i", "anullsrc=r=44100:cl=stereo"]
    args += ["-t", str(sec), "-vf", vf]
    if with_audio:
        args += ["-map", "0:v", "-map", "1:a", "-shortest",
                 "-c:a", "aac", "-ar", "44100", "-ac", "2"]
    args += ["-r", "30"] + venc.video_args(FFMPEG) + ["-pix_fmt", "yuv420p", out]
    _run(args)
    if os.path.exists(out):
        return out
    return None


def _fill_source_to_duration(src, total_sec, ratio, mirror=False, max_parts=40, keep_audio=False):
    """用同一个视频循环截取，精确填满 total_sec（源视频比目标短时自动多截几段）"""
    length = probe_duration(src)
    if length <= 0.2 or total_sec <= 0.2:
        return []
    parts = []
    remain = total_sec
    for _ in range(max_parts):
        if remain <= 0.2:
            break
        seg = _fill_segments_exact(src, remain, ratio, mirror, keep_audio=keep_audio)
        if not seg:
            break
        parts.extend(seg)
        remain -= min(length, remain)
    return parts


def lazy_mix(params, c):
    """params: audio_path / text / voice / ratio / head_type(random|fixed)
    head_dir / head_video / tail_dir / tail_multi / tail_seg_min / tail_seg_max
    tail_mirror / cover_src / cover_title / subtitle / out_video"""
    _tmp_dir()
    try:
        audio = params.get("audio_path")
        if not audio and (params.get("text") or "").strip():
            audio = _audio_for(params["text"], params.get("voice") or c.get("tts_voice"), c)
        if not audio or not os.path.exists(audio):
            raise MixError("缺少音频：请上传音频或输入文案。")
        ratio = params.get("ratio") or "16:9"
        out_res = set_output_resolution(params.get("resolution"))
        audio_len = probe_duration(audio)
        keep_audio = bool(params.get("keep_original_audio"))

        # ---- 头部（可选）：指定了就用指定视频，留空则从素材文件夹随机抽 ----
        head_src = None
        head_video = (params.get("head_video") or "").strip()
        if head_video and os.path.exists(head_video):
            head_src = head_video
        else:
            head_src = pick_random_video((params.get("tail_dir") or params.get("head_dir") or "").strip())
        if not head_src:
            raise MixError("素材文件夹里没有可用视频，请先选择素材文件夹。")
        head_len = probe_duration(head_src)
        # ---- 封面首帧（方案A：封面+标题作为成片第一画面，音频同时开始）----
        cover = None
        cover_clip = None
        cover_src = _cover_src_for(params, first_video=head_src)
        if cover_src:
            cover = os.path.splitext(params["out_video"])[0] + "_cover.png"
            make_cover(cover_src, params.get("cover_title", ""), cover,
                       style=params.get("cover_style"), subtitle=params.get("cover_subtitle"),
                       subtitle2=params.get("cover_subtitle2"), stickers=params.get("cover_stickers"),
                       text_opts=params.get("cover_text_opts"),
                       layers=params.get("cover_layers"), ratio=ratio,
                       bg_opts=params.get("cover_bg_opts"))
            if os.path.exists(cover):
                cover_clip = _cover_clip(cover, ratio, 2.0, with_audio=keep_audio)
        # 素材可用时长 = 音频总长 - 封面段时长（成片总长 ≈ 音频长，音频完整不截断）
        cover_sec = 2.0 if cover_clip else 0.0
        avail = audio_len - cover_sec
        if avail < 0.5:
            avail = audio_len

        head_clips = []
        try:
            head_fixed = max(0.0, min(60.0, float(params.get("head_seconds") or 0)))
        except (TypeError, ValueError):
            head_fixed = 0.0
        if head_fixed > 0.2:
            head_len = min(head_fixed, avail)
            head_clips = _fill_source_to_duration(head_src, head_len, ratio, False, keep_audio=keep_audio)
            total_head = sum(probe_duration(c) for c in head_clips)
            head_len = total_head if total_head > 0.2 else 0.0
        elif head_len >= avail - 0.2:
            # 头部比可用时长还长 → 裁到可用时长
            head_clips = _fill_segments_exact(head_src, avail, ratio, False, keep_audio=keep_audio)
        else:
            head_clips = [head_src]

        # ---- 尾部 ----
        tail_total = avail - head_len
        tail_clips = []
        if tail_total > 0.3:
            # 多切 0.35 秒安全余量：视频只会略长于音频，_mux_audio 再精确裁齐，
            # 避免混剪片段帧边界让视频短于音频、导致末尾时间轴对不上。
            tail_total += TAIL_SAFETY
            tail_mirror = bool(params.get("tail_mirror"))
            tail_zoom = bool(params.get("tail_zoom"))
            tail_kw = dict(mirror=tail_mirror, mirror_prob=0.3 if tail_mirror else 0.0, zoom=tail_zoom)
            # 懒人混剪：素材文件夹是唯一来源，多段拼接常开，每段在 1~30 秒内随机截取
            tail_clips = _fill_segments(params.get("tail_dir") or "", tail_total, ratio,
                                        seg_min=params.get("tail_seg_min", 3),
                                        seg_max=params.get("tail_seg_max", 3),
                                        seg_count=params.get("tail_seg_count"),
                                        keep_audio=keep_audio,
                                        **tail_kw)

        # ---- 组装 ----
        # 头部需要裁切统一比例（固定/随机视频原样 → 裁到目标比例）
        prepared = []
        if head_clips and os.path.exists(head_clips[0]) and head_clips[0] != head_src:
            prepared.extend(head_clips)
        else:
            hseg = head_len
            if hseg > avail:
                hseg = avail
            prepared = _fill_segments_exact(head_src, hseg, ratio, False, keep_audio=keep_audio)
        clips = (([cover_clip] if cover_clip else []) + prepared + tail_clips)
        joined = os.path.join(_tmp_dir(), f"mix_{int(time.time())}_{random.randint(1000, 9999)}.mp4")
        _concat(clips, joined)

        # ---- 配音轨（含可选背景音乐混音）----
        bgm_file = None
        if params.get("bgm_enabled") and params.get("bgm_file"):
            bgm_file = os.path.join(BASE_DIR, params["bgm_file"].lstrip("/"))
        _mux_audio(joined, audio, params["out_video"], bgm_file, params.get("bgm_volume", 20) / 100.0,
                   keep_original=keep_audio)

        # ---- 字幕 ----
        srt = _finish_subtitles(params["out_video"], c, audio, params.get("subtitle"), params.get("subtitle_style"),
                                params.get("subtitle_industry") or c.get("subtitle_industry"))
        # ---- 标题挂载（懒人封面：仅开头 2 秒 / 全程）----
        _finish_title(params["out_video"], params)
        return {"video": params["out_video"], "cover": cover, "srt": srt,
                "audio_len": round(audio_len, 1), "clips": len(clips),
                "resolution": out_res}
    finally:
        _clean_tmp()


def _fill_segments_exact(src, total_sec, ratio, mirror, keep_audio=False):
    """从单个视频截取填满 total_sec（不够则原样整段）"""
    length = probe_duration(src)
    if length <= 0.2:
        return []
    dur = min(length, total_sec)
    if dur <= 0.2:
        return []
    start = random.uniform(0, max(0.0, length - dur))
    out = os.path.join(_tmp_dir(), f"head_{random.randint(1000, 9999)}.mp4")
    _cut(src, start, dur, out, ratio, mirror, keep_audio=keep_audio)
    return [out]


# ================= 高级混剪 =================
def pro_mix(params, c):
    """params: audio_path / text / voice / ratio / groups[{source_type, dir, file, seconds, mirror}]
    cover_src / cover_title / subtitle / out_video"""
    _tmp_dir()
    try:
        audio = params.get("audio_path")
        if not audio and (params.get("text") or "").strip():
            audio = _audio_for(params["text"], params.get("voice") or c.get("tts_voice"), c)
        if not audio or not os.path.exists(audio):
            raise MixError("缺少音频：请上传音频或输入文案。")
        ratio = params.get("ratio") or "16:9"
        out_res = set_output_resolution(params.get("resolution"))
        audio_len = probe_duration(audio)
        keep_audio = bool(params.get("keep_original_audio"))

        groups = params.get("groups") or []
        pro_tail_mirror = bool(params.get("pro_tail_mirror"))
        pro_tail_zoom = bool(params.get("pro_tail_zoom"))
        active = []
        for idx, g in enumerate(groups, 1):
            if not g.get("enabled", True):
                continue
            secs = max(1.0, min(120.0, float(g.get("seconds") or 0)))
            st = (g.get("source_type") or g.get("source") or "folder").lower()
            if st == "file":
                src = (g.get("file") or "").strip()
                if not src or not os.path.exists(src):
                    raise MixError(f"第 {idx} 段固定视频不存在：{src or '未选择'}")
            else:
                d = (g.get("dir") or "").strip()
                if not d or not os.path.isdir(d):
                    raise MixError(f"第 {idx} 段素材文件夹不存在：{d or '未选择'}")
                src = pick_random_video(d)
                if not src:
                    raise MixError(f"第 {idx} 段文件夹中没有可用视频：{d}")
            active.append((g, src, st, secs))
        if not active:
            raise MixError("请至少设置一段视频素材。")

        # 段级「保留素材原声」：任一段勾选，则所有片段统一带音轨（未勾的段走静音轨），
        # 保证 concat 滤镜时间轴一致；最终 amix 时静音段不贡献声音。
        seg_keep = [bool(keep_audio or g.get("keep_original")) for (g, _s, _t, _d) in active]
        audio_track = any(seg_keep)

        clips = []
        for idx, (g, src, st, secs) in enumerate(active, 1):
            out = os.path.join(_tmp_dir(), f"seg_{idx}_{random.randint(1000, 9999)}.mp4")
            # 第 1 段固定标准输出：不镜像、不放大。
            first = (idx == 1)
            forced_mirror = False if first else bool(g.get("mirror"))
            mirror_prob = 0.3 if (pro_tail_mirror and not first and not forced_mirror) else 0.0
            zoom_on = bool(pro_tail_zoom and not first)
            _cut_one_source(src, secs, out, ratio, forced_mirror, st == "file",
                            keep_audio=audio_track, zoom=zoom_on,
                            mirror_prob=mirror_prob, silent=not seg_keep[idx - 1])
            clips.append(out)

        # ---- 封面首帧（方案A：封面+标题作为成片第一画面，音频同时开始）----
        cover = None
        cover_clip = None
        first_video = active[0][1] if active[0][2] == "file" else None
        first_dir = None if first_video else (active[0][0].get("dir") or "").strip() or None
        cover_src = _cover_src_for(params, first_video=first_video, first_dir=first_dir)
        if cover_src:
            cover = os.path.splitext(params["out_video"])[0] + "_cover.png"
            make_cover(cover_src, params.get("cover_title", ""), cover,
                       style=params.get("cover_style"), subtitle=params.get("cover_subtitle"),
                       subtitle2=params.get("cover_subtitle2"), stickers=params.get("cover_stickers"),
                       text_opts=params.get("cover_text_opts"),
                       layers=params.get("cover_layers"), ratio=ratio,
                       bg_opts=params.get("cover_bg_opts"))
            if os.path.exists(cover):
                cover_clip = _cover_clip(cover, ratio, 2.0, with_audio=audio_track)
        clips = (([cover_clip] if cover_clip else []) + clips)

        # 高级混剪各段时长之和可能因帧边界比音频略短；补一小段同源尾部，再由音频裁齐。
        video_len_now = sum(probe_duration(x) for x in clips)
        short = audio_len - video_len_now
        if short > 0.25:
            last_g, last_src, last_st, _ = active[-1]
            out = os.path.join(_tmp_dir(), f"seg_tail_{random.randint(1000, 9999)}.mp4")
            tail_has_tail = len(active) >= 2
            tail_mirror = bool(last_g.get("mirror")) if tail_has_tail else False
            tail_mirror_prob = 0.3 if (pro_tail_mirror and tail_has_tail and not tail_mirror) else 0.0
            _cut_one_source(last_src, short + TAIL_SAFETY, out, ratio,
                            tail_mirror, last_st == "file", keep_audio=audio_track,
                            zoom=bool(pro_tail_zoom and tail_has_tail),
                            mirror_prob=tail_mirror_prob, silent=not seg_keep[-1])
            clips.append(out)

        joined = os.path.join(_tmp_dir(), f"mix_{int(time.time())}_{random.randint(1000, 9999)}.mp4")
        _concat(clips, joined)

        # ---- 配音轨（含可选背景音乐混音）----
        bgm_file = None
        if params.get("bgm_enabled") and params.get("bgm_file"):
            bgm_file = os.path.join(BASE_DIR, params["bgm_file"].lstrip("/"))
        _mux_audio(joined, audio, params["out_video"], bgm_file, params.get("bgm_volume", 20) / 100.0,
                   keep_original=audio_track)

        srt = _finish_subtitles(params["out_video"], c, audio, params.get("subtitle"), params.get("subtitle_style"),
                                params.get("subtitle_industry") or c.get("subtitle_industry"))
        return {"video": params["out_video"], "cover": cover, "srt": srt,
                "audio_len": round(audio_len, 1), "clips": len(clips),
                "resolution": out_res}
    finally:
        _clean_tmp()


def _clean_tmp():
    clear_tmp_dir()
    _TLS.out_res = None
