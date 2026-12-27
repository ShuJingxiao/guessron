"""同学端后台网络客户端。"""
from __future__ import annotations

import json
import queue
import threading
from typing import Any

from .protocol import PROTOCOL_VERSION
from .ws import WSClosed, WSError, WebSocket


class NetworkError(Exception):
    """界面层可显示的连接错误。"""


class RoomClient:
    """连接房主的 WebSocket 客户端；网络收发全部在后台线程。"""

    def __init__(self, url: str, token: str, name: str) -> None:
        self.url = url.strip()
        self.token = token.strip().upper()
        self.name = name.strip() or "同学"
        self.events: queue.Queue[tuple[Any, ...]] = queue.Queue()
        self.view: dict[str, Any] | None = None
        self.lobby: dict[str, Any] | None = None
        self.version = 0
        self.seat = 1
        self.host_name = ""
        self.connected = False
        self.last_error = ""
        self._ws: WebSocket | None = None
        self._ws_lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._request_seq = 0
        self._closed_by_user = False
        self._generation = 0

    # ------------------------------------------------------------------
    # 生命周期
    # ------------------------------------------------------------------
    def connect(self) -> None:
        if (
            self._thread is not None
            and self._thread.is_alive()
            and not self._stop.is_set()
        ):
            return
        self._closed_by_user = False
        self._stop.clear()
        self._generation += 1
        generation = self._generation
        self._thread = threading.Thread(
            target=self._run,
            args=(generation,),
            name="guessron-client",
            daemon=True,
        )
        self._thread.start()

    def reconnect(self) -> None:
        self.disconnect()
        self.view = None
        self.lobby = None
        self.version = 0
        self.connected = False
        self.connect()

    def disconnect(self) -> None:
        self._closed_by_user = True
        self._generation += 1
        self._stop.set()
        with self._ws_lock:
            ws = self._ws
            self._ws = None
        if ws is not None:
            try:
                ws.close()
            except OSError:
                pass
        self.connected = False

    def close(self) -> None:
        self.disconnect()

    def poll(self) -> bool:
        changed = False
        while True:
            try:
                event = self.events.get_nowait()
            except queue.Empty:
                break
            changed = True
        return changed

    def event_list(self) -> list[tuple[Any, ...]]:
        events: list[tuple[Any, ...]] = []
        while True:
            try:
                events.append(self.events.get_nowait())
            except queue.Empty:
                break
        return events

    def _run(self, generation: int) -> None:
        ws: WebSocket | None = None
        try:
            ws = WebSocket.connect(self.url, timeout=6.0)
            with self._ws_lock:
                self._ws = ws
            self.connected = True
            self.last_error = ""
            self.events.put(("connected",))
            ws.send_json(
                {
                    "type": "join",
                    "token": self.token,
                    "name": self.name,
                    "protocol": PROTOCOL_VERSION,
                }
            )
            while not self._stop.is_set():
                text = ws.recv_text()
                try:
                    message = json.loads(text)
                except json.JSONDecodeError:
                    self.last_error = "消息解析失败"
                    self.events.put(("error", self.last_error))
                    continue
                if not isinstance(message, dict):
                    continue
                self._handle_message(message)
        except (WSError, OSError) as exc:
            self.last_error = str(exc) or "与房主连接断开"
        finally:
            self.connected = False
            with self._ws_lock:
                if self._ws is ws:
                    self._ws = None
            if ws is not None:
                try:
                    ws.close()
                except OSError:
                    pass
            if generation == self._generation and not self._closed_by_user:
                self.events.put(("disconnected", self.last_error or "与房主连接断开"))

    def _handle_message(self, message: dict[str, Any]) -> None:
        kind = message.get("type")
        if kind == "welcome":
            self.seat = int(message.get("seat", 1))
            self.host_name = str(message.get("host_name", self.host_name))
            self.events.put(("welcome", message))
        elif kind == "lobby":
            self.lobby = message
            self.host_name = str(message.get("host_name", self.host_name))
            self.events.put(("lobby", message))
        elif kind == "state":
            self.view = message.get("view")
            version = message.get("version")
            if isinstance(version, int):
                self.version = version
            self.events.put(("state", message))
        elif kind == "error":
            self.last_error = str(message.get("message", "操作失败"))
            self.events.put(("error", self.last_error))
        elif kind == "closed":
            self.last_error = str(message.get("message", "房主已结束房间"))
            self._closed_by_user = True
            self.events.put(("closed", self.last_error))
        elif kind == "pong":
            return

    # ------------------------------------------------------------------
    # 发送
    # ------------------------------------------------------------------
    def _send(self, message: dict[str, Any]) -> bool:
        with self._ws_lock:
            ws = self._ws
        if ws is None or not self.connected:
            raise NetworkError("尚未连接房主")
        try:
            ws.send_json(message)
            return True
        except (WSError, OSError) as exc:
            self.connected = False
            self.events.put(("disconnected", str(exc) or "与房主连接断开"))
            raise NetworkError("与房主连接断开") from exc

    def send_ready(self, ready: bool = True) -> None:
        self._send({"type": "ready", "ready": bool(ready)})

    def send_ready_next(self) -> None:
        self._send({"type": "ready_next"})

    def send_action(self, action: dict[str, Any]) -> None:
        self._request_seq += 1
        self._send(
            {
                "type": "action",
                "request_id": f"c{self._request_seq}",
                "version": self.version,
                "action": action,
            }
        )

    def send_ping(self) -> None:
        self._send({"type": "ping"})


__all__ = ["NetworkError", "RoomClient"]
