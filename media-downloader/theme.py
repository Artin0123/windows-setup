"""深色主題：字型、色板、clam 樣式、深色標題列與 dark_entry / dark_text 工廠。

字體：固定微軟雅黑 11（全 UI 一致，含表頭——clam 對 TNotebook.Tab 的 selected
狀態有預設 padding map（選中分頁會縮小）、Treeview.Heading 內建 TkHeadingFont
（比 11 小），都必須明確覆寫）。間距與欄寬用 px() 依顯示縮放等比放大。
只管外觀；不匯入業務邏輯。ttk 深色必切 clam（Windows 預設 vista/xpnative
會無視背景色）。
"""
import ctypes
import os
import tkinter as tk
import tkinter.font as tkfont
from tkinter import ttk

FONT_FAMILY = "Microsoft YaHei"


def _dpi_scale():
    """系統顯示縮放（100% = 1.0）。DPI 感知未開或取不到時以 100% 計。"""
    try:
        dpi = ctypes.windll.user32.GetDpiForSystem()
    except Exception:
        dpi = 96
    if not dpi or dpi <= 0:
        dpi = 96
    return dpi / 96.0


SCALE = _dpi_scale()                 # 間距 / 欄寬 / 視窗尺寸的等比係數
FONT_SIZE = 11                        # 字型固定 11（與 C# 版同一標準；不隨縮放放大）
FONT = (FONT_FAMILY, FONT_SIZE)


def px(v):
    """邏輯像素 → 實際像素（依顯示縮放等比放大；100% 時原樣）。"""
    return int(round(v * SCALE))


# Windows 深色配色，不做圓角與自繪控制項
BG = "#1e1e1e"        # 視窗底
PANEL = "#252526"     # 面板 / 狀態列
ENTRY_BG = "#2b2b2b"  # 輸入框
TEXT = "#e0e0e0"
DIM = "#909090"
BORDER = "#3c3c3c"
BTN_BG = "#333333"
BTN_ACTIVE = "#3f3f3f"
ACCENT = "#0078d7"    # 選取 / 焦點
SEL_FG = "#ffffff"
TREE_ROW = "#262626"
TREE_ALT = "#2c2c2c"
HEAD_BG = "#333333"
OK = "#3fb950"        # 下載完成（綠）
ERR = "#f14c4d"       # 下載失敗（紅）
OPT_ON = "#264f78"    # 參數管理：已套用選項的高亮底色

ICO = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                   "media-downloader.ico")

TAB_PAD = (px(14), px(5))          # 分頁標籤內距（所有狀態一致）
BTN_PAD = (px(10), px(3))          # 按鈕內距
ROW_PAD = px(6)                   # Treeview 行高餘裕（linespace 之上：防高 DPI 中文切邊，實測校準）


def apply(root):
    """套用 clam 深色樣式與視窗外觀；回傳 ttk.Style。"""
    style = ttk.Style(root)
    style.theme_use("clam")
    root.configure(bg=BG)

    style.configure(".", background=BG, foreground=TEXT, font=FONT,
                    bordercolor=BORDER, lightcolor=BTN_BG, darkcolor=BTN_BG)
    style.configure("TFrame", background=BG)
    style.configure("TLabel", background=BG, foreground=TEXT)
    style.configure("Dim.TLabel", background=BG, foreground=DIM)
    style.configure("Status.TLabel", background=PANEL, foreground=DIM)

    style.configure("TButton", background=BTN_BG, foreground=TEXT,
                    relief="flat", borderwidth=1, focusthickness=1,
                    padding=BTN_PAD)
    style.map("TButton",
              background=[("disabled", BG), ("active", BTN_ACTIVE)],
              foreground=[("disabled", DIM)])

    style.configure("TRadiobutton", background=BG, foreground=TEXT,
                    focuscolor=BG)
    style.map("TRadiobutton",
              background=[("active", BG)],
              foreground=[("disabled", DIM)],
              indicatorcolor=[("selected", ACCENT), ("!selected", ENTRY_BG)])

    style.configure("TNotebook", background=BG, borderwidth=0, tabmargins=(0, 0, 0, 0))
    style.configure("TNotebook.Tab", background=BTN_BG, foreground=TEXT,
                    padding=TAB_PAD, borderwidth=0)
    style.map("TNotebook.Tab",
              padding=[("selected", TAB_PAD)],      # 蓋掉 clam 預設：選中分頁不縮小
              background=[("selected", ACCENT), ("active", BTN_ACTIVE)],
              foreground=[("selected", SEL_FG), ("disabled", DIM)])

    # Treeview 行高依字體 linespace 動態計算（防高 DPI 下中文被切邊）
    f = tkfont.Font(root=root, family=FONT_FAMILY, size=FONT_SIZE)
    rowheight = f.metrics("linespace") + ROW_PAD
    style.configure("Treeview", background=TREE_ROW, foreground=TEXT,
                    fieldbackground=TREE_ROW, rowheight=rowheight,
                    borderwidth=0, relief="flat")
    style.map("Treeview",
              background=[("selected", ACCENT)],
              foreground=[("selected", SEL_FG)])
    # 表頭水平 padding = 2：Tk 畫儲存格文字時有 2px 固定内縮，表頭要跟它
    # 同基準線（實測同一字串下表頭 padding 0 → 内容右移 2px；6 → 左移 4px）
    style.configure("Treeview.Heading", background=HEAD_BG, foreground=TEXT,
                    relief="flat", padding=(px(2), px(3)), font=FONT)   # clam 內建 TkHeadingFont 較小，必須明確覆寫
    style.map("Treeview.Heading", background=[("active", BTN_ACTIVE)])

    for orient in ("Vertical", "Horizontal"):
        name = orient + ".TScrollbar"
        style.configure(name, background=BTN_BG, troughcolor=BG,
                        bordercolor=BG, arrowcolor=DIM, relief="flat")
        style.map(name, background=[("active", BTN_ACTIVE)])

    set_icon(root)
    return style


