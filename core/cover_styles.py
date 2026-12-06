# -*- coding: utf-8 -*-
"""封面模板样式系统：40 套（科技/饮食/知识/情感 各10）
每套 = 底图 + 字体样式层（标题字体/字号/配色/描边/排版/英文小字/角标/装饰条/顶部遮罩）。
文字层由代码渲染（PIL），永远准确可编辑；前端所见即所得。
"""
import os
from PIL import Image, ImageDraw, ImageFont, ImageFilter

FONT_DIR = r"C:\Windows\Fonts"
FONTS = {
    "msyhbd": "msyhbd.ttc",   # 微软雅黑 Bold
    "msyh": "msyh.ttc",       # 微软雅黑
    "simhei": "simhei.ttf",   # 黑体
    "simkai": "simkai.ttf",   # 楷体
    "simsun": "simsun.ttc",   # 宋体
    "arialbd": "arialbd.ttf", # Arial Bold
    "impact": "impact.ttf",   # Impact
    "emojifont": "seguiemj.ttf",  # Segoe UI Emoji（贴纸）
}


def _font(name, size):
    fp = os.path.join(FONT_DIR, FONTS.get(name, "msyhbd.ttc"))
    return ImageFont.truetype(fp, size)


# ================= 40 套样式配置 =================
# 每套字段：
#  font 标题字体 | size 标题字号(相对宽) | color 标题色 | stroke [色, 宽(相对宽)]
#  shadow [x,y 相对宽] | y 标题顶(相对高) | align center/left | max_chars 每行字数
#  line_h 行距(相对高) | overlay 顶部遮罩 alpha(0=无) | eng [英文词, 字号, 色, y]
#  bar [色, 宽(相对宽), 高(相对高), y] 装饰条 | badge [角标文字, 底色, y] | cat 类别
_C = {  # 每类配色板: [标题色, 描边色]  x10
    "科技": [
        ("#FFFFFF", "#00A8FF"), ("#FFFFFF", "#3D8BFF"), ("#00E5FF", "#0033CC"),
        ("#FFFFFF", "#7C4DFF"), ("#FFFFFF", "#00C2FF"), ("#B3F0FF", "#0055FF"),
        ("#FFFFFF", "#FF4D8F"), ("#00E5FF", "#1A237E"), ("#FFFFFF", "#0080FF"),
        ("#FFE082", "#0066CC"),
    ],
    "饮食": [
        ("#FFFFFF", "#FF7043"), ("#FFE0B2", "#B71C1C"), ("#FFFFFF", "#FF8A3D"),
        ("#FFF3E0", "#E65100"), ("#FFCC80", "#BF360C"), ("#FFFFFF", "#FF5722"),
        ("#FFECB3", "#AD1457"), ("#FFFFFF", "#F4511E"), ("#FFD54F", "#8D6E63"),
        ("#FFF8E1", "#C62828"),
    ],
    "知识": [
        ("#FFFFFF", "#3D5AFE"), ("#E8EAF6", "#1A237E"), ("#FFFFFF", "#00B0FF"),
        ("#ECEFF1", "#37474F"), ("#F3E5F5", "#6A1B9A"), ("#E0F7FA", "#00695C"),
        ("#FFFFFF", "#0D47A1"), ("#FFF8E1", "#5D4037"), ("#E8F5E9", "#1B5E20"),
        ("#FFFFFF", "#7B1FA2"),
    ],
    "情感": [
        ("#FFFFFF", "#FF6FA5"), ("#FFF0F5", "#C2185B"), ("#FCE4EC", "#E91E63"),
        ("#FFFFFF", "#8FB8FF"), ("#FFEBEE", "#D81B60"), ("#E3F2FD", "#5C6BC0"),
        ("#FFFFFF", "#F48FB1"), ("#FFF8E1", "#FFB300"), ("#F9FBE7", "#7CB342"),
        ("#FFFFFF", "#9575CD"),
    ],
    "vlog": [
        ("#FFFFFF", "#FF6B35"), ("#FFF8F0", "#E65100"), ("#E8F8F5", "#00897B"),
        ("#FFFFFF", "#F4511E"), ("#F3E8FF", "#7C4DFF"), ("#FFFDE7", "#F9A825"),
        ("#FFFFFF", "#00ACC1"), ("#E1F5FE", "#0277BD"), ("#FCE4EC", "#D81B60"),
        ("#F1F8E9", "#33691E"),
    ],
}
_ENG = {  # 英文小字 x10
    "科技": ["TECH INSIGHT", "FUTURE VISION", "AI FRONTIER", "SMART ERA", "NEXT GEN",
             "DIGITAL NOW", "CORE LAB", "DEEP VIEW", "NEW ORDER", "ZERO ONE"],
    "饮食": ["TASTE STORY", "HOME COOKING", "STREET FOOD", "CHEF'S TABLE", "SOUL MEAL",
             "FLAVOR MAP", "FOODIE PICKS", "BITE MOMENT", "FEAST TIME", "OVEN LOVE"],
    "知识": ["KNOWLEDGE HUB", "READ WITH ME", "MIND GROWTH", "SMART STUDY", "THINK DEEP",
             "BETTER SELF", "LOGIC CORE", "HANDS-ON", "MODEL THINKING", "DAILY GROWTH"],
    "情感": ["HEALING TIME", "TAKE IT EASY", "BE KIND", "LOVE YOURSELF", "GENTLE NIGHT",
             "MIDNIGHT FM", "DEAR ME", "SUNRISE MIND", "KEEP GOING", "WORTH IT"],
    "vlog": ["DAY BY DAY", "WANDER NOTES", "LIFE CLIPS", "MORNING ROUTINE", "CITY WALK",
             "CAFE TIME", "ON THE ROAD", "LITTLE JOYS", "WEEKEND VIBE", "REAL LIFE"],
}
_BADGE = {  # 角标 x10
    "科技": ["AI·科技前沿", "未来已来", "智能时代", "科技洞察", "效率引擎",
             "数字世界", "硬核干货", "深度解读", "商业前沿", "新纪元"],
    "饮食": ["深夜食堂", "招牌硬菜", "街头烟火", "一口满足", "治愈美食",
             "家宴味道", "探店打卡", "舌尖诱惑", "宴席大餐", "匠心烘焙"],
    "知识": ["一本书看懂", "干货笔记", "认知觉醒", "高效学习", "商业思维",
             "自我提升", "底层逻辑", "实战教程", "思维模型", "成长手册"],
    "情感": ["别放弃", "慢慢来", "放过自己", "好好爱自己", "温柔以待",
             "深夜电台", "致自己", "向阳而生", "心有所向", "人间值得"],
    "vlog": ["日常记录", "边走边拍", "生活碎片", "探店vlog", "城市漫游",
             "清晨时光", "在路上", "小确幸", "周末慢生活", "真实日常"],
}
_SUB = {  # 副标题预设 x10（文字选项卡可改/可删）
    "科技": ["硬核干货", "行业前沿", "实操拆解", "趋势解读", "技术笔记",
             "智能洞察", "深度报告", "效率指南", "未来观察", "数字生活"],
    "饮食": ["地道风味", "美食手记", "探店实拍", "家常味道", "舌尖之旅",
             "治愈食光", "招牌推荐", "味觉指南", "宴席精选", "匠心之作"],
    "知识": ["认知升级", "思维模型", "干货笔记", "高效成长", "深度解读",
             "底层逻辑", "实战教程", "读书笔记", "商业思维", "自我进化"],
    "情感": ["温柔日常", "情绪疗愈", "自我和解", "深夜絮语", "向阳生长",
             "写给自己的话", "慢一点也没关系", "好好生活", "心之所向", "与世界和解"],
    "vlog": ["生活手账", "旅行碎片", "今日份快乐", "城市漫游记", "烟火日常",
             "咖啡时光", "在路上", "小城漫步", "周末慢调", "平凡小确幸"],
}

