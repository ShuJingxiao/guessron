"""用 Pillow 绘制麻将牌面并缓存为 Tk 图像。"""
from __future__ import annotations

import os
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps
import tkinter as tk
from PIL import ImageTk

# 雀魂样式牌面位于 800x516 的 10x4 精灵表里，每格 80x129。
SHEET_CELL_W = 80
SHEET_CELL_H = 129
TOP_BEVEL_H = 11
TILE_ASPECT = SHEET_CELL_H / SHEET_CELL_W

from ..tiles import EAST, HAKU, HATSU, CHUN


_FONT_CANDIDATES = (
    r"C:\Windows\Fonts\NotoSerifSC-VF.ttf",
    r"C:\Windows\Fonts\simsun.ttc",
    r"C:\Windows\Fonts\msyh.ttc",
)
_ZH_NUMERALS = "一二三四五六七八九"
_RED = "#a52f28"
_INK = "#1d1b17"
_BLUE = "#1f4d78"
_GREEN = "#2f6b4c"
_GOLD = "#b99655"
_IVORY = "#f4eedc"
_IVORY_EDGE = "#d9d0ba"

# (x, y) 归一化坐标，适用于筒/索。
_PIP_LAYOUT: dict[int, list[tuple[float, float]]] = {
    1: [(0.5, 0.5)],
    2: [(0.5, 0.32), (0.5, 0.68)],
    3: [(0.30, 0.29), (0.50, 0.50), (0.70, 0.71)],
    4: [(0.33, 0.32), (0.67, 0.32), (0.33, 0.68), (0.67, 0.68)],
    5: [(0.32, 0.31), (0.68, 0.31), (0.50, 0.50), (0.32, 0.69), (0.68, 0.69)],
    6: [(0.33, 0.24), (0.67, 0.24), (0.33, 0.50), (0.67, 0.50), (0.33, 0.76), (0.67, 0.76)],
    7: [(0.25, 0.25), (0.50, 0.25), (0.75, 0.25), (0.25, 0.50), (0.50, 0.50), (0.75, 0.50), (0.50, 0.75)],
    8: [(0.35, 0.20), (0.65, 0.20), (0.35, 0.40), (0.65, 0.40), (0.35, 0.60), (0.65, 0.60), (0.35, 0.80), (0.65, 0.80)],
    9: [(0.27, 0.24), (0.50, 0.24), (0.73, 0.24), (0.27, 0.50), (0.50, 0.50), (0.73, 0.50), (0.27, 0.76), (0.50, 0.76), (0.73, 0.76)],
}


def _font_path() -> str:
    for path in _FONT_CANDIDATES:
        if os.path.exists(path):
            return path
    return _FONT_CANDIDATES[-1]


