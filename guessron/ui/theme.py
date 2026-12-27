"""界面配色、字体与背景图生成。"""
from __future__ import annotations

from functools import lru_cache

from PIL import Image, ImageDraw, ImageFilter

# 配色：深绿牌桌、象牙牌面、暖金点缀。
BG = "#07120f"
WOOD = "#2a1a11"
WOOD_LIGHT = "#5d3b23"
FELT = "#0e352a"
FELT_LIGHT = "#194c3b"
PANEL = "#0b211b"
PANEL_LIGHT = "#112c24"
PANEL_LINE = "#2c5747"
GOLD = "#c8a15a"
GOLD_SOFT = "#8d7544"
GOLD_BRIGHT = "#e5c27d"
IVORY = "#f2ead8"
TEXT = "#e9e3d3"
MUTED = "#9aafa3"
FAINT = "#6f8579"
RED = "#a83a2f"
RED_BRIGHT = "#d96a5a"
GREEN = "#4d9b74"
BLUE = "#4a7fa6"
BLUE_SOFT = "#7ea6c2"
BLACK_INK = "#1b1a17"

FONT_SANS = "Noto Sans SC"
FONT_SERIF = "Noto Serif SC"


def font(size: int, *, serif: bool = False, bold: bool = False) -> tuple:
    """返回像素字号字体，避免 Windows 150% 缩放时字号随 DPI 放大。

    设计稿按 96 DPI 的 point 尺寸书写，这里换算为像素（×4/3），
    再用负数字号让 Tk 按像素解释。
    """
    family = FONT_SERIF if serif else FONT_SANS
    px = max(7, int(round(size * 4 / 3)))
    return (family, -px, "bold") if bold else (family, -px)


@lru_cache(maxsize=4)
def make_background(width: int, height: int) -> Image.Image:
    """生成牌桌背景（按窗口尺寸缓存）。"""
    width = max(640, int(width))
    height = max(480, int(height))

    base = Image.new("RGBA", (width, height), BG)
    draw = ImageDraw.Draw(base)

    # 外框木纹
    draw.rounded_rectangle(
        (6, 6, width - 6, height - 6),
        radius=24,
        fill=WOOD,
        outline=WOOD_LIGHT,
        width=3,
    )
    # 内层牌桌
    felt_top = 26
    draw.rounded_rectangle(
        (22, felt_top, width - 22, height - 22),
        radius=20,
        fill=FELT,
        outline=GOLD_SOFT,
        width=2,
    )
    draw.rounded_rectangle(
        (29, felt_top + 7, width - 29, height - 29),
        radius=16,
        outline="#24503f",
        width=1,
    )

    # 中央柔光
    light = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    ld = ImageDraw.Draw(light)
    ld.ellipse(
        (width * 0.10, height * 0.02, width * 0.90, height * 0.82),
        fill=(68, 154, 116, 60),
    )
    light = light.filter(ImageFilter.GaussianBlur(radius=80))
    base = Image.alpha_composite(base, light)

    # 底部稍暗，增强层次
    dark = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    dd = ImageDraw.Draw(dark)
    dd.rectangle((0, int(height * 0.58), width, height), fill=(0, 0, 0, 78))
    dark = dark.filter(ImageFilter.GaussianBlur(radius=100))
    base = Image.alpha_composite(base, dark)

    return base.convert("RGB")
