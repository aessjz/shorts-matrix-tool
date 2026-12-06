# -*- coding: utf-8 -*-
"""本地声音克隆：ZipVoice-Distill INT8（纯 CPU，不联网）

默认参数固定为已验证版本：
- 4 步蒸馏
- guidance_scale=2.0
- 每次生成 3 条，按基频稳定性选最稳的一条
- 输出峰值 -3 dBFS
"""
import math
import os
import re
import json
import statistics
import threading
import time
import wave

from . import config

_LOCK = threading.Lock()
_TTS = None
_TTS_KEY = None


def model_dir():
    """模型目录：打包版在只读资源区，源码版/外置模型在软件目录。"""
    cands = []
    try:
        cands.append(os.path.join(config.RES_DIR, "models", "zipvoice"))
    except Exception:
        pass
    cands.append(os.path.join(config.BASE_DIR, "models", "zipvoice"))
    for p in cands:
        if os.path.isfile(os.path.join(p, "decoder.int8.onnx")):
            return p
    return cands[-1]


def _paths():
    md = model_dir()
    return {
        "dir": md,
        "encoder": os.path.join(md, "encoder.int8.onnx"),
        "decoder": os.path.join(md, "decoder.int8.onnx"),
        "vocoder": os.path.join(md, "vocos_24khz.onnx"),
        "tokens": os.path.join(md, "tokens.txt"),
        "lexicon": os.path.join(md, "lexicon.txt"),
    }


def _builtin_path():
    p = os.path.join(config.BASE_DIR, "static", "voices", "zipvoice_builtin.json")
    if os.path.isfile(p):
        return p
    return os.path.join(config.RES_DIR, "static", "voices", "zipvoice_builtin.json")


def builtin_voices():
    """12 个 ZipVoice 系统音色（参考录音+原文清单）。"""
    try:
        with open(_builtin_path(), "r", encoding="utf-8") as f:
            items = json.load(f)
        return items if isinstance(items, list) else []
    except Exception:
        return []


def builtin_voice(vid):
    for v in builtin_voices():
        if v.get("id") == vid:
            return v
    return None


def status(cfg=None):
    p = _paths()
    ok = all(os.path.isfile(p[k]) for k in ("encoder", "decoder", "vocoder", "tokens", "lexicon"))
    try:
        import sherpa_onnx  # noqa: F401
        has = True
    except Exception:
        has = False
    return {
        "ok": bool(ok and has),
        "engine": "本机语音合成",
        "model_dir": p["dir"],
        "sherpa_onnx": has,
        "num_steps": int((cfg or {}).get("zipvoice_num_steps") or 4),
        "guidance_scale": float((cfg or {}).get("zipvoice_guidance_scale") or 2.0),
        "candidates": int((cfg or {}).get("zipvoice_candidates") or 3),
        "threads": int((cfg or {}).get("zipvoice_threads") or 4),
        "peak_dbfs": float((cfg or {}).get("zipvoice_peak_dbfs") or -3.0),
    }


def _get_tts(cfg):
    global _TTS, _TTS_KEY
    p = _paths()
    missing = [k for k in ("encoder", "decoder", "vocoder", "tokens", "lexicon") if not os.path.isfile(p[k])]
    if missing:
        raise RuntimeError("语音模型文件缺失：%s" % ", ".join(missing))
    key = (p["dir"], int((cfg or {}).get("zipvoice_num_steps") or 4),
           float((cfg or {}).get("zipvoice_guidance_scale") or 2.0),
           int((cfg or {}).get("zipvoice_threads") or 4))
    if _TTS is not None and _TTS_KEY == key:
        return _TTS
    import sherpa_onnx
    zc = sherpa_onnx.OfflineTtsZipvoiceModelConfig(
        tokens=p["tokens"],
        encoder=p["encoder"],
        decoder=p["decoder"],
        vocoder=p["vocoder"],
        lexicon=p["lexicon"],
        guidance_scale=float((cfg or {}).get("zipvoice_guidance_scale") or 2.0),
    )
    mc = sherpa_onnx.OfflineTtsModelConfig(
        zipvoice=zc,
        num_threads=max(1, int((cfg or {}).get("zipvoice_threads") or (cfg or {}).get("local_asr_threads") or 4)),
        provider="cpu",
    )
    _TTS = sherpa_onnx.OfflineTts(sherpa_onnx.OfflineTtsConfig(model=mc))
    _TTS_KEY = key
    return _TTS


