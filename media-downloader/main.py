"""入口：DPI 感知必須在 tk.Tk() 之前（高 DPI 下文字不糊），
之後建 root、套深色主題、開主視窗。"""
import ctypes


def _dpi_awareness():
    """SetProcessDpiAwareness(1)：System DPI 感知（shcore 為 Win 8.1+ API，
    Python 3.15 的地板是 Win10，必在）。已被相容性設定指過時只是回傳錯誤碼，不丟例外。"""
    ctypes.windll.shcore.SetProcessDpiAwareness(1)


def _set_app_id():
    """設定獨立的 AppUserModelID，避免與其他透過 python.exe 啟動的視窗合併工作列圖示。"""
    try:
        fn = ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID
        fn.argtypes = [ctypes.c_wchar_p]
        fn.restype = ctypes.c_long
        fn("Artin0123.windows-setup.media-downloader")
    except Exception:
        pass


def main():
    _dpi_awareness()
    _set_app_id()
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
