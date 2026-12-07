"""入口：DPI 感知必須在 tk.Tk() 之前（高 DPI 下文字不糊），
之後建 root、套深色主題、開主視窗。"""
import ctypes
import sys


def _dpi_awareness():
    """SetProcessDpiAwareness(1)（Per-Monitor 失敗退 SetProcessDPIAware）。"""
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
        return
    except Exception:
        pass
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass


def main():
    _dpi_awareness()
    import tkinter as tk
    import gui
    import theme
    root = tk.Tk()
    theme.apply(root)
    gui.App(root)
    root.mainloop()


if __name__ == "__main__":
    main()