def read_wav(path):
    """读取 16-bit 单声道 PCM wav，返回 (采样率, [-1,1] float 列表)。"""
    with wave.open(path, "rb") as f:
        if f.getnchannels() != 1 or f.getsampwidth() != 2:
            raise RuntimeError("参考音频必须是 16-bit 单声道 WAV")
        sr = f.getframerate()
        raw = f.readframes(f.getnframes())
    samples = [int.from_bytes(raw[i:i + 2], "little", signed=True) / 32768.0
               for i in range(0, len(raw), 2)]
    return sr, samples


def _write_wav(path, samples, sr):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    pcm = bytearray()
    for v in samples:
        iv = int(round(max(-1.0, min(1.0, v)) * 32767))
        pcm += int(iv).to_bytes(2, "little", signed=True)
    with wave.open(path, "wb") as f:
        f.setnchannels(1)
        f.setsampwidth(2)
        f.setframerate(sr)
        f.writeframes(bytes(pcm))


def _voice_metrics(samples, sr):
    """纯 Python 基频/抖动评估，用于确定性选条。

    先降采样到 8k 降低计算量，再用归一化自相关逐帧跟踪；对倍频/半频跳变做中位数校正，
    最后给出 F0 标准差与相邻周期抖动（jitter，越小越稳）。voice_ratio 过低视为无效候选。
    """
    factor = max(1, int(sr // 8000))
    if factor > 1:
        ds = [sum(samples[i:i + factor]) / factor for i in range(0, len(samples) - factor + 1, factor)]
        sr8 = sr / factor
    else:
        ds, sr8 = samples, float(sr)
    win = int(sr8 * 0.04)
    step = int(sr8 * 0.02)
    min_lag = max(2, int(sr8 / 400.0))
    max_lag = max(min_lag + 1, int(sr8 / 70.0))
    f0s = []
    frames = 0
    for start in range(0, len(ds) - win, step):
        frames += 1
        frame = ds[start:start + win]
        mean = sum(frame) / win
        x = [v - mean for v in frame]
        e = sum(v * v for v in x)
        if e < 1e-4 * win:
            continue
        best_lag, best_r = 0, 0.0
        for lag in range(min_lag, min(max_lag, win - 1)):
            a = x[:win - lag]
            b = x[lag:]
            num = sum(p * q for p, q in zip(a, b))
            den = math.sqrt(sum(p * p for p in a) * sum(q * q for q in b)) + 1e-12
            r = num / den
            if r > best_r:
                best_r, best_lag = r, lag
        if best_lag and best_r >= 0.45:
            f0s.append(sr8 / float(best_lag))
    if len(f0s) < 8:
        return {"f0_std": 999.0, "jitter": 999.0, "voice_ratio": 0.0}
    med = statistics.median(f0s)
    fixed = []
    for f in f0s:
        if f > 1.8 * med:
            f = f / 2.0
        elif f < 0.55 * med:
            f = f * 2.0
        fixed.append(f)
    med2 = statistics.median(fixed)
    fixed = [f for f in fixed if 0.6 * med2 <= f <= 1.7 * med2]
    if len(fixed) < 8:
        return {"f0_std": 999.0, "jitter": 999.0, "voice_ratio": 0.0}
    periods = [1.0 / f for f in fixed]
    mean_t = sum(periods) / len(periods)
    diffs = [abs(periods[i] - periods[i - 1]) for i in range(1, len(periods))]
    jitter = (sum(diffs) / len(diffs) / mean_t * 100.0) if diffs else 999.0
    return {
        "f0_std": round(statistics.pstdev(fixed), 3),
        "jitter": round(jitter, 3),
        "voice_ratio": round(len(fixed) / float(max(1, frames)), 3),
    }


def _normalize_peak(samples, peak_dbfs):
    peak = max(abs(v) for v in samples) if samples else 0.0
    if peak <= 1e-9:
        raise RuntimeError("生成为空音频")
    target = 10 ** (float(peak_dbfs) / 20.0)
    gain = target / peak
    samples = [max(-1.0, min(1.0, v * gain)) for v in samples]
    return samples, 20 * math.log10(max(abs(v) for v in samples) + 1e-12)


def synthesize(text, ref_audio, ref_text, cfg=None, out_path=None):
    """合成一条音频，返回 (wav_path, meta)。"""
    text = (text or "").strip()
    ref_text = (ref_text or "").strip()
    # 云端短音频兜底会拼 <break>；本地引擎不支持 SSML，直接去掉标签并按 3 秒补静音。
    text = re.sub(r"<break[^>]*/>", "", text).strip()
    if not text:
        raise RuntimeError("文案为空")
    if not ref_text:
        raise RuntimeError("参考录音原文为空，无法克隆")
    if not os.path.isfile(ref_audio):
        raise RuntimeError("参考录音不存在：%s" % ref_audio)
    cfg = cfg or {}
    sr, pcm = read_wav(ref_audio)
    if sr != 24000:
        raise RuntimeError("参考音频采样率必须是 24kHz")
    steps = max(1, int(cfg.get("zipvoice_num_steps") or 4))
    cands = max(1, int(cfg.get("zipvoice_candidates") or 3))
    speed = float(cfg.get("zipvoice_speed") or cfg.get("tts_rate") or 1.0)
    peak_dbfs = float(cfg.get("zipvoice_peak_dbfs") or -3.0)
    tts = _get_tts(cfg)
    best = None
    started = time.time()
    with _LOCK:
        for i in range(cands):
            audio = tts.generate(text, ref_text, pcm, sr, speed=speed, num_steps=steps)
            samples = [float(v) for v in audio.samples]
            sr_out = int(audio.sample_rate)
            score = _voice_metrics(samples, sr_out)
            rec = {"samples": samples, "sr": sr_out, "metrics": score, "idx": i + 1}
            # 先保证是正常发声（有效帧占比≥15%），再按抖动优先、F0 波动次优选最稳的一条。
            rank = (0 if score["voice_ratio"] >= 0.15 else 1, score["jitter"], score["f0_std"])
            if best is None or rank < best["rank"]:
                rec["rank"] = rank
                best = rec
    samples, peak = _normalize_peak(best["samples"], peak_dbfs)
    # 万相口播要求音频≥3s；不足时直接尾部补静音，避免上层再用 <break> 触发二次合成。
    min_len = int(best["sr"] * 3.0)
    if len(samples) < min_len:
        samples = samples + [0.0] * (min_len - len(samples))
    if not out_path:
        out_path = os.path.join(config.DATA_DIR, "tts_local_%d.wav" % int(time.time() * 1000))
    _write_wav(out_path, samples, best["sr"])
    m = best["metrics"]
    meta = {
        "engine": "本机合成",
        "steps": steps,
        "guidance_scale": float(cfg.get("zipvoice_guidance_scale") or 2.0),
        "candidates": cands,
        "selected": best["idx"],
        "f0_std": m["f0_std"],
        "jitter": m["jitter"],
        "voice_ratio": m["voice_ratio"],
        "peak_dbfs": round(float(peak), 2),
        "duration": round(len(samples) / float(best["sr"]), 3),
        "elapsed": round(time.time() - started, 2),
    }
    return out_path, meta