# 排版起点 y x10（标题顶位置微调；布局编号改用 L0~L9 十大版式，见 build_styles）
_LAYOUT = [0.155, 0.175, 0.165, 0.165, 0.155,
           0.175, 0.175, 0.165, 0.155, 0.160]
# 横屏 16:9 标题起点 y x10（标题区在顶部留白带内，y 更靠上）
_LAYOUT_H = [0.125, 0.140, 0.135, 0.135, 0.125,
             0.140, 0.140, 0.130, 0.125, 0.130]
# 版式编号 x10：0经典居中 1左下标题+底栏 2斜切色带 3错位双行 4卡片衬底
#              5上下装饰线 6描边双层 7右上角标+大字左对齐 8双层标题+色块副标题 9分栏顶栏
_LAYOUT_ID = list(range(10))
# 字体轮换 x10
_FONTS = ["msyhbd", "simhei", "msyhbd", "simkai", "simsun",
          "msyhbd", "simhei", "simkai", "msyhbd", "simhei"]
_FONTS_H = ["msyhbd", "simhei", "simhei", "msyhbd", "simkai",
            "msyhbd", "simsun", "simhei", "msyhbd", "simhei"]


def build_styles():
    styles = {}
    for cat in ("科技", "饮食", "知识", "情感", "vlog"):
        for n in range(1, 11):
            pal = _C[cat][n - 1]
            ty = _LAYOUT[n - 1]
            layout = _LAYOUT_ID[n - 1]
            styles[f"{cat}{n}"] = {
                "cat": cat, "font": _FONTS[n - 1], "size": 0.115 if cat != "知识" else 0.105,
                "color": pal[0], "stroke": [pal[1], 0.011],
                "shadow": [0.005, 0.008], "y": ty, "align": "center" if layout in (0, 2, 4, 5, 6, 8, 9) else "left",
                "max_chars": 9 if cat != "知识" else 10, "line_h": 0.132,
                "overlay": 95, "eng": [_ENG[cat][n - 1], 0.033, pal[1], ty + 0.115],
                "sub": [_SUB[cat][n - 1], "msyh", 0.048, pal[1]],
                "bar": [pal[1], 0.14, 0.010, ty - 0.055],
                "badge": [_BADGE[cat][n - 1], pal[1], 0.075],
                "layout": layout, "accent": pal[1], "num": f"{n:02d}",
            }
    # 横屏 16:9 40 套（h_ 前缀，标题字号/行距/遮罩系数按宽屏缩放）
    for cat in ("科技", "饮食", "知识", "情感", "vlog"):
        for n in range(1, 11):
            pal = _C[cat][n - 1]
            ty = _LAYOUT_H[n - 1]
            layout = _LAYOUT_ID[n - 1]
            styles[f"h_{cat}{n}"] = {
                "cat": cat, "font": _FONTS_H[n - 1],
                "size": 0.056 if cat != "知识" else 0.050,
                "color": pal[0], "stroke": [pal[1], 0.008],
                "shadow": [0.004, 0.006], "y": ty,
                "align": "center" if layout in (0, 2, 4, 5, 6, 8, 9) else "left",
                "max_chars": 17 if cat != "知识" else 19, "line_h": 0.105,
                "overlay": 105, "eng": [_ENG[cat][n - 1], 0.021, pal[1], ty + 0.090],
                "sub": [_SUB[cat][n - 1], "msyh", 0.034, pal[1]],
                "bar": [pal[1], 0.12, 0.008, ty - 0.042],
                "badge": [_BADGE[cat][n - 1], pal[1], 0.055],
                "layout": layout, "accent": pal[1], "num": f"{n:02d}",
            }
    return styles


