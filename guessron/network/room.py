"""房主电脑内嵌的权威房间服务。

房主界面线程拥有唯一的 Game 实例；网络线程只负责 WebSocket 收发，
收到的事件通过队列交给界面线程处理，避免并发修改牌局。
"""
from __future__ import annotations

import json
import queue
import secrets
import socket
import threading
from typing import Any

from ..engine import EngineError, Game
from .protocol import PROTOCOL_VERSION, apply_action
from .ws import WSClosed, WSError, WebSocket


class HostRoom:
    def __init__(
        self,
        host_name: str,
        *,
        bind_host: str = "0.0.0.0",
        port: int = 8765,
        seed: int | None = None,
        initial_dealer: int | None = None,
    ) -> None:
        self.host_name = host_name.strip() or "房主"
        self._seed = seed
        self._initial_dealer = initial_dealer
        self.token = secrets.token_hex(4).upper()
        self.version = 0
        self.events: queue.Queue[tuple[Any, ...]] = queue.Queue()
        self._stop = threading.Event()
        self.guest_conn: WebSocket | None = None
        self.guest_name = ""
        self.guest_ready = False
        self.host_ready = False
        self.started = False
        self.engine: Game | None = None
        self.host_view: dict[str, Any] | None = None
        self.next_ready = [False, False]
        self.last_error = ""

        self._listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._listener.bind((bind_host, port))
        self._listener.listen(4)
        self._listener.settimeout(0.5)
        self.port = int(self._listener.getsockname()[1])
        self._thread = threading.Thread(
            target=self._accept_loop, name="guessron-host", daemon=True
        )
        self._thread.start()

    # ------------------------------------------------------------------
    # 网络线程
    # ------------------------------------------------------------------
    def _accept_loop(self) -> None:
        while not self._stop.is_set():
            try:
                sock, _addr = self._listener.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            sock.settimeout(10.0)
            threading.Thread(
                target=self._client_thread,
                args=(sock,),
                name="guessron-guest",
                daemon=True,
            ).start()

    def _client_thread(self, sock: socket.socket) -> None:
        ws: WebSocket | None = None
        try:
            ws = WebSocket.accept(sock)
            sock.settimeout(None)
            while not self._stop.is_set():
                text = ws.recv_text()
                try:
                    message = json.loads(text)
                except json.JSONDecodeError:
                    self._events_put(("protocol_error", ws, "消息不是合法 JSON"))
                    continue
                if not isinstance(message, dict):
                    self._events_put(("protocol_error", ws, "消息必须是对象"))
                    continue
                self._events_put(("message", ws, message))
        except (WSError, OSError):
            pass
        finally:
            if ws is not None:
                self._events_put(("disconnect", ws))
                ws.close()
            else:
                try:
                    sock.close()
                except OSError:
                    pass

    def _events_put(self, event: tuple[Any, ...]) -> None:
        self.events.put(event)

    # ------------------------------------------------------------------
    # 界面线程调用的公开接口
    # ------------------------------------------------------------------
    def poll(self) -> bool:
        """在 Tk 主线程处理网络事件；返回牌局/大厅状态是否改变。"""
        changed = False
        for _ in range(200):
            try:
                event = self.events.get_nowait()
            except queue.Empty:
                break
            kind = event[0]
            if kind == "message":
                changed = self._handle_message(event[1], event[2]) or changed
            elif kind == "protocol_error":
                self._send_error(event[1], None, event[2])
            elif kind == "disconnect":
                changed = self._handle_disconnect(event[1]) or changed
        return changed

    def set_host_ready(self, ready: bool | None = None) -> None:
        if self.started:
            return
        self.host_ready = (not self.host_ready) if ready is None else bool(ready)
        self._send_lobby()
        self._try_start()

    def host_ready_next(self) -> None:
        if not self.started or self.engine is None:
            raise EngineError("牌局尚未开始")
        if self.engine.pending.get("type") != "hand_over":
            raise EngineError("现在不可确认下一局")
        if self.next_ready[0]:
            return
        self.next_ready[0] = True
        self._after_next_ready()

    def host_action(self, action: Any) -> None:
        if not self.started or self.engine is None:
            raise EngineError("牌局尚未开始")
        apply_action(self.engine, action)
        self.version += 1
        self._broadcast_state()

    def preview_discard(self, tile: int) -> dict[str, Any]:
        if not self.started or self.engine is None:
            raise EngineError("牌局尚未开始")
        return self.engine.preview_discard(tile)

    def close(self) -> None:
        self._stop.set()
        try:
            self._listener.close()
        except OSError:
            pass
        conn = self.guest_conn
        if conn is not None:
            self._send(conn, {"type": "closed", "message": "房主已结束房间"})
        self.guest_conn = None
        if conn is not None:
            try:
                conn.close()
            except OSError:
                pass
        self.engine = None
        self.host_view = None

    # ------------------------------------------------------------------
    # 消息处理
    # ------------------------------------------------------------------
    def _handle_message(self, conn: WebSocket, message: dict[str, Any]) -> bool:
        kind = message.get("type")
        if kind == "join":
            return self._handle_join(conn, message)
        if self.guest_conn is not conn:
            self._send_error(conn, message.get("request_id"), "尚未加入房间")
            return False
        if kind == "ready":
            return self._handle_ready(conn, message)
        if kind == "action":
            return self._handle_action(conn, message)
        if kind == "ready_next":
            return self._handle_ready_next(conn, message)
        if kind == "ping":
            self._send(conn, {"type": "pong"})
            return False
        self._send_error(conn, message.get("request_id"), "未知消息类型")
        return False

    def _handle_join(self, conn: WebSocket, message: dict[str, Any]) -> bool:
        if message.get("protocol") not in (None, PROTOCOL_VERSION):
            self._send_error(conn, message.get("request_id"), "协议版本不匹配")
            conn.close()
            return False
        token = str(message.get("token", "")).strip().upper()
        if token != self.token:
            self._send_error(conn, message.get("request_id"), "房间令牌错误")
            conn.close()
            return False
        name = str(message.get("name", "")).strip()[:20] or "同学"
        old = self.guest_conn
        if old is not None and old is not conn:
            # 重连：关闭旧连接，保留房间和已经开始的牌局。
            self._send(old, {"type": "closed", "message": "同一座位已在其他连接重连"})
            try:
                old.close()
            except OSError:
                pass
        self.guest_conn = conn
        self.guest_name = name
        if not self.started:
            self.guest_ready = False
        self._send(
            conn,
            {
                "type": "welcome",
                "seat": 1,
                "room": self.token,
                "name": name,
                "protocol": PROTOCOL_VERSION,
            },
        )
        if self.started and self.engine is not None:
            self._refresh_host_view()
            self._send_state(conn)
        else:
            self._send_lobby()
        return True

    def _handle_ready(self, conn: WebSocket, message: dict[str, Any]) -> bool:
        if self.started:
            return False
        self.guest_ready = bool(message.get("ready", True))
        self._send_lobby()
        self._try_start()
        return True

    def _handle_action(self, conn: WebSocket, message: dict[str, Any]) -> bool:
        request_id = message.get("request_id")
        if not self.started or self.engine is None:
            self._send_error(conn, request_id, "牌局尚未开始")
            return False
        version = message.get("version")
        if not isinstance(version, int) or version != self.version:
            self._send_error(conn, request_id, "状态已更新，请稍后重试")
            return False
        try:
            apply_action(self.engine, message.get("action"))
        except EngineError as exc:
            self._send_error(conn, request_id, str(exc))
            return False
        self.version += 1
        self._broadcast_state()
        return True

    def _handle_ready_next(self, conn: WebSocket, message: dict[str, Any]) -> bool:
        if not self.started or self.engine is None:
            return False
        if self.engine.pending.get("type") != "hand_over":
            return False
        if not self.next_ready[1]:
            self.next_ready[1] = True
            self._after_next_ready()
        return True

    def _handle_disconnect(self, conn: WebSocket) -> bool:
        if conn is not self.guest_conn:
            return False
        self.guest_conn = None
        if not self.started:
            self.guest_ready = False
        if self.started and self.engine is not None:
            self._refresh_host_view()
        return True

    # ------------------------------------------------------------------
    # 大厅与牌局
    # ------------------------------------------------------------------
    def _try_start(self) -> bool:
        if (
            self.started
            or not self.host_ready
            or not self.guest_ready
            or self.guest_conn is None
            or not self.guest_name
        ):
            return False
        self.engine = Game(
            (self.host_name, self.guest_name),
            seed=self._seed,
            initial_dealer=self._initial_dealer,
        )
        self.started = True
        self.next_ready = [False, False]
        self.version = 1
        self._broadcast_state()
        return True

    def _after_next_ready(self) -> None:
        assert self.engine is not None
        if self.next_ready[0] and self.next_ready[1]:
            self.engine.advance()
            self.next_ready = [False, False]
        self.version += 1
        self._broadcast_state()

    def _broadcast_state(self) -> None:
        if self.engine is None:
            return
        self._refresh_host_view()
        if self.guest_conn is not None:
            self._send_state(self.guest_conn)

    def _refresh_host_view(self) -> None:
        if self.engine is None:
            self.host_view = None
            return
        view = self.engine.get_view_for(0, suppress_handoff=True, online=True)
        view["online"] = {
            "seat": 0,
            "is_host": True,
            "ready_next": self.next_ready[0],
            "ready_next_both": self.next_ready[0] and self.next_ready[1],
            "guest_online": self.guest_conn is not None,
        }
        self.host_view = view

    def _send_state(self, conn: WebSocket) -> None:
        if self.engine is None:
            return
        view = self.engine.get_view_for(1, suppress_handoff=True, online=True)
        view["online"] = {
            "seat": 1,
            "is_host": False,
            "ready_next": self.next_ready[1],
            "ready_next_both": self.next_ready[0] and self.next_ready[1],
            "guest_online": True,
        }
        self._send(
            conn,
            {"type": "state", "version": self.version, "view": view},
        )

    def _send_lobby(self) -> None:
        if self.guest_conn is None or self.started:
            return
        self._send(
            self.guest_conn,
            {
                "type": "lobby",
                "host_name": self.host_name,
                "guest_name": self.guest_name,
                "host_ready": self.host_ready,
                "guest_ready": self.guest_ready,
                "connected": True,
            },
        )

    def _send(self, conn: WebSocket, message: dict[str, Any]) -> bool:
        try:
            conn.send_json(message)
            return True
        except (WSError, OSError):
            return False

    def _send_error(
        self,
        conn: WebSocket,
        request_id: Any,
        message: str,
    ) -> None:
        self.last_error = message
        self._send(
            conn,
            {"type": "error", "request_id": request_id, "message": message},
        )

    def _send_guest_error(self, conn: WebSocket, message: str) -> None:
        self._send_error(conn, None, message)


__all__ = ["HostRoom"]
