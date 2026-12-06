"""
视频编码器自动选择。

目标：在不牺牲稳定性的前提下，优先使用机器上真正可用且更快的硬件编码器；
弱 GPU、驱动不匹配、编码器不可用时自动回退 CPU（libx264）。

选择逻辑：
1. 用当前机器上的 ffmpeg 实测候选编码器（NVENC / QSV / AMF / VideoToolbox / CPU）；
2. 硬件编码器必须能成功编码，且耗时不能明显慢于 CPU；
3. 结果按「ffmpeg 文件 + 机器名」缓存到 data/venc_profile.json，后续启动不重复测速。
"""
import hashlib
import json
import os
import socket
import subprocess
import time

from . import config as cfgmod

DATA_DIR = cfgmod.DATA_DIR
CACHE_PATH = os.path.join(DATA_DIR, "venc_profile.json")
_NUL = os.devnull

CPU_ARGS = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "20"]

# 顺序即硬件优先级：NVIDIA → Intel → AMD → Apple
_CANDIDATES = [
    (
        "nvenc",
        ["-c:v", "h264_nvenc", "-preset", "p4", "-tune", "hq",
         "-rc", "vbr", "-cq", "20", "-b:v", "0", "-pix_fmt", "yuv420p"],
    ),
    (
        "qsv",
        ["-c:v", "h264_qsv", "-preset", "veryfast", "-global_quality", "20",
         "-pix_fmt", "nv12"],
    ),
    (
        "amf",
        ["-c:v", "h264_amf", "-quality", "balanced", "-rc", "cqp",
         "-qp_i", "20", "-qp_p", "20", "-pix_fmt", "yuv420p"],
    ),
    (
        "videotoolbox",
        ["-c:v", "h264_videotoolbox", "-q:v", "65", "-pix_fmt", "yuv420p"],
    ),
]

_profile = None


def _run(cmd, timeout=45):
    try:
        return subprocess.run(
            cmd, capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=timeout,
            creationflags=0x08000000 if os.name == "nt" else 0,
        )
    except Exception:
        return None


def _ffmpeg_key(ffmpeg):
    try:
        st = os.stat(ffmpeg)
        base = f"{os.path.abspath(ffmpeg)}|{st.st_size}|{st.st_mtime_ns}"
    except Exception:
        base = os.path.abspath(ffmpeg)
    return hashlib.sha1((base + "|" + socket.gethostname()).encode("utf-8")).hexdigest()[:16]


def _read_cache(key):
    try:
        with open(CACHE_PATH, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        if data.get("key") == key and data.get("encoder"):
            return data
    except Exception:
        pass
    return None


def _write_cache(key, data):
    try:
        os.makedirs(os.path.dirname(CACHE_PATH), exist_ok=True)
        with open(CACHE_PATH, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2)
    except Exception:
        pass


def _benchmark(ffmpeg, args, seconds=20):
    """真实编码 12 秒 720x1280/30fps 彩条，返回耗时；失败返回 None。"""
    cmd = [
        ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
        "-f", "lavfi", "-i", "testsrc2=size=720x1280:rate=30",
        "-t", str(seconds), "-an",
    ] + list(args) + ["-f", "null", _NUL]
    t0 = time.perf_counter()
    p = _run(cmd, timeout=60)
    if p is None or p.returncode != 0:
        return None
    return time.perf_counter() - t0


def _quick_ok(ffmpeg, args):
    """缓存命中后快速确认编码器仍可用，避免驱动/ffmpeg 更新后静默失败。"""
    return _benchmark(ffmpeg, args, seconds=1) is not None


def detect(ffmpeg, force=False):
    """返回 {encoder, args, cpu_seconds, hw_seconds, reason}。"""
    global _profile
    if _profile and not force:
        return _profile

    key = _ffmpeg_key(ffmpeg)
    cached = None if force else _read_cache(key)
    if cached:
        enc = next((x for x in _CANDIDATES if x[0] == cached.get("encoder")), None)
        if enc and _quick_ok(ffmpeg, enc[1]):
            _profile = cached
            return _profile
        if cached.get("encoder") == "cpu":
            _profile = cached
            return _profile

    cpu_sec = _benchmark(ffmpeg, CPU_ARGS)
    selected = {
        "key": key,
        "encoder": "cpu",
        "name": "CPU (libx264)",
        "args": CPU_ARGS,
        "cpu_seconds": round(cpu_sec, 3) if cpu_sec else None,
        "hw_seconds": None,
        "reason": "未检测到可用硬件编码器",
    }
    if cpu_sec is None:
        # 连 CPU 编码都测不出来时仍返回 CPU，避免阻断业务；真正编码失败由上层报错。
        _profile = selected
        return _profile

    for name, args in _CANDIDATES:
        hw_sec = _benchmark(ffmpeg, args)
        if hw_sec is None:
            continue
        # 弱 GPU 明显更慢时不用；略慢或接近时优先 GPU，把 CPU 留给解码和其他任务。
        if hw_sec <= cpu_sec * 1.35:
            selected = {
                "key": key,
                "encoder": name,
                "name": name,
                "args": args,
                "cpu_seconds": round(cpu_sec, 3),
                "hw_seconds": round(hw_sec, 3),
                "reason": f"硬件编码实测不慢于 CPU（{hw_sec:.2f}s vs {cpu_sec:.2f}s）",
            }
            break

    try:
        _write_cache(key, selected)
    except Exception:
        pass
    _profile = selected
    return _profile


def video_args(ffmpeg, fast=False):
    """混剪所有编码点统一使用的视频编码参数。

    fast=True 只用于中间片段（之后还会拼接、烧字幕二次编码），
    换更快的编码档位降低每段启动/编码开销；最终成片仍用正常档位。
    """
    try:
        d = detect(ffmpeg)
        args = list(d["args"])
        if fast:
            enc = d.get("encoder")
            if enc == "nvenc" and "p4" in args:
                args[args.index("p4")] = "p2"
            elif enc == "cpu" and "veryfast" in args:
                args[args.index("veryfast")] = "superfast"
            elif enc == "qsv" and "veryfast" in args:
                args[args.index("veryfast")] = "faster"
            elif enc == "amf" and "balanced" in args:
                args[args.index("balanced")] = "speed"
        return args
    except Exception:
        return list(CPU_ARGS)


def info(ffmpeg):
    try:
        d = detect(ffmpeg)
        return {"encoder": d.get("encoder"), "name": d.get("name"),
                "reason": d.get("reason"), "cpu_seconds": d.get("cpu_seconds"),
                "hw_seconds": d.get("hw_seconds")}
    except Exception:
        return {"encoder": "cpu", "name": "CPU (libx264)"}