def dark_entry(parent, **kw):
    """深色單行輸入框（含游標與選區顏色；原生 tk.Entry 不會自己處理這些）。"""
    kw.setdefault("bg", ENTRY_BG)
    kw.setdefault("fg", TEXT)
    kw.setdefault("insertbackground", TEXT)          # 游標
    kw.setdefault("selectbackground", ACCENT)        # 選區
    kw.setdefault("selectforeground", SEL_FG)
    kw.setdefault("disabledbackground", BG)
    kw.setdefault("disabledforeground", DIM)
    kw.setdefault("highlightthickness", 1)
    kw.setdefault("highlightbackground", BORDER)
    kw.setdefault("highlightcolor", ACCENT)
    kw.setdefault("relief", "flat")
    kw.setdefault("font", FONT)
    return tk.Entry(parent, **kw)


def dark_text(parent, **kw):
    """深色多行文字框（連結輸入 / 下載日誌共用）。"""
    kw.setdefault("bg", ENTRY_BG)
    kw.setdefault("fg", TEXT)
    kw.setdefault("insertbackground", TEXT)
    kw.setdefault("selectbackground", ACCENT)
    kw.setdefault("selectforeground", SEL_FG)
    kw.setdefault("highlightthickness", 1)
    kw.setdefault("highlightbackground", BORDER)
    kw.setdefault("highlightcolor", ACCENT)
    kw.setdefault("relief", "flat")
    kw.setdefault("font", FONT)
    kw.setdefault("wrap", "none")
    kw.setdefault("padx", px(5))
    kw.setdefault("pady", px(3))
    kw.setdefault("undo", False)
    return tk.Text(parent, **kw)


def scrollbar_visible(widget, first, last):
    """捲軸顯示決策（純邏輯，供測試直接驗證）：
    內容未映射（分頁未選取，比例失真）或沒超過可視範圍 → 隱藏。"""
    try:
        f, l = float(first), float(last)
    except (TypeError, ValueError):
        f, l = 0.0, 1.0
    if not widget.winfo_ismapped():
        return False
    return not (f <= 0.0 and l >= 1.0)


def attach_scroll(widget, scrollbar, horizontal=False):
    """把 widget 的捲動回呼接上捲軸，並在內容沒超過可視範圍時自動隱藏捲軸
    （grid_remove：記住原 grid 設定，需要時再 grid 回來；捲軸欄收合後內容欄自動拓寬）。
    分頁未選取時 widget 尚未映射（高度 0，回報比例失真），一律先隱藏，
    等分頁顯示、真實回報進來再重新判斷。回傳 cmd 供測試直接驅動。"""
    def cmd(first, last):
        if scrollbar_visible(widget, first, last):
            scrollbar.grid()
        else:
            scrollbar.grid_remove()
        scrollbar.set(first, last)

    if horizontal:
        widget.configure(xscrollcommand=cmd)
    else:
        widget.configure(yscrollcommand=cmd)
    return cmd


def set_icon(root):
    """視窗 / 工作列圖示（media-downloader.ico 由 build_icon.py 於建置時產出）。"""
    if os.path.exists(ICO):
        try:
            root.iconbitmap(default=ICO)
        except tk.TclError:
            pass


def apply_dark_titlebar(root):
    """DWM 深色標題列（DWMWA_USE_IMMERSIVE_DARK_MODE = 20）；舊系統靜默忽略。
    必須在視窗實體化後（update_idletasks 之後）呼叫。"""
    try:
        root.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(root.winfo_id())
        value = ctypes.c_int(1)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(
            hwnd, 20, ctypes.byref(value), ctypes.sizeof(value))
    except Exception:
        pass
