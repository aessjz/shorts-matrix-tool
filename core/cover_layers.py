# -*- coding: utf-8 -*-
"""分层封面模板渲染：底图 + 文字层 / 标签层 / 形状层 / 贴纸层。

坐标与前端一致：
- x, y, w, h 都是相对画布的 0~1；
- size / padding / radius / stroke 相对画布宽度；
- 文字层支持多行、左/中/右对齐、自动按 max_w 换行；
- 图层数组顺序 = 从下到上。
"""
from __future__ import annotations

import os
import re
from typing import Any, Dict, List, Optional, Tuple

from PIL import Image, ImageDraw, ImageFont, ImageEnhance

FONT_DIR = r"C:\Windows\Fonts"
FONT_FILES = {
    "msyh": "msyh.ttc",
    "msyhbd": "msyhbd.ttc",
    "simhei": "simhei.ttf",
    "simsun": "simsun.ttc",
    "simkai": "simkai.ttf",
    "arialbd": "arialbd.ttf",
    "emojifont": "seguiemj.ttf",
}
_FONT_CACHE: Dict[Tuple[str, int], ImageFont.FreeTypeFont] = {}


def _font(key: str, px: int) -> ImageFont.FreeTypeFont:
    px = max(8, int(px))
    k = (key if key in FONT_FILES else "msyh", px)
    if k in _FONT_CACHE:
        return _FONT_CACHE[k]
    path = os.path.join(FONT_DIR, FONT_FILES.get(k[0], "msyh.ttc"))
    if not os.path.exists(path):
        path = os.path.join(FONT_DIR, "msyh.ttc")
    try:
        f = ImageFont.truetype(path, px)
    except Exception:
        f = ImageFont.load_default()
    _FONT_CACHE[k] = f
    return f


def _rgba(color: str, opacity: Optional[float] = None) -> Tuple[int, int, int, int]:
    s = str(color or "#FFFFFF").strip()
    if s.startswith("#"):
        s = s[1:]
    if len(s) == 3:
        s = "".join(c * 2 for c in s)
    if len(s) == 8:
        a = int(s[6:8], 16)
        s = s[:6]
    else:
        a = 255
    try:
        r, g, b = int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16)
    except Exception:
        r, g, b = 255, 255, 255
    if opacity is not None:
        try:
            a = int(a * max(0.0, min(1.0, float(opacity))))
        except Exception:
            pass
    return (r, g, b, a)


