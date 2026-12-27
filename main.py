"""程序入口：python main.py"""
from __future__ import annotations

import ctypes
import os
import sys


def enable_windows_dpi_awareness() -> None:
    if os.name != "nt":
        return
    try:
        # Windows 10/11：让 Tk 窗口在高 DPI 屏幕上清晰显示。
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass


def main() -> int:
    enable_windows_dpi_awareness()
    import tkinter as tk
    from guessron.ui.app import App

    root = tk.Tk()
    root.option_add("*tearOff", False)
    App(root)
    root.mainloop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
