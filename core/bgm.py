# -*- coding: utf-8 -*-
"""智能背景音乐匹配：只按「行业」一个维度在曲库里加权随机抽取。

设计原则
- 行业即方向：每个行业直接绑定「这类内容在抖音上最常用什么听感」的曲库组合，
  不再让用户选风格，避免「行业 + 风格」互相打架。
- 权重：主曲库 3，次曲库 1~2；池内加权随机，同一行业也能出不同歌。
- 心理 / 疗愈 / 情绪表达统一归到「情感」类（温柔钢琴 + 氛围铺底）。
- 记录最近 5 首已用，连拍时优先避开，保证 10 条成片不撞歌。
- 曲库目录 = static/bgm/<分类>/，新增曲目不用改代码。
"""
import json
import os
import random

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BGM_DIR = os.path.join(BASE_DIR, "static", "bgm")
DATA_DIR = os.path.join(BASE_DIR, "data")
RECENT_FILE = os.path.join(DATA_DIR, "bgm_recent.json")
EXCLUDE_DIRS = {"示例曲"}

AUDIO_EXTS = (".mp3", ".wav", ".m4a", ".ogg", ".flac", ".aac")

# 行业 -> [(曲库目录, 权重)]，第一个为主曲库（权重最高）
# 依据：各类目短视频最常用的配乐形态（探店生活流、知识口播、直播快剪、情绪治愈、科技推进）
INDUSTRY_POOLS = {
    # 餐饮 / 美食探店：烟火气、轻快节奏，画面翻台快
    "餐饮": [("轻快vlog", 3), ("卡点", 1), ("氛围感", 1)],
    # 教培 / 知识付费：口播讲解为主，配乐要稳、不抢话
    "教培": [("知识沉稳", 3), ("轻快vlog", 1)],
    # 带货 / 直播切片：强鼓点，跟着卖点切镜头
    "带货": [("卡点", 3), ("轻快vlog", 2)],
    # 情感 / 心理 / 疗愈：钢琴铺底、氛围留白，不出现强鼓点
    "情感": [("治愈钢琴", 3), ("氛围感", 2)],
    # 科技 / 数码 / AI：电子推进感 + 沉稳解说底
    "科技": [("卡点", 2), ("知识沉稳", 2), ("氛围感", 1)],
    # —— 常见主流行业（下拉里可选，池子按同样逻辑给）——
    "美妆": [("轻快vlog", 3), ("卡点", 1)],
    "母婴": [("治愈钢琴", 2), ("轻快vlog", 2)],
    "健身": [("卡点", 3), ("轻快vlog", 1)],
    "家居": [("轻快vlog", 2), ("氛围感", 2)],
    "旅拍": [("轻快vlog", 3), ("氛围感", 2)],
    "汽车": [("卡点", 2), ("知识沉稳", 2)],
    "职场": [("知识沉稳", 2), ("轻快vlog", 2)],
    "医疗": [("知识沉稳", 3), ("治愈钢琴", 1)],
    # 兜底：通用内容
    "通用": [("氛围感", 2), ("轻快vlog", 2), ("治愈钢琴", 1)],
    "": [("氛围感", 2), ("轻快vlog", 2), ("治愈钢琴", 1)],
}

# 老行业名 / 老风格名兼容（老任务、老前端传参不报错）
INDUSTRY_ALIAS = {
    "心理": "情感",
    "心理学": "情感",
    "情绪": "情感",
    "美食": "餐饮",
    "饮食": "餐饮",
    "教育": "教培",
    "知识": "教培",
    "电商": "带货",
    "直播": "带货",
    "数码": "科技",
}

STYLE_LABELS = {
    "知识沉稳": "大气沉稳",
    "轻快vlog": "烟火轻快",
    "古风禅意": "国风禅意",
    "治愈钢琴": "治愈纪实",
    "氛围感": "氛围情绪",
    "卡点": "节奏卡点",
    "示例曲": "示例曲",
}

