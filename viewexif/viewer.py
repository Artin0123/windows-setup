"""viewexif 雙欄中繼資料檢視器（左右雙 tk.Text 同步 + place 水平平移 + 極簡無箭頭捲軸）。"""
import ctypes
import os
import tkinter as tk
import tkinter.font as tkfont
from tkinter import ttk

FONT_FAMILY = "Microsoft YaHei"
FONT_SIZE = 11
BG = "#1E1E1E"
FG = "#E1E1E1"
KEY_COLOR = "#7FC8F8"

SEL_BG = "#264F78"
PANEL = "#252526"
BTN_BG = "#333333"
BORDER = "#4B4B4E"
DIVIDER = "#3C3C3C"
WRAP_ON_FG = "#82D2FF"
WRAP_OFF_FG = "#C8C8C8"
SCROLL_BG = "#333333"
SCROLL_ACTIVE = "#3F3F3F"


def apply_window_icon(root, ico_path):
    if ico_path and os.path.isfile(ico_path):
        try:
            root.iconbitmap(default=ico_path)
        except Exception:
            pass


def apply_dark_titlebar(root):
    try:
        root.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(root.winfo_id())
        dwm = ctypes.windll.dwmapi.DwmSetWindowAttribute
        val = ctypes.c_int(1)
        if dwm(hwnd, 20, ctypes.byref(val), ctypes.sizeof(val)) != 0:
            dwm(hwnd, 19, ctypes.byref(val), ctypes.sizeof(val))
    except Exception:
        pass


def apply_scrollbar_theme(root):
    style = ttk.Style(root)
    style.theme_use("clam")
    for orient, sticky in (("Vertical", "ns"), ("Horizontal", "ew")):
        name = f"{orient}.TScrollbar"
        style.layout(
            name,
            [(f"{orient}.Scrollbar.trough", {
                "sticky": sticky,
                "children": [(f"{orient}.Scrollbar.thumb", {"expand": 1, "sticky": "nswe"})],
            })],
        )
        style.configure(
            name,
            background=SCROLL_BG,
            troughcolor=BG,
            bordercolor=BG,
            borderwidth=0,
            gripcount=0,
            relief="flat",
        )
        style.map(name, background=[("active", SCROLL_ACTIVE)])


