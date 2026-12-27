"""最小 WebSocket（RFC 6455）实现，只用 Python 标准库。

用于房主内置服务与同学端之间的 JSON 文本帧。支持 ws:// 与 wss://，
不依赖第三方网络库，方便单文件部署和 Tailscale 虚拟网络连接。
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import socket
import ssl
import struct
import threading
from typing import Any
from urllib.parse import urlparse


class WSError(Exception):
    """WebSocket 握手或连接错误。"""


class WSClosed(WSError):
    """连接已关闭。"""


MAX_MESSAGE_BYTES = 2 * 1024 * 1024
MAX_HANDSHAKE_BYTES = 64 * 1024
_WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


def _recv_exact(sock: socket.socket, count: int) -> bytes:
    data = bytearray()
    while len(data) < count:
        chunk = sock.recv(count - len(data))
        if not chunk:
            raise WSClosed("连接已关闭")
        data.extend(chunk)
    return bytes(data)


def _read_http_headers(sock: socket.socket) -> bytes:
    data = bytearray()
    while not data.endswith(b"\r\n\r\n"):
        chunk = sock.recv(1)
        if not chunk:
            raise WSHandshakeError("握手期间连接已关闭")
        data.extend(chunk)
        if len(data) > MAX_HANDSHAKE_BYTES:
            raise WSHandshakeError("握手头过长")
    return bytes(data)


class WSHandshakeError(WSError):
    """HTTP Upgrade 握手失败。"""


def _headers_from_http(raw: bytes) -> tuple[str, dict[str, str]]:
    text = raw.decode("latin-1")
    lines = text.split("\r\n")
    first = lines[0] if lines else ""
    headers: dict[str, str] = {}
    for line in lines[1:]:
        if not line:
            continue
        if ":" not in line:
            continue
        key, value = line.split(":", 1)
        headers[key.strip().lower()] = value.strip()
    return first, headers


class WebSocket:
    """线程安全的阻塞 WebSocket 连接。只处理文本消息。"""

    def __init__(self, sock: socket.socket, *, is_client: bool) -> None:
        self.sock = sock
        self.is_client = is_client
        self._send_lock = threading.Lock()
        self._closed = False

    # ------------------------------------------------------------------
    # 握手
    # ------------------------------------------------------------------
    @classmethod
    def accept(cls, sock: socket.socket) -> "WebSocket":
        raw = _read_http_headers(sock)
        first, headers = _headers_from_http(raw)
        parts = first.split()
        if len(parts) < 2 or parts[0].upper() != "GET":
            raise WSHandshakeError("请求不是 WebSocket Upgrade")
        if headers.get("upgrade", "").lower() != "websocket":
            raise WSHandshakeError("缺少 Upgrade: websocket")
        if "upgrade" not in headers.get("connection", "").lower():
            raise WSHandshakeError("缺少 Connection: Upgrade")
        key = headers.get("sec-websocket-key")
        if not key:
            raise WSHandshakeError("缺少 Sec-WebSocket-Key")
        accept_value = base64.b64encode(
            hashlib.sha1((key + _WS_GUID).encode("ascii")).digest()
        ).decode("ascii")
        response = (
            "HTTP/1.1 101 Switching Protocols\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Accept: {accept_value}\r\n"
            "\r\n"
        )
        sock.sendall(response.encode("ascii"))
        return cls(sock, is_client=False)

    @classmethod
    def connect(cls, url: str, *, timeout: float = 5.0) -> "WebSocket":
        parsed = urlparse(url.strip())
        if parsed.scheme not in ("ws", "wss"):
            raise WSHandshakeError("地址必须使用 ws:// 或 wss://")
        host = parsed.hostname
        if not host:
            raise WSHandshakeError("地址缺少主机名")
        secure = parsed.scheme == "wss"
        port = parsed.port or (443 if secure else 80)
        try:
            sock = socket.create_connection((host, port), timeout=timeout)
        except OSError as exc:
            raise WSError(f"连接不到 {host}:{port}：{exc}") from exc
        if secure:
            context = ssl.create_default_context()
            try:
                sock = context.wrap_socket(sock, server_hostname=host)
            except OSError as exc:
                sock.close()
                raise WSError(f"TLS 握手失败：{exc}") from exc
        key = base64.b64encode(os.urandom(16)).decode("ascii")
        path = parsed.path or "/"
        if parsed.query:
            path += "?" + parsed.query
        port_part = ""
        if (secure and port != 443) or (not secure and port != 80):
            port_part = f":{port}"
        request = (
            f"GET {path} HTTP/1.1\r\n"
            f"Host: {host}{port_part}\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            "Sec-WebSocket-Version: 13\r\n"
            "\r\n"
        )
        try:
            sock.sendall(request.encode("ascii"))
            raw = _read_http_headers(sock)
        except OSError as exc:
            sock.close()
            raise WSError(f"WebSocket 握手失败：{exc}") from exc
        first, headers = _headers_from_http(raw)
        status_parts = first.split()
        if len(status_parts) < 2 or status_parts[1] != "101":
            sock.close()
            raise WSHandshakeError(f"服务器未接受 WebSocket：{first}")
        expected = base64.b64encode(
            hashlib.sha1((key + _WS_GUID).encode("ascii")).digest()
        ).decode("ascii")
        if headers.get("sec-websocket-accept") != expected:
            sock.close()
            raise WSHandshakeError("WebSocket 握手校验失败")
        sock.settimeout(None)
        return cls(sock, is_client=True)

    # ------------------------------------------------------------------
    # 发送
    # ------------------------------------------------------------------
    def _send_frame(self, opcode: int, payload: bytes) -> None:
        if self._closed:
            raise WSClosed("连接已关闭")
        header = bytearray()
        header.append(0x80 | (opcode & 0x0F))
        length = len(payload)
        mask_bit = 0x80 if self.is_client else 0x00
        if length < 126:
            header.append(mask_bit | length)
        elif length <= 0xFFFF:
            header.append(mask_bit | 126)
            header.extend(struct.pack(">H", length))
        else:
            header.append(mask_bit | 127)
            header.extend(struct.pack(">Q", length))
        if self.is_client:
            mask = os.urandom(4)
            header.extend(mask)
            payload = bytes(byte ^ mask[i % 4] for i, byte in enumerate(payload))
        try:
            with self._send_lock:
                self.sock.sendall(bytes(header) + payload)
        except OSError as exc:
            raise WSClosed(f"发送失败：{exc}") from exc

    def send_text(self, text: str) -> None:
        self._send_frame(0x1, text.encode("utf-8"))

    def send_json(self, message: dict[str, Any]) -> None:
        self.send_text(json.dumps(message, ensure_ascii=False, separators=(",", ":")))

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            # 发送关闭帧；连接已坏时忽略。
            header = bytearray([0x88])
            if self.is_client:
                header.append(0x80)
                header.extend(os.urandom(4))
            else:
                header.append(0)
            self.sock.sendall(bytes(header))
        except OSError:
            pass
        try:
            self.sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        try:
            self.sock.close()
        except OSError:
            pass

    # ------------------------------------------------------------------
    # 接收
    # ------------------------------------------------------------------
    def _recv_frame(self) -> tuple[bool, int, bytes]:
        header = _recv_exact(self.sock, 2)
        first, second = header[0], header[1]
        fin = bool(first & 0x80)
        opcode = first & 0x0F
        masked = bool(second & 0x80)
        length = second & 0x7F
        if length == 126:
            length = struct.unpack(">H", _recv_exact(self.sock, 2))[0]
        elif length == 127:
            length = struct.unpack(">Q", _recv_exact(self.sock, 8))[0]
        if length > MAX_MESSAGE_BYTES:
            raise WSClosed("消息过大")
        mask = _recv_exact(self.sock, 4) if masked else None
        payload = _recv_exact(self.sock, length)
        if mask:
            payload = bytes(byte ^ mask[i % 4] for i, byte in enumerate(payload))
        return fin, opcode, payload

    def recv_text(self) -> str:
        fragments = bytearray()
        message_opcode: int | None = None
        while True:
            try:
                fin, opcode, payload = self._recv_frame()
            except WSClosed:
                raise
            except OSError as exc:
                raise WSClosed(f"连接错误：{exc}") from exc
            if opcode == 0x8:
                raise WSClosed("对方关闭连接")
            if opcode == 0x9:
                self._send_frame(0xA, payload)
                continue
            if opcode == 0xA:
                continue
            if opcode == 0x1:
                message_opcode = 0x1
                fragments = bytearray(payload)
            elif opcode == 0x0:
                if message_opcode != 0x1:
                    raise WSClosed("无效的续帧")
                fragments.extend(payload)
            else:
                raise WSClosed(f"不支持的帧类型：{opcode}")
            if fin:
                try:
                    return fragments.decode("utf-8")
                except UnicodeDecodeError as exc:
                    raise WSClosed("收到无效的 UTF-8 文本") from exc


__all__ = ["WSClosed", "WSError", "WSHandshakeError", "WebSocket"]