STYLES = build_styles()


def get_style(template_id):
    return STYLES.get(template_id or "")


# ================= 渲染 =================
def _load_bg(src, w=1080, h=1440):
    """读底图：任意比例等比居中裁剪到 3:4"""
    img = Image.open(src).convert("RGB")
    sw, sh = img.size
    target = w / h
    if sw / sh > target:  # 太宽：裁左右
        nw = int(sh * target)
        x0 = (sw - nw) // 2
        img = img.crop((x0, 0, x0 + nw, sh))
    else:  # 太高：裁上下
        nh = int(sw / target)
        y0 = (sh - nh) // 2
        img = img.crop((0, y0, sw, y0 + nh))
    return img.resize((w, h), Image.LANCZOS)


def _top_overlay(img, alpha, ratio=0.40):
    """顶部渐变遮罩：alpha→0，保证标题区可读"""
    if alpha <= 0:
        return
    w, h = img.size
    ov = Image.new("L", (w, int(h * ratio)), 0)
    d = ImageDraw.Draw(ov)
    for yy in range(ov.size[1]):
        a = int(alpha * (1 - yy / ov.size[1]))
        if a > 0:
            d.line([(0, yy), (w, yy)], fill=a)
    img.paste((0, 0, 0), (0, 0), ov)


def _draw_eng(draw, text, size, color, y, w, font="arialbd", spacing=0.03, x_left=None, x_right=None):
    """英文小字：逐字符带间距；默认居中，可左对齐(x_left)/右对齐(x_right)"""
    f = _font(font, size)
    pad = int(size * spacing)
    total = sum(draw.textlength(ch, font=f) for ch in text) + pad * (len(text) - 1)
    if x_right is not None:
        x = x_right - total
    elif x_left is not None:
        x = x_left
    else:
        x = (w - total) // 2
    for ch in text:
        draw.text((x, y), ch, font=f, fill=color)
        x += draw.textlength(ch, font=f) + pad


def _draw_bar(draw, img, color, bw, bh, by, w, h, left=False):
    """发光渐变装饰条：半透明外晕 + 主体 + 亮芯渐变"""
    if left:
        x = int(w * 0.09)
    else:
        x = int(w * 0.43)
    x2 = x + int(w * bw)
    y2 = by + int(h * bh)
    c = _hex(color)
    core = tuple(min(255, c[k] + 120) for k in range(3))
    draw.rectangle([x - int(w * 0.010), by - int(h * 0.008), x2 + int(w * 0.010),
                    y2 + int(h * 0.008)], fill=(c[0], c[1], c[2], 90))
    draw.rectangle([x, by, x2, y2], fill=c)
    grad = _make_vgrad(w, h, [(0.0, core), (1.0, c)])
    m = _text_mask(img.size, lambda md: md.rectangle([x, by, x2, y2]))
    img.paste(grad, (0, 0), m)


def _hex(c):
    c = (c or "#FFFFFF").lstrip("#")
    try:
        return tuple(int(c[i:i + 2], 16) for i in (0, 2, 4))
    except Exception:
        return (255, 255, 255)


def _rgba(c, a=255):
    r, g, b = _hex(c)
    return (r, g, b, a)


def _stops_color(stops, r):
    """渐变 stops=[(y_ratio, rgb), ...] 按 r 插值取色"""
    for i in range(len(stops) - 1):
        r0, c0 = stops[i]
        r1, c1 = stops[i + 1]
        if r <= r1:
            t = 0.0 if r1 == r0 else (r - r0) / (r1 - r0)
            return tuple(int(c0[k] + (c1[k] - c0[k]) * t) for k in range(3))
    return stops[-1][1]


