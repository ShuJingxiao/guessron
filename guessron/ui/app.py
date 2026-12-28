"""Tkinter 界面：联机首页、大厅、牌桌、B 阶段猜牌、结果与终局。"""
from __future__ import annotations

import math
import time
import traceback
import tkinter as tk
from tkinter import font as tkfont
from tkinter import messagebox
from typing import Any, Callable, Sequence

from PIL import ImageTk

from ..engine import EngineError
from ..network.adapters import GuestGameAdapter, HostGameAdapter
from ..network.client import NetworkError, RoomClient
from ..network.room import HostRoom
from ..network.util import (
    default_ipv4,
    normalize_ws_url,
    tailscale_ipv4,
)
from ..tiles import EAST, tile_name
from . import theme
from .dialogs import open_rules_window
from .tile_images import TILE_ASPECT, TileImageCache

ACTION_H = 36
ACTION_FONT = 11
PLATE_W = 190
PLATE_H = 64
BASE_W = 1400
BASE_H = 920


class App:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("猜听牌 · 双人麻将")

        # 逻辑画布固定 1400x920，按屏幕做整体等比缩放；2K 窗口约为 1.6 倍。
        screen_w = self.root.winfo_screenwidth()
        screen_h = self.root.winfo_screenheight()
        default_scale = min(
            1.6,
            (screen_w - 120) / BASE_W,
            (screen_h - 120) / BASE_H,
        )
        default_scale = max(0.75, default_scale)
        win_w = int(round(BASE_W * default_scale))
        win_h = int(round(BASE_H * default_scale))
        win_x = max(0, (screen_w - win_w) // 2)
        win_y = max(0, (screen_h - win_h - 60) // 2)
        self.root.geometry(f"{win_w}x{win_h}+{win_x}+{win_y}")
        self.root.minsize(int(round(BASE_W * 0.72)), int(round(BASE_H * 0.72)))
        self.root.configure(bg=theme.BG)

        self.canvas = tk.Canvas(
            self.root,
            bg=theme.BG,
            highlightthickness=0,
            borderwidth=0,
        )
        self.canvas.pack(fill="both", expand=True)

        self.tiles = TileImageCache(self.root)
        self.engine: Any | None = None
        self.screen = "setup"
        self.host_room: HostRoom | None = None
        self.net_client: RoomClient | None = None
        self.host_lan_ip = ""
        self.host_tailscale_ip: str | None = None
        self.net_disconnected = False
        self.net_status = ""
        self._network_job: str | None = None
        self._last_ping = 0.0
        self.hotspots: list[tuple[float, float, float, float, Callable[[], None]]] = []
        self.view: dict[str, Any] | None = None
        self.selected_tile: int | None = None
        self.selected_from_drawn = False
        self.selected_key: tuple[int, bool] | None = None
        self.discard_mode = "single"  # single / double
        self.hover_key: tuple[int, bool] | None = None
        self.hover_tile: int | None = None
        self.hover_from_drawn = False
        self._hand_regions: list[
            tuple[float, float, float, float, int, bool, tuple[int, bool]]
        ] = []
        self.chi_options: list[tuple[int, int]] | None = None
        self.declare_mode: str | None = None  # riichi / tenpai，正在选择宣言弃牌
        self.declare_eligible: set[int] = set()
        self._settings_window: tk.Toplevel | None = None
        self.guess_selected: list[int] = []
        self.guess_panel_collapsed = False
        self.toast_text: str | None = None
        self._toast_job: str | None = None
        self._resize_job: str | None = None
        self._auto_discard_job: str | None = None
        self._auto_discard_key: tuple[Any, ...] | None = None
        self._auto_discard_sent_key: tuple[Any, ...] | None = None
        self._bg_photo: ImageTk.PhotoImage | None = None
        self._bg_size: tuple[int, int] | None = None
        self.render_scale = 1.0
        self.scene_offset = (0.0, 0.0)
        self._measure_fonts: dict[tuple, tkfont.Font] = {}
        self._rules_window: tk.Toplevel | None = None

        # 首页只保留联机入口；房主昵称输入框
        self.host_name_var = tk.StringVar(value="房主")
        self.entries: list[tk.Entry] = []
        entry = tk.Entry(
            self.root,
            textvariable=self.host_name_var,
            bg=theme.PANEL_LIGHT,
            fg=theme.IVORY,
            insertbackground=theme.IVORY,
            selectbackground=theme.GOLD,
            selectforeground=theme.BG,
            relief="flat",
            highlightthickness=1,
            highlightbackground=theme.PANEL_LINE,
            highlightcolor=theme.GOLD,
            font=theme.font(14),
            justify="center",
        )
        entry.bind("<Return>", lambda _e: self._open_host_lobby())
        self.entries.append(entry)

        # 联机加入输入框：昵称、房主地址、房间令牌。
        self.net_name_var = tk.StringVar(value="同学")
        self.net_address_var = tk.StringVar(value="")
        self.net_token_var = tk.StringVar(value="")
        self.net_entries: list[tk.Entry] = []
        for var, callback in (
            (self.net_name_var, self._connect_guest),
            (self.net_address_var, self._connect_guest),
            (self.net_token_var, self._connect_guest),
        ):
            entry = tk.Entry(
                self.root,
                textvariable=var,
                bg=theme.PANEL_LIGHT,
                fg=theme.IVORY,
                insertbackground=theme.IVORY,
                selectbackground=theme.GOLD,
                selectforeground=theme.BG,
                relief="flat",
                highlightthickness=1,
                highlightbackground=theme.PANEL_LINE,
                highlightcolor=theme.GOLD,
                font=theme.font(13),
                justify="center",
            )
            entry.bind("<Return>", lambda _e, cb=callback: cb())
            self.net_entries.append(entry)

        self.canvas.bind("<Button-1>", self._on_click)
        self.canvas.bind("<Motion>", self._on_motion)
        self.canvas.bind("<Configure>", self._on_configure)
        self.root.bind("<Escape>", self._on_escape)
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

        self.root.update_idletasks()
        self._redraw()
        self._network_job = self.root.after(50, self._poll_network)

    # ------------------------------------------------------------------
    # 基础绘制工具
    # ------------------------------------------------------------------

    def _measure(self, text: str, font: tuple | None = None) -> tuple[int, int]:
        font = font or theme.font(11)
        key = (font[0], font[1], font[2] if len(font) > 2 else "normal")
        f = self._measure_fonts.get(key)
        if f is None:
            f = tkfont.Font(
                family=key[0],
                size=key[1],
                weight=key[2],
            )
            self._measure_fonts[key] = f
        return f.measure(text), f.metrics("linespace")

    def _round_rect(
        self,
        x1: float,
        y1: float,
        x2: float,
        y2: float,
        radius: float,
        **kwargs: Any,
    ) -> int:
        radius = max(0.0, min(radius, (x2 - x1) / 2, (y2 - y1) / 2))
        if "width" in kwargs:
            kwargs["width"] = max(1, int(round(float(kwargs["width"]) * self.render_scale)))
        points = [
            x1 + radius, y1,
            x2 - radius, y1,
            x2 - radius, y1,
            x2, y1,
            x2, y1 + radius,
            x2, y2 - radius,
            x2, y2 - radius,
            x2, y2,
            x2 - radius, y2,
            x1 + radius, y2,
            x1 + radius, y2,
            x1, y2,
            x1, y2 - radius,
            x1, y1 + radius,
            x1, y1 + radius,
            x1, y1,
        ]
        return self.canvas.create_polygon(
            points,
            smooth=True,
            splinesteps=24,
            **kwargs,
        )

    def _scaled_font(self, font: tuple | tkfont.Font) -> tuple | tkfont.Font:
        """将逻辑像素字体按当前场景缩放，供 Canvas 文本使用。"""
        if not isinstance(font, tuple) or len(font) < 2:
            return font
        family, size, *rest = font
        if isinstance(size, int):
            scaled = max(1, int(round(abs(size) * self.render_scale)))
            size = -scaled if size < 0 else scaled
        return (family, size, *rest)

    def _text(
        self,
        x: float,
        y: float,
        text: str,
        *,
        font: tuple | None = None,
        fill: str = theme.TEXT,
        anchor: str = "center",
        width: float | None = None,
        justify: str = "left",
    ) -> int:
        kwargs: dict[str, Any] = {
            "text": text,
            "font": self._scaled_font(font or theme.font(11)),
            "fill": fill,
            "anchor": anchor,
            "justify": justify,
        }
        if width is not None:
            kwargs["width"] = width * self.render_scale
        return self.canvas.create_text(x, y, **kwargs)

    def _chip(
        self,
        x: float,
        y: float,
        text: str,
        *,
        fill: str = theme.PANEL_LIGHT,
        outline: str = theme.PANEL_LINE,
        fg: str = theme.TEXT,
        font: tuple | None = None,
        height: float = 26,
        padx: float = 12,
        anchor: str = "w",
    ) -> float:
        font = font or theme.font(10)
        text_w, _ = self._measure(text, font)
        width = text_w + padx * 2
        if anchor == "e":
            x1 = x - width
        elif anchor == "center":
            x1 = x - width / 2
        else:
            x1 = x
        self._round_rect(
            x1,
            y - height / 2,
            x1 + width,
            y + height / 2,
            height / 2,
            fill=fill,
            outline=outline,
            width=1,
        )
        self._text(
            x1 + width / 2,
            y,
            text,
            font=font,
            fill=fg,
            anchor="center",
        )
        return width

    BUTTON_STYLES = {
        "primary": ("#c8a15a", "#e5c27d", "#14110b"),
        "danger": ("#a83a2f", "#d96a5a", "#fff5e6"),
        "secondary": ("#143a2e", "#3f705d", "#f2ead8"),
        "ghost": ("#0d221c", "#2c4e42", "#b8c8bd"),
        "muted": ("#13261f", "#223c33", "#73877b"),
        "blue": ("#254f6b", "#4a7fa6", "#f2ead8"),
    }

    def _button(
        self,
        x1: float,
        y1: float,
        width: float,
        height: float,
        text: str,
        callback: Callable[[], None] | None,
        *,
        style: str = "secondary",
        enabled: bool = True,
        font: tuple | None = None,
    ) -> None:
        fill, outline, fg = self.BUTTON_STYLES[style if enabled else "muted"]
        self._round_rect(x1, y1 + 3, x1 + width, y1 + height + 3, 9, fill="#04100c")
        self._round_rect(
            x1,
            y1,
            x1 + width,
            y1 + height,
            9,
            fill=fill,
            outline=outline,
            width=1,
        )
        self._text(
            x1 + width / 2,
            y1 + height / 2,
            text,
            font=font or theme.font(11, bold=True),
            fill=fg,
        )
        if enabled and callback is not None:
            self._hotspot(x1, y1, x1 + width, y1 + height, callback)

    def _layout_buttons(
        self,
        items: Sequence[dict[str, Any]],
        max_width: float,
        *,
        font_size: int = ACTION_FONT,
        height: float = ACTION_H,
        gap: float = 8,
    ) -> tuple[list[tuple[list[tuple[dict[str, Any], float]], float]], float]:
        font = theme.font(font_size, bold=True)
        rows: list[tuple[list[tuple[dict[str, Any], float]], float]] = []
        row: list[tuple[dict[str, Any], float]] = []
        row_w = 0.0
        for item in items:
            width = max(78.0, self._measure(item["text"], font)[0] + 30)
            if row and row_w + gap + width > max_width:
                rows.append((row, row_w))
                row = []
                row_w = 0.0
            row_w += (gap if row else 0) + width
            row.append((item, width))
        if row:
            rows.append((row, row_w))
        total_h = len(rows) * height + max(0, len(rows) - 1) * gap
        return rows, total_h

    def _draw_button_rows(
        self,
        rows: Sequence[tuple[Sequence[tuple[dict[str, Any], float]], float]],
        x1: float,
        x2: float,
        top: float,
        *,
        font_size: int = ACTION_FONT,
        height: float = ACTION_H,
        gap: float = 8,
    ) -> None:
        font = theme.font(font_size, bold=True)
        y = top
        for row, row_w in rows:
            x = (x1 + x2) / 2 - row_w / 2
            for item, width in row:
                self._button(
                    x,
                    y,
                    width,
                    height,
                    item["text"],
                    item.get("callback"),
                    style=item.get("style", "secondary"),
                    enabled=item.get("enabled", True),
                    font=font,
                )
                x += width + gap
            y += height + gap

    def _hotspot(
        self,
        x1: float,
        y1: float,
        x2: float,
        y2: float,
        callback: Callable[[], None],
    ) -> None:
        self.hotspots.append((x1, y1, x2, y2, callback))

    def _draw_tile(
        self,
        x: float,
        y: float,
        w: int,
        h: int,
        tile: int | None,
        *,
        back: bool = False,
        highlight: bool = False,
        rotated: bool = False,
        rotate_left: bool = False,
        dimmed: bool = False,
    ) -> tuple[float, float, float, float]:
        self._round_rect(
            x + 2,
            y + 3,
            x + w + 2,
            y + h + 3,
            max(4, w * 0.09),
            fill="#04110d",
        )
        image_w = max(1, int(round(w * self.render_scale)))
        image_h = max(1, int(round(h * self.render_scale)))
        if dimmed and tile is not None and not back:
            image = self.tiles.face_gray(tile, image_w, image_h)
        elif rotated and tile is not None and not back:
            image = self.tiles.face_rotated(
                tile, image_w, image_h, left=rotate_left
            )
        else:
            image = (
                self.tiles.back(image_w, image_h)
                if back or tile is None
                else self.tiles.face(tile, image_w, image_h)
            )
        self.canvas.create_image(x, y, image=image, anchor="nw")
        if highlight:
            self._round_rect(
                x - 2,
                y - 2,
                x + w + 2,
                y + h + 2,
                max(4, w * 0.09),
                fill="",
                outline=theme.GOLD_BRIGHT,
                width=3,
            )
        return (x, y, x + w, y + h)

    def _draw_declaration_marker(
        self,
        x: float,
        y: float,
        width: float,
        height: float,
        declaration: str | None,
        *,
        label_above: bool = True,
    ) -> None:
        if declaration not in ("riichi", "tenpai"):
            return
        label = "立直" if declaration == "riichi" else "听牌"
        self._round_rect(
            x - 1, y - 1, x + width + 1, y + height + 1,
            max(4, min(width, height) * 0.1),
            fill="", outline=theme.GOLD_BRIGHT, width=2,
        )
        # 标签放在牌面外，避免盖住横放宣言牌；上下方向按牌河位置选择。
        chip_y = y - 10 if label_above else y + height + 10
        self._chip(
            x + width / 2,
            chip_y,
            label,
            fill="#3d2c18",
            outline=theme.GOLD,
            fg="#ffe8b5",
            height=16,
            padx=4,
            font=theme.font(8, bold=True),
            anchor="center",
        )

    # ------------------------------------------------------------------
    # 背景、事件与重绘
    # ------------------------------------------------------------------

    def _canvas_size(self) -> tuple[int, int]:
        w = self.canvas.winfo_width()
        h = self.canvas.winfo_height()
        if w < 100 or h < 100:
            return 1400, 920
        return w, h

    def _begin_frame(self) -> tuple[int, int]:
        actual_w, actual_h = self._canvas_size()
        self.canvas.delete("all")
        self.hotspots = []
        self._hand_regions = []
        self.canvas.configure(cursor="")
        self.render_scale = min(actual_w / BASE_W, actual_h / BASE_H)
        self.scene_offset = (
            (actual_w - BASE_W * self.render_scale) / 2,
            (actual_h - BASE_H * self.render_scale) / 2,
        )
        return BASE_W, BASE_H

    def _finish_frame(self) -> None:
        actual_w, actual_h = self._canvas_size()
        if self.render_scale != 1.0:
            self.canvas.scale("all", 0, 0, self.render_scale, self.render_scale)
        if self.scene_offset != (0.0, 0.0):
            self.canvas.move("all", self.scene_offset[0], self.scene_offset[1])
        if self._bg_size != (actual_w, actual_h) or self._bg_photo is None:
            image = theme.make_background(actual_w, actual_h)
            self._bg_photo = ImageTk.PhotoImage(image, master=self.root)
            self._bg_size = (actual_w, actual_h)
        background = self.canvas.create_image(
            0, 0, image=self._bg_photo, anchor="nw"
        )
        self.canvas.tag_lower(background)

    def _on_configure(self, _event: tk.Event) -> None:
        if self._resize_job is not None:
            self.root.after_cancel(self._resize_job)
        self._resize_job = self.root.after(90, self._resize_redraw)

    def _resize_redraw(self) -> None:
        self._resize_job = None
        self._redraw()

    def _to_scene(self, x: float, y: float) -> tuple[float, float]:
        scale = self.render_scale or 1.0
        off_x, off_y = self.scene_offset
        return (x - off_x) / scale, (y - off_y) / scale

    def _on_motion(self, event: tk.Event) -> None:
        x, y = self._to_scene(event.x, event.y)
        inside = any(
            x1 <= x <= x2 and y1 <= y <= y2
            for x1, y1, x2, y2, _cb in self.hotspots
        )
        self.canvas.configure(cursor="hand2" if inside else "")
        if self.discard_mode != "single" or self.chi_options is not None:
            return
        new = None
        for x1, y1, x2, y2, tile, from_drawn, key in self._hand_regions:
            if x1 <= x <= x2 and y1 <= y <= y2:
                if self.declare_mode is None or tile in self.declare_eligible:
                    new = (key, tile, from_drawn)
                break
        if new is None:
            if self.hover_key is not None:
                self.hover_key = None
                self.hover_tile = None
                self.hover_from_drawn = False
                self._redraw()
            return
        if new[0] != self.hover_key:
            self.hover_key = new[0]
            self.hover_tile = new[1]
            self.hover_from_drawn = bool(new[2])
            self._redraw()

    def _on_escape(self, _event: tk.Event) -> None:
        if self.declare_mode is not None:
            self._cancel_declare_mode()
            return
        if self._rules_window is not None and self._rules_window.winfo_exists():
            self._rules_window.destroy()
            self._rules_window = None

    def _on_click(self, event: tk.Event) -> None:
        x, y = self._to_scene(event.x, event.y)
        for x1, y1, x2, y2, callback in reversed(self.hotspots):
            if x1 <= x <= x2 and y1 <= y <= y2:
                try:
                    callback()
                except EngineError as exc:
                    self._notify(str(exc))
                    self._redraw()
                except Exception as exc:  # UI 不应因单次操作崩溃
                    traceback.print_exc()
                    self._notify(f"操作失败：{exc}")
                    self._redraw()
                break

    def _notify(self, message: str, duration: int = 3200) -> None:
        self.toast_text = message
        if self._toast_job is not None:
            self.root.after_cancel(self._toast_job)
        self._toast_job = self.root.after(duration, self._clear_toast)

    def _clear_toast(self) -> None:
        self._toast_job = None
        self.toast_text = None
        self._redraw()

    def _run_engine(self, action: Callable[[], None]) -> None:
        if self.engine is None:
            return
        try:
            action()
        except EngineError as exc:
            self._notify(str(exc))
            self._redraw()
            return
        except Exception as exc:
            traceback.print_exc()
            self._notify(f"操作失败：{exc}")
            self._redraw()
            return
        self.selected_tile = None
        self.selected_from_drawn = False
        self.selected_key = None
        self.hover_key = None
        self.hover_tile = None
        self.hover_from_drawn = False
        self.chi_options = None
        self.declare_mode = None
        self.declare_eligible = set()
        self.guess_selected = []
        self.guess_panel_collapsed = False
        self._redraw()

    def _cancel_auto_discard(self) -> None:
        job = self._auto_discard_job
        self._auto_discard_job = None
        self._auto_discard_key = None
        if job is not None:
            try:
                self.root.after_cancel(job)
            except tk.TclError:
                pass

    def _b_draw_auto_key(
        self, view: dict[str, Any] | None
    ) -> tuple[Any, ...] | None:
        if view is None:
            return None
        pending = view.get("pending", {})
        if pending.get("type") != "b_draw" or not self._viewer_can_act(view):
            return None
        actions = pending.get("actions") or {}
        if (
            actions.get("tsumo")
            or actions.get("ankan")
            or actions.get("kakan")
            or actions.get("ron")
        ):
            return None
        b = view.get("b") or {}
        return (
            view.get("viewer"),
            b.get("batch_index"),
            actions.get("batch_draws"),
            pending.get("player"),
            pending.get("tile"),
        )

    def _sync_auto_discard(self, view: dict[str, Any] | None) -> None:
        key = self._b_draw_auto_key(view)
        if self._auto_discard_sent_key is not None:
            if key == self._auto_discard_sent_key:
                # 网络客户端发出摸切后，服务端视图可能还没刷新；
                # 同一个摸牌状态不能重复自动提交。
                if self._auto_discard_job is not None:
                    self._cancel_auto_discard()
                return
            self._auto_discard_sent_key = None
        if key is None:
            if self._auto_discard_job is not None:
                self._cancel_auto_discard()
            return
        if self._auto_discard_job is not None:
            if self._auto_discard_key == key:
                return
            self._cancel_auto_discard()
        self._auto_discard_key = key
        self._auto_discard_job = self.root.after(
            500, self._auto_discard_drawn
        )

    def _auto_discard_drawn(self) -> None:
        self._auto_discard_job = None
        key = self._auto_discard_key
        self._auto_discard_key = None
        if key is None or self._b_draw_auto_key(self.view) != key:
            return
        if self.engine is None:
            return
        self._auto_discard_sent_key = key
        self._run_engine(self.engine.b_discard_drawn)

    def _redraw(self) -> None:
        w, h = self._begin_frame()
        if self.screen == "join":
            self._hide_entries()
            self._draw_join(w, h)
            self._place_net_entries()
        elif self.screen == "host_lobby":
            self._hide_entries()
            self._draw_host_lobby(w, h)
        elif self.screen == "guest_lobby":
            self._hide_entries()
            self._draw_guest_lobby(w, h)
        elif self.screen == "setup" or self.engine is None:
            self.screen = "setup"
            self._hide_entries()
            self._draw_setup(w, h)
            self._place_entries()
        else:
            self._hide_entries()
            view = self.engine.get_view()
            self.view = view
            self._sync_auto_discard(view)
            pending = view.get("pending", {})
            if self.hover_key is not None and (
                pending.get("type") != "turn"
                or pending.get("player") != view.get("viewer")
            ):
                self.hover_key = None
                self.hover_tile = None
                self.hover_from_drawn = False
            if self.chi_options and pending.get("type") != "response":
                self.chi_options = None
            if (
                self.declare_mode is not None
                and (
                    pending.get("type") != "turn"
                    or pending.get("player") != view.get("viewer")
                    or not self._viewer_can_act(view)
                )
            ):
                self.declare_mode = None
                self.declare_eligible = set()
            if view.get("mode") == "waiting":
                self.screen = "waiting"
                self._draw_waiting(w, h)
            elif view.get("mode") == "match_over":
                self.screen = "match_over"
                self._draw_match_over(view, w, h)
            else:
                self.screen = "game"
                self._draw_game(view, w, h)
        if (
            self.net_client is not None
            and self.net_disconnected
            and self.screen in ("game", "match_over", "guest_lobby", "waiting")
        ):
            self._draw_net_disconnected(w, h)
        self._draw_toast(w, h)
        self._finish_frame()

    def _draw_toast(self, w: int, h: int) -> None:
        if not self.toast_text:
            return
        font = theme.font(11, bold=True)
        text_w, _ = self._measure(self.toast_text, font)
        width = min(w - 80, text_w + 52)
        x1 = w / 2 - width / 2
        y = 78
        self._round_rect(
            x1,
            y - 20,
            x1 + width,
            y + 20,
            12,
            fill="#3d1b15",
            outline="#9d4a3e",
            width=1,
        )
        self._text(
            w / 2,
            y,
            self.toast_text,
            font=font,
            fill="#ffe8d8",
            width=width - 24,
            anchor="center",
        )

    # ------------------------------------------------------------------
    # 首页
    # ------------------------------------------------------------------

    _entry_slots: list[tuple[float, float, float, float]] = []
    _net_entry_slots: list[tuple[float, float, float, float]] = []

    def _place_entry_set(
        self,
        entries: Sequence[tk.Entry],
        slots: Sequence[tuple[float, float, float, float]],
        *,
        font_size: int = 14,
    ) -> None:
        scale = self.render_scale
        off_x, off_y = self.scene_offset
        entry_font = self._scaled_font(theme.font(font_size))
        for entry, (x, y, width, height) in zip(entries, slots):
            entry.configure(font=entry_font)
            entry.place(
                x=int(round(off_x + x * scale)),
                y=int(round(off_y + y * scale)),
                width=int(round(width * scale)),
                height=int(round(height * scale)),
            )
            entry.lift()

    def _place_entries(self) -> None:
        self._place_entry_set(self.entries, self._entry_slots, font_size=14)

    def _place_net_entries(self) -> None:
        self._place_entry_set(self.net_entries, self._net_entry_slots, font_size=13)

    def _hide_entries(self) -> None:
        for entry in self.entries:
            entry.place_forget()
        for entry in self.net_entries:
            entry.place_forget()

    def _draw_setup(self, w: int, h: int) -> None:
        title_y = int(h * 0.195)
        self._text(
            w / 2,
            title_y - 68,
            "二人麻雀 · A / B 阶段",
            font=theme.font(12, bold=True),
            fill=theme.GOLD,
        )
        self._text(
            w / 2 + 3,
            title_y + 4,
            "猜听牌",
            font=theme.font(72, serif=True, bold=True),
            fill="#04100c",
        )
        self._text(
            w / 2,
            title_y,
            "猜听牌",
            font=theme.font(72, serif=True, bold=True),
            fill=theme.IVORY,
        )
        # 标题下的细金线
        self.canvas.create_line(
            w / 2 - 118, title_y + 58, w / 2 + 118, title_y + 58,
            fill=theme.GOLD_SOFT, width=1,
        )
        self._text(
            w / 2,
            title_y + 86,
            "一局手牌，两段攻防",
            font=theme.font(16),
            fill=theme.MUTED,
        )

        # 规则标签
        chips = [
            ("8 局制", "primary"),
            ("A 阶段：正常麻将", "secondary"),
            ("B 阶段：猜听牌", "secondary"),
        ]
        widths = []
        font = theme.font(10, bold=True)
        for text, _style in chips:
            widths.append(self._measure(text, font)[0] + 26)
        gap = 10
        total = sum(widths) + gap * (len(chips) - 1)
        x = w / 2 - total / 2
        for (text, style), chip_w in zip(chips, widths):
            if style == "primary":
                self._chip(
                    x, title_y + 124, text,
                    fill=theme.GOLD, outline=theme.GOLD_BRIGHT, fg=theme.BG,
                    font=font, height=26, padx=13,
                )
            else:
                self._chip(
                    x, title_y + 124, text,
                    fill=theme.PANEL, outline=theme.PANEL_LINE, fg=theme.TEXT,
                    font=font, height=26, padx=13,
                )
            x += chip_w + gap
        self._draw_decorative_fan(w, title_y + 124 + 70)

        panel_w = min(740, w - 140)
        panel_h = 184
        panel_x1 = (w - panel_w) / 2
        panel_y1 = int(h * 0.50)
        panel_x2 = panel_x1 + panel_w
        panel_y2 = panel_y1 + panel_h
        self._round_rect(
            panel_x1, panel_y1 + 5, panel_x2, panel_y2 + 5, 18, fill="#04100c"
        )
        self._round_rect(
            panel_x1,
            panel_y1,
            panel_x2,
            panel_y2,
            18,
            fill=theme.PANEL,
            outline=theme.PANEL_LINE,
            width=1,
        )
        self._text(
            panel_x1 + 28,
            panel_y1 + 26,
            "联机模式",
            font=theme.font(11, bold=True),
            fill=theme.GOLD,
            anchor="w",
        )
        self.canvas.create_line(
            panel_x1 + 28, panel_y1 + 42, panel_x1 + panel_w - 28, panel_y1 + 42,
            fill=theme.PANEL_LINE, width=1,
        )
        label_font = theme.font(10, bold=True)
        entry_w = min(360, panel_w - 130)
        entry_x = panel_x1 + 56
        self._text(entry_x, panel_y1 + 66, "房主昵称", font=label_font, fill=theme.MUTED, anchor="w")
        entry_y = panel_y1 + 82
        self._entry_slots = [
            (entry_x, entry_y, entry_w, 38),
        ]
        self._text(
            panel_x1 + 28,
            panel_y1 + 148,
            "房主电脑作为服务器 · 同学在加入页填写地址与房间令牌",
            font=theme.font(9),
            fill=theme.FAINT,
            anchor="w",
        )

        # 联机入口：创建房间 / 加入房间
        online_y = panel_y2 + 44
        online_w = 244
        online_gap = 18
        online_x = w / 2 - (online_w * 2 + online_gap) / 2
        self._button(
            online_x,
            online_y,
            online_w,
            46,
            "创建联机房间（房主）",
            self._open_host_lobby,
            style="primary",
            font=theme.font(10, bold=True),
        )
        self._button(
            online_x + online_w + online_gap,
            online_y,
            online_w,
            46,
            "加入联机房间（同学）",
            self._open_join_screen,
            style="secondary",
            font=theme.font(10, bold=True),
        )
        self._text(
            w / 2,
            h - 88,
            "联机模式 · 房主电脑作为权威服务器 · 跨局域网使用 Tailscale",
            font=theme.font(9),
            fill=theme.FAINT,
        )
        # 可点击的规则链接
        tw = self._measure("规则说明", theme.font(10, bold=True))[0]
        self._text(
            w / 2,
            h - 42,
            "规则说明",
            font=theme.font(10, bold=True),
            fill=theme.GOLD,
        )
        self._hotspot(
            w / 2 - tw / 2 - 8,
            h - 56,
            w / 2 + tw / 2 + 8,
            h - 28,
            self._open_rules,
        )
    def _draw_decorative_fan(self, w: int, y: float) -> None:
        tiles = [0, 13, 22, 33, 31]
        offsets = [-8, -4, 0, 4, 8]
        tile_w = 44
        tile_h = int(round(tile_w * TILE_ASPECT))
        gap = 9
        total = len(tiles) * tile_w + (len(tiles) - 1) * gap
        x = w / 2 - total / 2
        for tile, offset in zip(tiles, offsets):
            self._draw_tile(x, y - tile_h / 2 + offset, tile_w, tile_h, tile)
            x += tile_w + gap

    # ------------------------------------------------------------------
    # 首页启动 / 规则 / 重开
    # ------------------------------------------------------------------

    def _open_rules(self) -> None:
        if self._rules_window is not None and self._rules_window.winfo_exists():
            self._rules_window.lift()
            return
        self._rules_window = open_rules_window(self.root, scale=self.render_scale)

    def _close_settings(self) -> None:
        window = self._settings_window
        self._settings_window = None
        if window is not None:
            try:
                window.destroy()
            except tk.TclError:
                pass

    def _open_settings(self) -> None:
        if self._settings_window is not None and self._settings_window.winfo_exists():
            self._settings_window.lift()
            return
        window = tk.Toplevel(self.root)
        self._settings_window = window
        window.title("设置")
        window.configure(bg=theme.BG)
        window.transient(self.root)
        window.resizable(False, False)
        frame = tk.Frame(
            window,
            bg=theme.PANEL,
            padx=24,
            pady=18,
            highlightthickness=1,
            highlightbackground=theme.PANEL_LINE,
        )
        frame.pack(padx=16, pady=16)
        tk.Label(
            frame,
            text="出牌方式",
            bg=theme.PANEL,
            fg=theme.GOLD,
            font=theme.font(12, bold=True),
            anchor="w",
        ).pack(fill="x", anchor="w")
        mode_var = tk.StringVar(window, value=self.discard_mode)

        def apply_mode() -> None:
            mode = mode_var.get()
            if mode == self.discard_mode:
                return
            self.discard_mode = mode
            self.selected_tile = None
            self.selected_from_drawn = False
            self.selected_key = None
            self.hover_key = None
            self.hover_tile = None
            self.hover_from_drawn = False
            self.chi_options = None
            self.declare_mode = None
            self.declare_eligible = set()
            self._redraw()

        for value, title, description in (
            ("single", "单击出牌", "鼠标指向手牌时该牌凸起，单击一次即可出牌；立直/听牌宣言请指向目标牌后点击按钮。"),
            ("double", "双击出牌", "第一次点击手牌时该牌凸起，再点击同一张牌即可出牌；立直/听牌宣言可先选中再点击按钮。"),
        ):
            tk.Radiobutton(
                frame,
                text=title,
                variable=mode_var,
                value=value,
                command=apply_mode,
                bg=theme.PANEL,
                fg=theme.IVORY,
                selectcolor=theme.PANEL_LIGHT,
                activebackground=theme.PANEL,
                activeforeground=theme.IVORY,
                font=theme.font(11, bold=True),
                anchor="w",
                highlightthickness=0,
                bd=0,
            ).pack(fill="x", anchor="w", pady=(12, 2))
            tk.Label(
                frame,
                text=description,
                bg=theme.PANEL,
                fg=theme.MUTED,
                font=theme.font(9),
                anchor="w",
                justify="left",
                wraplength=430,
            ).pack(fill="x", anchor="w", padx=24)
        tk.Button(
            frame,
            text="关闭",
            command=self._close_settings,
            bg=theme.PANEL_LIGHT,
            fg=theme.IVORY,
            activebackground=theme.GOLD,
            activeforeground=theme.BG,
            relief="flat",
            padx=20,
            pady=5,
            font=theme.font(10, bold=True),
        ).pack(anchor="e", pady=(18, 0))
        window.protocol("WM_DELETE_WINDOW", self._close_settings)
        window.update_idletasks()
        try:
            x = self.root.winfo_rootx() + max(
                0, (self.root.winfo_width() - window.winfo_reqwidth()) // 2
            )
            y = self.root.winfo_rooty() + max(
                0, (self.root.winfo_height() - window.winfo_reqheight()) // 2
            )
            window.geometry(f"+{x}+{y}")
        except tk.TclError:
            pass

    def _return_to_setup(self) -> None:
        self._close_online()
        self.engine = None
        self.screen = "setup"
        self.selected_tile = None
        self.selected_from_drawn = False
        self.selected_key = None
        self.hover_key = None
        self.hover_tile = None
        self.hover_from_drawn = False
        self.chi_options = None
        self.declare_mode = None
        self.declare_eligible = set()
        self.guess_selected = []
        self.guess_panel_collapsed = False
        self._redraw()

    def _ask_new_game(self) -> None:
        if self.engine is not None and not messagebox.askyesno(
            "重新开始",
            "当前牌局尚未结束，确定返回首页重新开始？",
            parent=self.root,
        ):
            return
        self._return_to_setup()

    # ------------------------------------------------------------------
    # 联机：生命周期、轮询与大厅
    # ------------------------------------------------------------------
    def _close_online(self) -> None:
        room = self.host_room
        self.host_room = None
        if room is not None:
            try:
                room.close()
            except Exception:
                pass
        client = self.net_client
        self.net_client = None
        if client is not None:
            try:
                client.close()
            except Exception:
                pass
        self.net_disconnected = False
        self.net_status = ""
        self.hover_key = None
        self.hover_tile = None
        self.hover_from_drawn = False
        self.chi_options = None
        self.declare_mode = None
        self.declare_eligible = set()
        self._cancel_auto_discard()
        self._auto_discard_sent_key = None

    def _on_close(self) -> None:
        try:
            self._close_online()
        finally:
            self.root.destroy()

    def _open_host_lobby(self) -> None:
        self._close_online()
        name = self.host_name_var.get().strip() or "房主"
        room: HostRoom | None = None
        try:
            room = HostRoom(name, port=8765)
        except OSError:
            try:
                room = HostRoom(name, port=0)
            except OSError as exc:
                self._notify(f"创建房间失败：{exc}")
                self._redraw()
                return
        self.host_room = room
        self.host_lan_ip = default_ipv4()
        self.host_tailscale_ip = tailscale_ipv4()
        self.engine = None
        self.screen = "host_lobby"
        self.selected_tile = None
        self.selected_from_drawn = False
        self.guess_selected = []
        self.guess_panel_collapsed = False
        self._redraw()

    def _open_join_screen(self) -> None:
        self._close_online()
        self.engine = None
        self.screen = "join"
        self._redraw()

    def _connect_guest(self) -> None:
        if self.net_client is not None:
            self._close_online()
        name = self.net_name_var.get().strip() or "同学"
        token = self.net_token_var.get().strip().upper()
        url = normalize_ws_url(self.net_address_var.get())
        if not url or not token:
            self._notify("请填写房主地址和房间令牌")
            self._redraw()
            return
        if not (url.startswith("ws://") or url.startswith("wss://")):
            self._notify("地址需使用 ws:// 或 wss://")
            self._redraw()
            return
        client = RoomClient(url, token, name)
        self.net_client = client
        self.net_disconnected = False
        self.net_status = "正在连接房主..."
        self.engine = None
        self.screen = "guest_lobby"
        self._redraw()
        client.connect()

    def _poll_network(self) -> None:
        try:
            if self.host_room is not None:
                changed = self.host_room.poll()
                if changed:
                    self._sync_host_room()
            if self.net_client is not None:
                if self.net_client.connected:
                    now = time.monotonic()
                    if now - self._last_ping > 15.0:
                        self._last_ping = now
                        try:
                            self.net_client.send_ping()
                        except NetworkError:
                            pass
                events = self.net_client.event_list()
                if events:
                    for event in events:
                        self._handle_net_event(event)
                    self._redraw()
        except tk.TclError:
            return
        try:
            self._network_job = self.root.after(50, self._poll_network)
        except tk.TclError:
            pass

    def _sync_host_room(self) -> None:
        room = self.host_room
        if room is None:
            return
        if self.screen == "host_lobby":
            if room.started:
                self.engine = HostGameAdapter(room)
                self.screen = "game"
                self.selected_tile = None
                self.selected_from_drawn = False
                self.guess_selected = []
                self.guess_panel_collapsed = False
            self._redraw()
        elif self.screen in ("game", "match_over"):
            self._redraw()

    def _handle_net_event(self, event: tuple[Any, ...]) -> None:
        kind = event[0]
        if kind == "connected":
            self.net_status = "已连接，等待房主"
        elif kind == "lobby":
            self.net_status = "已连接，等待双方准备"
            self.net_disconnected = False
        elif kind == "state":
            client = self.net_client
            if client is not None:
                if not isinstance(self.engine, GuestGameAdapter):
                    self.engine = GuestGameAdapter(client)
                    self.screen = "game"
                    self.selected_tile = None
                    self.selected_from_drawn = False
                    self.guess_selected = []
                    self.guess_panel_collapsed = False
                self.net_disconnected = False
                self.net_status = ""
        elif kind == "error":
            message = str(event[1])
            self.net_status = message
            self._notify(message)
        elif kind == "closed":
            message = str(event[1])
            self.net_disconnected = True
            self.net_status = message
            self._notify(message)
        elif kind == "disconnected":
            message = str(event[1])
            self.net_disconnected = True
            self.net_status = message
            self._notify("与房主连接断开，可点击重新连接")

    def _toggle_host_ready(self) -> None:
        room = self.host_room
        if room is None:
            return
        room.set_host_ready()
        self._sync_host_room()

    def _toggle_guest_ready(self) -> None:
        client = self.net_client
        if client is None or not client.connected:
            self._notify("尚未连接房主")
            self._redraw()
            return
        lobby = client.lobby or {}
        try:
            client.send_ready(not bool(lobby.get("guest_ready")))
        except NetworkError as exc:
            self._notify(str(exc))
        self._redraw()

    def _copy_host_invite(self) -> None:
        room = self.host_room
        if room is None:
            return
        lines = [f"房间令牌：{room.token}"]
        if self.host_lan_ip:
            lines.append(f"局域网地址：ws://{self.host_lan_ip}:{room.port}")
        if self.host_tailscale_ip:
            lines.append(f"Tailscale 地址：ws://{self.host_tailscale_ip}:{room.port}")
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append("\n".join(lines))
            self._notify("已复制联机信息")
        except tk.TclError:
            self._notify("复制失败，请手动记录地址")
        self._redraw()

    def _reconnect_guest(self) -> None:
        client = self.net_client
        if client is None:
            return
        self.net_status = "正在重新连接..."
        client.reconnect()
        self._redraw()

    # ------------------------------------------------------------------
    # 联机大厅绘制
    # ------------------------------------------------------------------
    def _draw_join(self, w: int, h: int) -> None:
        self._text(w / 2, 94, "加入联机房间", font=theme.font(30, serif=True, bold=True), fill=theme.IVORY)
        self._text(
            w / 2, 142,
            "填写房主提供的地址和房间令牌；房主电脑作为服务器。",
            font=theme.font(11), fill=theme.MUTED,
        )
        panel_x1, panel_y1, panel_w, panel_h = 310.0, 188.0, 780.0, 500.0
        panel_x2 = panel_x1 + panel_w
        panel_y2 = panel_y1 + panel_h
        self._round_rect(panel_x1, panel_y1 + 5, panel_x2, panel_y2 + 5, 18, fill="#04100c")
        self._round_rect(panel_x1, panel_y1, panel_x2, panel_y2, 18, fill=theme.PANEL, outline=theme.PANEL_LINE, width=1)
        entry_x = panel_x1 + 210
        entry_w = panel_w - 250
        slots = []
        for index, (label, hint) in enumerate(
            (
                ("昵称", "游戏中显示的名字"),
                ("房主地址", "ws://192.168.x.x:8765 或 wss://..."),
                ("房间令牌", "房主大厅显示的 8 位令牌"),
            )
        ):
            row_y = panel_y1 + 92 + index * 88
            self._text(panel_x1 + 42, row_y, label, font=theme.font(11, bold=True), fill=theme.GOLD, anchor="w")
            self._text(panel_x1 + 42, row_y + 28, hint, font=theme.font(9), fill=theme.FAINT, anchor="w")
            slots.append((entry_x, row_y - 20, entry_w, 40))
        self._net_entry_slots = slots
        self._text(
            panel_x1 + 42, panel_y1 + 390,
            "同一 Wi-Fi 用局域网地址；不同网络需双方安装并登录同一个 Tailscale tailnet。",
            font=theme.font(9), fill=theme.FAINT, anchor="w",
        )
        button_y = panel_y2 + 28
        self._button(
            w / 2 - 220, button_y, 210, 46, "连接房间", self._connect_guest,
            style="primary", font=theme.font(12, bold=True),
        )
        self._button(
            w / 2 + 10, button_y, 210, 46, "返回首页", self._return_to_setup,
            style="ghost", font=theme.font(11, bold=True),
        )

    def _draw_host_lobby(self, w: int, h: int) -> None:
        room = self.host_room
        if room is None:
            return
        self._text(w / 2, 82, "联机房间 · 房主", font=theme.font(30, serif=True, bold=True), fill=theme.IVORY)
        connected = room.guest_conn is not None
        if room.started:
            status = "双方已准备，正在开始..."
        elif connected:
            status = f"同学已连接：{room.guest_name}" + (" · 已准备" if room.guest_ready else " · 未准备")
        else:
            status = "等待同学加入"
        self._text(w / 2, 124, status, font=theme.font(12, bold=True), fill=theme.GOLD if connected else theme.MUTED)

        x1, y1, panel_w, panel_h = 220.0, 156.0, 960.0, 566.0
        x2, y2 = x1 + panel_w, y1 + panel_h
        self._round_rect(x1, y1 + 5, x2, y2 + 5, 18, fill="#04100c")
        self._round_rect(x1, y1, x2, y2, 18, fill=theme.PANEL, outline=theme.PANEL_LINE, width=1)
        self._text(x1 + 34, y1 + 36, f"房主：{room.host_name}", font=theme.font(12, bold=True), fill=theme.IVORY, anchor="w")
        self._text(x1 + 34, y1 + 74, "房间令牌", font=theme.font(10), fill=theme.MUTED, anchor="w")
        self._text(x1 + 34, y1 + 112, room.token, font=theme.font(24, bold=True), fill=theme.GOLD_BRIGHT, anchor="w")
        self._text(
            x1 + panel_w - 34, y1 + 36,
            f"我：{'已准备' if room.host_ready else '未准备'}  ·  同学：{'已准备' if room.guest_ready else '未准备'}",
            font=theme.font(10), fill=theme.MUTED, anchor="e",
        )
        address_y = y1 + 168
        addresses = [
            ("局域网", f"ws://{self.host_lan_ip}:{room.port}" if self.host_lan_ip else "未检测到"),
            (
                "Tailscale",
                f"ws://{self.host_tailscale_ip}:{room.port}"
                if self.host_tailscale_ip
                else "未检测到（运行“安装Tailscale.bat”并登录同一 tailnet 后可用）",
            ),
        ]
        for index, (label, value) in enumerate(addresses):
            row_y = address_y + index * 52
            self._text(x1 + 40, row_y, label, font=theme.font(10, bold=True), fill=theme.GOLD, anchor="w")
            self._text(x1 + 160, row_y, value, font=theme.font(11), fill=theme.IVORY, anchor="w", width=700)
        self._text(
            x1 + 34, y1 + 392,
            "同学打开“加入联机房间”，填写上面的任一地址和房间令牌；双方准备后自动开局。",
            font=theme.font(10), fill=theme.MUTED, anchor="w", width=panel_w - 68,
        )
        self._text(
            x1 + 34, y1 + 430,
            "同机双开能连但另一台电脑连不上：在房主电脑双击根目录“允许局域网连接.bat”并同意 UAC。",
            font=theme.font(9), fill=theme.GOLD, anchor="w", width=panel_w - 68,
        )
        button_y = 748
        self._button(
            x1, button_y, 200, 44,
            "取消准备" if room.host_ready else "我准备好了",
            self._toggle_host_ready,
            style="primary" if not room.host_ready else "secondary",
            font=theme.font(11, bold=True),
        )
        self._button(
            x1 + 216, button_y, 200, 44, "复制联机信息", self._copy_host_invite,
            style="ghost", font=theme.font(11, bold=True),
        )
        self._button(
            x1 + 432, button_y, 200, 44, "关闭房间并返回", self._return_to_setup,
            style="ghost", font=theme.font(11, bold=True),
        )

    def _draw_guest_lobby(self, w: int, h: int) -> None:
        client = self.net_client
        if client is None:
            return
        self._text(w / 2, 92, "联机房间 · 同学", font=theme.font(30, serif=True, bold=True), fill=theme.IVORY)
        status = self.net_status or ("正在连接房主..." if not client.connected else "已连接")
        self._text(w / 2, 138, status, font=theme.font(12, bold=True), fill=theme.GOLD if client.connected else theme.MUTED)
        panel_x1, panel_y1, panel_w, panel_h = 340.0, 190.0, 720.0, 440.0
        panel_x2, panel_y2 = panel_x1 + panel_w, panel_y1 + panel_h
        self._round_rect(panel_x1, panel_y1 + 5, panel_x2, panel_y2 + 5, 18, fill="#04100c")
        self._round_rect(panel_x1, panel_y1, panel_x2, panel_y2, 18, fill=theme.PANEL, outline=theme.PANEL_LINE, width=1)
        lobby = client.lobby or {}
        self._text(panel_x1 + 36, panel_y1 + 42, "你的昵称", font=theme.font(10), fill=theme.MUTED, anchor="w")
        self._text(panel_x1 + 36, panel_y1 + 82, client.name, font=theme.font(16, bold=True), fill=theme.IVORY, anchor="w")
        self._text(panel_x1 + panel_w - 36, panel_y1 + 42, "房主", font=theme.font(10), fill=theme.MUTED, anchor="e")
        self._text(panel_x1 + panel_w - 36, panel_y1 + 82, str(lobby.get("host_name") or client.host_name or "等待信息"), font=theme.font(16, bold=True), fill=theme.IVORY, anchor="e")
        line_y = panel_y1 + 132
        self.canvas.create_line(panel_x1 + 36, line_y, panel_x2 - 36, line_y, fill=theme.PANEL_LINE, width=1)
        self._text(panel_x1 + 36, line_y + 44, "准备状态", font=theme.font(11, bold=True), fill=theme.GOLD, anchor="w")
        host_ready = bool(lobby.get("host_ready"))
        guest_ready = bool(lobby.get("guest_ready"))
        self._text(
            panel_x1 + 36, line_y + 92,
            f"房主：{'已准备' if host_ready else '未准备'}    ·    你：{'已准备' if guest_ready else '未准备'}",
            font=theme.font(12), fill=theme.IVORY, anchor="w",
        )
        self._text(
            panel_x1 + 36, line_y + 156,
            "双方都准备后，房主电脑会自动开局。",
            font=theme.font(10), fill=theme.MUTED, anchor="w",
        )
        if client.connected and lobby:
            self._text(
                panel_x1 + 36, line_y + 196,
                "如果等待较久，请确认房主界面显示的连接状态。",
                font=theme.font(9), fill=theme.FAINT, anchor="w",
            )
        button_y = panel_y2 + 28
        connected = client.connected and bool(lobby)
        self._button(
            w / 2 - 220, button_y, 210, 46,
            "取消准备" if guest_ready else "我准备好了",
            self._toggle_guest_ready,
            style="primary",
            enabled=connected,
            font=theme.font(12, bold=True),
        )
        self._button(
            w / 2 + 10, button_y, 210, 46, "断开并返回", self._return_to_setup,
            style="ghost", font=theme.font(11, bold=True),
        )

    def _draw_waiting(self, w: int, h: int) -> None:
        self._text(w / 2, h / 2 - 18, "正在同步牌局…", font=theme.font(18, bold=True), fill=theme.IVORY)
        self._text(w / 2, h / 2 + 24, "请稍候", font=theme.font(11), fill=theme.MUTED)

    def _draw_net_disconnected(self, w: int, h: int) -> None:
        self.canvas.create_rectangle(
            0, 0, w, h, fill="#000000", stipple="gray50", outline=""
        )
        self._hotspot(0, 0, w, h, lambda: None)
        panel_w, panel_h = min(620.0, w - 80.0), 300.0
        x1 = w / 2 - panel_w / 2
        y1 = h / 2 - panel_h / 2
        x2, y2 = x1 + panel_w, y1 + panel_h
        self._round_rect(x1, y1 + 6, x2, y2 + 6, 20, fill="#04100c")
        self._round_rect(x1, y1, x2, y2, 20, fill=theme.PANEL, outline=theme.RED_BRIGHT, width=2)
        self._text(w / 2, y1 + 52, "连接已断开", font=theme.font(22, bold=True), fill=theme.IVORY)
        message = self.net_status or "与房主连接断开"
        self._text(w / 2, y1 + 112, message, font=theme.font(11), fill=theme.MUTED, width=panel_w - 80)
        self._button(
            w / 2 - 220, y2 - 90, 200, 44, "重新连接", self._reconnect_guest,
            style="primary", font=theme.font(11, bold=True),
        )
        self._button(
            w / 2 + 20, y2 - 90, 200, 44, "返回首页", self._return_to_setup,
            style="ghost", font=theme.font(11, bold=True),
        )

    # ------------------------------------------------------------------
    # 牌桌
    # ------------------------------------------------------------------

    def _player_badge(self, x: float, y: float, seat_wind: int) -> None:
        is_east = seat_wind == EAST
        fill = "#5b4324" if is_east else "#213f57"
        outline = theme.GOLD if is_east else theme.BLUE_SOFT
        r = 17
        self.canvas.create_oval(
            x - r, y - r, x + r, y + r,
            fill=fill, outline=outline, width=2,
        )
        self._text(
            x, y, "东" if is_east else "西",
            font=theme.font(12, bold=True),
            fill=theme.GOLD_BRIGHT if is_east else theme.IVORY,
        )

    def _draw_player_info(
        self,
        player: dict[str, Any],
        w: int,
        y: float,
        *,
        is_viewer: bool,
    ) -> None:
        left = 42
        self._player_badge(left + 16, y, player["seat_wind"])
        name = player["name"]
        self._text(
            left + 44,
            y - 9,
            name,
            font=theme.font(14, bold=True),
            fill=theme.IVORY,
            anchor="w",
        )
        tags: list[str] = []
        if is_viewer:
            tags.append("你")
        if player.get("riichi"):
            tags.append("立直")
        elif player.get("declared") == "tenpai":
            tags.append("听牌")
        if player.get("temp_furiten"):
            tags.append("振听")
        if tags:
            self._text(
                left + 44,
                y + 12,
                " · ".join(tags),
                font=theme.font(9, bold=True),
                fill=theme.GOLD if "立直" in tags else theme.MUTED,
                anchor="w",
            )
        self._text(
            w - 42,
            y - 9,
            f"得点 {player['score']}",
            font=theme.font(13, bold=True),
            fill=theme.GOLD_BRIGHT,
            anchor="e",
        )
        self._text(
            w - 42,
            y + 12,
            f"立直棒 {player['riichi_sticks']}",
            font=theme.font(9),
            fill=theme.MUTED,
            anchor="e",
        )

    def _draw_river(
        self,
        x: float,
        y: float,
        width: float,
        height: float,
        discards: Sequence[dict[str, Any]],
        *,
        label: str,
        label_at_right: bool = False,
    ) -> None:
        self._round_rect(
            x, y, x + width, y + height, 10,
            fill="#081c17", outline="#214135", width=1,
        )
        label_font = theme.font(9)
        if label_at_right:
            self._text(x + width - 12, y + 15, label, font=label_font, fill=theme.FAINT, anchor="e")
        else:
            self._text(x + 12, y + 15, label, font=label_font, fill=theme.FAINT, anchor="w")
        if not discards:
            self._text(x + width / 2, y + height / 2 + 4, "—", font=theme.font(11), fill=theme.FAINT)
            return

        label_h = 22
        avail_h = height - label_h - 6
        tile_w = 24
        tile_h = int(round(tile_w * TILE_ASPECT))
        gap = 3
        while tile_w > 16:
            capacity = max(1, int((width - 18) // (tile_w + gap)))
            rows_needed = math.ceil(len(discards) / capacity)
            max_rows = max(1, int((avail_h + gap) // (tile_h + gap)))
            if rows_needed <= max_rows:
                break
            tile_w -= 2
            tile_h = int(round(tile_w * TILE_ASPECT))
        capacity = max(1, int((width - 18) // (tile_w + gap)))
        max_rows = max(1, int((avail_h + gap) // (tile_h + gap)))
        max_items = capacity * max_rows
        shown = discards[:max_items]
        for idx, discard in enumerate(shown):
            row = idx // capacity
            col = idx % capacity
            tx = x + 12 + col * (tile_w + gap)
            ty = y + label_h + row * (tile_h + gap)
            if discard.get("hidden") or discard.get("tile") is None:
                self._draw_tile(tx, ty, tile_w, tile_h, None, back=True)
            else:
                self._draw_tile(tx, ty, tile_w, tile_h, discard["tile"])
        if len(discards) > len(shown):
            self._text(
                x + width - 12,
                y + height - 12,
                f"+{len(discards) - len(shown)}",
                font=theme.font(9, bold=True),
                fill=theme.GOLD,
                anchor="e",
            )

    @staticmethod
    def _meld_display_tiles(meld: Any) -> list[int]:
        """吃牌显示时固定把来自对手的那张放在三张牌的正中间。"""
        if isinstance(meld, dict):
            kind = meld.get("kind")
            tiles = list(meld.get("tiles", []))
            called_tile = meld.get("called_tile")
        else:
            kind = getattr(meld, "kind", None)
            tiles = list(getattr(meld, "tiles", []))
            called_tile = getattr(meld, "called_tile", None)
        if (
            kind == "chi"
            and called_tile is not None
            and len(tiles) == 3
            and called_tile in tiles
        ):
            others = [tile for tile in tiles if tile != called_tile]
            return [others[0], called_tile, others[-1]]
        return tiles

    @staticmethod
    def _meld_kind(meld: Any) -> str | None:
        if isinstance(meld, dict):
            return meld.get("kind")
        return getattr(meld, "kind", None)

    @staticmethod
    def _meld_width(meld: Any, tile_w: int, tile_h: int, *, gap: float = 1.0) -> float:
        """按实际横放/叠放后的尺寸计算一组副露的宽度。"""
        kind = App._meld_kind(meld)
        if isinstance(meld, dict):
            tiles = list(meld.get("tiles", []))
        else:
            tiles = list(getattr(meld, "tiles", []))
        if kind == "ankan" and len(tiles) >= 4:
            return 4 * tile_w + 3 * gap
        if kind in ("chi", "pon") and len(tiles) >= 3:
            return 2 * tile_w + tile_h + 2 * gap
        if kind in ("kan", "kakan") and len(tiles) >= 4:
            # 三张碰的底牌（中间横放）+ 中间上方再叠一张横牌。
            return 2 * tile_w + tile_h + 2 * gap
        return len(tiles) * tile_w + max(0, len(tiles) - 1) * gap

    @staticmethod
    def _meld_upward_extent(
        meld: Any, tile_w: int, tile_h: int, *, gap: float = 1.0
    ) -> float:
        """明杠/加杠的上叠牌超出普通牌行顶部的距离。"""
        if App._meld_kind(meld) not in ("kan", "kakan"):
            return 0.0
        if isinstance(meld, dict):
            tiles = meld.get("tiles", [])
        else:
            tiles = getattr(meld, "tiles", [])
        if len(tiles) < 4:
            return 0.0
        mid_y = tile_h - tile_w
        extra_y = mid_y - tile_w - gap
        return max(0.0, -extra_y)

    @staticmethod
    def _meld_geometry(
        meld: Any,
        tile_w: int,
        tile_h: int,
        *,
        stack_up: bool = True,
        gap: float = 1.0,
    ) -> list[dict[str, Any]]:
        """生成副露的绘制块。

        雀魂样式：
        - 暗杠：四张一排，最左、最右为牌背；
        - 吃/碰：三张，中间（吃的被鸣牌）横放；
        - 明杠/加杠：碰的三张中间横放，其上再叠一张横牌。
        """
        kind = App._meld_kind(meld)
        ordered = App._meld_display_tiles(meld)
        pieces: list[dict[str, Any]] = []

        def upright(tile: int, x: float, *, back: bool = False) -> None:
            pieces.append(
                {
                    "tile": tile,
                    "x": x,
                    "y": 0.0,
                    "w": tile_w,
                    "h": tile_h,
                    "rotated": False,
                    "rotate_left": False,
                    "back": back,
                }
            )

        def horizontal(tile: int, x: float, y: float) -> None:
            pieces.append(
                {
                    "tile": tile,
                    "x": x,
                    "y": y,
                    "w": tile_h,
                    "h": tile_w,
                    "rotated": True,
                    "rotate_left": True,
                    "back": False,
                }
            )

        if kind == "ankan" and len(ordered) >= 4:
            for index, tile in enumerate(ordered[:4]):
                upright(tile, index * (tile_w + gap), back=index in (0, 3))
            return pieces

        if kind in ("chi", "pon") and len(ordered) >= 3:
            upright(ordered[0], 0)
            horizontal(
                ordered[1],
                tile_w + gap,
                tile_h - tile_w,
            )
            upright(ordered[2], tile_w + gap + tile_h + gap)
            return pieces

        if kind in ("kan", "kakan") and len(ordered) >= 4:
            upright(ordered[0], 0)
            mid_x = tile_w + gap
            mid_y = tile_h - tile_w
            horizontal(ordered[1], mid_x, mid_y)
            upright(ordered[2], tile_w + gap + tile_h + gap)
            extra_y = mid_y - tile_w - gap if stack_up else mid_y + tile_w + gap
            horizontal(ordered[3], mid_x, extra_y)
            return pieces

        # 未知/异常数据退化为普通竖排，避免整个界面无法绘制。
        for index, tile in enumerate(ordered):
            upright(tile, index * (tile_w + gap))
        return pieces

    def _draw_meld(
        self,
        x: float,
        y: float,
        meld: Any,
        *,
        tile_w: int,
        tile_h: int,
        stack_up: bool = True,
    ) -> float:
        for piece in self._meld_geometry(
            meld, tile_w, tile_h, stack_up=stack_up
        ):
            self._draw_tile(
                x + piece["x"],
                y + piece["y"],
                piece["w"],
                piece["h"],
                piece["tile"],
                back=piece["back"],
                rotated=piece["rotated"],
                rotate_left=piece.get("rotate_left", False),
            )
        return App._meld_width(meld, tile_w, tile_h)

    def _draw_melds(
        self,
        x_right: float,
        y: float,
        melds: Sequence[dict[str, Any]],
        *,
        tile_w: int = 26,
        tile_h: int = 35,
        align_right: bool = True,
        stack_up: bool = True,
    ) -> float:
        if not melds:
            self._text(
                x_right,
                y + tile_h / 2,
                "无副露",
                font=theme.font(9),
                fill=theme.FAINT,
                anchor="e",
            )
            return 0.0
        # 先按实际横放/叠放后的宽度算总宽度，再从右往左排。
        group_gap = 8
        widths = [App._meld_width(meld, tile_w, tile_h) for meld in melds]
        total_w = sum(widths) + group_gap * (len(melds) - 1)
        if align_right:
            start_x = x_right - total_w
        else:
            start_x = x_right
        cx = start_x
        for meld, width in zip(melds, widths):
            self._draw_meld(cx, y, meld, tile_w=tile_w, tile_h=tile_h, stack_up=stack_up)
            cx += width + group_gap
        return total_w

    def _declaration_eligible(
        self, view: dict[str, Any], mode: str
    ) -> set[int]:
        """返回当前手牌中，打出后可以作为指定宣言的牌种。"""
        if (
            mode not in ("riichi", "tenpai")
            or self.engine is None
            or view.get("pending", {}).get("type") != "turn"
            or not self._viewer_can_act(view)
        ):
            return set()
        hand = (
            view.get("players", [{}])[view.get("viewer", 0)].get("hand") or []
        )
        eligible: set[int] = set()
        for tile in sorted(set(hand)):
            try:
                preview = self.engine.preview_discard(tile)
            except EngineError:
                continue
            if mode == "riichi" and preview.get("can_riichi"):
                eligible.add(tile)
            elif mode == "tenpai" and preview.get("can_tenpai"):
                eligible.add(tile)
        return eligible

    def _begin_declare_mode(self, mode: str) -> None:
        if mode not in ("riichi", "tenpai") or self.view is None:
            return
        eligible = self._declaration_eligible(self.view, mode)
        if not eligible:
            return
        self.declare_mode = mode
        self.declare_eligible = eligible
        self.selected_tile = None
        self.selected_from_drawn = False
        self.selected_key = None
        self.hover_key = None
        self.hover_tile = None
        self.hover_from_drawn = False
        self._redraw()

    def _cancel_declare_mode(self) -> None:
        self.declare_mode = None
        self.declare_eligible = set()
        self.selected_tile = None
        self.selected_from_drawn = False
        self.selected_key = None
        self.hover_key = None
        self.hover_tile = None
        self.hover_from_drawn = False
        self._redraw()

    def _active_hand_choice(
        self, view: dict[str, Any]
    ) -> tuple[int, bool] | None:
        """当前用于宣言/预览的手牌：单击模式看悬停，双击模式看已选。"""
        if self.discard_mode == "single":
            if self.hover_tile is None:
                return None
            return (self.hover_tile, bool(self.hover_from_drawn))
        if self.selected_tile is None:
            return None
        return (self.selected_tile, bool(self.selected_from_drawn))

    def _discard_hand_tile(
        self, tile: int, from_drawn: bool, declare: str | None = None
    ) -> None:
        if self.view is None:
            return
        me = self.view["players"][self.view["viewer"]]
        last_drawn = me.get("last_drawn")
        tsumogiri = bool(
            from_drawn and last_drawn is not None and last_drawn == tile
        )
        self._run_engine(
            lambda: self.engine.discard(
                tile, declare, tsumogiri=tsumogiri
            )
        )

    def _hand_tile_hotspot(
        self,
        tile: int,
        *,
        from_drawn: bool = False,
        key: tuple[int, bool] | None = None,
    ) -> None:
        if (
            self.pending_type() != "turn"
            or self.view is None
            or not self._viewer_can_act(self.view)
        ):
            return
        me = self.view["players"][self.view["viewer"]]
        if tile not in (me["hand"] or []):
            return
        if from_drawn and me.get("last_drawn") != tile:
            return
        if self.declare_mode is not None and tile not in self.declare_eligible:
            return
        declare = self.declare_mode
        if self.discard_mode == "single":
            self._discard_hand_tile(tile, from_drawn, declare=declare)
            return
        same = bool(
            self.selected_tile is not None
            and (
                self.selected_key == key
                if key is not None
                else (
                    self.selected_tile == tile
                    and self.selected_from_drawn == from_drawn
                )
            )
        )
        if same:
            self._discard_hand_tile(tile, from_drawn, declare=declare)
            return
        self.selected_tile = tile
        self.selected_from_drawn = bool(from_drawn)
        self.selected_key = key
        self._redraw()

    def pending_type(self) -> str:
        if self.view is None:
            return ""
        return self.view.get("pending", {}).get("type", "")

    @staticmethod
    def _viewer_can_act(view: dict[str, Any]) -> bool:
        pending = view.get("pending", {})
        ptype = pending.get("type")
        if ptype not in ("turn", "response", "b_guess", "b_draw"):
            return False
        return pending.get("player") == view.get("viewer")

    def _draw_hand(
        self,
        x1: float,
        x2: float,
        bottom: float,
        hand: Sequence[int],
        last_drawn: int | None,
        *,
        selectable: bool,
        tile_w_override: int | None = None,
        x_start: float | None = None,
    ) -> None:
        hand = list(hand)
        base = list(hand)
        if last_drawn is not None and base:
            try:
                base.remove(last_drawn)
            except ValueError:
                pass
        n = len(base) + (1 if last_drawn is not None else 0)
        if n == 0:
            return
        extra_gap = 14 if last_drawn is not None else 0
        gap = 4
        avail = x2 - x1
        if tile_w_override is not None:
            tile_w = int(tile_w_override)
        else:
            tile_w = int(min(62, max(34, (avail - extra_gap - (n - 1) * gap) / n)))
        tile_h = int(round(tile_w * TILE_ASPECT))
        total_w = n * tile_w + (n - 1) * gap + extra_gap
        x = x_start if x_start is not None else (x1 + x2) / 2 - total_w / 2
        y = bottom - tile_h
        selected = self.selected_tile
        selected_is_drawn = self.selected_from_drawn
        lift = 14.0
        hover_key = self.hover_key if self.discard_mode == "single" else None
        declare_mode = self.declare_mode
        declare_eligible = self.declare_eligible
        for index, tile in enumerate(base):
            key = (index, False)
            enabled = not declare_mode or tile in declare_eligible
            highlighted = bool(
                selectable
                and enabled
                and (
                    (self.discard_mode == "single" and hover_key == key)
                    or (
                        self.discard_mode == "double"
                        and (
                            (
                                self.selected_key == key
                                and self.selected_tile is not None
                            )
                            if self.selected_key is not None
                            else (
                                selected == tile and not selected_is_drawn
                            )
                        )
                    )
                )
            )
            draw_y = y - (lift if highlighted else 0.0)
            self._draw_tile(
                x,
                draw_y,
                tile_w,
                tile_h,
                tile,
                highlight=highlighted,
                dimmed=bool(selectable and not enabled),
            )
            if selectable:
                if enabled:
                    self._hotspot(
                        x,
                        draw_y,
                        x + tile_w,
                        y + tile_h,
                        lambda t=tile, k=key: self._hand_tile_hotspot(
                            t, from_drawn=False, key=k
                        ),
                    )
                self._hand_regions.append(
                    (x, draw_y, x + tile_w, y + tile_h, tile, False, key)
                )
            x += tile_w + gap
        if last_drawn is not None:
            x += extra_gap - gap
            key = (-1, True)
            enabled = not declare_mode or last_drawn in declare_eligible
            highlighted = bool(
                selectable
                and enabled
                and (
                    (self.discard_mode == "single" and hover_key == key)
                    or (
                        self.discard_mode == "double"
                        and (
                            (
                                self.selected_key == key
                                and self.selected_tile is not None
                            )
                            if self.selected_key is not None
                            else (
                                selected == last_drawn and selected_is_drawn
                            )
                        )
                    )
                )
            )
            draw_y = y - (lift if highlighted else 0.0)
            self._draw_tile(
                x,
                draw_y,
                tile_w,
                tile_h,
                last_drawn,
                highlight=highlighted,
                dimmed=bool(selectable and not enabled),
            )
            if selectable:
                if enabled:
                    self._hotspot(
                        x,
                        draw_y,
                        x + tile_w,
                        y + tile_h,
                        lambda t=last_drawn, k=key: self._hand_tile_hotspot(
                            t, from_drawn=True, key=k
                        ),
                    )
                self._hand_regions.append(
                    (x, draw_y, x + tile_w, y + tile_h, last_drawn, True, key)
                )

    # ------------------------------------------------------------------
    # 牌桌布局
    # ------------------------------------------------------------------

    def _draw_topbar(self, view: dict[str, Any], w: int) -> None:
        bar_h = 56
        self.canvas.create_rectangle(0, 0, w, bar_h, fill="#06130f", outline="")
        self.canvas.create_line(0, bar_h, w, bar_h, fill=theme.GOLD_SOFT, width=1)
        self._text(
            28, 28, "猜听牌",
            font=theme.font(20, serif=True, bold=True),
            fill=theme.IVORY,
            anchor="w",
        )
        font = theme.font(10, bold=True)
        stage = view.get("stage", "A")
        stage_text = "A 阶段" if stage == "A" else "B 阶段"
        stage_fill = "#3d2c18" if stage == "A" else "#3d1d1a"
        stage_outline = theme.GOLD if stage == "A" else theme.RED_BRIGHT
        stage_fg = theme.GOLD_BRIGHT if stage == "A" else "#ffd9cf"
        dealer_name = view["names"][view["dealer"]]
        chips = [
            (f"第 {view['hand_no']} / {view['total_hands']} 局", theme.PANEL_LIGHT, theme.PANEL_LINE, theme.TEXT),
            (stage_text, stage_fill, stage_outline, stage_fg),
            (f"东家 {dealer_name}", theme.PANEL_LIGHT, theme.PANEL_LINE, theme.TEXT),
        ]
        online = view.get("online")
        if online and online.get("is_host") and not online.get("guest_online"):
            chips.append(("同学已掉线", "#3d1d1a", theme.RED_BRIGHT, "#ffd9cf"))
        widths = [self._measure(text, font)[0] + 24 for text, *_ in chips]
        gap = 8
        total = sum(widths) + gap * (len(chips) - 1)
        x = max(138.0, w / 2 - total / 2)
        for (text, fill, outline, fg), chip_w in zip(chips, widths):
            self._chip(
                x, 28, text,
                fill=fill, outline=outline, fg=fg,
                height=26, padx=12, font=font,
            )
            x += chip_w + gap

        # 右侧按钮
        btn_y = 12
        btn_h = 32
        right = w - 26
        for text, callback in (
            ("设置", self._open_settings),
            ("规则", self._open_rules),
            ("重开", self._ask_new_game),
        ):
            width = self._measure(text, theme.font(10, bold=True))[0] + 26
            self._button(
                right - width, btn_y, width, btn_h, text,
                callback, style="ghost", font=theme.font(10, bold=True),
            )
            right -= width + 8

    def _draw_game(self, view: dict[str, Any], w: int, h: int) -> None:
        viewer = view["viewer"]
        me = view["players"][viewer]
        opp = view["players"][1 - viewer]
        pending = view["pending"]
        ptype = pending["type"]

        self._draw_topbar(view, w)

        content_top = 64
        content_bottom = h - 14
        hand = me.get("hand") or []
        melds = me.get("melds") or []
        hand_layout = self._hand_meld_layout(w, hand, me.get("last_drawn"), melds)
        hand_h = hand_layout["tile_h"]
        hand_tile_w = hand_layout["tile_w"]
        hand_bottom = content_bottom
        hand_top = hand_bottom - hand_h

        opp_melds = opp.get("melds") or []
        opp_layout = self._row_meld_layout(
            w, int(opp.get("hand_count", 0) or 0), 0, opp_melds
        )
        opp_extra_h = max(
            (
                self._meld_upward_extent(
                    meld, opp_layout["tile_w"], opp_layout["tile_h"]
                )
                for meld in opp_melds
            ),
            default=0.0,
        )
        opp_row_top = content_top + 8 + opp_extra_h

        items, preview = self._action_items(view)
        action_max_w = max(200.0, w - 64.0)
        rows, action_h = self._layout_buttons(items, action_max_w)
        action_bottom = hand_top - 12
        action_top = action_bottom - action_h
        prompt_text = self._prompt_for(view, preview)
        prompt_center = action_top - 30
        viewer_river_bottom = prompt_center - 36

        hub_h = 156.0
        opp_river_top = opp_row_top + opp_layout["tile_h"] + 10
        hub_center_y = (opp_river_top + viewer_river_bottom) / 2
        hub_top = hub_center_y - hub_h / 2
        hub_bottom = hub_center_y + hub_h / 2
        opp_river_bottom = hub_top - 12
        viewer_river_top = hub_bottom + 12

        last = view.get("last_discard")

        # 左上桌面信息：宝牌、供托点数、积棒点数
        self._draw_table_info(view, 24, content_top)
        # 对手区域：顶部手牌/副露、上方牌河
        self._draw_opponent_hand_backs(
            opp,
            opp_layout["hand_left"],
            opp_row_top,
            opp_layout["tile_w"],
            opp_layout["tile_h"],
        )
        if opp_melds:
            self._draw_melds(
                opp_layout["meld_right"],
                opp_row_top,
                opp_melds,
                tile_w=opp_layout["tile_w"],
                tile_h=opp_layout["tile_h"],
                align_right=True,
            )
        opp_last = (
            len(opp.get("discards", [])) - 1
            if last and last.get("player") == 1 - viewer
            else None
        )
        self._draw_table_river(
            w / 2, opp.get("discards", []),
            area_top=opp_river_top, area_bottom=opp_river_bottom,
            align="bottom", highlight_index=opp_last,
        )

        # 中央信息盘
        self._draw_hub(view, w / 2, hub_center_y, min(560.0, w - 240.0), hub_h)

        # 自己区域：下方牌河、手牌/副露
        viewer_last = (
            len(me.get("discards", [])) - 1
            if last and last.get("player") == viewer
            else None
        )
        self._draw_table_river(
            w / 2, me.get("discards", []),
            area_top=viewer_river_top, area_bottom=viewer_river_bottom,
            align="top", highlight_index=viewer_last,
        )
        # 手牌与副露：副露与手牌同尺寸，整组居中
        if melds:
            self._draw_melds(
                hand_layout["meld_right"],
                hand_bottom - hand_h,
                melds,
                tile_w=hand_tile_w,
                tile_h=hand_h,
                align_right=True,
            )
        self._draw_hand(
            w / 2 - hand_layout["total_w"] / 2,
            w / 2 + hand_layout["total_w"] / 2,
            hand_bottom,
            hand,
            me.get("last_drawn"),
            selectable=ptype == "turn" and self._viewer_can_act(view),
            tile_w_override=hand_tile_w,
            x_start=hand_layout["hand_left"],
        )

        actor = self._viewer_can_act(view)
        if rows:
            self._draw_button_rows(
                rows,
                w / 2 - action_max_w / 2,
                w / 2 + action_max_w / 2,
                action_top,
            )

        if ptype == "b_guess":
            if actor:
                self._draw_guess_overlay(view, w, h)
            elif prompt_text:
                self._draw_prompt_pill(
                    prompt_text, w / 2, prompt_center, max(300.0, w - 300.0)
                )
        else:
            if prompt_text and ptype != "hand_over":
                self._draw_prompt_pill(
                    prompt_text, w / 2, prompt_center, max(300.0, w - 300.0)
                )
            if ptype == "hand_over":
                self._draw_result_overlay(view, w, h)
        if self.chi_options:
            self._draw_chi_chooser(w, h, hand_top)
        if ptype in ("b_guess", "b_draw"):
            self._draw_guess_history(view, w, content_top + 8)

    @staticmethod
    def _stable_hand_tile_width(w: int) -> int:
        """手牌牌宽只跟窗口宽度有关，不受摸牌/副露/当前手牌张数影响。"""
        gap = 4
        drawn_gap = 14
        max_w = max(200.0, w - 2 * (PLATE_W + 36))
        # 按开局最多 14 张（含摸牌）预留，保证整局手牌大小稳定。
        return int(
            min(62, max(34, (max_w - drawn_gap - 13 * gap) / 14))
        )

    def _hand_metrics(
        self,
        w: int,
        hand: Sequence[int],
        last_drawn: int | None,
    ) -> tuple[float, int, int]:
        """返回 (可用最大宽度, 牌高, 牌宽)，确保手牌在左右信息牌之间。"""
        n = len(hand)
        if n <= 0:
            return max(200.0, w - 2 * (PLATE_W + 36)), 0, 0
        max_w = max(200.0, w - 2 * (PLATE_W + 36))
        tile_w = self._stable_hand_tile_width(w)
        tile_h = int(round(tile_w * TILE_ASPECT))
        return max_w, tile_h, tile_w

    def _row_meld_layout(
        self,
        w: int,
        hand_count: int,
        extra_gap: int,
        melds: Sequence[dict[str, Any]],
    ) -> dict[str, Any]:
        """手牌（或暗手牌背）与副露共用同一个牌宽和高，并让整组居中。"""
        n = hand_count
        hand_gap = 4
        meld_group_gap = 8
        meld_tile_gap = 1
        between_gap = 14 if melds else 0
        max_w = max(200.0, w - 2 * (PLATE_W + 36))

        def widths(tw: int) -> tuple[float, float, float]:
            hand_w = n * tw + max(0, n - 1) * hand_gap + extra_gap
            meld_w = 0.0
            if melds:
                th = int(round(tw * TILE_ASPECT))
                meld_w = sum(
                    App._meld_width(m, tw, th, gap=meld_tile_gap) + meld_group_gap
                    for m in melds
                ) - meld_group_gap
            return hand_w, meld_w, hand_w + between_gap + meld_w

        tile_w = 62
        while tile_w > 34:
            _hand_w, _meld_w, total_w = widths(tile_w)
            if total_w <= max_w:
                break
            tile_w -= 1
        hand_w, meld_w, total_w = widths(tile_w)
        tile_h = int(round(tile_w * TILE_ASPECT))
        group_left = w / 2 - total_w / 2
        return {
            "tile_w": tile_w,
            "tile_h": tile_h,
            "hand_w": hand_w,
            "meld_w": meld_w,
            "total_w": total_w,
            "hand_left": group_left,
            "meld_right": (
                group_left + hand_w + between_gap + meld_w if melds else None
            ),
        }

    def _hand_meld_layout(
        self,
        w: int,
        hand: Sequence[int],
        last_drawn: int | None,
        melds: Sequence[dict[str, Any]],
    ) -> dict[str, Any]:
        """自己的手牌与副露布局：手牌牌宽固定，摸牌和副露不参与缩放。"""
        n = len(hand)
        hand_gap = 4
        drawn_gap = 14
        meld_gap = 28
        meld_group_gap = 8
        meld_tile_gap = 1
        tile_w = self._stable_hand_tile_width(w)
        tile_h = int(round(tile_w * TILE_ASPECT))
        hand_w = n * tile_w + max(0, n - 1) * hand_gap
        if last_drawn is not None:
            hand_w += drawn_gap
        meld_w = 0.0
        if melds:
            meld_w = sum(
                App._meld_width(m, tile_w, tile_h, gap=meld_tile_gap)
                + meld_group_gap
                for m in melds
            ) - meld_group_gap
        between_gap = meld_gap if melds else 0
        total_w = hand_w + between_gap + meld_w
        group_left = w / 2 - total_w / 2
        return {
            "tile_w": tile_w,
            "tile_h": tile_h,
            "hand_w": hand_w,
            "meld_w": meld_w,
            "total_w": total_w,
            "hand_left": group_left,
            "meld_right": (
                group_left + hand_w + between_gap + meld_w if melds else None
            ),
            "drawn_gap": drawn_gap if last_drawn is not None else 0,
            "meld_gap": between_gap,
        }

    def _ellipsize(self, text: str, font: tuple, max_width: float) -> str:
        if self._measure(text, font)[0] <= max_width:
            return text
        while len(text) > 1 and self._measure(text + "…", font)[0] > max_width:
            text = text[:-1]
        return text + "…"

    def _draw_player_plate(
        self,
        player: dict[str, Any],
        x: float,
        y: float,
        *,
        is_viewer: bool,
    ) -> None:
        self._round_rect(
            x, y + 4, x + PLATE_W, y + PLATE_H + 4, 14, fill="#04100c"
        )
        self._round_rect(
            x, y, x + PLATE_W, y + PLATE_H, 14,
            fill="#0a211b", outline="#315b4a", width=1,
        )
        self._player_badge(x + 28, y + 32, player["seat_wind"])

        tags: list[str] = []
        if is_viewer:
            tags.append("你")
        if player.get("riichi"):
            tags.append("立直")
        elif player.get("declared") == "tenpai":
            tags.append("听牌")
        if player.get("temp_furiten"):
            tags.append("振听")
        tag_text = " · ".join(tags)
        tag_font = theme.font(9, bold=True)
        name_font = theme.font(12, bold=True)
        name_max = 72.0 if tag_text else 120.0
        name = self._ellipsize(str(player["name"]), name_font, name_max)
        self._text(
            x + 50, y + 20, name,
            font=name_font, fill=theme.IVORY, anchor="w",
        )
        if tag_text:
            self._text(
                x + PLATE_W - 14, y + 20, tag_text,
                font=tag_font,
                fill=theme.GOLD if ("立直" in tags or "你" in tags) else theme.MUTED,
                anchor="e",
            )
        self._text(
            x + 50, y + 43, f"得点 {player['score']}",
            font=theme.font(11, bold=True), fill=theme.GOLD_BRIGHT, anchor="w",
        )
        self._text(
            x + PLATE_W - 14, y + 43, f"立直棒 {player['riichi_sticks']}",
            font=theme.font(9), fill=theme.MUTED, anchor="e",
        )

    def _draw_opponent_hand_backs(
        self,
        opp: dict[str, Any],
        x: float,
        y: float,
        tile_w: int,
        tile_h: int,
    ) -> None:
        backs = int(opp.get("hand_count", 0) or 0)
        if backs <= 0:
            return
        gap = 4
        bx = x
        for _ in range(backs):
            self._draw_tile(bx, y, tile_w, tile_h, None, back=True)
            bx += tile_w + gap

    @staticmethod
    def _river_capacity(
        max_width: float, tile_w: int, gap: int = 3
    ) -> int:
        """牌河每行容量：随可用宽度增加，最多 18 张（旧版的 2.25 倍）。"""
        fit = int((max_width + gap) // (tile_w + gap))
        return max(8, min(18, fit))

    def _draw_table_river(
        self,
        cx: float,
        discards: Sequence[dict[str, Any]],
        *,
        area_top: float,
        area_bottom: float,
        align: str,
        highlight_index: int | None = None,
    ) -> None:
        if not discards:
            return
        n = len(discards)
        gap = 3
        tile_w = 32
        area_h = max(1.0, area_bottom - area_top)
        max_width = min(
            900.0, max(200.0, cx * 2 - 2 * (PLATE_W + 36))
        )
        while True:
            capacity = self._river_capacity(max_width, tile_w, gap)
            tile_h = int(round(tile_w * TILE_ASPECT))
            rows_needed = math.ceil(n / capacity)
            block_h = rows_needed * tile_h + max(0, rows_needed - 1) * gap
            if block_h <= area_h:
                break
            if tile_w > 12:
                tile_w -= 2
            else:
                break
        tile_h = int(round(tile_w * TILE_ASPECT))
        rows_needed = math.ceil(n / capacity)
        block_h = rows_needed * tile_h + max(0, rows_needed - 1) * gap
        if align == "bottom":
            y = area_bottom - block_h
        else:
            y = area_top
        for row in range(rows_needed):
            chunk = discards[row * capacity:(row + 1) * capacity]
            slot_widths = [
                tile_h if discard.get("riichi") else tile_w
                for discard in chunk
            ]
            row_w = sum(slot_widths) + max(0, len(chunk) - 1) * gap
            x = cx - row_w / 2
            row_y = y + row * (tile_h + gap)
            for col, (discard, slot_w) in enumerate(zip(chunk, slot_widths)):
                idx = row * capacity + col
                highlight = highlight_index is not None and idx == highlight_index
                is_riichi = bool(discard.get("riichi"))
                hidden = bool(discard.get("hidden") or discard.get("tile") is None)
                draw_x, draw_y, draw_w, draw_h = x, row_y, tile_w, tile_h
                if hidden:
                    self._draw_tile(x, row_y, tile_w, tile_h, None, back=True, highlight=highlight)
                elif is_riichi:
                    draw_y = row_y + (tile_h - tile_w)
                    draw_w, draw_h = tile_h, tile_w
                    self._draw_tile(
                        draw_x,
                        draw_y,
                        draw_w,
                        draw_h,
                        discard["tile"],
                        highlight=highlight,
                        rotated=True,
                        rotate_left=True,
                    )
                else:
                    self._draw_tile(x, row_y, tile_w, tile_h, discard["tile"], highlight=highlight)
                declaration = discard.get("declaration")
                if declaration is None and is_riichi:
                    declaration = "riichi"
                if not hidden:
                    self._draw_declaration_marker(
                        draw_x, draw_y, draw_w, draw_h, declaration,
                        label_above=(align == "bottom"),
                    )
                if highlight:
                    tsumogiri = bool(discard.get("tsumogiri"))
                    if tsumogiri:
                        tag_fill, tag_outline, tag_fg = "#102f37", "#3d7c8c", "#cff3f7"
                        tag_text = "摸切"
                    else:
                        tag_fill, tag_outline, tag_fg = "#2a2418", "#6b5430", "#eadcbe"
                        tag_text = "手切"
                    self._chip(
                        x + slot_w + 6,
                        row_y + tile_h / 2,
                        tag_text,
                        fill=tag_fill, outline=tag_outline, fg=tag_fg,
                        height=22, padx=7, font=theme.font(9, bold=True),
                    )
                x += slot_w + gap

    def _draw_table_info(
        self,
        view: dict[str, Any],
        x: float,
        y: float,
    ) -> None:
        """左上角：宝牌指示牌、场供（供托）点数和积棒点数。"""
        panel_w, panel_h = 190.0, 148.0
        self._round_rect(
            x, y + 4, x + panel_w, y + panel_h + 4, 14, fill="#04100c"
        )
        self._round_rect(
            x, y, x + panel_w, y + panel_h, 14,
            fill="#0a211b", outline="#315b4a", width=1,
        )
        self._text(
            x + 12, y + 21, "宝牌",
            font=theme.font(9, bold=True), fill=theme.MUTED, anchor="w",
        )
        indicators = list(view.get("dora_indicators", []))[:5]
        if indicators:
            step = 33.5 if len(indicators) >= 5 else 36.0
            dx = x + 12
            for indicator in indicators:
                self._draw_tile(dx, y + 30, 32, 52, indicator)
                dx += step

        row_y = y + 104
        self._text(
            x + 12, row_y, "供托",
            font=theme.font(9), fill=theme.MUTED, anchor="w",
        )
        self._text(
            x + panel_w - 12, row_y, f"{view['kyotaku'] * 1000:,} 点",
            font=theme.font(11, bold=True), fill=theme.GOLD_BRIGHT, anchor="e",
        )
        row_y += 22
        self._text(
            x + 12, row_y, "积棒",
            font=theme.font(9), fill=theme.MUTED, anchor="w",
        )
        self._text(
            x + panel_w - 12, row_y, f"{view['honba'] * 300:,} 点",
            font=theme.font(11, bold=True), fill=theme.GOLD_BRIGHT, anchor="e",
        )

    def _draw_hub(
        self,
        view: dict[str, Any],
        cx: float,
        cy: float,
        width: float,
        height: float,
    ) -> None:
        x1 = cx - width / 2
        y1 = cy - height / 2
        x2 = cx + width / 2
        y2 = cy + height / 2
        stage = view.get("stage", "A")
        self._round_rect(x1, y1 + 6, x2, y2 + 6, 22, fill="#04100c")
        self._round_rect(
            x1, y1, x2, y2, 22,
            fill="#0a211b", outline=theme.GOLD_SOFT if stage == "A" else theme.RED_BRIGHT,
            width=2 if stage == "B" else 1,
        )
        self._round_rect(
            x1 + 7, y1 + 7, x2 - 7, y2 - 7, 17,
            fill="", outline="#1d4537", width=1,
        )

        # 牌山信息（顶部）；巡目只在 A 阶段显示
        top_info = f"牌山 {view['wall_remaining']}"
        if stage == "A":
            top_info += f" · 第 {view.get('a_junme', 1)} 巡"
        self._text(
            cx, y1 + 19, top_info,
            font=theme.font(9), fill=theme.MUTED,
        )

        # 两家座位与总点数
        block_w, block_h = 170.0, 92.0
        block_y = y1 + 30
        for idx, block_x in enumerate((x1 + 22, x2 - 22 - block_w)):
            player = view["players"][idx]
            self._round_rect(
                block_x, block_y, block_x + block_w, block_y + block_h, 12,
                fill="#0c2a22", outline="#214135", width=1,
            )
            self._player_badge(block_x + 26, block_y + 50, player["seat_wind"])
            tags: list[str] = []
            if idx == view["viewer"]:
                tags.append("你")
            if player.get("riichi"):
                tags.append("立直")
            elif player.get("declared") == "tenpai":
                tags.append("听牌")
            if player.get("temp_furiten"):
                tags.append("振听")
            tag_text = " · ".join(tags)
            name_font = theme.font(11, bold=True)
            name_max = 82.0 if tag_text else 112.0
            name = self._ellipsize(str(player["name"]), name_font, name_max)
            self._text(
                block_x + 50, block_y + 24, name,
                font=name_font, fill=theme.IVORY, anchor="w",
            )
            if tag_text:
                self._text(
                    block_x + block_w - 12, block_y + 24, tag_text,
                    font=theme.font(9, bold=True),
                    fill=theme.GOLD if ("你" in tags or "立直" in tags) else theme.MUTED,
                    anchor="e",
                )
            points = int(
                player.get(
                    "points",
                    player.get("score", 0) + player.get("riichi_sticks", 0) * 1000,
                )
            )
            self._text(
                block_x + 50, block_y + 56, f"{points:,} 点",
                font=theme.font(17, bold=True), fill=theme.GOLD_BRIGHT, anchor="w",
            )

        # 中央场风与阶段
        circle_cy = y1 + 68
        r = 33
        self.canvas.create_oval(
            cx - r, circle_cy - r, cx + r, circle_cy + r,
            fill="#12392e", outline=theme.GOLD, width=2,
        )
        self.canvas.create_oval(
            cx - r + 5, circle_cy - r + 5, cx + r - 5, circle_cy + r - 5,
            fill="", outline="#2f6450", width=1,
        )
        self._text(
            cx, circle_cy - 3, "东",
            font=theme.font(26, serif=True, bold=True),
            fill=theme.IVORY,
        )
        if stage == "A":
            self._chip(
                cx, y1 + 126, "A 阶段",
                fill="#3d2c18", outline=theme.GOLD, fg=theme.GOLD_BRIGHT,
                height=24, padx=14, font=theme.font(9, bold=True), anchor="center",
            )
        else:
            self._chip(
                cx, y1 + 126, "B 阶段",
                fill="#3d1d1a", outline=theme.RED_BRIGHT, fg="#ffd9cf",
                height=24, padx=14, font=theme.font(9, bold=True), anchor="center",
            )

    def _draw_prompt_pill(
        self,
        text: str,
        cx: float,
        cy: float,
        max_width: float,
    ) -> None:
        font = theme.font(11, bold=True)
        text_w, _ = self._measure(text, font)
        width = min(max_width, text_w + 34)
        self._round_rect(
            cx - width / 2, cy - 15, cx + width / 2, cy + 15,
            15, fill="#0b211b", outline="#315b4a", width=1,
        )
        self._text(
            cx, cy, text,
            font=font, fill=theme.TEXT, anchor="center",
            width=width - 20,
        )

    def _draw_opponent_zone(
        self,
        view: dict[str, Any],
        opp: dict[str, Any],
        w: int,
        rect: tuple[float, float, float, float],
    ) -> None:
        x1, y1, x2, y2 = rect
        self._draw_player_info(opp, w, y1 + 22, is_viewer=False)

        # 手牌背面
        backs = int(opp.get("hand_count", 0))
        tile_w, gap = 26, 3
        tile_h = int(round(tile_w * TILE_ASPECT))
        total_w = backs * tile_w + max(0, backs - 1) * gap
        bx = w / 2 - total_w / 2
        by = y1 + 38
        for _ in range(backs):
            self._draw_tile(bx, by, tile_w, tile_h, None, back=True)
            bx += tile_w + gap
        # 副露放右侧（放在信息文字下方，避免压住立直棒/得点）
        self._draw_melds(
            x2 - 28, y1 + 48, opp.get("melds", []),
            tile_w=22, tile_h=35, align_right=True,
        )
        # 牌河
        river_x = x1 + 16
        river_y = y1 + 92
        river_w = x2 - x1 - 32
        river_h = y2 - river_y - 8
        self._draw_river(
            river_x, river_y, river_w, river_h, opp.get("discards", []),
            label="对手牌河",
        )

    def _draw_viewer_zone(
        self,
        view: dict[str, Any],
        me: dict[str, Any],
        viewer: int,
        w: int,
        rect: tuple[float, float, float, float],
    ) -> None:
        x1, y1, x2, y2 = rect
        self._draw_player_info(me, w, y1 + 22, is_viewer=True)

        melds = me.get("melds", [])
        has_melds = bool(melds)
        public_y = y1 + 46
        public_h = 98
        if has_melds:
            river_w = int((x2 - x1 - 60) * 0.66)
            self._draw_river(
                x1 + 16, public_y, river_w, public_h,
                me.get("discards", []), label="你的牌河",
            )
            meld_x = x1 + 16 + river_w + 14
            meld_w = x2 - 16 - meld_x
            if meld_w > 100:
                self._round_rect(
                    meld_x, public_y, x2 - 16, public_y + public_h, 10,
                    fill="#081c17", outline="#214135", width=1,
                )
                self._text(
                    meld_x + 12, public_y + 15, "副露",
                    font=theme.font(9), fill=theme.FAINT, anchor="w",
                )
                self._draw_melds(
                    x2 - 28, public_y + 26, melds,
                    tile_w=20, tile_h=32, align_right=True,
                )
        else:
            self._draw_river(
                x1 + 16, public_y, x2 - x1 - 32, public_h,
                me.get("discards", []), label="你的牌河",
            )

        # 手牌
        hand = me.get("hand") or []
        selectable = view["pending"].get("type") == "turn"
        hand_bottom = y2 - 16
        self._draw_hand(
            x1 + 16, x2 - 16, hand_bottom, hand, me.get("last_drawn"),
            selectable=selectable,
        )
        # 手牌上方的小标签
        self._text(
            x1 + 22, hand_bottom - 114, "你的手牌",
            font=theme.font(9), fill=theme.FAINT, anchor="w",
        )

    def _action_items(
        self, view: dict[str, Any]
    ) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
        pending = view["pending"]
        ptype = pending["type"]
        viewer = view["viewer"]
        items: list[dict[str, Any]] = []
        preview: dict[str, Any] | None = None
        if not self._viewer_can_act(view):
            return items, preview

        if ptype == "turn":
            actions = pending.get("actions", {})
            riichi_tiles = self._declaration_eligible(view, "riichi")
            tenpai_tiles = self._declaration_eligible(view, "tenpai")
            if self.declare_mode is not None:
                active_tiles = (
                    riichi_tiles if self.declare_mode == "riichi" else tenpai_tiles
                )
                if active_tiles:
                    self.declare_eligible = active_tiles
                else:
                    self.declare_mode = None
                    self.declare_eligible = set()
            else:
                self.declare_eligible = set()
            if self.declare_mode is not None:
                label = "立直" if self.declare_mode == "riichi" else "听牌宣言"
                items.append(
                    {
                        "text": f"取消{label}",
                        "style": "ghost",
                        "callback": self._cancel_declare_mode,
                    }
                )
                return items, preview

            choice = self._active_hand_choice(view)
            sel = choice[0] if choice is not None else None
            hand = view["players"][viewer].get("hand") or []
            if sel is not None and sel in hand:
                try:
                    preview = self.engine.preview_discard(sel)
                except EngineError:
                    preview = None
            if actions.get("tsumo"):
                items.append(
                    {
                        "text": "自摸和牌",
                        "style": "danger",
                        "callback": lambda: self._run_engine(self.engine.tsumo),
                    }
                )
            if riichi_tiles:
                items.append(
                    {
                        "text": "立直",
                        "style": "blue",
                        "callback": lambda: self._begin_declare_mode("riichi"),
                    }
                )
            if tenpai_tiles:
                items.append(
                    {
                        "text": "听牌宣言",
                        "style": "secondary",
                        "callback": lambda: self._begin_declare_mode("tenpai"),
                    }
                )
            for tile in actions.get("ankan", []):
                items.append(
                    {
                        "text": f"暗杠 {tile_name(tile)}",
                        "style": "ghost",
                        "callback": (lambda t=tile: self._run_engine(lambda: self.engine.ankan(t))),
                    }
                )
            for tile in actions.get("kakan", []):
                items.append(
                    {
                        "text": f"加杠 {tile_name(tile)}",
                        "style": "ghost",
                        "callback": (lambda t=tile: self._run_engine(lambda: self.engine.kakan(t))),
                    }
                )

        elif ptype == "response":
            options = pending["options"]
            tile = pending["tile"]
            if options.get("ron"):
                items.append(
                    {
                        "text": "荣和",
                        "style": "danger",
                        "callback": lambda: self._run_engine(lambda: self.engine.respond("ron")),
                    }
                )
            chi_pairs = [tuple(pair) for pair in options.get("chi", [])]
            if chi_pairs:
                items.append(
                    {
                        "text": "吃",
                        "style": "secondary",
                        "callback": (
                            lambda pairs=chi_pairs: self._open_chi_chooser(pairs)
                        ),
                    }
                )
            if options.get("pon"):
                items.append(
                    {
                        "text": "碰",
                        "style": "secondary",
                        "callback": lambda: self._run_engine(lambda: self.engine.respond("pon")),
                    }
                )
            if options.get("kan"):
                items.append(
                    {
                        "text": "杠",
                        "style": "secondary",
                        "callback": lambda: self._run_engine(lambda: self.engine.respond("kan")),
                    }
                )
            items.append(
                {
                    "text": "跳过",
                    "style": "ghost",
                    "callback": lambda: self._run_engine(lambda: self.engine.respond("skip")),
                }
            )

        elif ptype == "b_draw":
            actions = pending.get("actions", {})
            has_win = bool(actions.get("tsumo"))
            has_ankan = bool(actions.get("ankan"))
            if has_win:
                items.append(
                    {
                        "text": "自摸和牌",
                        "style": "danger",
                        "callback": lambda: self._run_engine(self.engine.b_tsumo),
                    }
                )
            for tile in actions.get("ankan", []):
                items.append(
                    {
                        "text": f"暗杠 {tile_name(tile)}",
                        "style": "ghost",
                        "callback": (lambda t=tile: self._run_engine(lambda: self.engine.b_ankan(t))),
                    }
                )
            if has_win or has_ankan:
                items.append(
                    {
                        "text": "摸切（放弃和牌）" if has_win else "摸切",
                        "style": "ghost" if has_win else "secondary",
                        "callback": lambda: self._run_engine(self.engine.b_discard_drawn),
                    }
                )

        return items, preview

    def _open_chi_chooser(self, pairs: Sequence[tuple[int, int]]) -> None:
        options = [tuple(pair) for pair in pairs]
        if len(options) == 1:
            pair = options[0]
            self._run_engine(lambda: self.engine.respond("chi", pair))
            return
        self.chi_options = options
        self.selected_tile = None
        self.selected_from_drawn = False
        self.selected_key = None
        self._redraw()

    def _cancel_chi_chooser(self) -> None:
        self.chi_options = None
        self._redraw()

    def _draw_chi_chooser(self, w: int, h: int, hand_top: float) -> None:
        pairs = self.chi_options or []
        if not pairs:
            return
        # 只在手牌上方显示紧凑的选项条，不遮挡整张牌桌。
        self._hotspot(0, 0, w, h, self._cancel_chi_chooser)
        tile_w = 30
        tile_h = int(round(tile_w * TILE_ASPECT))
        gap = 3
        box_pad = 8
        box_w = 2 * tile_w + gap + box_pad * 2
        box_h = tile_h + box_pad * 2
        cell_gap = 14
        cols = min(3, len(pairs))
        rows = math.ceil(len(pairs) / cols)
        row_w = cols * box_w + (cols - 1) * cell_gap
        cancel_w = 64
        panel_w = max(290, row_w + cancel_w + 44)
        panel_h = rows * box_h + max(0, rows - 1) * cell_gap + 24
        x1 = w / 2 - panel_w / 2
        x2 = x1 + panel_w
        y2 = hand_top - 10
        y1 = y2 - panel_h
        self._round_rect(x1, y1 + 4, x2, y2 + 4, 14, fill="#04100c")
        self._round_rect(
            x1, y1, x2, y2, 14,
            fill=theme.PANEL, outline=theme.GOLD, width=1,
        )
        start_x = x1 + 16
        for index, pair in enumerate(pairs):
            row = index // cols
            col = index % cols
            bx = start_x + col * (box_w + cell_gap)
            by = y1 + 12 + row * (box_h + cell_gap)
            self._round_rect(
                bx, by, bx + box_w, by + box_h, 9,
                fill="#0b211b", outline=theme.PANEL_LINE, width=1,
            )
            tx = bx + box_pad
            for tile in sorted(pair):
                self._draw_tile(tx, by + box_pad, tile_w, tile_h, tile)
                tx += tile_w + gap
            self._hotspot(
                bx, by, bx + box_w, by + box_h,
                lambda p=tuple(pair): self._run_engine(
                    lambda: self.engine.respond("chi", p)
                ),
            )
        self._button(
            x2 - 16 - cancel_w, y1 + 12, cancel_w, 30, "取消",
            self._cancel_chi_chooser,
            style="ghost", font=theme.font(9, bold=True),
        )

    def _prompt_for(
        self,
        view: dict[str, Any],
        preview: dict[str, Any] | None,
    ) -> str:
        pending = view["pending"]
        ptype = pending["type"]
        if not self._viewer_can_act(view):
            if ptype == "hand_over":
                return ""
            if ptype == "b_guess":
                return "对方正在猜牌…"
            player = pending.get("player")
            if isinstance(player, int) and 0 <= player < len(view["names"]):
                return f"等待 {view['names'][player]} 行动…"
            return "等待对方行动…"
        me = view["players"][view["viewer"]]
        if ptype == "turn":
            actions = pending.get("actions", {})
            if self.declare_mode is not None:
                label = (
                    "立直" if self.declare_mode == "riichi" else "听牌宣言"
                )
                choice = self._active_hand_choice(view)
                if choice is None:
                    if self.discard_mode == "single":
                        return f"{label}：请指向高亮手牌，单击完成"
                    return f"{label}：请点击高亮手牌，再点一次完成"
                selected, _from_drawn = choice
                if self.discard_mode == "single":
                    return f"{label}：已指向 {tile_name(selected)}，单击完成"
                return f"{label}：已选 {tile_name(selected)}，再点击一次完成"
            if actions.get("tsumo"):
                return "自摸机会！也可以选择手牌打出"
            choice = self._active_hand_choice(view)
            if choice is None:
                if self.discard_mode == "single":
                    return "你的回合 · 将鼠标指向手牌，单击直接出牌"
                return "你的回合 · 点击手牌突起，再点击一次出牌"
            selected, from_drawn = choice
            prefix = "已指向" if self.discard_mode == "single" else "已选"
            name = tile_name(selected)
            last_drawn = me.get("last_drawn")
            if last_drawn is not None and selected == last_drawn:
                mode_text = "摸切" if from_drawn else "手切"
            else:
                mode_text = "手切"
            mode_suffix = f" · {mode_text}"
            if preview is None:
                return f"{prefix} {name}{mode_suffix}"
            if preview["can_riichi"]:
                return f"{prefix} {name}{mode_suffix} · 可立直"
            if preview["can_tenpai"]:
                return f"{prefix} {name}{mode_suffix} · 可听牌宣言"
            if preview.get("tenpai_reason"):
                return f"{prefix} {name}{mode_suffix} · {preview['tenpai_reason']}"
            return f"{prefix} {name}{mode_suffix}"

        if ptype == "response":
            text = f"对手打出 {tile_name(pending['tile'])} · 请选择响应"
            if pending.get("declaration_type") == "riichi":
                text += "（对手宣言立直）"
            elif pending.get("declaration_type") == "tenpai":
                text += "（对手宣言听牌）"
            return text

        if ptype == "b_guess":
            return "B 阶段 · 守方猜出攻方的听牌张"
        if ptype == "b_draw":
            actions = pending.get("actions", {})
            draws = actions.get("batch_draws", 0)
            text = f"B 阶段 · 攻方第 {draws} / 5 次摸牌"
            if actions.get("tsumo"):
                text += " · 可自摸"
            elif not actions.get("ankan"):
                text += " · 自动摸切中…"
            return text
        if ptype == "hand_over":
            return "本局结束"
        return ""

    def _draw_center_zone(
        self,
        view: dict[str, Any],
        w: int,
        rect: tuple[float, float, float, float],
    ) -> None:
        cx1, cy1, cx2, cy2 = rect
        self._round_rect(
            cx1, cy1 + 3, cx2, cy2 + 3, 14, fill="#04100c"
        )
        self._round_rect(
            cx1, cy1, cx2, cy2, 14,
            fill=theme.PANEL, outline=theme.PANEL_LINE, width=1,
        )

        # 顶部信息条
        x = cx1 + 22
        strip_y = cy1 + 27
        self._text(x, strip_y, "宝牌", font=theme.font(9), fill=theme.MUTED, anchor="w")
        x += 38
        for indicator in view.get("dora_indicators", [])[:5]:
            self._draw_tile(x, cy1 + 8, 21, 34, indicator)
            x += 25
        x += 14
        for text in (
            f"牌山 {view['wall_remaining']}",
            f"积棒 {view['honba']}",
            f"供托 {view['kyotaku']}",
        ):
            x += self._chip(
                x, strip_y, text,
                height=24, padx=10, font=theme.font(9),
            ) + 6

        last = view.get("last_discard")
        if last is not None:
            last_w = 26
            last_h = int(round(last_w * TILE_ASPECT))
            tile_x = cx2 - 20 - last_w
            self._text(
                tile_x - 8, strip_y, "刚打出",
                font=theme.font(9), fill=theme.MUTED, anchor="e",
            )
            if last.get("hidden") or last.get("tile") is None:
                self._draw_tile(tile_x, cy1 + 7, last_w, last_h, None, back=True)
            else:
                self._draw_tile(tile_x, cy1 + 7, last_w, last_h, last["tile"])
        else:
            self._text(
                cx2 - 22, strip_y, "尚无弃牌",
                font=theme.font(9), fill=theme.FAINT, anchor="e",
            )

        # 操作区
        items, preview = self._action_items(view)
        max_w = cx2 - cx1 - 44
        rows, total_h = self._layout_buttons(
            items, max_w, font_size=ACTION_FONT, height=ACTION_H, gap=8
        )
        button_bottom = cy2 - 12
        button_top = button_bottom - total_h
        prompt_y = (button_top - 8) if rows else (cy2 - 22)
        prompt = self._prompt_for(view, preview)
        if prompt:
            self._text(
                (cx1 + cx2) / 2,
                prompt_y,
                prompt,
                font=theme.font(11, bold=True),
                fill=theme.TEXT,
                anchor="s",
                width=cx2 - cx1 - 60,
            )
        if rows:
            self._draw_button_rows(
                rows, cx1 + 16, cx2 - 16, button_top,
                font_size=ACTION_FONT, height=ACTION_H, gap=8,
            )

    # ------------------------------------------------------------------
    # B 阶段猜牌遮罩
    # ------------------------------------------------------------------

    def _toggle_guess(self, tile: int) -> None:
        if self.view is None or not self._viewer_can_act(self.view):
            return
        pending = self.view.get("pending", {})
        if tile in pending.get("guessed_tiles", []):
            return
        if tile in self.guess_selected:
            self.guess_selected.remove(tile)
        else:
            self.guess_selected = [tile]
        self._redraw()

    def _set_guess_panel_collapsed(self, collapsed: bool) -> None:
        if self.guess_panel_collapsed == collapsed:
            return
        self.guess_panel_collapsed = collapsed
        self._redraw()

    def _draw_guess_history(
        self, view: dict[str, Any], w: int, y: float
    ) -> None:
        """B 阶段攻方视角：显示守方本轮已经提交的猜牌（含猜错）。"""
        b = view.get("b") or {}
        if b.get("attacker") != view.get("viewer"):
            return
        guesses = list(b.get("round_guesses", []))
        panel_w = 184.0
        panel_h = 96.0
        x1 = w - 24 - panel_w
        x2 = w - 24
        y1 = y
        y2 = y1 + panel_h
        self._round_rect(x1, y1 + 4, x2, y2 + 4, 12, fill="#04100c")
        self._round_rect(
            x1, y1, x2, y2, 12,
            fill="#0a211b", outline="#315b4a", width=1,
        )
        self._text(
            (x1 + x2) / 2, y1 + 20, "对方猜牌",
            font=theme.font(9, bold=True), fill=theme.GOLD_BRIGHT,
        )
        slot_w, slot_h, gap = 28, 46, 8
        total_w = 2 * slot_w + gap
        sx = (x1 + x2) / 2 - total_w / 2
        sy = y1 + 36
        for index in range(2):
            px = sx + index * (slot_w + gap)
            if index < len(guesses):
                self._draw_tile(px, sy, slot_w, slot_h, guesses[index])
            else:
                self._round_rect(
                    px, sy, px + slot_w, sy + slot_h, 7,
                    fill="#0c2a22", outline="#2a4e3f", width=1,
                )
                self._text(
                    px + slot_w / 2, sy + slot_h / 2, "?",
                    font=theme.font(14, bold=True), fill=theme.FAINT,
                )

    def _draw_guess_overlay(self, view: dict[str, Any], w: int, h: int) -> None:
        if self.guess_panel_collapsed:
            expand_w, expand_h = 178, 38
            self._button(
                w - 24 - expand_w, 70, expand_w, expand_h,
                "展开猜牌", lambda: self._set_guess_panel_collapsed(False),
                style="primary", font=theme.font(11, bold=True),
            )
            return

        # 背景遮罩；点击面板外只拦截操作，只有“收起”按钮能收起面板
        self.canvas.create_rectangle(
            0, 0, w, h, fill="#000000", stipple="gray50", outline=""
        )
        self._hotspot(0, 0, w, h, lambda: None)

        panel_w = min(760, w - 100)
        panel_h = 382
        x1 = w / 2 - panel_w / 2
        y1 = int(h * 0.5 - panel_h / 2) - 18
        x2 = x1 + panel_w
        y2 = y1 + panel_h
        pending = view.get("pending", {})
        round_guesses = list(pending.get("round_guesses", []))
        round_count = int(pending.get("round_guess_count", len(round_guesses)))
        next_submission = min(round_count + 1, 2)
        guessed_tiles = set(pending.get("guessed_tiles", []))
        self._round_rect(x1, y1 + 6, x2, y2 + 6, 20, fill="#04100c")
        self._round_rect(
            x1, y1, x2, y2, 20,
            fill="#0b211b", outline=theme.GOLD_SOFT, width=2,
        )
        # 头部
        collapse_w, collapse_h = 86, 30
        collapse_x = x2 - 24 - collapse_w
        collapse_y = y1 + 16
        self._button(
            collapse_x, collapse_y, collapse_w, collapse_h,
            "收起", lambda: self._set_guess_panel_collapsed(True),
            style="secondary", font=theme.font(10, bold=True),
        )
        self._text(
            x1 + 28, y1 + 34, "B 阶段 · 猜听牌",
            font=theme.font(17, serif=True, bold=True),
            fill=theme.GOLD_BRIGHT, anchor="w",
        )
        batch = view.get("b", {}).get("batch_index", 0) if view.get("b") else 0
        self._text(
            collapse_x - 14, y1 + 31,
            f"第 {batch + 1} 轮 · 本轮第 {next_submission} / 2 次",
            font=theme.font(9),
            fill=theme.MUTED, anchor="e",
        )
        self._text(
            x1 + 28, y1 + 62,
            "每轮两次各 1 张；猜过的牌变灰，本阶段不可重复猜。可收起面板查看牌河。",
            font=theme.font(10),
            fill=theme.MUTED, anchor="w",
        )
        # 网格
        grid_x = x1 + 30
        grid_y = y1 + 88
        tw, th = 32, 52
        gap_x, gap_y = 5, 3
        labels = ["万", "筒", "索", "字"]
        for row, label in enumerate(labels):
            base = row * 9
            count = 9 if row < 3 else 7
            row_y = grid_y + row * (th + gap_y)
            self._text(
                grid_x + 8, row_y + th / 2, label,
                font=theme.font(11, bold=True), fill=theme.GOLD, anchor="w",
            )
            for col in range(count):
                tile = base + col
                tx = grid_x + 30 + col * (tw + gap_x)
                used = tile in guessed_tiles
                selected = tile in self.guess_selected and not used
                self._draw_tile(
                    tx, row_y, tw, th, tile,
                    highlight=selected, dimmed=used,
                )
                if not used:
                    self._hotspot(
                        tx, row_y, tx + tw, row_y + th,
                        lambda t=tile: self._toggle_guess(t),
                    )

        # 右侧选择区
        side_x = grid_x + 30 + 9 * (tw + gap_x) + 14
        side_x2 = x2 - 24
        self._round_rect(
            side_x, grid_y, side_x2, grid_y + 4 * th + 3 * gap_y + 16,
            10, fill="#081c17", outline="#214135", width=1,
        )
        self._text(
            side_x + 14, grid_y + 20, f"本轮第 {next_submission} / 2 次",
            font=theme.font(11, bold=True), fill=theme.GOLD_BRIGHT, anchor="w",
        )
        slot_y = grid_y + 38
        for i in range(2):
            sx = side_x + 16 + i * 46
            tile_to_show: int | None = None
            if i < len(round_guesses):
                tile_to_show = round_guesses[i]
            elif i == len(round_guesses) and self.guess_selected:
                tile_to_show = self.guess_selected[0]
            if tile_to_show is not None:
                self._draw_tile(sx, slot_y, 37, 60, tile_to_show)
            else:
                self._round_rect(
                    sx, slot_y, sx + 37, slot_y + 60, 8,
                    fill="#0c2a22", outline="#2a4e3f", width=1,
                )
                self._text(
                    sx + 18.5, slot_y + 30, "?",
                    font=theme.font(18, bold=True), fill=theme.FAINT,
                )
        self._text(
            side_x + 14, slot_y + 86,
            "猜中后：守方亮牌\n本局流局，积棒 +1，同一局重开",
            font=theme.font(9), fill=theme.MUTED, anchor="nw", justify="left",
        )
        # 确认按钮
        confirm_w = 150
        confirm_enabled = len(self.guess_selected) == 1
        self._button(
            side_x + (side_x2 - side_x - confirm_w) / 2,
            y2 - 62,
            confirm_w,
            42,
            "提交猜牌",
            (
                (lambda tile=self.guess_selected[0]: self._run_engine(lambda: self.engine.submit_guess(tile)))
                if confirm_enabled
                else None
            ),
            style="primary",
            enabled=confirm_enabled,
            font=theme.font(12, bold=True),
        )

    # ------------------------------------------------------------------
    # 结果弹窗
    # ------------------------------------------------------------------

    def _draw_revealed_hand(
        self,
        x: float,
        y: float,
        width: float,
        entry: dict[str, Any],
        *,
        tile_w: int = 32,
        tile_h: int = 52,
    ) -> float:
        label = f"{entry['name']} 的手牌"
        self._text(x, y, label, font=theme.font(10, bold=True), fill=theme.MUTED, anchor="w")
        cx = x
        cy = y + 22
        hand = entry.get("hand", [])
        gap = 3
        for tile in hand:
            self._draw_tile(cx, cy, tile_w, tile_h, tile)
            cx += tile_w + gap
        for meld in entry.get("melds", []):
            cx += 8
            meld_w = self._draw_meld(cx, cy, meld, tile_w=tile_w, tile_h=tile_h)
            cx += meld_w + gap
        return cy + tile_h

    def _draw_result_overlay(self, view: dict[str, Any], w: int, h: int) -> None:
        result = view.get("hand_result")
        if not result:
            return
        self.canvas.create_rectangle(
            0, 0, w, h, fill="#000000", stipple="gray50", outline=""
        )
        self._hotspot(0, 0, w, h, lambda: None)

        panel_w = min(1020, w - 84)
        panel_h = min(480, h - 170)
        x1 = w / 2 - panel_w / 2
        y1 = h / 2 - panel_h / 2
        x2 = x1 + panel_w
        y2 = y1 + panel_h
        self._round_rect(x1, y1 + 6, x2, y2 + 6, 22, fill="#04100c")
        self._round_rect(
            x1, y1, x2, y2, 22,
            fill="#0b211b", outline=theme.GOLD_SOFT, width=2,
        )

        kind = result["kind"]
        header_font = theme.font(28, serif=True, bold=True)
        if kind == "win":
            title = "和牌"
            subtitle = f"第 {result['hand_no']} 局 · {'B 阶段' if result['b_phase'] else 'A 阶段'} · {'自摸' if result['tsumo'] else '荣和'}"
            header_color = theme.GOLD_BRIGHT
        elif kind == "b_guard":
            title = "守方看破"
            subtitle = f"第 {result['hand_no']} 局 · B 阶段 · 猜听牌命中"
            header_color = theme.GOLD_BRIGHT
        else:
            title = "流局"
            subtitle = f"第 {result['hand_no']} 局 · {result.get('reason', '')}"
            header_color = theme.IVORY

        self._text(x1 + 34, y1 + 44, title, font=header_font, fill=header_color, anchor="w")
        self._text(x1 + 36, y1 + 80, subtitle, font=theme.font(10), fill=theme.MUTED, anchor="w")
        # 右上角当前得点
        self._text(
            x2 - 34, y1 + 36,
            f"{view['names'][0]} {view['points'][0]:,} 点   ·   {view['names'][1]} {view['points'][1]:,} 点",
            font=theme.font(10), fill=theme.MUTED, anchor="e",
        )

        content_x = x1 + 36
        content_w = panel_w - 72
        y = y1 + 112

        if kind == "win":
            win: Any = result["win"]
            if isinstance(win, dict):
                yakuman = tuple(win.get("yakuman", ()))
                yaku = tuple((str(name), int(han)) for name, han in win.get("yaku", ()))
                dora = int(win.get("dora", 0))
                ura = int(win.get("ura", 0))
                han = int(win.get("han", 0))
                fu = int(win.get("fu", 0))
                limit = str(win.get("limit", ""))
            else:
                yakuman = win.yakuman
                yaku = win.yaku
                dora = win.dora
                ura = win.ura
                han = win.han
                fu = win.fu
                limit = win.limit
            winner_name = view["names"][result["winner"]]
            ura_indicators = list(result.get("ura_indicators") or [])
            method = "自摸和牌" if result["tsumo"] else f"荣和（{view['names'][result['from_player']]} 放铳）"
            self._text(
                content_x, y,
                f"{winner_name} · {method} · 和牌张 {tile_name(result['winning_tile'])}",
                font=theme.font(13, bold=True), fill=theme.IVORY, anchor="w",
            )
            y += 28
            # 役种
            if yakuman:
                yaku_text = "役满：" + "、".join(yakuman)
                han_text = f"役满 ×{len(yakuman)}"
            else:
                parts = [f"{name} {value}番" for name, value in yaku]
                if dora:
                    parts.append(f"宝牌 {dora}")
                if ura:
                    parts.append(f"里宝牌 {ura}")
                yaku_text = "、".join(parts)
                han_text = f"{han} 番 {fu} 符"
                if limit:
                    han_text += f" · {limit}"
            self._text(
                content_x, y, yaku_text,
                font=theme.font(10), fill=theme.TEXT, anchor="nw",
                width=content_w,
            )
            # 手动根据文本行数推进较少；役种通常一行。
            y += 42
            self._text(
                content_x, y, han_text,
                font=theme.font(10, bold=True), fill=theme.GOLD_BRIGHT, anchor="w",
            )
            y += 25
            if ura_indicators:
                self._text(
                    content_x, y + 4, "里宝牌指示牌：",
                    font=theme.font(9), fill=theme.MUTED, anchor="w",
                )
                ux = content_x + 112
                for tile in ura_indicators[:5]:
                    self._draw_tile(ux, y - 4, 21, 34, tile)
                    ux += 27
                ura_text = "里宝牌（役满不计）" if yakuman else f"里宝牌 {ura}"
                self._text(
                    ux + 10, y + 4, ura_text,
                    font=theme.font(9, bold=True), fill=theme.GOLD_BRIGHT, anchor="w",
                )
                y += 38
            points_text = (
                f"牌局得点 {result['hand_points']}   +   积棒 {result['honba_before']} ×300"
                f"   +   供托 {result['kyotaku_before']} ×1000"
                f"   =   本次 +{result['total_awarded']}"
            )
            self._text(
                content_x, y, points_text,
                font=theme.font(10), fill=theme.MUTED, anchor="w",
            )
            y += 30
            if result.get("b_phase") and result.get("b", {}).get("waits"):
                waits = result["b"]["waits"]
                self._text(
                    content_x, y + 4, "宣言时听牌：",
                    font=theme.font(9), fill=theme.MUTED, anchor="w",
                )
                wx = content_x + 90
                for tile in waits[:10]:
                    self._draw_tile(wx, y - 4, 21, 34, tile)
                    wx += 27
                y += 40
            # 公开手牌
            for entry in result.get("revealed_hands", []):
                bottom = self._draw_revealed_hand(content_x, y, content_w, entry)
                y = bottom + 12

        elif kind == "b_guard":
            guessed = result.get("guessed", ())
            attacker = result["b"]["attacker"] if result.get("b") else None
            defender = result["b"]["defender"] if result.get("b") else None
            self._text(
                content_x, y,
                f"{view['names'][defender]} 猜中：{'、'.join(tile_name(t) for t in guessed)}",
                font=theme.font(13, bold=True), fill=theme.IVORY, anchor="w",
            )
            y += 28
            self._text(
                content_x, y, "攻方听牌成立，本局流局；积棒 +1，同一局重开（局数不增加）。",
                font=theme.font(10), fill=theme.MUTED, anchor="w",
            )
            y += 30
            waits = result.get("b", {}).get("waits", [])
            self._text(
                content_x, y, "实际听牌：",
                font=theme.font(9), fill=theme.MUTED, anchor="w",
            )
            wx = content_x + 82
            for tile in waits[:12]:
                self._draw_tile(wx, y - 6, 21, 34, tile)
                wx += 27
            y += 36
            for entry in result.get("revealed_hands", []):
                bottom = self._draw_revealed_hand(content_x, y, content_w, entry)
                y = bottom + 12

        else:  # draw
            reason = result.get("reason", "流局")
            self._text(
                content_x, y, f"{reason} · 本局流局，积棒 +1",
                font=theme.font(13, bold=True), fill=theme.IVORY, anchor="w",
            )
            self._text(
                content_x, y + 28, "局数不增加，同一局重开。",
                font=theme.font(9), fill=theme.MUTED, anchor="w",
            )
            y += 50
            if result.get("b_phase") and result.get("b", {}).get("waits"):
                self._text(
                    content_x, y + 4, "攻方听牌：",
                    font=theme.font(9), fill=theme.MUTED, anchor="w",
                )
                wx = content_x + 82
                for tile in result["b"]["waits"][:12]:
                    self._draw_tile(wx, y - 4, 21, 34, tile)
                    wx += 27
                y += 38
            for entry in result.get("revealed_hands", []):
                bottom = self._draw_revealed_hand(content_x, y, content_w, entry)
                y = bottom + 10

        # 底部按钮
        online = view.get("online") or {}
        waiting_ready = bool(online.get("ready_next"))
        if result.get("kind") in ("draw", "b_guard"):
            next_label = "重开本局"
        elif result.get("last_hand"):
            next_label = "终局结算"
        else:
            next_label = "下一局"
        if waiting_ready:
            next_label = "等待对方确认"
        button_w = 190
        self._button(
            x2 - 34 - button_w,
            y2 - 64,
            button_w,
            44,
            next_label,
            (lambda: self._run_engine(self.engine.advance)) if not waiting_ready else None,
            style="primary",
            enabled=not waiting_ready,
            font=theme.font(12, bold=True),
        )
        note = "联机模式 · 双方都确认后继续。"
        self._text(
            x1 + 36, y2 - 42,
            note,
            font=theme.font(9), fill=theme.FAINT, anchor="w",
        )

    # ------------------------------------------------------------------
    # 终局
    # ------------------------------------------------------------------

    def _draw_match_over(self, view: dict[str, Any], w: int, h: int) -> None:
        data = view["match_result"]
        scores = data["scores"]
        names = data["names"]
        winner = data["winner"]

        panel_w = min(900, w - 120)
        panel_h = 600
        x1 = w / 2 - panel_w / 2
        y1 = h / 2 - panel_h / 2 - 8
        x2 = x1 + panel_w
        y2 = y1 + panel_h
        self._round_rect(x1, y1 + 6, x2, y2 + 6, 26, fill="#04100c")
        self._round_rect(
            x1, y1, x2, y2, 26,
            fill=theme.PANEL, outline=theme.GOLD_SOFT, width=2,
        )
        self._text(
            w / 2, y1 + 54, "终 局",
            font=theme.font(36, serif=True, bold=True), fill=theme.GOLD_BRIGHT,
        )
        self._text(
            w / 2, y1 + 98,
            "8 局结束" if data["hands_played"] >= 8 else f"{data['hands_played']} 局结束",
            font=theme.font(10), fill=theme.MUTED,
        )
        if winner is None:
            title = "平局"
            color = theme.IVORY
        else:
            title = f"{names[winner]} 获胜"
            color = theme.GOLD_BRIGHT
        self._text(
            w / 2, y1 + 146, title,
            font=theme.font(30, serif=True, bold=True), fill=color,
        )

        # 两张得点卡
        card_w = 320
        card_h = 118
        gap = 26
        start_x = w / 2 - (card_w * 2 + gap) / 2
        card_y = y1 + 188
        for i in range(2):
            cx1 = start_x + i * (card_w + gap)
            cx2 = cx1 + card_w
            is_winner = winner == i
            self._round_rect(
                cx1, card_y, cx2, card_y + card_h, 14,
                fill="#102c24" if not is_winner else "#173d30",
                outline=theme.GOLD if is_winner else theme.PANEL_LINE,
                width=2 if is_winner else 1,
            )
            self._text(
                cx1 + 20, card_y + 28, names[i],
                font=theme.font(14, bold=True),
                fill=theme.IVORY if not is_winner else theme.GOLD_BRIGHT,
                anchor="w",
            )
            self._text(
                cx2 - 20, card_y + 28,
                "东" if i == data.get("dealer") else "西",
                font=theme.font(11, bold=True),
                fill=theme.MUTED, anchor="e",
            )
            self._text(
                cx1 + 20, card_y + 72, f"{scores[i]:,}",
                font=theme.font(30, bold=True), fill=theme.IVORY, anchor="w",
            )
            self._text(
                cx2 - 20, card_y + 82, "总点数",
                font=theme.font(10), fill=theme.MUTED, anchor="e",
            )

        # 供托说明
        text_y = y1 + 332
        award = data.get("kyotaku_award", {})
        if award.get("points", 0) > 0:
            if award.get("split"):
                note = f"末局流局 · 供托 {award['points']} 点由双方平分"
            else:
                to = award.get("to")
                note = f"末局流局 · 供托 {award['points']} 点归 {names[to] if to is not None else '领先者'}"
            self._text(w / 2, text_y, note, font=theme.font(10), fill=theme.GOLD, anchor="center")

        stats = data.get("stats", {})
        rows = [
            ("和牌", "wins"),
            ("自摸", "tsumo"),
            ("荣和", "ron"),
            ("立直", "riichi"),
            ("B 阶段守中", "b_guards"),
        ]
        table_x = w / 2 - 230
        stat_y = y1 + 372
        self._text(table_x - 20, stat_y, "", font=theme.font(9), fill=theme.MUTED)
        for i in range(2):
            self._text(
                table_x + 150 + i * 120, stat_y - 6, names[i],
                font=theme.font(10, bold=True), fill=theme.MUTED, anchor="center",
            )
        for row_idx, (label, key) in enumerate(rows):
            ry = stat_y + 24 + row_idx * 23
            self._text(
                table_x, ry, label,
                font=theme.font(9), fill=theme.MUTED, anchor="w",
            )
            for i in range(2):
                value = stats.get(key, [0, 0])[i]
                self._text(
                    table_x + 150 + i * 120, ry, str(value),
                    font=theme.font(10, bold=True), fill=theme.TEXT, anchor="center",
                )

        # 按钮
        btn_y = y2 - 66
        btn_w = 220
        self._button(
            w / 2 - btn_w / 2,
            btn_y,
            btn_w,
            46,
            "返回首页",
            self._return_to_setup,
            style="primary",
            font=theme.font(12, bold=True),
        )


def run() -> None:
    root = tk.Tk()
    App(root)
    root.mainloop()
