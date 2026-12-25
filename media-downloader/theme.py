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
    """系統顯示縮放（100% = 1.0）。GetDpiForSystem 為 Win10 1607+ API，
    與本程式支援的 Python 同一個地板，不另設舊系統後備。"""
    return ctypes.windll.user32.GetDpiForSystem() / 96.0


SCALE = _dpi_scale()                 # 間距 / 欄寬 / 視窗尺寸的等比係數


def heading_pad(level):
    """表頭水平 padding：對齊 Tk 9 儲存格文字的預設内縮——源碼公式
    （ttkTreeview.c DrawCells：round(4 × 縮放等級)）再扣掉 clam 表頭
    border 元素的 2px（ttkClamTheme.c BorderElement 預設 borderwidth=2）。
    100% → 2（恰為 Tk 8.6 時代的舊校準值）、125% → 3、150% → 4、200% → 6。"""
    return max(1, int(4 * level + 0.5) - 2)   # int(x+0.5)：與 C 的 round() 同半進位


HEAD_PAD = heading_pad(SCALE)       # 表頭水平 padding（對齊儲存格文字基準線）
TEXT_INSET = HEAD_PAD + 2           # 儲存格與表頭文字的單側水平内縮（= round(4×等級)；
                                    # 表頭 = clam border 2px + HEAD_PAD，兩者同寬）
FONT_SIZE = 11                        # 字型固定 11（不隨顯示縮放放大；間距 / 欄寬才等比放大）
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
TAB_BORDER = "#505050"  # 分頁標籤邊框（比 PANEL 亮一階，左/上/右界線清晰）
BTN_BG = "#333333"
BTN_ACTIVE = "#3f3f3f"
ACCENT = "#0078d7"    # 選取 / 焦點
SEL_FG = "#ffffff"
TREE_ROW = "#262626"
TREE_ALT = "#313131"
HEAD_BG = "#333333"
OK = "#3fb950"        # 下載完成（綠）
ERR = "#f14c4d"       # 下載失敗（紅）

_HERE = os.path.dirname(os.path.abspath(__file__))
_APP_DIR = os.path.dirname(_HERE) if os.path.isfile(_HERE) else _HERE
ICO = os.path.join(_APP_DIR, "media-downloader.ico")
_EXE_ICO = os.path.join(_APP_DIR, "media-downloader.exe")

TAB_PAD = (px(14), px(5))          # 分頁標籤內距（所有狀態一致）
BTN_PAD = (px(12), px(5))          # 按鈕內距
FIELD_VPAD = BTN_PAD[1] + 1        # 輸入框 / 下拉選單垂直內距（補齊按鈕 border+focus 多出的 2px，各縮放皆與按鈕同高）
ROW_PAD = px(8)                   # Treeview 行高餘裕（linespace 之上：防高 DPI 中文切邊，實測校準）