def _make_vgrad(w, h, stops):
    """整幅垂直渐变 RGB 图（逐行插值，用于文字/色带渐变填充）"""
    grad = Image.new("RGB", (w, h))
    d = ImageDraw.Draw(grad)
    for yy in range(h):
        d.line([(0, yy), (w, yy)], fill=_stops_color(stops, yy / max(1, h - 1)))
    return grad


def _text_mask(size, cb):
    """把 cb(md) 画的内容转成 L 灰度 mask（用于渐变填充 / 辉光）"""
    m = Image.new("L", size, 0)
    md = ImageDraw.Draw(m)
    cb(md)
    return m


def _title_enhanced(draw, img, x, y, text, font, st, w, h,
                    size_boost=0.0, stroke_boost=0.0, shadow_off=None, solid=False):
    """B 站级标题：底部辉光 + 硬阴影 + 描边 + 白→主题色渐变主体。
    img 须为 RGBA。返回 None（标题绘制在 img 上）。
    solid=True：主体直接使用主题色（用户自定义颜色时标题必须立即可见变色）。"""
    sw = int(w * (st["stroke"][1] + stroke_boost))
    if shadow_off is None:
        shadow_off = (int(w * st["shadow"][0]), int(w * st["shadow"][1]))
    shx, shy = shadow_off
    accent = tuple(_hex(st["accent"]))
    # 1 辉光（最底：accent 柔光）
    gm = _text_mask(img.size, lambda md: md.text((x, y), text, font=font, fill=255, stroke_width=sw))
    gl = Image.new("RGBA", img.size, (0, 0, 0, 0))
    gl.putalpha(gm)
    gl = gl.filter(ImageFilter.GaussianBlur(max(7, int(w * 0.012))))
    img.alpha_composite(gl)
    # 2 硬阴影
    draw.text((x + shx, y + shy), text, font=font, fill=(0, 0, 0))
    # 3 描边 + 内部底
    draw.text((x, y), text, font=font, fill=(0, 0, 0),
              stroke_width=sw, stroke_fill=tuple(_hex(st["stroke"][0])))
    # 4 渐变主体（白 → 白 → 主题色；solid 时整体用主题色系）
    if solid:
        light = (min(255, accent[0] + 130), min(255, accent[1] + 130), min(255, accent[2] + 130))
        stops = [(0.0, light), (0.45, accent), (1.0, accent)]
    else:
        stops = [(0.0, (255, 255, 255)), (0.5, (255, 255, 255)),
                 (0.62, (min(255, accent[0] + 110), min(255, accent[1] + 110), min(255, accent[2] + 110))),
                 (1.0, accent)]
    grad = _make_vgrad(img.size[0], img.size[1], stops)
    body = _text_mask(img.size, lambda md: md.text((x, y), text, font=font, fill=255))
    img.paste(grad, (0, 0), body)


def _tw(draw, text, font):
    b = draw.textbbox((0, 0), text, font=font)
    return b[2] - b[0]


def _fs(w, is_h, v):
    """附加装饰元素字号：横屏按高度比例收缩"""
    return int(w * v * (0.62 if is_h else 1.0))


def _draw_title_lines(draw, img, lines, st, w, h, font=None, x=None, y=None,
                      size_boost=0.0, stroke_boost=0.0, shadow_off=None,
                      fill=None, stroke_fill=None, block_color=None, block_round=0.02,
                      solid=False):
    """通用标题渲染（支持整行底色块）。B 站级：辉光+阴影+渐变主体。返回末行底部 y 像素值。"""
    line_h = int(h * st["line_h"])
    if y is None:
        y = int(h * st["y"])
    base_x = int(w * 0.08) if st["align"] == "left" else None
    fy = y
    for i, ln in enumerate(lines):
        f = font or _font(st["font"], int(w * (st["size"] + size_boost)))
        tw_px = _tw(draw, ln, f)
        if st["align"] == "center":
            xx = (w - tw_px) // 2
            if block_color:
                pad = int(w * 0.02)
                draw.rounded_rectangle([xx - pad, fy - int(h * 0.008), xx + tw_px + pad,
                                        fy + int(w * (st["size"] + size_boost)) + int(h * 0.008)],
                                       radius=int(w * block_round), fill=block_color)
        else:
            xx = x if x is not None else base_x
            if block_color:
                pad = int(w * 0.015)
                draw.rounded_rectangle([xx - pad, fy - int(h * 0.006), xx + tw_px + pad,
                                        fy + int(w * (st["size"] + size_boost)) + int(h * 0.006)],
                                       radius=int(w * block_round), fill=block_color)
        _title_enhanced(draw, img, xx, fy, ln, f, st, w, h,
                        size_boost=size_boost, stroke_boost=stroke_boost, shadow_off=shadow_off,
                        solid=solid)
        fy += line_h
    return fy - line_h  # 最后一行顶部


def _draw_badge(draw, text, color, by, w, font="msyhbd", right=False):
    """角标：left 左上 / right 右上。"""
    f = _font(font, int(w * 0.032))
    tw = draw.textlength(text, font=f)
    pad_x, pad_y = int(w * 0.018), int(w * 0.010)
    if right:
        x1 = int(w * 0.92) - int(tw) - pad_x * 2
    else:
        x1 = int(w * 0.075)
    box = [x1, by, x1 + int(tw) + pad_x * 2, by + int(w * 0.032) + pad_y * 2]
    draw.rounded_rectangle(box, radius=int(w * 0.012), fill=color)
    draw.text((box[0] + pad_x, box[1] + pad_y - int(w * 0.002)), text, font=f, fill=(255, 255, 255))


