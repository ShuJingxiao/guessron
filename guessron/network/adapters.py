"""把房主/同学网络会话包装成界面可用的 engine 适配器。"""
from __future__ import annotations

from typing import Any

from ..engine import EngineError
from .client import NetworkError, RoomClient
from .room import HostRoom


class HostGameAdapter:
    """房主界面使用；动作仍在房主 Tk 线程中由权威 Game 执行。"""

    def __init__(self, room: HostRoom) -> None:
        self.room = room

    def get_view(self) -> dict[str, Any]:
        if self.room.host_view is None:
            return {"mode": "waiting", "pending": {"type": "waiting"}}
        return self.room.host_view

    def preview_discard(self, tile: int) -> dict[str, Any]:
        return self.room.preview_discard(tile)

    def confirm_handoff(self) -> None:
        return None

    def discard(
        self,
        tile: int,
        declare: str | None = None,
        *,
        tsumogiri: bool | None = None,
    ) -> None:
        self.room.host_action(
            {
                "type": "discard",
                "tile": tile,
                "declare": declare,
                "tsumogiri": tsumogiri,
            }
        )

    def tsumo(self) -> None:
        self.room.host_action({"type": "tsumo"})

    def ankan(self, tile: int) -> None:
        self.room.host_action({"type": "ankan", "tile": tile})

    def kakan(self, tile: int) -> None:
        self.room.host_action({"type": "kakan", "tile": tile})

    def respond(self, action: str, chi: tuple[int, int] | None = None) -> None:
        self.room.host_action(
            {
                "type": "respond",
                "action": action,
                "chi": list(chi) if chi is not None else None,
            }
        )

    def b_tsumo(self) -> None:
        self.room.host_action({"type": "b_tsumo"})

    def b_ankan(self, tile: int) -> None:
        self.room.host_action({"type": "b_ankan", "tile": tile})

    def b_discard_drawn(self) -> None:
        self.room.host_action({"type": "b_discard_drawn"})

    def submit_guess(self, tile: int) -> None:
        self.room.host_action({"type": "guess", "tile": tile})

    def advance(self) -> None:
        self.room.host_ready_next()


class GuestGameAdapter:
    """同学界面使用；只发送意图，不发手牌和完整牌局状态。"""

    def __init__(self, client: RoomClient) -> None:
        self.client = client

    def get_view(self) -> dict[str, Any]:
        if self.client.view is None:
            return {"mode": "waiting", "pending": {"type": "waiting"}}
        return self.client.view

    def preview_discard(self, tile: int) -> dict[str, Any]:
        view = self.client.view or {}
        pending = view.get("pending", {})
        for preview in pending.get("discard_previews", []):
            if preview.get("tile") == tile:
                return preview
        raise EngineError("当前不可调用弃牌预览")

    def confirm_handoff(self) -> None:
        return None

    def _send(self, action: dict[str, Any]) -> None:
        try:
            self.client.send_action(action)
        except NetworkError as exc:
            raise EngineError(str(exc)) from exc

    def discard(
        self,
        tile: int,
        declare: str | None = None,
        *,
        tsumogiri: bool | None = None,
    ) -> None:
        self._send(
            {
                "type": "discard",
                "tile": tile,
                "declare": declare,
                "tsumogiri": tsumogiri,
            }
        )

    def tsumo(self) -> None:
        self._send({"type": "tsumo"})

    def ankan(self, tile: int) -> None:
        self._send({"type": "ankan", "tile": tile})

    def kakan(self, tile: int) -> None:
        self._send({"type": "kakan", "tile": tile})

    def respond(self, action: str, chi: tuple[int, int] | None = None) -> None:
        self._send(
            {
                "type": "respond",
                "action": action,
                "chi": list(chi) if chi is not None else None,
            }
        )

    def b_tsumo(self) -> None:
        self._send({"type": "b_tsumo"})

    def b_ankan(self, tile: int) -> None:
        self._send({"type": "b_ankan", "tile": tile})

    def b_discard_drawn(self) -> None:
        self._send({"type": "b_discard_drawn"})

    def submit_guess(self, tile: int) -> None:
        self._send({"type": "guess", "tile": tile})

    def advance(self) -> None:
        try:
            self.client.send_ready_next()
        except NetworkError as exc:
            raise EngineError(str(exc)) from exc


__all__ = ["HostGameAdapter", "GuestGameAdapter"]