# 行业听感说明（前端同一张表，兜底用）
INDUSTRY_TIPS = {
    "餐饮": "轻快吉他 + 轻打击，烟火气，适合探店与出餐快剪",
    "教培": "沉稳钢琴底，不抢人声，适合口播讲解",
    "带货": "强鼓点可卡点，跟卖点切镜头，节奏往前推",
    "情感": "慢速钢琴 + 氛围铺底，无鼓点，适合情绪与治愈",
    "科技": "电子推进感 + 沉稳底，适合数码评测与 AI 讲解",
    "美妆": "轻快明亮，适合上妆前后对比与种草",
    "母婴": "温柔钢琴 + 轻快，适合育儿日常与陪伴",
    "健身": "强节奏鼓点，适合训练动作与燃脂打卡",
    "家居": "松弛生活感，适合空间展示与改造前后",
    "旅拍": "轻快氛围，适合沿途风景与城市漫游",
    "汽车": "推进感与沉稳并存，适合车型讲解与试驾",
    "职场": "沉稳克制，适合经验分享与干货拆解",
    "医疗": "冷静沉稳，适合科普与就诊流程说明",
    "通用": "氛围铺底，什么内容都不违和",
    "": "氛围铺底，什么内容都不违和",
}

RECENT_KEEP = 5


def _scan_dir(name):
    d = os.path.join(BGM_DIR, name)
    if not os.path.isdir(d):
        return []
    out = []
    for fn in sorted(os.listdir(d)):
        if fn.lower().endswith(AUDIO_EXTS):
            out.append({
                "file": "static/bgm/%s/%s" % (name, fn),
                "name": "%s · %s" % (os.path.splitext(fn)[0], STYLE_LABELS.get(name, name)),
                "cat": name,
            })
    return out


def norm_industry(industry):
    name = (industry or "").strip()
    name = INDUSTRY_ALIAS.get(name, name)
    return name if name in INDUSTRY_POOLS else ""


def pool_for(industry):
    """返回 [(item, weight)]：按行业绑定的曲库组合展开"""
    key = norm_industry(industry)
    pools = INDUSTRY_POOLS.get(key) or INDUSTRY_POOLS["通用"]
    out = []
    for dirname, weight in pools:
        for it in _scan_dir(dirname):
            out.append((it, weight))
    if not out:  # 兜底：扫全部非示例曲目录
        for entry in sorted(os.listdir(BGM_DIR)) if os.path.isdir(BGM_DIR) else []:
            full = os.path.join(BGM_DIR, entry)
            if os.path.isdir(full) and entry not in EXCLUDE_DIRS:
                for it in _scan_dir(entry):
                    out.append((it, 1))
    return out


def _load_recent():
    try:
        with open(RECENT_FILE, "r", encoding="utf-8") as f:
            v = json.load(f)
        return [str(x) for x in v][-RECENT_KEEP:]
    except Exception:
        return []


def _save_recent(items):
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
        with open(RECENT_FILE, "w", encoding="utf-8") as f:
            json.dump(items[-RECENT_KEEP:], f, ensure_ascii=False)
    except Exception:
        pass


def pick(industry="", style="", avoid=None):
    """按行业随机抽一首。style 参数只为兼容老调用，已不参与匹配。"""
    key = norm_industry(industry)
    pairs = pool_for(key)
    if not pairs:
        raise RuntimeError("曲库为空：请把音乐放进 static/bgm/ 目录")

    recent = _load_recent()
    avoid_set = set(str(x) for x in (avoid or []) if x)
    # 先剔除最近 5 首 + 本次要避开的；不够再放开最近记录
    cand = [(it, w) for it, w in pairs if it["file"] not in recent and it["file"] not in avoid_set]
    if not cand:
        cand = [(it, w) for it, w in pairs if it["file"] not in avoid_set] or pairs

    total = sum(w for _, w in cand)
    r = random.uniform(0, total)
    acc = 0.0
    chosen = cand[-1][0]
    for it, w in cand:
        acc += w
        if r <= acc:
            chosen = it
            break

    recent.append(chosen["file"])
    _save_recent(recent)
    return {
        "file": chosen["file"],
        "name": chosen["name"],
        "cat": chosen["cat"],
        "industry": key,
        "pool": len(pairs),
    }


def pick_avoid_recent(industry="", style=""):
    """批量出片内部用：自动避开最近用过的曲目（失败返回 None，不阻塞出片）"""
    try:
        return pick(industry, style)
    except Exception:
        return None
