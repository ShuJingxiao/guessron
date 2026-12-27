"""地址检测与联机 URL 辅助。"""
from __future__ import annotations

import ipaddress
import os
import shutil
import socket
import subprocess


def default_ipv4() -> str:
    """返回默认路由网卡的 IPv4；只用于显示局域网地址。"""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect(("8.8.8.8", 80))
        return str(sock.getsockname()[0])
    except OSError:
        return "127.0.0.1"
    finally:
        sock.close()


def tailscale_ipv4() -> str | None:
    """检测 Tailscale 的 IPv4；未安装或未登录时返回 None。"""
    exe = shutil.which("tailscale") or shutil.which("tailscale.exe")
    if not exe:
        for candidate in (
            os.path.normpath(
                os.path.join(
                    os.path.dirname(__file__), "..", "..",
                    "runtime", "tailscale", "tailscale.exe",
                )
            ),
            r"E:\Tailscale\tailscale.exe",
            r"C:\Program Files\Tailscale\tailscale.exe",
        ):
            if os.path.isfile(candidate):
                exe = candidate
                break
    if not exe:
        return None
    try:
        completed = subprocess.run(
            [exe, "ip", "-4"],
            capture_output=True,
            text=True,
            timeout=2.0,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if completed.returncode != 0:
        return None
    for line in completed.stdout.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            ipaddress.IPv4Address(line)
        except ValueError:
            continue
        return line
    return None


def normalize_ws_url(text: str) -> str:
    text = text.strip()
    if not text:
        return text
    if text.startswith("https://"):
        text = "wss://" + text[len("https://"):]
    elif text.startswith("http://"):
        text = "ws://" + text[len("http://"):]
    elif "://" not in text:
        host = text.split("/", 1)[0]
        # 省略端口时给一个常见默认值，方便手动输入 IP。
        if ":" not in host:
            text = f"ws://{host}:8765"
        else:
            text = f"ws://{text}"
    return text.rstrip("/")


__all__ = [
    "default_ipv4",
    "tailscale_ipv4",
    "normalize_ws_url",
]