def _fit_cover(src: Image.Image, w: int, h: int) -> Image.Image:
    sw, sh = src.size
    scale = max(w / max(1, sw), h / max(1, sh))
    nw, nh = int(round(sw * scale)), int(round(sh * scale))
    im = src.resize((nw, nh), Image.LANCZOS)
    left = max(0, (nw - w) // 2)
    top = max(0, (nh - h) // 2)
    return im.crop((left, top, left + w, top + h))


def _apply_bg_opts(im: Image.Image, w: int, h: int, opts: Optional[Dict[str, Any]]) -> Image.Image:
    """底图调整：缩放（1~2，避免露黑边）、水平/垂直偏移（画布宽高的 -0.5~0.5）、亮度（0.3~1.4）。"""
    if not isinstance(opts, dict):
        return im
    try:
        zoom = max(1.0, min(2.0, float(opts.get("zoom") or 1)))
    except Exception:
        zoom = 1.0
    try:
        ox = max(-0.5, min(0.5, float(opts.get("x") or 0)))
        oy = max(-0.5, min(0.5, float(opts.get("y") or 0)))
    except Exception:
        ox, oy = 0.0, 0.0
    try:
        bright = max(0.3, min(1.4, float(opts.get("brightness") or 1)))
    except Exception:
        bright = 1.0
    if zoom != 1.0:
        nw, nh = max(w, int(round(w * zoom))), max(h, int(round(h * zoom)))
        big = im.resize((nw, nh), Image.LANCZOS)
        left = int(round((nw - w) / 2 + ox * w))
        top = int(round((nh - h) / 2 + oy * h))
        left = max(0, min(nw - w, left))
        top = max(0, min(nh - h, top))
        im = big.crop((left, top, left + w, top + h))
    elif ox or oy:
        # 未缩放时偏移用安全边裁剪（先放大 1.2 倍再平移，避免直接露出底色）
        nw, nh = int(w * 1.2), int(h * 1.2)
        big = im.resize((nw, nh), Image.LANCZOS)
        left = int(round((nw - w) / 2 + ox * w))
        top = int(round((nh - h) / 2 + oy * h))
        left = max(0, min(nw - w, left))
        top = max(0, min(nh - h, top))
        im = big.crop((left, top, left + w, top + h))
    if bright != 1.0:
        im = ImageEnhance.Brightness(im).enhance(bright)
    return im


def _text_width(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.FreeTypeFont, stroke: int = 0) -> int:
    try:
        box = draw.textbbox((0, 0), text, font=font, stroke_width=max(0, stroke))
        return max(0, box[2] - box[0])
    except Exception:
        return max(0, int(draw.textlength(text, font=font)))


def _wrap(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.FreeTypeFont, max_px: int, stroke: int = 0) -> List[str]:
    """按像素宽度折行；优先保留原有换行，CJK 逐字、英文按单词。"""
    max_px = max(20, int(max_px))
    out: List[str] = []
    for raw in str(text or "").split("\n"):
        if not raw:
            out.append("")
            continue
        line = ""
        for token in re.findall(r"[A-Za-z0-9_\-]+|[\u4e00-\u9fff]|[\s]|.", raw):
            cand = line + token
            if line and _text_width(draw, cand, font, stroke) > max_px:
                out.append(line.rstrip())
                line = token.lstrip() if token.isspace() else token
            else:
                line = cand
        if line:
            out.append(line.rstrip())
    return out or [""]


def _draw_text_layer(draw: ImageDraw.ImageDraw, layer: Dict[str, Any], W: int, H: int, img: Image.Image | None = None) -> None:
    text = str(layer.get("text") or "")
    if not text:
        return
    size = float(layer.get("size") or 0.06)
    sc = max(0.5, min(2.0, float(layer.get("scale") or 1)))
    px = max(8, int(round(size * W * sc)))
    font_key = str(layer.get("font") or "")
    if layer.get("bold") and font_key not in ("simhei", "msyhbd", "arialbd"):
        font_key = "msyhbd"
    font = _font(font_key or "msyh", px)
    color = _rgba(layer.get("color") or "#FFFFFF", layer.get("opacity"))
    stroke = max(0, int(round(float(layer.get("stroke") or 0) * W * sc)))
    stroke_color = _rgba(layer.get("stroke_color") or "#000000")
    align = str(layer.get("align") or "left").lower()
    x = float(layer.get("x") or 0) * W
    y = float(layer.get("y") or 0) * H
    max_w = float(layer.get("max_w") or 0)
    lines = _wrap(draw, text, font, max_w * W, stroke) if max_w > 0 else text.split("\n")
    line_step = px * float(layer.get("line_h") or 1.18)
    xscale = float(layer.get("xscale") or 1)
    try:
        rot = float(layer.get("rot") or 0.0)
    except Exception:
        rot = 0.0
    if img is not None and abs(rot) >= 1:
        # 旋转：整块文字画到临时透明图 → 旋转 → 按中心合成回原图
        tw = max([_text_width(draw, ln, font) for ln in lines] or [px])
        th = line_step * max(1, len(lines))
        pad = max(4, stroke + 4)
        tmp = Image.new("RGBA", (int(tw) + pad * 2, int(th) + pad * 2), (0, 0, 0, 0))
        td = ImageDraw.Draw(tmp)
        for i, ln in enumerate(lines):
            if align == "center":
                ax, anchor = pad + tw / 2, "ma"
            elif align == "right":
                ax, anchor = pad + tw, "ra"
            else:
                ax, anchor = pad, "la"
            td.text((ax, pad + i * line_step), ln, font=font, fill=color,
                    stroke_width=stroke, stroke_fill=stroke_color, anchor=anchor)
        rotimg = tmp.rotate(-rot, resample=Image.BICUBIC, expand=True)
        left = x - (tw / 2 if align == "center" else tw if align == "right" else 0)
        cxp, cyp = left + tw / 2, y + th / 2
        img.alpha_composite(rotimg, (int(cxp - rotimg.width / 2), int(cyp - rotimg.height / 2)))
        return
    if img is not None and abs(xscale - 1) > 0.01 and len(lines) == 1:
        line = lines[0]
        bbox = font.getbbox(line, stroke_width=stroke)
        tw = max(1, bbox[2] - bbox[0])
        th = max(1, bbox[3] - bbox[1])
        pad = max(2, stroke + 2)
        tmp = Image.new("RGBA", (tw + pad * 2, th + pad * 2), (0, 0, 0, 0))
        td = ImageDraw.Draw(tmp)
        td.text((pad - bbox[0], pad - bbox[1]), line, font=font, fill=color,
                stroke_width=stroke, stroke_fill=stroke_color)
        nw = max(1, int(round(tmp.width * xscale)))
        tmp = tmp.resize((nw, tmp.height), Image.LANCZOS)
        if align == "center":
            dx = x - nw / 2
        elif align == "right":
            dx = x - nw
        else:
            dx = x
        dy = y - pad + bbox[1]
        img.paste(tmp, (int(round(dx)), int(round(dy))), tmp)
        return
    anchor_x = "la"
    if align == "center":
        anchor_x = "ma"
    elif align == "right":
        anchor_x = "ra"
    for i, line in enumerate(lines):
        draw.text((x, y + i * line_step), line, font=font, fill=color,
                  stroke_width=stroke, stroke_fill=stroke_color, anchor=anchor_x)


def _draw_tag_layer(draw: ImageDraw.ImageDraw, layer: Dict[str, Any], W: int, H: int) -> None:
    text = str(layer.get("text") or "")
    if not text:
        return
    size = float(layer.get("size") or 0.035)
    sc = max(0.5, min(2.0, float(layer.get("scale") or 1)))
    px = max(8, int(round(size * W * sc)))
    font = _font("msyhbd" if layer.get("bold", True) else "msyh", px)
    pad = max(2, int(round(float(layer.get("padding") or 0.015) * W * sc)))
    radius = max(0, int(round(float(layer.get("radius") or 0.012) * W * sc)))
    stroke = max(0, int(round(float(layer.get("border_width") or 0.0015) * W * sc)))
    x = float(layer.get("x") or 0) * W
    y = float(layer.get("y") or 0) * H
    tw = _text_width(draw, text, font)
    try:
        th = font.getbbox("国")[3] - font.getbbox("国")[1]
    except Exception:
        th = px
    bw, bh = tw + pad * 2, th + pad * 2
    fill = _rgba(layer.get("bg") or "#FFFFFF", layer.get("opacity"))
    border = _rgba(layer.get("border") or "#FFFFFF")
    if fill[3] > 0 or (layer.get("border") and stroke > 0):
        draw.rounded_rectangle([x, y, x + bw, y + bh], radius=radius,
                               fill=fill if fill[3] > 0 else None,
                               outline=border if stroke > 0 else None, width=stroke)
    draw.text((x + pad, y + pad - 1), text, font=font,
              fill=_rgba(layer.get("color") or "#111111"), anchor="la")


def _draw_shape_layer(draw: ImageDraw.ImageDraw, layer: Dict[str, Any], W: int, H: int) -> None:
    shape = str(layer.get("shape") or "rect").lower()
    sc = max(0.5, min(2.0, float(layer.get("scale") or 1)))
    x = float(layer.get("x") or 0) * W
    y = float(layer.get("y") or 0) * H
    w = float(layer.get("w") or 0) * W * sc
    h = float(layer.get("h") or 0) * H * sc
    fill = _rgba(layer.get("fill") or layer.get("color") or "#FFFFFF", layer.get("opacity"))
    radius = max(0, int(round(float(layer.get("radius") or 0) * W * sc)))
    if shape == "line":
        h = max(1, h)
        draw.rounded_rectangle([x, y, x + w, y + h], radius=max(1, h // 2), fill=fill)
    elif shape == "rect":
        draw.rounded_rectangle([x, y, x + w, y + h], radius=radius, fill=fill)
    elif shape == "ellipse":
        draw.ellipse([x, y, x + w, y + h], fill=fill)
    elif shape == "triangle":
        draw.polygon([(x, y + h), (x + w / 2, y), (x + w, y + h)], fill=fill)


def _draw_sticker_layer(draw: ImageDraw.ImageDraw, layer: Dict[str, Any], W: int, H: int,
                        img: Optional[Image.Image] = None) -> None:
    ch = str(layer.get("text") or layer.get("char") or "")
    if not ch:
        return
    sc = max(0.5, min(2.0, float(layer.get("scale") or 1)))
    px = max(12, int(round(float(layer.get("size") or 0.08) * W * sc)))
    font = _font("emojifont", px)
    x = float(layer.get("x") or 0) * W
    y = float(layer.get("y") or 0) * H
    try:
        rot = float(layer.get("rot") or 0.0)
    except Exception:
        rot = 0.0
    if img is not None and abs(rot) >= 1:
        try:
            bbox = draw.textbbox((0, 0), ch, font=font)
            tw, th = max(1, bbox[2] - bbox[0]), max(1, bbox[3] - bbox[1])
        except Exception:
            tw = th = px
        pad = int(max(tw, th) * 0.35) + 6
        tmp = Image.new("RGBA", (tw + pad * 2, th + pad * 2), (0, 0, 0, 0))
        td = ImageDraw.Draw(tmp)
        ox, oy = pad - bbox[0], pad - bbox[1]
        try:
            td.text((ox, oy), ch, font=font, embedded_color=True)
        except Exception:
            td.text((ox, oy), ch, font=font, fill=_rgba(layer.get("color") or "#FFFFFF"))
        rotimg = tmp.rotate(-rot, resample=Image.BICUBIC, expand=True)
        img.alpha_composite(rotimg, (int(x + tw / 2 - rotimg.width / 2), int(y + th / 2 - rotimg.height / 2)))
        return
    try:
        draw.text((x, y), ch, font=font, embedded_color=True, anchor="la")
    except Exception:
        draw.text((x, y), ch, font=font, fill=_rgba(layer.get("color") or "#FFFFFF"), anchor="la")


def render_cover_layers(src_image: str, out_path: str, layers: List[Dict[str, Any]],
                        ratio: str = "9:16", size: Optional[Tuple[int, int]] = None,
                        bg_opts: Optional[Dict[str, Any]] = None) -> str:
    """渲染分层封面。size 优先级最高，其次 ratio。"""
    if size is None:
        if str(ratio) == "16:9":
            W, H = 1920, 1080
        elif str(ratio) == "1:1":
            W, H = 1080, 1080
        else:
            W, H = 1080, 1920
    else:
        W, H = int(size[0]), int(size[1])
    src = Image.open(src_image).convert("RGB")
    bg = _apply_bg_opts(_fit_cover(src, W, H), W, H, bg_opts).convert("RGBA")
    overlay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    for layer in (layers or []):
        if not isinstance(layer, dict) or layer.get("visible") is False:
            continue
        typ = str(layer.get("type") or "text").lower()
        if typ in ("text", "title"):
            _draw_text_layer(draw, layer, W, H, overlay)
        elif typ in ("tag", "label"):
            _draw_tag_layer(draw, layer, W, H)
        elif typ in ("shape", "rect", "line"):
            _draw_shape_layer(draw, layer, W, H)
        elif typ in ("sticker", "emoji"):
            _draw_sticker_layer(draw, layer, W, H, overlay)
    out = Image.alpha_composite(bg, overlay).convert("RGB")
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    out.save(out_path, "PNG")
    return out_path