class TileImageCache:
    """牌面 / 牌背的 ImageTk 缓存。"""

    def __init__(self, master: tk.Misc) -> None:
        self.master = master
        self._cache: dict[tuple, ImageTk.PhotoImage] = {}
        self._fonts: dict[int, ImageFont.FreeTypeFont] = {}
        self._font_path = _font_path()

        # 优先使用雀魂样式公开牌面；素材缺失时回退到 Pillow 自绘。
        self._sheet: Image.Image | None = None
        self._back_image: Image.Image | None = None
        asset_dir = Path(__file__).resolve().parent / "assets" / "majsoul"
        try:
            sheet = Image.open(asset_dir / "mjui.png").convert("RGBA")
            back = Image.open(asset_dir / "b.png").convert("RGBA")
            if sheet.width >= SHEET_CELL_W * 10 and sheet.height >= SHEET_CELL_H * 4:
                self._sheet = sheet
                self._back_image = back
        except Exception:
            self._sheet = None
            self._back_image = None

    def _font(self, size: int) -> ImageFont.FreeTypeFont:
        if size not in self._fonts:
            self._fonts[size] = ImageFont.truetype(self._font_path, size)
        return self._fonts[size]

    # ------------------------------------------------------------------
    # 对外接口
    # ------------------------------------------------------------------

    def face(self, tile: int, width: int, height: int) -> ImageTk.PhotoImage:
        width = max(12, int(width))
        height = max(16, int(height))
        key = ("face", tile, width, height)
        if key not in self._cache:
            if self._sheet is not None:
                image = self._asset_face(tile, width, height)
            else:
                image = self._render_face(tile, width, height)
            self._cache[key] = ImageTk.PhotoImage(image, master=self.master)
        return self._cache[key]

    def face_gray(self, tile: int, width: int, height: int) -> ImageTk.PhotoImage:
        """已猜过的牌：保留牌面但去色、降透明度。"""
        width = max(12, int(width))
        height = max(16, int(height))
        key = ("face_gray", tile, width, height)
        if key not in self._cache:
            if self._sheet is not None:
                row, col = self._tile_cell(tile)
                x0 = col * SHEET_CELL_W
                y0 = row * SHEET_CELL_H
                cell = self._sheet.crop(
                    (x0, y0, x0 + SHEET_CELL_W, y0 + SHEET_CELL_H)
                )
                gray = ImageOps.grayscale(cell.convert("RGB")).convert("RGBA")
                alpha = cell.getchannel("A").point(lambda value: int(value * 0.55))
                gray.putalpha(alpha)
                image = gray.resize((width, height), Image.Resampling.LANCZOS)
            else:
                upright = self._render_face(tile, width, height)
                gray = ImageOps.grayscale(upright.convert("RGB")).convert("RGBA")
                alpha = upright.getchannel("A").point(
                    lambda value: int(value * 0.55)
                )
                gray.putalpha(alpha)
                image = gray
            self._cache[key] = ImageTk.PhotoImage(image, master=self.master)
        return self._cache[key]

    def face_rotated(
        self, tile: int, width: int, height: int, *, left: bool = False
    ) -> ImageTk.PhotoImage:
        """返回旋转 90° 的牌面；left=True 时逆时针旋转，立体边仍留在上边。"""
        width = max(16, int(width))
        height = max(12, int(height))
        key = ("face_rot", tile, width, height, left)
        if key not in self._cache:
            angle = 90 if left else -90
            if self._sheet is not None:
                row, col = self._tile_cell(tile)
                x0 = col * SHEET_CELL_W
                y0 = row * SHEET_CELL_H
                cell = self._sheet.crop(
                    (x0, y0, x0 + SHEET_CELL_W, y0 + SHEET_CELL_H)
                )
                if left:
                    # 只旋转牌面；把原来的上侧立体边拆出来放在横牌顶部。
                    bevel_h = max(2, int(round(height * TOP_BEVEL_H / SHEET_CELL_W)))
                    body = cell.crop(
                        (0, TOP_BEVEL_H, SHEET_CELL_W, SHEET_CELL_H)
                    ).rotate(angle, expand=True).resize(
                        (width, height - bevel_h), Image.Resampling.LANCZOS
                    )
                    bevel = cell.crop(
                        (0, 0, SHEET_CELL_W, TOP_BEVEL_H)
                    ).resize((width, bevel_h), Image.Resampling.LANCZOS)
                    image = Image.new("RGBA", (width, height), (0, 0, 0, 0))
                    image.paste(body, (0, bevel_h), body)
                    image.paste(bevel, (0, 0), bevel)
                else:
                    image = cell.rotate(angle, expand=True).resize(
                        (width, height), Image.Resampling.LANCZOS
                    )
            else:
                upright = self._render_face(tile, height, width)
                image = upright.rotate(angle, expand=True).resize(
                    (width, height), Image.Resampling.LANCZOS
                )
            self._cache[key] = ImageTk.PhotoImage(image, master=self.master)
        return self._cache[key]

    def back(self, width: int, height: int) -> ImageTk.PhotoImage:
        width = max(12, int(width))
        height = max(16, int(height))
        key = ("back", width, height)
        if key not in self._cache:
            if self._back_image is not None:
                image = self._back_image.resize(
                    (width, height), Image.Resampling.LANCZOS
                )
            else:
                image = self._render_back(width, height)
            self._cache[key] = ImageTk.PhotoImage(image, master=self.master)
        return self._cache[key]

    @staticmethod
    def _tile_cell(tile: int) -> tuple[int, int]:
        """返回 (行, 列)。精灵表行顺序：索、万、筒、字。"""
        if 0 <= tile < 9:
            return 1, tile          # 万
        if tile < 18:
            return 2, tile - 9      # 筒
        if tile < 27:
            return 0, tile - 18     # 索
        return 3, tile - 27         # 字牌

    def _asset_face(self, tile: int, width: int, height: int) -> Image.Image:
        row, col = self._tile_cell(tile)
        x0 = col * SHEET_CELL_W
        y0 = row * SHEET_CELL_H
        cell = self._sheet.crop(
            (x0, y0, x0 + SHEET_CELL_W, y0 + SHEET_CELL_H)
        )
        return cell.resize((width, height), Image.Resampling.LANCZOS)

    # ------------------------------------------------------------------
    # 绘制
    # ------------------------------------------------------------------

    def _render_face(self, tile: int, width: int, height: int) -> Image.Image:
        ss = 2
        W, H = width * ss, height * ss
        image = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        draw = ImageDraw.Draw(image)
        margin = max(1.0, W * 0.018)
        radius = W * 0.11

        # 牌体
        draw.rounded_rectangle(
            (margin, margin, W - margin, H - margin),
            radius=radius,
            fill=_IVORY,
            outline="#7a7466",
            width=max(1, int(W * 0.022)),
        )
        # 底部轻微阴影，制造厚度
        draw.rounded_rectangle(
            (margin * 1.8, H * 0.78, W - margin * 1.8, H - margin * 1.7),
            radius=radius * 0.6,
            fill=(226, 217, 197, 120),
        )
        # 内框线
        inset = max(2.0, W * 0.085)
        draw.rounded_rectangle(
            (inset, inset, W - inset, H - inset),
            radius=radius * 0.72,
            outline=_IVORY_EDGE,
            width=max(1, int(W * 0.012)),
        )

        if tile < 27:
            suit = tile // 9
            rank = tile % 9 + 1
            if suit == 0:
                self._draw_man(draw, W, H, rank)
            elif suit == 1:
                self._draw_pin(draw, W, H, rank)
            else:
                self._draw_sou(draw, W, H, rank)
        else:
            self._draw_honor(draw, W, H, tile)

        # 缩回目标尺寸
        if ss != 1:
            image = image.resize((width, height), Image.Resampling.LANCZOS)
        return image

    def _draw_man(self, draw: ImageDraw.ImageDraw, W: int, H: int, rank: int) -> None:
        numeral = _ZH_NUMERALS[rank - 1]
        self._draw_text(draw, (W * 0.5, H * 0.345), numeral, H * 0.34, _INK)
        self._draw_text(draw, (W * 0.5, H * 0.665), "萬", H * 0.33, _RED)

    def _draw_honor(self, draw: ImageDraw.ImageDraw, W: int, H: int, tile: int) -> None:
        chars = {EAST: "東", 28: "南", 29: "西", 30: "北", HAKU: "白", HATSU: "發", CHUN: "中"}
        char = chars[tile]
        if tile == HAKU:
            # 白板：蓝框 + 白字
            inset = W * 0.21
            draw.rounded_rectangle(
                (inset, H * 0.19, W - inset, H * 0.78),
                radius=W * 0.04,
                outline=_BLUE,
                width=max(2, int(W * 0.045)),
            )
            self._draw_text(draw, (W * 0.5, H * 0.49), char, H * 0.30, _BLUE)
        elif tile == HATSU:
            self._draw_text(draw, (W * 0.5, H * 0.50), char, H * 0.47, _GREEN)
        elif tile == CHUN:
            self._draw_text(draw, (W * 0.5, H * 0.50), char, H * 0.47, _RED)
        else:
            self._draw_text(draw, (W * 0.5, H * 0.50), char, H * 0.46, _INK)

    def _draw_pin(self, draw: ImageDraw.ImageDraw, W: int, H: int, rank: int) -> None:
        positions = _PIP_LAYOUT[rank]
        base = min(W, H)
        if rank == 1:
            radius = base * 0.20
        elif rank in (2, 3):
            radius = base * 0.10
        elif rank in (4, 5, 6):
            radius = base * 0.085
        else:
            radius = base * 0.072

        for index, (nx, ny) in enumerate(positions):
            cx, cy = nx * W, ny * H
            if rank in (5, 7) and index == (2 if rank == 5 else 4):
                color = _RED
            elif rank == 9 and index == 4:
                color = _RED
            elif rank == 3 and index == 1:
                color = _RED
            elif rank >= 6 and index % 3 == 1:
                color = _GREEN
            else:
                color = _BLUE
            # 外圈
            draw.ellipse(
                (cx - radius, cy - radius, cx + radius, cy + radius),
                fill=color,
                outline="#20313e",
                width=max(1, int(base * 0.008)),
            )
            # 内白圈
            inner = radius * 0.66
            draw.ellipse(
                (cx - inner, cy - inner, cx + inner, cy + inner),
                fill=_IVORY,
            )
            # 中心点
            center = radius * 0.33
            draw.ellipse(
                (cx - center, cy - center, cx + center, cy + center),
                fill=color,
            )

    def _draw_sou(self, draw: ImageDraw.ImageDraw, W: int, H: int, rank: int) -> None:
        if rank == 1:
            self._draw_bird(draw, W, H)
            return
        positions = _PIP_LAYOUT[rank]
        if rank <= 3:
            stick_h = H * 0.21
            stick_w = W * 0.085
        elif rank <= 6:
            stick_h = H * 0.17
            stick_w = W * 0.075
        else:
            stick_h = H * 0.135
            stick_w = W * 0.066
        for index, (nx, ny) in enumerate(positions):
            cx, cy = nx * W, ny * H
            if rank in (5, 7) and index == (2 if rank == 5 else 4):
                color = _RED
            elif index % 3 == 1:
                color = "#3d7a56"
            else:
                color = _GREEN
            self._draw_bamboo(draw, cx, cy, stick_w, stick_h, color)

    def _draw_bamboo(
        self, draw: ImageDraw.ImageDraw, cx: float, cy: float, w: float, h: float, color: str
    ) -> None:
        draw.rounded_rectangle(
            (cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2),
            radius=w * 0.38,
            fill=color,
            outline="#173c2b",
            width=max(1, int(w * 0.09)),
        )
        # 竹节
        for frac in (-0.18, 0.18):
            y = cy + h * frac
            draw.line(
                (cx - w * 0.38, y, cx + w * 0.38, y),
                fill="#d8c48e",
                width=max(1, int(w * 0.10)),
            )
        # 中心高光
        draw.line(
            (cx - w * 0.12, cy - h * 0.34, cx - w * 0.12, cy + h * 0.34),
            fill="#78b08b",
            width=max(1, int(w * 0.10)),
        )

    def _draw_bird(self, draw: ImageDraw.ImageDraw, W: int, H: int) -> None:
        # 一索：简化的小鸟，绿色身体、红色尾羽和喙。
        body = (W * 0.30, H * 0.38, W * 0.72, H * 0.72)
        draw.ellipse(body, fill=_GREEN, outline="#1d4332", width=max(1, int(W * 0.015)))
        # 尾巴
        draw.line((W * 0.36, H * 0.60, W * 0.16, H * 0.78), fill=_RED, width=max(2, int(W * 0.04)))
        draw.line((W * 0.38, H * 0.65, W * 0.19, H * 0.83), fill="#b34a38", width=max(2, int(W * 0.035)))
        draw.line((W * 0.42, H * 0.62, W * 0.24, H * 0.86), fill="#b34a38", width=max(2, int(W * 0.03)))
        # 翅膀
        draw.ellipse((W * 0.39, H * 0.47, W * 0.64, H * 0.64), fill="#5a9b72", outline="#275a40", width=max(1, int(W * 0.012)))
        # 头
        hx, hy, hr = W * 0.67, H * 0.34, W * 0.115
        draw.ellipse((hx - hr, hy - hr, hx + hr, hy + hr), fill="#4c8f69", outline="#1d4332", width=max(1, int(W * 0.014)))
        # 喙
        draw.polygon(
            [(hx + hr * 0.75, hy - hr * 0.05), (hx + hr * 1.65, hy + hr * 0.15), (hx + hr * 0.7, hy + hr * 0.35)],
            fill=_GOLD,
            outline="#6d5525",
        )
        # 眼睛
        draw.ellipse((hx + hr * 0.10, hy - hr * 0.36, hx + hr * 0.36, hy - hr * 0.10), fill=_INK)
        # 脚
        draw.line((W * 0.47, H * 0.70, W * 0.45, H * 0.82), fill="#7a4a2c", width=max(1, int(W * 0.02)))
        draw.line((W * 0.56, H * 0.70, W * 0.58, H * 0.82), fill="#7a4a2c", width=max(1, int(W * 0.02)))

    def _draw_text(
        self,
        draw: ImageDraw.ImageDraw,
        xy: tuple[float, float],
        text: str,
        size: float,
        fill: str,
    ) -> None:
        font = self._font(max(6, int(round(size))))
        draw.text(xy, text, font=font, fill=fill, anchor="mm")

    def _render_back(self, width: int, height: int) -> Image.Image:
        ss = 2
        W, H = width * ss, height * ss
        image = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        draw = ImageDraw.Draw(image)
        margin = max(1.0, W * 0.018)
        radius = W * 0.11
        draw.rounded_rectangle(
            (margin, margin, W - margin, H - margin),
            radius=radius,
            fill="#173f35",
            outline="#6f5b32",
            width=max(1, int(W * 0.03)),
        )
        inset = max(2.0, W * 0.09)
        draw.rounded_rectangle(
            (inset, inset, W - inset, H - inset),
            radius=radius * 0.7,
            outline="#9b804b",
            width=max(1, int(W * 0.014)),
        )
        # 中央菱形徽记
        cx, cy = W / 2, H / 2
        r = min(W, H) * 0.17
        draw.polygon(
            [(cx, cy - r), (cx + r, cy), (cx, cy + r), (cx - r, cy)],
            fill="#173f35",
            outline=_GOLD,
        )
        inner = r * 0.48
        draw.polygon(
            [(cx, cy - inner), (cx + inner, cy), (cx, cy + inner), (cx - inner, cy)],
            fill=_GOLD,
        )
        if ss != 1:
            image = image.resize((width, height), Image.Resampling.LANCZOS)
        return image