class Viewer(tk.Frame):
    """雙欄中繼資料檢視器：左欄 key_text、右欄 val_text，右上角附 Wrap 切換鈕。"""

    def __init__(self, master, rows, wrap=True):
        super().__init__(master, bg=BG, highlightthickness=0, bd=0)
        self.wrap = wrap
        self.scroll_x = 0
        self.content_w = 0
        self._row_ranges = []
        self._last_vw = 0
        self._sync_after = None
        self.scale = ctypes.windll.user32.GetDpiForSystem() / 96.0

        f_main = tkfont.Font(root=master, family=FONT_FAMILY, size=FONT_SIZE)

        pad_l = int(26 * self.scale)
        pad_r = int(14 * self.scale)
        row_gap = int(16 * self.scale)
        col_gap = int(24 * self.scale)
        lv_px = f_main.measure("  ")
        self.key_w = max((f_main.measure(k) for k, _ in rows), default=0) + 4
        self.pad_l = pad_l
        self.val_left = pad_l + self.key_w + col_gap
        self._sel_drag = None

        half_gap = row_gap // 2
        text_opts = dict(
            bg=BG,
            insertbackground=BG,
            selectbackground=SEL_BG,
            selectforeground=FG,
            font=f_main,
            spacing1=half_gap,
            spacing2=row_gap,
            spacing3=half_gap,
            padx=0,
            pady=0,
            bd=0,
            highlightthickness=0,
            undo=False,
        )
        self.key_text = tk.Text(self, fg=KEY_COLOR, wrap="none", width=1, **text_opts)
        self.val_viewport = tk.Frame(self, bg=BG, highlightthickness=0, bd=0)
        self.val_text = tk.Text(
            self.val_viewport, fg=FG, wrap="word" if wrap else "none", **text_opts
        )

        self.vs = ttk.Scrollbar(self, orient="vertical", command=self._on_vs)
        self.hs = ttk.Scrollbar(self, orient="horizontal", command=self._on_hs)

        wrap_fg = WRAP_ON_FG if wrap else WRAP_OFF_FG
        wrap_box = tk.Frame(self, bg=BORDER, bd=0, highlightthickness=0)
        self.wrap_btn = tk.Button(
            wrap_box,
            text="Wrap",
            font=f_main,
            bg=BTN_BG,
            fg=wrap_fg,
            activebackground=BTN_BG,
            activeforeground=wrap_fg,
            relief="flat",
            bd=0,
            padx=int(10 * self.scale),
            pady=int(3 * self.scale),
            highlightthickness=0,
            takefocus=False,
            command=self.toggle_wrap,
        )
        self.wrap_btn.pack(padx=1, pady=1)
        wrap_box.update_idletasks()
        btn_h = wrap_box.winfo_reqheight()
        top_band = btn_h + int(12 * self.scale)
        self.top_band = top_band
        self._last_vw = 0

        self.grid_rowconfigure(0, weight=1)
        self.grid_columnconfigure(0, minsize=pad_l + self.key_w + col_gap, weight=0)
        self.grid_columnconfigure(1, weight=1)
        self.key_text.grid(row=0, column=0, sticky="nsew", padx=(pad_l, col_gap), pady=(top_band, 0))
        self.val_viewport.grid(row=0, column=1, sticky="nsew", pady=(top_band, 0))
        self.vs.grid(row=0, column=2, sticky="ns", pady=(top_band, 0))
        self.key_text.configure(yscrollcommand=lambda f, l: self._on_yscroll(self.val_text, f, l))
        self.val_text.configure(yscrollcommand=lambda f, l: self._on_yscroll(self.key_text, f, l))
        self.val_text.place(x=0, y=0, relwidth=1.0, relheight=1.0)
        tk.Frame(self, bg=PANEL, height=top_band - 1, bd=0, highlightthickness=0).place(
            x=0, y=0, relwidth=1.0, height=top_band - 1
        )
        tk.Frame(self, bg=DIVIDER, height=1, bd=0, highlightthickness=0).place(
            x=0, y=top_band - 1, relwidth=1.0, height=1
        )
        btn_y = (top_band - btn_h) // 2
        wrap_box.place(relx=1.0, x=-btn_y, y=btn_y, anchor="ne")
        wrap_box.lift()
        for t in (self.key_text, self.val_text):
            t.tag_configure("tight", spacing1=0, spacing2=0, spacing3=0)
            t.tag_configure("row_start", spacing1=half_gap)
            t.tag_configure("row_end", spacing3=half_gap)
            t.bind("<Escape>", lambda _e, w=t: w.tag_remove("sel", "1.0", "end"))
            t.bind("<B1-Motion>", lambda e, w=t: w.after_idle(self._clamp_eol, w, e.y), add="+")
            t.bind("<Double-Button-1>", lambda _e, w=t: w.after_idle(self._trim_sel, w))
            t.bind("<Triple-Button-1>", lambda _e, w=t: w.after_idle(self._trim_sel, w))
            t.bind("<MouseWheel>", self._on_wheel)

        self.key_text.bind("<ButtonPress-1>", self._on_key_press)
        self.key_text.bind("<B1-Motion>", lambda e: self._drag_sel(e, self.pad_l, 0), add="+")
        self.key_text.bind("<ButtonRelease-1>", lambda _e: self._end_drag())
        self.val_text.bind("<ButtonPress-1>", lambda _e: self.key_text.tag_remove("sel", "1.0", "end"))
        self.val_viewport.bind("<Configure>", lambda _e: self._layout_val())
        self.val_text.bind("<Shift-MouseWheel>", lambda e: self._scroll_x_by(-int(e.delta / 120) * int(40 * self.scale)) if e.delta else None)
        self.val_text.bind("<Left>", lambda _e: self._scroll_x_by(-int(40 * self.scale)))
        self.val_text.bind("<Right>", lambda _e: self._scroll_x_by(int(40 * self.scale)))
        self.bind("<ButtonPress-1>", self._on_gap_press)
        self.bind("<B1-Motion>", lambda e: self._drag_sel(e, 0, self.top_band))
        self.bind("<ButtonRelease-1>", lambda _e: self._end_drag())

        self._populate(rows, f_main, lv_px, pad_r)
        self.val_text.configure(state="disabled")
        self._sync_keys()

    def _start_drag(self, w, ox, ey):
        anchor = w.index(f"@0,{ey}")
        self._sel_drag = (w, ox, anchor)
        w.focus_set()
        w.tag_remove("sel", "1.0", "end")

    def _drag_sel(self, event, src_x, src_y):
        if not self._sel_drag:
            return
        w, ox, anchor = self._sel_drag
        ey = max(0, event.y - src_y)
        cur = w.index(f"@{max(0, event.x + src_x - ox)},{ey}")
        w.tag_remove("sel", "1.0", "end")
        if w.compare(cur, ">=", anchor):
            w.tag_add("sel", anchor, cur)
        else:
            w.tag_add("sel", cur, anchor)
        self._clamp_eol(w, ey)
        return "break"

    def _end_drag(self):
        self._sel_drag = None

    def _on_key_press(self, event):
        self._sel_drag = None
        self.val_text.tag_remove("sel", "1.0", "end")
        idx = self.key_text.index(f"@{event.x},{event.y}")
        box = self.key_text.bbox(idx)
        if self.key_text.get(idx) == "\n" or (box and event.x >= box[0] + box[2]):
            self._start_drag(self.val_text, self.val_left, event.y)
            return "break"

    def _on_gap_press(self, event):
        if event.y < self.top_band:
            return
        ey = event.y - self.top_band
        if event.x < self.pad_l:
            self.val_text.tag_remove("sel", "1.0", "end")
            self._start_drag(self.key_text, self.pad_l, ey)
        else:
            self.key_text.tag_remove("sel", "1.0", "end")
            self._start_drag(self.val_text, self.val_left, ey)

    @staticmethod
    def _clamp_eol(w, ey):
        ranges = w.tag_ranges("sel")
        if not ranges:
            return
        last = ranges[1]
        if str(last).endswith(".0") and w.compare(last, ">", ranges[0]):
            if w.compare(last, "==", "end"):
                w.tag_remove("sel", "end-1c", "end")
            else:
                info = w.dlineinfo(last)
                if info and ey < info[1]:
                    w.tag_remove("sel", f"{last}-1c", last)

    @staticmethod
    def _trim_sel(w):
        ranges = w.tag_ranges("sel")
        if not ranges:
            return
        first, last = ranges[0], ranges[1]
        txt = w.get(first, last)
        trimmed = txt.rstrip(" \t\r\n")
        if not trimmed:
            w.tag_remove("sel", "1.0", "end")
        elif len(trimmed) < len(txt):
            w.tag_remove("sel", f"{first}+{len(trimmed)}c", last)

    def _populate(self, rows, f_main, lv_px, pad_r):
        vt = self.val_text
        seen_lv = set()
        last_row = len(rows) - 1
        max_w = 0
        for ri, (key, lines) in enumerate(rows):
            line_meta = []
            last_li = len(lines) - 1
            for li, (lv, line_txt, is_json) in enumerate(lines):
                tag = f"lv{lv}"
                indent = lv * lv_px
                if tag not in seen_lv:
                    seen_lv.add(tag)
                    vt.tag_configure(tag, lmargin1=indent, lmargin2=indent, rmargin=pad_r)
                max_w = max(max_w, indent + f_main.measure(line_txt) + pad_r)
                tags = [tag]
                if is_json:
                    tags.append("tight")
                    if li == 0 or not lines[li - 1][2]:
                        tags.append("row_start")
                    if li == last_li or not lines[li + 1][2]:
                        tags.append("row_end")
                vt.insert("end", ("\n" if li > 0 else "") + line_txt, tuple(tags))
                v_ln = int(vt.index("end-1c").split(".")[0])
                line_meta.append((v_ln, is_json))
            self._row_ranges.append((key, line_meta))
            if ri < last_row:
                last_json = bool(lines and lines[-1][2])
                vt.insert("end", "\n", ("tight", "row_end") if last_json else ())
        self.content_w = max_w

    def _sync_keys(self):
        self.val_text.update_idletasks()
        kt = self.key_text
        y0 = self.val_text.yview()[0]
        kt.configure(state="normal")
        kt.delete("1.0", "end")
        last_row = len(self._row_ranges) - 1
        for ri, (key, line_meta) in enumerate(self._row_ranges):
            last_mi = len(line_meta) - 1
            for mi, (v_ln, is_json) in enumerate(line_meta):
                cnt = self.val_text.count(f"{v_ln}.0", f"{v_ln}.0 + 1 lines", "displaylines")
                dlines = max(1, cnt[0]) if cnt else 1
                for di in range(dlines):
                    tags = []
                    if is_json:
                        tags.append("tight")
                        if di == 0 and (mi == 0 or not line_meta[mi - 1][1]):
                            tags.append("row_start")
                        if di == dlines - 1 and (mi == last_mi or not line_meta[mi + 1][1]):
                            tags.append("row_end")
                    txt = key if (mi == 0 and di == 0) else ""
                    is_very_last = (ri == last_row and mi == last_mi and di == dlines - 1)
                    nl = "" if is_very_last else "\n"
                    kt.insert("end", txt + nl, tuple(tags))
        kt.configure(state="disabled")
        kt.yview_moveto(y0)

    def _schedule_sync_keys(self):
        if self._sync_after is not None:
            self.after_cancel(self._sync_after)
        self._sync_after = self.after(50, self._run_sync_keys)

    def _run_sync_keys(self):
        self._sync_after = None
        self._sync_keys()

    def _layout_val(self):
        vw = self.val_viewport.winfo_width()
        if vw <= 1:
            return
        if self.wrap or self.content_w <= vw:
            self.scroll_x = 0
            self.val_text.place(x=0, y=0, width="", relwidth=1.0, relheight=1.0)
            self.hs.grid_remove()
            if self.wrap and vw != self._last_vw:
                self._last_vw = vw
                self._schedule_sync_keys()
        else:
            self.val_text.place(x=0, y=0, width=self.content_w, relwidth=0.0, relheight=1.0)
            self.hs.grid(row=1, column=1, sticky="ew")
            self._scroll_to_x(self.scroll_x)

    def _on_vs(self, *args):
        self.key_text.yview(*args)
        self.val_text.yview(*args)

    def _on_yscroll(self, other, first, last):
        if float(first) <= 0.0 and float(last) >= 1.0:
            self.vs.grid_remove()
        else:
            self.vs.grid()
        self.vs.set(first, last)
        other.yview_moveto(first)

    def _on_wheel(self, event):
        steps = -int(event.delta / 120) * 3 if event.delta else 0
        if steps:
            self.key_text.yview_scroll(steps, "units")
            self.val_text.yview_scroll(steps, "units")
        return "break"

    def _scroll_to_x(self, x):
        if self.wrap:
            return
        vw = max(1, self.val_viewport.winfo_width())
        cw = max(vw, self.content_w)
        self.scroll_x = max(0, min(cw - vw, int(x)))
        self.val_text.place_configure(x=-self.scroll_x)
        self.hs.set(self.scroll_x / cw, min(1.0, (self.scroll_x + vw) / cw))

    def _scroll_x_by(self, delta):
        if not self.wrap:
            self._scroll_to_x(self.scroll_x + delta)
            return "break"

    def _on_hs(self, action, *args):
        vw = max(1, self.val_viewport.winfo_width())
        cw = max(vw, self.content_w)
        if action == "moveto":
            self._scroll_to_x(round(float(args[0]) * cw))
        elif action == "scroll":
            step = int(40 * self.scale) if args[1] == "units" else max(40, vw - 40)
            self._scroll_to_x(self.scroll_x + int(args[0]) * step)

    def toggle_wrap(self):
        self.wrap = not self.wrap
        fg = WRAP_ON_FG if self.wrap else WRAP_OFF_FG
        self.wrap_btn.configure(fg=fg, activeforeground=fg)
        self.val_text.configure(wrap="word" if self.wrap else "none")
        self._last_vw = 0
        self._layout_val()
        if not self.wrap:
            if self._sync_after is not None:
                self.after_cancel(self._sync_after)
                self._sync_after = None
            self._sync_keys()
