# -*- coding: utf-8 -*-
"""本地离线字幕识别：sherpa-onnx + Paraformer-zh（纯 CPU，不联网）

对外只暴露一个与云端 fun-asr 相同的数据结构：
    [(text, begin_ms, end_ms), ...]
这样 mix.py / app.py 只需替换识别器，不用改字幕烧录和时间轴。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import wave
from array import array

from core import config as cfgmod
from core import subtitle_terms

BASE_DIR = cfgmod.BASE_DIR
RES_DIR = cfgmod.RES_DIR
MODEL_NAME = "paraformer-zh-2024-03-09"
MODEL_FILE = "model.int8.onnx"
TOKENS_FILE = "tokens.txt"
VAD_FILE = "silero_vad.onnx"

_LOCK = threading.RLock()
_REC = None
_REC_KEY = None

_FILLER = {"嗯", "啊", "呃", "哦", "唉", "呀", "诶", "哎"}

# 批量混剪字幕复用：同一段音频只跑一次 ASR，后续任务直接读时间轴缓存
CACHE_DIR = os.path.join(BASE_DIR, "data", "asr_cache")
_CACHE_VERSION = 3  # 断句规则/行业词库变化时递增，避免复用旧时间轴
_CACHE = {}
_CACHE_LOCK = threading.RLock()
_DIGEST_CACHE = {}

# 断句用标点与词边界（避免把“包括/经验/然后”这类词从中间劈开）
_SENT_PUNCT = "。！？!?；;"
_SOFT_PUNCT = "，,、：:"
_PARTICLES = "的了呢吧啊呀哦嘛着过"
_PROTECTED_WORDS = (
    "包括", "经验", "一个", "这个", "那个", "什么", "怎么", "为什么", "因为", "所以",
    "然后", "就是", "觉得", "认为", "自己", "大家", "我们", "你们", "他们", "可以",
    "不能", "不要", "不会", "没有", "已经", "还是", "或者", "但是", "如果", "虽然",
    "由于", "对于", "关于", "以及", "并且", "而且", "比如", "例如", "其实", "不过",
    "于是", "因此", "只要", "只有", "除了", "需要", "应该", "可能", "一定", "真的",
    "非常", "特别", "比较", "有点", "一些", "这些", "那些", "这种", "那种", "时候",
    "问题", "东西", "事情", "地方", "感觉", "知道", "看到", "听到", "告诉", "发现",
    "开始", "结束", "继续", "注意力", "强迫", "恐惧", "焦虑", "压力", "负面", "转移",
    "施加", "导致", "陷入", "始终", "好像", "方面", "专注力", "家里",
    "百分之百", "越来越", "的时候", "这个时候", "那个",
)
_BREAK_AFTER = (
    "然后", "但是", "因为", "所以", "如果", "就是", "其实", "不过", "而且", "还有",
    "比如", "首先", "其次", "最后", "接着", "于是", "因此", "虽然", "尽管", "无论",
    "不管", "只要", "只有", "除了", "包括", "需要", "应该", "可以", "不能", "不要",
    "不会", "没有", "已经", "还是", "或者", "以及", "并且", "对于", "关于", "由于",
    "认为", "觉得", "知道", "看到", "听到", "发现", "开始", "继续",
    "经验", "问题", "时候", "压力", "负面", "转移", "施加", "导致", "陷入",
)
_BREAK_BEFORE = (
    "然后", "但是", "因为", "所以", "如果", "就是", "其实", "不过", "而且", "还有",
    "比如", "首先", "其次", "最后", "接着", "于是", "因此", "虽然", "尽管", "只要",
    "只有", "除了", "对于", "关于", "由于", "以及", "或者", "但是", "而是",
)


def _audio_digest(path):
    """音频内容指纹（缓存到进程内，批量任务同一文件不重复读盘）。"""
    try:
        st = os.stat(path)
        k = (os.path.abspath(path), int(st.st_size), int(st.st_mtime_ns))
        with _CACHE_LOCK:
            if k in _DIGEST_CACHE:
                return _DIGEST_CACHE[k]
        h = hashlib.sha1()
        with open(path, "rb") as fh:
            for chunk in iter(lambda: fh.read(1 << 20), b""):
                h.update(chunk)
        digest = h.hexdigest()
        with _CACHE_LOCK:
            _DIGEST_CACHE[k] = digest
        return digest
    except Exception:
        return ""


def _model_signature(model_path):
    try:
        st = os.stat(model_path)
        return "%s|%d|%d" % (os.path.abspath(model_path), int(st.st_size), int(st.st_mtime_ns))
    except Exception:
        return os.path.abspath(model_path or "")


def _cache_key(audio_path, model_path, max_chars, tag, industry="general"):
    digest = _audio_digest(audio_path)
    if not digest:
        return ""
    raw = "%s|%s|%s|%s|%s|v%d" % (
        digest, _model_signature(model_path), int(max_chars), tag,
        subtitle_terms.normalize(industry), _CACHE_VERSION,
    )
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()


def _cache_get(key):
    if not key:
        return None
    with _CACHE_LOCK:
        if key in _CACHE:
            return list(_CACHE[key])
    path = os.path.join(CACHE_DIR, key + ".json")
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        segs = [(str(t), int(b), int(e)) for t, b, e in data.get("segments") or []]
        if segs:
            with _CACHE_LOCK:
                _CACHE[key] = segs
            return list(segs)
    except Exception:
        pass
    return None


def _cache_put(key, segments):
    if not key or not segments:
        return
    segs = [(str(t), int(b), int(e)) for t, b, e in segments]
    with _CACHE_LOCK:
        _CACHE[key] = segs
    try:
        os.makedirs(CACHE_DIR, exist_ok=True)
        path = os.path.join(CACHE_DIR, key + ".json")
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump({"version": 1, "segments": segs, "ts": int(time.time())},
                      fh, ensure_ascii=False)
        os.replace(tmp, path)
    except Exception:
        pass


def clear_cache():
    """清空字幕识别缓存（换模型/改断句规则后调用）。"""
    with _CACHE_LOCK:
        _CACHE.clear()
        _DIGEST_CACHE.clear()
    try:
        for name in os.listdir(CACHE_DIR):
            if name.endswith(".json") or name.endswith(".tmp"):
                try:
                    os.remove(os.path.join(CACHE_DIR, name))
                except Exception:
                    pass
    except Exception:
        pass


def _candidate_roots(cfg=None):
    roots = []
    custom = ((cfg or {}).get("local_asr_model_dir") or "").strip()
    if custom:
        roots.append(os.path.abspath(custom))
    if getattr(sys, "frozen", False):
        roots.append(os.path.join(os.path.dirname(sys.executable), "models", "asr"))
    roots.append(os.path.join(BASE_DIR, "models", "asr"))
    roots.append(os.path.join(RES_DIR, "models", "asr"))
    # 去重且保持顺序
    out = []
    for r in roots:
        if r and r not in out:
            out.append(r)
    return out


def _resolve(cfg=None):
    """返回模型、词表、VAD 的实际路径；找不到时保留候选路径用于状态展示。"""
    custom = ((cfg or {}).get("local_asr_model_dir") or "").strip()
    if custom and os.path.isdir(custom):
        dirs = [os.path.abspath(custom)] + _candidate_roots(cfg)
    else:
        dirs = _candidate_roots(cfg)

    model_dir = ""
    for root in dirs:
        for d in (root, os.path.join(root, MODEL_NAME)):
            if os.path.isfile(os.path.join(d, MODEL_FILE)):
                model_dir = d
                break
        if model_dir:
            break
    if not model_dir:
        model_dir = os.path.join(dirs[0], MODEL_NAME) if dirs else ""

    model = os.path.join(model_dir, MODEL_FILE) if model_dir else ""
    tokens = os.path.join(model_dir, TOKENS_FILE) if model_dir else ""
    vad = ""
    for root in ([model_dir, os.path.dirname(model_dir)] + dirs if model_dir else dirs):
        for name in (VAD_FILE, "silero_vad_v5.onnx"):
            p = os.path.join(root, name)
            if os.path.isfile(p):
                vad = p
                break
        if vad:
            break
    return {"model_dir": model_dir, "model": model, "tokens": tokens, "vad": vad}


def _has_sherpa():
    try:
        import sherpa_onnx  # noqa: F401
        return True
    except Exception:
        return False


def status(cfg=None):
    p = _resolve(cfg)
    return {
        "ok": bool(p["model"] and p["tokens"] and p["vad"] and _has_sherpa()),
        "engine": "sherpa-onnx + Paraformer-zh",
        "model_dir": p["model_dir"],
        "model": p["model"],
        "tokens": p["tokens"],
        "vad": p["vad"],
        "sherpa_onnx": _has_sherpa(),
        "threads": int((cfg or {}).get("local_asr_threads") or 2),
    }


def _ffmpeg_path():
    cands = []
    if getattr(sys, "frozen", False):
        cands.append(os.path.join(os.path.dirname(sys.executable), "ffmpeg.exe"))
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        cands.append(os.path.join(meipass, "ffmpeg.exe"))
        cands.append(os.path.join(meipass, "_internal", "ffmpeg.exe"))
    cands += [
        os.path.join(BASE_DIR, "ffmpeg.exe"),
        os.path.join(BASE_DIR, "tools", "ffmpeg.exe"),
    ]
    for p in cands:
        if p and os.path.isfile(p):
            return p
    return shutil.which("ffmpeg") or "ffmpeg"


def _to_wav16k(src):
    """任意音频/视频音轨 → 16k 单声道 PCM wav。"""
    fd, dst = tempfile.mkstemp(prefix="local_asr_", suffix=".wav")
    os.close(fd)
    cmd = [_ffmpeg_path(), "-y", "-i", src, "-vn", "-ar", "16000", "-ac", "1",
           "-c:a", "pcm_s16le", dst]
    kwargs = {}
    if os.name == "nt":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=120, **kwargs)
        if r.returncode != 0 or not os.path.isfile(dst) or os.path.getsize(dst) <= 0:
            raise RuntimeError("ffmpeg 转音频失败：%s" % (r.stderr or "")[-400:])
        return dst
    except Exception:
        try:
            os.remove(dst)
        except Exception:
            pass
        raise


def _read_wav(path):
    with wave.open(path, "rb") as f:
        sr = f.getframerate()
        n = f.getnframes()
        raw = f.readframes(n)
        width = f.getsampwidth()
    if width != 2:
        raise RuntimeError("本地字幕只支持 16-bit PCM wav")
    a = array("h")
    a.frombytes(raw)
    # 归一化到 [-1, 1]，sherpa-onnx 需要 float 样本
    samples = [x / 32768.0 for x in a]
    return sr, samples


def _recognizer(model, tokens, threads):
    global _REC, _REC_KEY
    key = (os.path.abspath(model), os.path.abspath(tokens), int(threads))
    if _REC is not None and _REC_KEY == key:
        return _REC
    import sherpa_onnx
    _REC = sherpa_onnx.OfflineRecognizer.from_paraformer(
        paraformer=model,
        tokens=tokens,
        num_threads=max(1, int(threads)),
        sample_rate=16000,
        provider="cpu",
    )
    _REC_KEY = key
    return _REC


def _decode(rec, sr, samples):
    stream = rec.create_stream()
    stream.accept_waveform(sr, samples)
    rec.decode_stream(stream)
    text = (getattr(stream.result, "text", "") or "").strip()
    return re.sub(r"[ \t]+", " ", text)


def _clean_text(text):
    text = re.sub(r"\s+", " ", (text or "").strip())
    # 去掉句首口头填充词，字幕更干净
    text = re.sub(r"^(?:(?:嗯|啊|呃|哦|唉|呀|诶|哎)[，,。.、]?\s*)+", "", text)
    return text.strip()


def _is_filler(text):
    t = re.sub(r"[\s，。！？；、,.!?;]", "", text or "")
    return (not t) or (len(t) <= 2 and all(ch in _FILLER for ch in t))


def _merge_short(segments):
    """把 VAD 切碎的 1~2 字残句并回相邻句，避免字幕闪一下单字。"""
    out = []
    for text, begin, end in segments:
        text = _clean_text(text)
        if not text or _is_filler(text):
            continue
        if out and len(re.sub(r"[\s，。！？；、,.!?;]", "", text)) <= 2:
            prev = out[-1]
            out[-1] = (prev[0] + text, prev[1], max(prev[2], end))
        else:
            out.append((text, begin, end))
    return out


def _cuts_word(text, cut):
    """判断切点是否落在受保护词内部。"""
    for word in _PROTECTED_WORDS:
        start = 0
        while True:
            i = text.find(word, start)
            if i < 0:
                break
            if i < cut < i + len(word):
                return True
            start = i + 1
    return False


def _best_cut(text, max_chars):
    """在 1~max_chars 内找最像自然停顿的切点：标点 > 连接词/语气词 > 不拆词。"""
    n = len(text)
    if n <= max_chars:
        return n
    lo = max(5, max_chars - 3)
    hi = min(max_chars, n - 1)
    best, best_score = hi, -10 ** 9
    for cut in range(lo, hi + 1):
        if _cuts_word(text, cut):
            continue
        prev = text[cut - 1]
        nxt = text[cut] if cut < n else ""
        score = 0.0
        if prev in _SENT_PUNCT:
            score += 120
        elif prev in _SOFT_PUNCT:
            score += 80
        if any(text[max(0, cut - len(w)):cut] == w for w in _BREAK_AFTER):
            score += 40
        if any(text[cut:cut + len(w)] == w for w in _BREAK_BEFORE):
            score += 35
        if prev in _PARTICLES:
            score += 20
        if nxt in _SOFT_PUNCT + _SENT_PUNCT:
            score -= 50
        score += (cut - lo) * 3.0
        if score > best_score:
            best, best_score = cut, score
    return best


def smart_split_text(text, max_chars=14):
    """按语义/标点断句，再按每行上限兜底；不把词从中间劈开。"""
    text = re.sub(r"\s+", "", (text or "").strip())
    if not text:
        return []
    max_chars = max(6, int(max_chars or 14))
    if len(text) <= max_chars:
        return [text]
    lines = []
    for chunk in [x for x in re.split(r"(?<=[。！？!?；;])", text) if x]:
        while len(chunk) > max_chars:
            cut = _best_cut(chunk, max_chars)
            if cut <= 0 or cut >= len(chunk):
                cut = max_chars
            lines.append(chunk[:cut])
            chunk = chunk[cut:]
        if chunk:
            lines.append(chunk)
    return [x for x in lines if x]


def _split_text(text, max_chars=14):
    return smart_split_text(text, max_chars)


def _vad_sentences(rec, sr, samples, vad_path):
    """按静音切句，返回 [(text, begin_ms, end_ms), ...]。

    VAD 必须按 512 样本块送入；一次性送入整段会出现只保留尾句的问题。
    """
    import sherpa_onnx
    vcfg = sherpa_onnx.VadModelConfig()
    vcfg.silero_vad.model = vad_path
    vcfg.silero_vad.threshold = 0.35
    vcfg.silero_vad.min_silence_duration = 0.25
    vcfg.silero_vad.min_speech_duration = 0.15
    vcfg.silero_vad.max_speech_duration = 20
    vcfg.sample_rate = 16000
    vcfg.num_threads = 1
    vad = sherpa_onnx.VoiceActivityDetector(vcfg, buffer_size_in_seconds=60)

    out = []

    def drain():
        while not vad.empty():
            seg = vad.front
            st = seg.start / float(sr)
            en = st + len(seg.samples) / float(sr)
            text = _decode(rec, sr, seg.samples)
            text = _clean_text(text)
            if text and not _is_filler(text):
                out.append((text, int(st * 1000), int(en * 1000)))
            vad.pop()

    for i in range(0, len(samples), 512):
        vad.accept_waveform(samples[i:i + 512])
        drain()
    vad.flush()
    drain()
    return out


def _segments_to_sentences(segments, max_chars=14):
    out = []
    for text, begin, end in segments:
        if not text or _is_filler(text):
            continue
        if end <= begin:
            end = begin + max(600, len(text) * 180)
        chunks = _split_text(text, max_chars)
        if not chunks:
            continue
        total = max(1, sum(len(x) for x in chunks))
        used = 0
        for chunk in chunks:
            b = begin + int((used / total) * (end - begin))
            e = begin + int(((used + len(chunk)) / total) * (end - begin))
            if e <= b:
                e = b + 220
            out.append((chunk, max(0, b), max(0, e)))
            used += len(chunk)
    return out


def transcribe(audio_path, cfg=None, max_chars=14, use_cache=True, industry=""):
    """音频 → [(中文文本, 开始毫秒, 结束毫秒), ...]。失败抛异常。"""
    p = _resolve(cfg)
    if not p["model"] or not os.path.isfile(p["model"]):
        raise RuntimeError("本地字幕模型不存在：%s" % (p["model"] or "未找到"))
    if not os.path.isfile(p["tokens"]):
        raise RuntimeError("本地字幕词表不存在：%s" % p["tokens"])
    if not p["vad"] or not os.path.isfile(p["vad"]):
        raise RuntimeError("本地字幕 VAD 模型不存在：%s" % (p["vad"] or "未找到"))

    max_chars = max(6, int(max_chars or 14))
    industry = subtitle_terms.normalize(industry or (cfg or {}).get("subtitle_industry"))
    key = _cache_key(audio_path, p["model"], max_chars, "local", industry) if use_cache else ""
    if use_cache:
        cached = _cache_get(key)
        if cached:
            return cached

    wav = _to_wav16k(audio_path)
    try:
        sr, samples = _read_wav(wav)
    finally:
        try:
            os.remove(wav)
        except Exception:
            pass
    if not samples:
        raise RuntimeError("音频为空，无法识别")

    threads = int((cfg or {}).get("local_asr_threads") or 2)
    with _LOCK:
        rec = _recognizer(p["model"], p["tokens"], threads)
        segments = _vad_sentences(rec, sr, samples, p["vad"])
        if not segments:
            # VAD 没切出句子时兜底整段识别
            text = _decode(rec, sr, samples)
            if text:
                segments = [(text, 0, int(len(samples) / float(sr) * 1000))]
        if segments:
            segments = [(subtitle_terms.correct_text(t, industry), b, e) for t, b, e in segments]
        result = _segments_to_sentences(_merge_short(segments), max_chars)
    if not result:
        raise RuntimeError("本地字幕未识别到有效中文语音")
    _cache_put(key, result)
    return result


def transcribe_with_fallback(cfg, audio_path, max_chars=14, industry=""):
    """按 asr_mode 走本地/云端；auto 为本地优先、失败回退云端。

    同一音频（内容指纹相同）只识别一次，批量混剪的后续任务直接复用时间轴。
    """
    cfg = cfg or {}
    mode = str(cfg.get("asr_mode") or "auto").lower()
    if mode not in ("auto", "local", "cloud"):
        mode = "auto"
    max_chars = max(6, int(max_chars or 14))
    industry = subtitle_terms.normalize(industry or cfg.get("subtitle_industry"))
    p = _resolve(cfg)
    key = _cache_key(audio_path, p["model"], max_chars, "fallback", industry)
    cached = _cache_get(key)
    if cached:
        return cached

    local_error = None
    if mode in ("auto", "local"):
        try:
            result = transcribe(audio_path, cfg, max_chars=max_chars, use_cache=True, industry=industry)
            _cache_put(key, result)
            return result
        except Exception as e:
            local_error = e
            if mode == "local":
                raise
    if mode in ("auto", "cloud"):
        if cfg.get("api_key"):
            from core import ali_api
            fmt = os.path.splitext(audio_path)[1].lstrip(".").lower() or "wav"
            result = ali_api.fun_asr_transcribe(cfg, audio_path, fmt)
            result = [(subtitle_terms.correct_text(t, industry), b, e) for t, b, e in result]
            _cache_put(key, result)
            return result
        raise RuntimeError("本地字幕不可用：%s；且未配置云端 API Key" % (local_error or "未知错误"))
    raise RuntimeError("字幕已关闭")


def sample_path():
    p = os.path.join(_resolve({})["model_dir"], "test_wavs", "0.wav")
    return p if os.path.isfile(p) else ""