def _draw_sticker(draw, stk, w, h):
    """渲染贴纸：emoji/字符 + 浅阴影。stk: {char, x(0-1), y(0-1), size(相对宽), color, shadow}"""
    size_px = int(w * (stk.get("size") or 0.10))
    try:
        f = _font("emojifont", size_px)
    except Exception:
        f = _font("msyhbd", size_px)
    char = (stk.get("char") or "⭐")[:4]
    x = int(w * stk.get("x", 0.85))
    y = int(h * stk.get("y", 0.12))
    if stk.get("shadow"):
        draw.text((x + int(w * 0.004), y + int(w * 0.006)), char, font=f, fill=(0, 0, 0, 120))
    try:
        draw.text((x, y), char, font=f, fill=stk.get("color", (255, 255, 255)))
    except Exception:
        draw.text((x, y), char, font=f, fill=(255, 255, 255))


def _sticker_fill(stk):
    fill = stk.get("color", (255, 255, 255))
    if isinstance(fill, str):
        try:
            from PIL import ImageColor
            return ImageColor.getrgb(fill) + (255,)
        except Exception:
            return (255, 255, 255, 255)
    return fill


def _draw_sticker_any(img, draw, stk, w, h):
    """贴纸绘制入口：无旋转走原路径（逐字节等价），有旋转则临时图旋转后合成。"""
    try:
        rot = float(stk.get("rot") or 0.0)
    except Exception:
        rot = 0.0
    if abs(rot) < 1 or img is None:
        _draw_sticker(draw, stk, w, h)
        return
    size_px = int(w * (stk.get("size") or 0.10))
    try:
        f = _font("emojifont", size_px)
    except Exception:
        f = _font("msyhbd", size_px)
    char = (stk.get("char") or "⭐")[:4]
    x = int(w * stk.get("x", 0.85))
    y = int(h * stk.get("y", 0.12))
    try:
        bbox = draw.textbbox((0, 0), char, font=f)
        tw, th = max(1, bbox[2] - bbox[0]), max(1, bbox[3] - bbox[1])
    except Exception:
        tw = th = size_px
    pad = int(max(tw, th) * 0.4) + 8
    tmp = Image.new("RGBA", (tw + pad * 2, th + pad * 2), (0, 0, 0, 0))
    td = ImageDraw.Draw(tmp)
    ox, oy = pad - bbox[0], pad - bbox[1]
    if stk.get("shadow"):
        td.text((ox + 2, oy + 2), char, font=f, fill=(0, 0, 0, 120))
    try:
        td.text((ox, oy), char, font=f, fill=_sticker_fill(stk))
    except Exception:
        td.text((ox, oy), char, font=f, fill=(255, 255, 255, 255))
    rotated = tmp.rotate(-rot, resample=Image.BICUBIC, expand=True)
    ccx, ccy = x + tw / 2.0, y + th / 2.0
    img.alpha_composite(rotated, (int(ccx - rotated.width / 2.0), int(ccy - rotated.height / 2.0)))


def _vignette(img, strength=62):
    """中心柔光、四角轻微压暗（聚焦标题区）"""
    w, h = img.size
    cx, cy = w // 2, int(h * 0.40)
    rx, ry = int(w * 0.70), int(h * 0.60)
    mask = Image.new("L", (w, h), 0)
    md = ImageDraw.Draw(mask)
    md.ellipse([cx - rx, cy - ry, cx + rx, cy + ry], fill=255)
    mask = mask.filter(ImageFilter.GaussianBlur(int(w * 0.055)))
    inv = mask.point(lambda v: int((255 - v) * strength / 255))
    dark = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    dark.putalpha(inv)
    img.alpha_composite(dark)


