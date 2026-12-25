"""viewexif 入口：呼叫 exiftool、解析中繼資料並啟動雙欄檢視器視窗。"""
import ctypes
import os
import sys
import tkinter as tk
from tkinter import messagebox

import config
import exiftool
import parsing
import viewer


def _set_app_id():
    try:
        fn = ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID
        fn.argtypes = [ctypes.c_wchar_p]
        fn.restype = ctypes.c_long
        fn("Artin0123.windows-setup.viewexif")
    except Exception:
        pass


def _window_icon_path():
    ico = os.path.join(config.APP_DIR, "viewexif.ico")
    return ico if os.path.isfile(ico) else os.path.join(config.APP_DIR, "viewexif.exe")


def _show_error(msg):
    root = tk.Tk()
    root.withdraw()
    viewer.apply_window_icon(root, _window_icon_path())
    messagebox.showinfo("viewexif", msg, parent=root)
    root.destroy()


def main(argv=None):
    ctypes.windll.shcore.SetProcessDpiAwareness(1)
    _set_app_id()
    args = sys.argv[1:] if argv is None else list(argv)

    if not args:
        _show_error("用法：viewexif <圖片檔>（也可把圖片拖放到本程式上）")
        return 1

    target = args[0]
    if not os.path.isfile(target):
        _show_error(f"找不到檔案：\n{target}")
        return 1

    raw_json, err = exiftool.run_exiftool(target, config.APP_DIR)
    if err is not None:
        _show_error(err)
        return 1

    rows = parsing.build_rows(raw_json)
    if rows is None:
        _show_error("無法解析 exiftool 的輸出。")
        return 1

    cfg_path = os.path.join(config.APP_DIR, "config.json")
    cfg = config.load(cfg_path)
    saved_cfg = dict(cfg)

    root = tk.Tk()
    root.withdraw()  # 先隱藏建窗並套用深色標題列，避免 Win10 初次顯示為淺色
    root.title(f"Metadata: {os.path.basename(target)}")
    root.minsize(config.DEFAULT_WIDTH, config.DEFAULT_HEIGHT)
    root.configure(bg=viewer.BG)
    viewer.apply_scrollbar_theme(root)

    geo = config.parse_geometry(cfg.get("geometry"))
    vx, vy = root.winfo_vrootx(), root.winfo_vrooty()
    vw, vh = root.winfo_vrootwidth(), root.winfo_vrootheight()
    if geo and vx <= geo[2] < vx + vw and vy <= geo[3] < vy + vh:
        root.geometry(cfg["geometry"])
    else:
        cx = max(0, (root.winfo_screenwidth() - config.DEFAULT_WIDTH) // 2)
        cy = max(0, (root.winfo_screenheight() - config.DEFAULT_HEIGHT) // 2)
        root.geometry(f"{config.DEFAULT_WIDTH}x{config.DEFAULT_HEIGHT}+{cx}+{cy}")

    v = viewer.Viewer(root, rows, wrap=cfg.get("wrap", True))
    v.pack(fill="both", expand=True)

    def on_close():
        cfg["wrap"] = v.wrap
        if root.state() == "normal":
            cfg["geometry"] = root.geometry()
        if cfg != saved_cfg or not os.path.exists(cfg_path):
            config.save(cfg_path, cfg)
        root.destroy()

    root.protocol("WM_DELETE_WINDOW", on_close)
    viewer.apply_window_icon(root, _window_icon_path())
    viewer.apply_dark_titlebar(root)
    root.deiconify()
    v.val_text.focus_set()
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
