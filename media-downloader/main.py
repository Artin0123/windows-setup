"""入口：DPI 感知必須在 tk.Tk() 之前（高 DPI 下文字不糊），
之後建 root、套深色主題、開主視窗。"""
import ctypes


def _dpi_awareness():
    """SetProcessDpiAwareness(1)：Per-Monitor DPI 感知（shcore 為 Win 8.1+ API，
    Python 3.15 的地板是 Win10，必在）。已被相容性設定指過時只是回傳錯誤碼，不丟例外。"""
    ctypes.windll.shcore.SetProcessDpiAwareness(1)


def main():
    _dpi_awareness()
    import tkinter as tk
    import gui
    import theme
    root = tk.Tk()
    root.withdraw()  # 先隱藏建窗並套用深色標題列，避免 Win10 初次顯示為淺色
    theme.apply(root)
    gui.App(root)
    root.deiconify()
    root.mainloop()


if __name__ == "__main__":
    main()