def render_cover(src, title, out_path, template_id=None, subtitle=None, subtitle2=None,
                 stickers=None, size=(1080, 1440), text_opts=None):
    """渲染成品封面。template_id 以 h_ 开头 → 横屏 16:9（默认 1920×1080）。
    text_opts: 三层独立样式，每层 {font, size(相对宽), stroke(相对宽), color(#RRGGBB), bold}。
      结构一：{title:{...}, sub:{...}, sub2:{...}} —— 分别覆盖主标题/中文副标题/英文小字，缺省跟随模板；
      结构二（兼容旧）：单层 {font,size,...} —— 只覆盖主标题文字层。"""
    is_h = bool(template_id) and str(template_id).startswith("h_")
    if is_h and size == (1080, 1440):
        size = (1920, 1080)
    w, h = size
    img = _load_bg(src, w, h).convert("RGBA")
    st = get_style(template_id)
    # 三层 opts 解析（兼容旧单层结构）
    if isinstance(text_opts, dict) and any(k in text_opts for k in ("title", "sub", "sub2")):
        title_opts = text_opts.get("title") or {}
        sub_opts = text_opts.get("sub") or {}
        sub2_opts = text_opts.get("sub2") or {}
    else:
        title_opts = text_opts or {}
        sub_opts = {}
        sub2_opts = {}
    # 标题文字层覆盖（只影响标题，装饰/副标题保持模板默认）
    t_st = st
    if st is not None and title_opts:
        t_st = dict(st)
        if title_opts.get("font"):
            t_st["font"] = title_opts["font"]
        if title_opts.get("size") is not None:
            try:
                t_st["size"] = max(0.03, min(0.32, float(title_opts["size"])))
            except (TypeError, ValueError):
                pass
        if title_opts.get("stroke") is not None:
            try:
                t_st["stroke"] = (st["stroke"][0], max(0.0, min(0.06, float(title_opts["stroke"]))))
            except (TypeError, ValueError):
                pass
        if title_opts.get("color"):
            c = str(title_opts["color"]).strip()
            if c.startswith("#") and len(c) == 7:
                t_st["accent"] = c
        if title_opts.get("bold"):
            bm = {"msyh": "msyhbd", "simhei": "simhei", "simsun": "simsun", "simkai": "simkai"}
            t_st["font"] = bm.get(t_st.get("font") or "msyh", t_st.get("font") or "msyh")
    _top_overlay(img, st["overlay"] if st else 90, ratio=0.30 if is_h else 0.40)
    draw = ImageDraw.Draw(img)
    if st is None:
        f = _font("msyhbd", int(w * 0.08))
        draw.text((w // 2, int(h * 0.42)), (title or ""), font=f, fill=(255, 255, 255),
                  anchor="mm", stroke_width=int(w * 0.004), stroke_fill=(0, 0, 0))
        img.convert("RGB").save(out_path, "PNG")
        return out_path

    layout = st["layout"]
    accent = _hex(st["accent"])
    title = (title or "").strip()
    sub_text = (subtitle2 or "").strip()
    eng_text = (subtitle or "").strip() or st["eng"][0]
    # 标题按行切分
    lines = []
    if title:
        max_chars = st["max_chars"]
        cur = ""
        for ch in title:
            if len(cur) >= max_chars:
                lines.append(cur)
                cur = ch
            else:
                cur += ch
        if cur:
            lines.append(cur)
        lines = lines[:3]

    # ---------- 版式公共：角标（L9 分栏顶栏已含分类+序号，不再画角标） ----------
    if layout != 9:
        _draw_badge(draw, st["badge"][0], st["badge"][1], int(h * st["badge"][2]), w, right=(layout == 7))

    # ---------- 版式专用装饰 ----------
    if layout == 0:  # L0 经典居中：标题上发光渐变横条
        _draw_bar(draw, img, st["bar"][0], st["bar"][1], st["bar"][2], int(h * st["bar"][3]), w, h)
    if layout == 1:  # L1 左下标题 + 底部信息栏
        # 左竖条
        bx = int(w * 0.055)
        draw.rectangle([bx, int(h * (st["y"] + 0.005)), bx + int(w * 0.010),
                        int(h * (st["y"] + 0.005)) + int(h * 0.16)], fill=accent)
        # 底部信息栏
        by = int(h * 0.875)
        bh = int(h * 0.065)
        draw.rounded_rectangle([0, by, w, by + bh], radius=int(h * 0.012), fill=_rgba(st["accent"], 235))
        cf = _font("msyhbd", _fs(w, is_h, 0.032))
        draw.text((int(w * 0.05), by + (bh - cf.size) // 2 + int(h * 0.004)), st["cat"], font=cf, fill=(255, 255, 255))
        nf = _font("arialbd", _fs(w, is_h, 0.048))
        draw.text((w - int(w * 0.05) - _tw(draw, st["num"], nf), by + (bh - nf.size) // 2 + int(h * 0.004)),
                  st["num"], font=nf, fill=(255, 255, 255))
    elif layout == 2:  # L2 斜切色带（避开左上角标，起点下移）：半透明带 + 上缘高光
        y1 = int(h * st["y"]) - int(h * 0.020)
        y2 = int(h * st["y"]) + int(h * (st["line_h"] * max(1, len(lines)))) + int(h * 0.015)
        pts = [(int(w * 0.10), y1), (int(w * 0.94), y1), (int(w * 0.78), y2), (int(w * 0.16), y2)]
        draw.polygon(pts, fill=_rgba(st["accent"], 175))
        # 上缘高光斜线
        hi = tuple(min(255, _hex(st["accent"])[k] + 130) for k in range(3))
        draw.line([(int(w * 0.10), y1 + int(h * 0.006)), (int(w * 0.94), y1 + int(h * 0.006))],
                  fill=(hi[0], hi[1], hi[2], 150), width=max(2, int(w * 0.004)))
    elif layout == 3:  # L3 错位双行
        pass  # 块在标题渲染时处理
    elif layout == 4:  # L4 卡片衬底
        y_top = int(h * st["y"]) - int(h * 0.022)
        y_bot = y_top + int(h * (st["line_h"] * max(1, len(lines)))) + int(h * 0.040)
        draw.rounded_rectangle([int(w * 0.075), y_top, int(w * 0.925), y_bot],
                               radius=int(h * 0.020), fill=(0, 0, 0, 92))
    elif layout == 5:  # L5 上下装饰线：发光渐变线 + 端点光晕圆
        ly = int(h * st["y"]) - int(h * 0.045)
        lw = int(w * 0.20)
        lx = (w - lw) // 2
        c = _hex(st["accent"])
        core = tuple(min(255, c[k] + 120) for k in range(3))
        draw.rectangle([lx, ly, lx + lw, ly + int(h * 0.006)], fill=(c[0], c[1], c[2], 200))
        grad = _make_vgrad(w, h, [(0.0, core), (1.0, c)])
        m = _text_mask(img.size, lambda md: md.rectangle([lx, ly, lx + lw, ly + int(h * 0.006)]))
        img.paste(grad, (0, 0), m)
        for ex in (lx, lx + lw):
            r = int(w * 0.007)
            draw.ellipse([ex - r * 3, ly - r * 3, ex + r * 3, ly + r * 3], fill=(c[0], c[1], c[2], 110))
            draw.ellipse([ex - r, ly - r, ex + r, ly + r], fill=(core[0], core[1], core[2], 255))
    elif layout == 9:  # L9 分栏顶栏：深色渐变条 + 左侧主题色光带
        by = int(h * 0.040)
        bh = int(h * 0.078)
        draw.rounded_rectangle([0, by, w, by + bh], radius=int(h * 0.014), fill=(0, 0, 0, 118))
        c = _hex(st["accent"])
        draw.rounded_rectangle([0, by, int(w * 0.10), by + bh], radius=int(h * 0.014),
                               fill=(c[0], c[1], c[2], 210))
        cf = _font("msyhbd", _fs(w, is_h, 0.030))
        draw.text((int(w * 0.115), by + (bh - cf.size) // 2 + int(h * 0.004)), st["cat"], font=cf, fill=(255, 255, 255))
        nf = _font("arialbd", _fs(w, is_h, 0.042))
        draw.text((w - int(w * 0.05) - _tw(draw, st["num"], nf), by + (bh - nf.size) // 2 + int(h * 0.004)),
                  st["num"], font=nf, fill=(255, 255, 255))

    # ---------- 标题 ----------
    solid = bool(text_opts and text_opts.get("color"))
    last_top = int(h * st["y"])
    if lines:
        if layout == 3:  # 错位双行：首行居中，次行左缩进 + 色块；单行时首行整行垫色块
            block = _rgba(t_st["accent"], 232)
            f = _font(t_st["font"], int(w * t_st["size"]))
            line_h = int(h * st["line_h"])
            y = int(h * st["y"])
            for i, ln in enumerate(lines):
                tw_px = _tw(draw, ln, f)
                if i == 0 and len(lines) == 1:
                    pad = int(w * 0.02)
                    xx = (w - tw_px) // 2
                    draw.rounded_rectangle([xx - pad, y - int(h * 0.008),
                                            xx + tw_px + pad,
                                            y + int(w * t_st["size"]) + int(h * 0.008)],
                                           radius=int(w * 0.02), fill=block)
                    _title_enhanced(draw, img, xx, y, ln, f, t_st, w, h, solid=solid)
                elif i == 0:
                    xx = (w - tw_px) // 2
                    _draw_title_lines(draw, img, [ln], t_st, w, h, font=f, y=y + i * line_h, solid=solid)
                else:
                    xx = int(w * 0.16)
                    pad = int(w * 0.015)
                    draw.rounded_rectangle([xx - pad, y + i * line_h - int(h * 0.006),
                                            xx + tw_px + pad,
                                            y + i * line_h + int(w * t_st["size"]) + int(h * 0.006)],
                                           radius=int(w * 0.018), fill=block)
                    _title_enhanced(draw, img, xx, y + i * line_h, ln, f, t_st, w, h, solid=solid)
            last_top = y + (len(lines) - 1) * line_h
        elif layout == 6:  # 描边双层：加粗描边 + 深阴影
            last_top = _draw_title_lines(draw, img, lines, t_st, w, h, size_boost=0.018,
                                         stroke_boost=0.006, shadow_off=(int(w * 0.014), int(h * 0.018)),
                                         solid=solid)
        elif layout == 7:  # 右上角标 + 大字左对齐
            last_top = _draw_title_lines(draw, img, lines, t_st, w, h, size_boost=0.018, solid=solid)
        elif layout == 8:  # 双层标题
            last_top = _draw_title_lines(draw, img, lines, t_st, w, h, size_boost=0.010, solid=solid)
        elif layout == 2:  # 斜切带上的标题（居中）
            last_top = _draw_title_lines(draw, img, lines, t_st, w, h, solid=solid)
        else:
            last_top = _draw_title_lines(draw, img, lines, t_st, w, h, solid=solid)

    # ---------- 副标题 / 英文 ----------
    def _draw_sub_eng():
        _bm = {"msyh": "msyhbd", "simhei": "simhei", "simsun": "simsun",
               "simkai": "simkai", "arial": "arialbd", "arialbd": "arialbd"}
        # 中文副标题层样式覆盖（sub_opts）
        sf_name = st["sub"][1]
        sf_size = st["sub"][2]
        sub_fill = st["sub"][3]
        if sub_opts.get("font"):
            sf_name = str(sub_opts["font"])
        if sub_opts.get("size") is not None:
            try:
                sf_size = max(0.02, min(0.10, float(sub_opts["size"])))
            except (TypeError, ValueError):
                pass
        if sub_opts.get("color"):
            c = str(sub_opts["color"]).strip()
            if c.startswith("#") and len(c) == 7:
                sub_fill = c
        if sub_opts.get("bold"):
            sf_name = _bm.get(sf_name, sf_name)
        # 英文小字层样式覆盖（sub2_opts）
        eng_size = st["eng"][1]
        eng_fill = _hex(st["eng"][2])
        eng_font = "arialbd"
        if sub2_opts.get("font"):
            eng_font = str(sub2_opts["font"])
        if sub2_opts.get("size") is not None:
            try:
                eng_size = max(0.015, min(0.08, float(sub2_opts["size"])))
            except (TypeError, ValueError):
                pass
        if sub2_opts.get("color"):
            c = str(sub2_opts["color"]).strip()
            if c.startswith("#") and len(c) == 7:
                eng_fill = _hex(c)
        if sub2_opts.get("bold"):
            eng_font = _bm.get(eng_font, eng_font)
        if sub_text:
            sf = _font(sf_name, int(w * sf_size))
            sw_t = _tw(draw, sub_text, sf)
            sy = last_top + int(h * st["line_h"]) + int(h * 0.010)
            sub_stroke_w = int(w * (sub_opts.get("stroke", 0.004) if sub_opts.get("stroke") is not None else 0.004))
            if layout in (1, 7):
                sx = int(w * 0.10)
                eng_y = sy + int(w * sf_size) + int(h * 0.012)
                draw.text((sx, sy), sub_text, font=sf, fill=sub_fill, stroke_width=sub_stroke_w,
                          stroke_fill=(0, 0, 0) if sub_fill != "#FFFFFF" else (255, 255, 255))
                if layout == 1:
                    ey = int(h * 0.78)
                    _draw_eng(draw, eng_text, _fs(w, is_h, 0.030), eng_fill, ey, w, font=eng_font, x_right=w - int(w * 0.06))
                else:
                    _draw_eng(draw, eng_text, int(w * eng_size), eng_fill, eng_y, w, font=eng_font, x_left=int(w * 0.10))
                return
            if layout == 8:
                pad_x, pad_y = int(w * 0.030), int(h * 0.012)
                box = [(w - sw_t) // 2 - pad_x, sy - pad_y, (w - sw_t) // 2 + sw_t + pad_x,
                       sy + int(w * sf_size) + pad_y]
                draw.rounded_rectangle(box, radius=int(h * 0.014), fill=_rgba(st["accent"], 230))
                draw.text(((w - sw_t) // 2, sy), sub_text, font=sf, fill=(255, 255, 255))
                _draw_eng(draw, eng_text, _fs(w, is_h, 0.028), eng_fill, int(h * 0.78), w, font=eng_font, x_right=w - int(w * 0.06))
                return
            if layout == 6:
                pad_x, pad_y = int(w * 0.030), int(h * 0.012)
                box = [(w - sw_t) // 2 - pad_x, sy - pad_y, (w - sw_t) // 2 + sw_t + pad_x,
                       sy + int(w * sf_size) + pad_y]
                draw.rounded_rectangle(box, radius=int(h * 0.014), fill=_rgba(st["accent"], 230))
                draw.text(((w - sw_t) // 2, sy), sub_text, font=sf, fill=(255, 255, 255))
                _draw_eng(draw, eng_text, int(w * eng_size), eng_fill,
                          sy + int(w * sf_size) + int(h * 0.012), w, font=eng_font)
                return
            sx = (w - sw_t) // 2 if st["align"] == "center" else int(w * 0.10)
            draw.text((sx, sy), sub_text, font=sf, fill=sub_fill, stroke_width=sub_stroke_w,
                      stroke_fill=(0, 0, 0) if sub_fill != "#FFFFFF" else (255, 255, 255))
            eng_y = sy + int(w * sf_size) + int(h * 0.012)
        else:
            eng_y = int(h * (st["y"] + max(1, len(lines)) * st["line_h"] + 0.02)) if title else int(h * st["eng"][3])
        if layout == 5 and not sub_text:
            eng_y = last_top + int(h * st["line_h"]) + int(h * 0.030)
        _draw_eng(draw, eng_text, int(w * eng_size), eng_fill, eng_y, w, font=eng_font)

    _draw_sub_eng()

    # 贴纸（叠加在画面角落）
    for stk in (stickers or []):
        _draw_sticker_any(img, draw, stk, w, h)
    _vignette(img)
    img.convert("RGB").save(out_path, "PNG")
    return out_path


def style_summary():
    return {k: {"cat": v["cat"], "font": v["font"], "title": v["badge"][0]}
            for k, v in STYLES.items()}
