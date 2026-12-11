"""agy-switch 入口點（由 agy-switch.exe 或 python main.py 啟動）。"""

from __future__ import annotations

import tkinter as tk

import gui


def main() -> int:
    gui.apply_windows_dpi()
    gui.apply_app_id()
    root = tk.Tk()
    gui.App(root)
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