def apply(root):
    """套用 clam 深色樣式與視窗外觀。"""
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

    style.configure("TCombobox", fieldbackground=ENTRY_BG, background=BTN_BG,
                    foreground=TEXT, arrowcolor=TEXT, bordercolor=BORDER,
                    lightcolor=BORDER, darkcolor=BORDER, padding=(px(6), FIELD_VPAD))
    style.map("TCombobox",
              fieldbackground=[("disabled", BG), ("readonly", ENTRY_BG)],
              foreground=[("disabled", DIM), ("readonly", TEXT)],
              background=[("disabled", BG), ("active", BTN_ACTIVE)],
              arrowcolor=[("disabled", DIM)],
              selectbackground=[("readonly", ENTRY_BG)],
              selectforeground=[("readonly", TEXT)])
    root.option_add("*TCombobox*Listbox.background", ENTRY_BG)
    root.option_add("*TCombobox*Listbox.foreground", TEXT)
    root.option_add("*TCombobox*Listbox.selectBackground", ACCENT)
    root.option_add("*TCombobox*Listbox.selectForeground", SEL_FG)
    root.option_add("*TCombobox*Listbox.font", FONT)

    style.configure("TNotebook", background=BG, bordercolor=TAB_BORDER,
                    lightcolor=BG, darkcolor=BG, borderwidth=0,
                    tabmargins=(0, 0, 0, 0))
    style.configure("TNotebook.Tab", background=PANEL, foreground=TEXT,
                    lightcolor=PANEL, darkcolor=PANEL, bordercolor=TAB_BORDER,
                    padding=TAB_PAD, borderwidth=1)
    style.map("TNotebook.Tab",
              padding=[("selected", TAB_PAD)],      # 蓋掉 clam 預設：選中分頁不縮小
              background=[("selected", ACCENT), ("active", BTN_BG)],
              lightcolor=[("selected", ACCENT), ("active", BTN_BG), ("!selected", PANEL)],
              bordercolor=[("selected", ACCENT), ("!selected", TAB_BORDER)],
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
    # 表頭水平 padding：由 heading_pad(SCALE) 依 Tk 9 源碼公式算出
    #（見函式註解；Tk 8.6 時代的固定 2px 在 9 已改為隨縮放等級的公式）
    style.configure("Treeview.Heading", background=HEAD_BG, foreground=TEXT,
                    relief="flat", padding=(HEAD_PAD, px(3)), font=FONT)   # clam 內建 TkHeadingFont 較小，必須明確覆寫
    style.map("Treeview.Heading", background=[("active", BTN_ACTIVE)])

    for orient in ("Vertical", "Horizontal"):
        name = orient + ".TScrollbar"
        style.configure(name, background=BTN_BG, troughcolor=BG,
                        bordercolor=BG, arrowcolor=DIM, relief="flat")
        style.map(name, background=[("active", BTN_ACTIVE)])

    set_icon(root)


# 深色文字元件的共用基底（dark_entry / dark_text 同一套：配色改一處即可）
_DARK_TEXT_BASE = {
    "bg": ENTRY_BG,
    "fg": TEXT,
    "insertbackground": TEXT,          # 游標
    "selectbackground": ACCENT,        # 選區
    "selectforeground": SEL_FG,
    "highlightthickness": 1,
    "highlightbackground": BORDER,
    "highlightcolor": ACCENT,
    "relief": "flat",
    "font": FONT,
}


def _paste_first_line(event):
    """單行輸入框貼上含換行文字時只取第一個非空行（瀏覽器網址列風格）。"""
    w = event.widget
    try:
        text = w.clipboard_get()
    except tk.TclError:
        return "break"
    if "\r" not in text and "\n" not in text:
        return None
    line = next((ln.strip() for ln in text.splitlines() if ln.strip()), "")
    if w.selection_present():
        w.delete("sel.first", "sel.last")
    if line:
        w.insert("insert", line)
    return "break"


def dark_entry(parent, **kw):
    """深色單行輸入框（含游標與選區顏色；高度與按鈕對齊；貼上多行時只取第一行非空文字）。"""
    e = tk.Entry(parent, **{**_DARK_TEXT_BASE,
                            "bd": FIELD_VPAD,
                            "disabledbackground": BG,
                            "disabledforeground": DIM, **kw})
    e.bind("<<Paste>>", _paste_first_line)
    return e


def dark_text(parent, **kw):
    """深色多行文字框（下載日誌用）。"""
    return tk.Text(parent, **{**_DARK_TEXT_BASE, "wrap": "none",
                              "padx": px(5), "pady": px(3),
                              "undo": False, **kw})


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
    等分頁顯示、真實回報進來再重新判斷。"""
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


def set_icon(root):
    """視窗 / 工作列圖示（優先同目錄 .ico，部署版無 .ico 時直接讀取 .exe 內嵌圖示）。"""
    path = ICO if os.path.isfile(ICO) else (_EXE_ICO if os.path.isfile(_EXE_ICO) else "")
    if path:
        try:
            root.iconbitmap(default=path)
        except tk.TclError:
            pass


def apply_dark_titlebar(root):
    """DWM 深色標題列（DWMWA_USE_IMMERSIVE_DARK_MODE = 20 / 19）；舊系統靜默忽略。
    必須在視窗實體化後（update_idletasks 之後）呼叫，且建議於 deiconify 前呼叫。"""
    try:
        root.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(root.winfo_id())
        dwm = ctypes.windll.dwmapi.DwmSetWindowAttribute
        value = ctypes.c_int(1)
        if dwm(hwnd, 20, ctypes.byref(value), ctypes.sizeof(value)) != 0:
            dwm(hwnd, 19, ctypes.byref(value), ctypes.sizeof(value))
    except Exception:
        pass
