"""Tkinter 深色平面視窗（配色與版面結構對齊 codex-proxy/gui.py）。"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import queue
import threading
import tkinter as tk
from tkinter import filedialog, font as tkfont, ttk
import webbrowser

import cloud
import creds

BG = "#0f172a"
CARD = "#1e293b"
CARD_ALT = "#172033"
BORDER = "#334155"
FG = "#e2e8f0"
MUTED = "#94a3b8"
SELECTED = "#334155"
OK = "#4ade80"
ERROR = "#f87171"
FONT_FAMILY = "Microsoft YaHei"
FONT_SIZE = 11
PAD_X = 14
BLOCK_GAP = 14
GAP_H = 8

COLUMNS = ("email", "q5h", "q7d", "status")
HEADINGS = ("帳號", "5h (Gemini / Claude)", "7d (Gemini / Claude)", "狀態")
BASE_COL_WIDTHS = {"email": 220, "q5h": 185, "q7d": 185, "status": 76}
MESSAGE_COLORS = {"info": FG, "ok": OK, "error": ERROR}


def apply_windows_dpi() -> None:
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def apply_app_id() -> None:
    try:
        fn = ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID
        fn.argtypes = [ctypes.c_wchar_p]
        fn.restype = ctypes.c_long
        fn("Artin0123.windows-setup.agy-switch")
    except Exception:
        pass


def apply_dark_titlebar(root: tk.Tk) -> None:
    try:
        root.update_idletasks()
        hwnd = wintypes.HWND(int(root.frame(), 0))
        dwm = ctypes.windll.dwmapi.DwmSetWindowAttribute
        val = ctypes.c_int(1)
        if dwm(hwnd, 20, ctypes.byref(val), ctypes.sizeof(val)) != 0:
            dwm(hwnd, 19, ctypes.byref(val), ctypes.sizeof(val))
        dwm(hwnd, 35, ctypes.byref(ctypes.c_int(0x002A170F)), 4)  # #0f172a (BGR)
        dwm(hwnd, 36, ctypes.byref(ctypes.c_int(0x00F0E8E2)), 4)  # #e2e8f0 (BGR)
    except Exception:
        pass


def apply_window_icon(root: tk.Tk) -> None:
    ico = os.path.join(os.path.dirname(os.path.abspath(__file__)), "agy-switch.ico")
    if os.path.isfile(ico):
        try:
            root.iconbitmap(default=ico)
        except Exception:
            pass


def _scale_tk(root: tk.Tk) -> float:
    try:
        dpi = ctypes.windll.user32.GetDpiForSystem()
        root.tk.call("tk", "scaling", dpi / 72.0)
        return max(1.0, dpi / 96.0)
    except Exception:
        return 1.0


def scroll_visible(first, last) -> bool:
    try:
        f, l = float(first), float(last)
    except (TypeError, ValueError):
        return False
    return f > 0.0 or l < 1.0


class App:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.accounts: list[dict] = []
        self.active_email: str = ""
        self.busy = False
        self._oauth_cancel: threading.Event | None = None
        self._pending_delete: str | None = None
        self._quota_gen = 0
        self.ui_queue: queue.Queue = queue.Queue()

        root.title("agy-switch")
        root.configure(bg=BG)
        apply_window_icon(root)
        apply_dark_titlebar(root)
        scale = _scale_tk(root)
        self._scale = scale
        pad_x, gap = round(PAD_X * scale), round(BLOCK_GAP * scale)

        self._setup_styles(scale)
        self._cell_font = tkfont.Font(root=root, family=FONT_FAMILY, size=FONT_SIZE)
        self._head_font = tkfont.Font(root=root, family=FONT_FAMILY, size=FONT_SIZE, weight="bold")

        # ── 第 1 塊：帳號表格（固定可視 5 列，水平／垂直捲軸依內容自動浮現） ──
        mid = tk.Frame(root, bg=BORDER, padx=1, pady=1)
        mid.pack(fill="both", expand=True, padx=pad_x, pady=(gap, gap))
        mid.grid_rowconfigure(0, weight=1)
        mid.grid_columnconfigure(0, weight=1)

        self.hscroll = ttk.Scrollbar(mid, orient="horizontal", style="Dark.Horizontal.TScrollbar")
        self._hscroll_visible = False
        self.vscroll = ttk.Scrollbar(mid, orient="vertical", style="Dark.Vertical.TScrollbar")
        self._vscroll_visible = False
        self.tree = ttk.Treeview(
            mid,
            columns=COLUMNS,
            show="headings",
            selectmode="browse",
            height=5,
            xscrollcommand=self._on_xscroll,
            yscrollcommand=self._on_yscroll,
        )
        self.hscroll.configure(command=self.tree.xview)
        self.vscroll.configure(command=self.tree.yview)
        self.tree.tag_configure("odd", background=CARD_ALT)
        self.tree.tag_configure("even", background=CARD)
        self.tree.bind("<Button-1>", self._block_separator)
        self.tree.bind("<Motion>", self._block_separator)
        self.tree.bind("<Double-1>", self._on_double_click)
        self.tree.bind("<<TreeviewSelect>>", lambda _e: self._reset_delete_confirm())

        for col, heading in zip(COLUMNS, HEADINGS):
            anchor = "w" if col == "email" else "center"
            w = round(BASE_COL_WIDTHS[col] * scale)
            self.tree.heading(col, text=heading, anchor=anchor)
            self.tree.column(col, width=w, minwidth=w, anchor=anchor, stretch=(col == "email"))
        self.tree.grid(row=0, column=0, sticky="nsew")

        # ── 第 2 塊：按鈕列 ─────────────────────────────────────────────
        btns = tk.Frame(root, bg=BG)
        btns.pack(fill="x", padx=pad_x, pady=(0, gap))
        self.btn_refresh = self._button(btns, "刷新額度", self.on_refresh)
        self.btn_add = self._button(btns, "OAuth 登入", self.on_add_oauth)
        self.btn_switch = self._button(btns, "設為目前帳號", self.on_switch)
        self.btn_delete = self._button(btns, "刪除帳號", self.on_delete)
        self.btn_import = self._button(btns, "匯入帳號", self.on_import)
        self.btn_export = self._button(btns, "匯出帳號", self.on_export)

        # ── 第 3 塊：底部狀態列（所有提示與錯誤都在這裡，不用彈窗） ─────
        self.msg_var = tk.StringVar(value="")
        self.msg_label = tk.Label(
            root, textvariable=self.msg_var, bg=BG, fg=FG, font=(FONT_FAMILY, FONT_SIZE), anchor="w"
        )
        self.msg_label.pack(fill="x", padx=pad_x, pady=(0, gap))
        self._pad_x = pad_x
        self._gap = gap
        self._btn_gap = round(GAP_H * scale)
        self._row_h = round(30 * scale)
        self.validation_frame = tk.Frame(root, bg=BG)
        self._validation_items: list[tuple[str, str]] = []
        self._validation_expanded = False

        self.accounts = creds.load_vault()
        self._sync_from_keyring()
        self._render_table()

        root.update_idletasks()
        win_w = max(round(660 * scale), root.winfo_reqwidth())
        win_h = max(round(290 * scale), root.winfo_reqheight())
        self._base_win_h = win_h
        pos_x = max(0, (root.winfo_screenwidth() - win_w) // 2)
        pos_y = max(0, (root.winfo_screenheight() - win_h) // 2)
        root.geometry(f"{win_w}x{win_h}+{pos_x}+{pos_y}")
        root.minsize(win_w, win_h)

        root.after(100, self._poll_queue)

    def _setup_styles(self, scale: float) -> None:
        style = ttk.Style()
        style.theme_use("clam")
        style.configure(
            "Treeview",
            background=CARD,
            fieldbackground=CARD,
            foreground=FG,
            rowheight=round(30 * scale),
            borderwidth=0,
            font=(FONT_FAMILY, FONT_SIZE),
        )
        style.layout("Treeview", [("Treeview.treearea", {"sticky": "nswe"})])
        style.configure(
            "Treeview.Heading",
            background="#0b1220",
            foreground=MUTED,
            borderwidth=0,
            relief="flat",
            font=(FONT_FAMILY, FONT_SIZE, "bold"),
        )
        style.map("Treeview", background=[("selected", SELECTED)], foreground=[("selected", FG)])
        style.map("Treeview.Heading", background=[("active", "#0b1220")])
        for name in ("Dark.Horizontal.TScrollbar", "Dark.Vertical.TScrollbar"):
            style.configure(
                name,
                background=CARD,
                troughcolor="#0b1220",
                bordercolor=BORDER,
                arrowcolor=MUTED,
                relief="flat",
                borderwidth=0,
            )
            style.map(name, background=[("active", SELECTED), ("pressed", BORDER)])

    def _button(self, parent: tk.Frame, text: str, command) -> tk.Button:
        s = self._scale
        btn = tk.Button(
            parent,
            text=text,
            command=command,
            bg=CARD,
            fg=FG,
            activebackground=SELECTED,
            activeforeground=FG,
            bd=0,
            highlightthickness=0,
            padx=round(14 * s),
            pady=round(6 * s),
            cursor="hand2",
            font=(FONT_FAMILY, FONT_SIZE),
        )
        btn.pack(side="left", padx=(0, round(GAP_H * s)))
        return btn

    def _block_separator(self, event) -> str | None:
        """禁止拖動調整欄位寬度，且游標移到分隔線時不出現雙向箭頭。"""
        if self.tree.identify_region(event.x, event.y) == "separator":
            return "break"
        return None

    def _on_double_click(self, event) -> None:
        if self.tree.identify_region(event.x, event.y) == "cell":
            self.on_switch()

    def _on_xscroll(self, first: str, last: str) -> None:
        self.hscroll.set(first, last)
        if scroll_visible(first, last):
            if not self._hscroll_visible:
                self.hscroll.grid(row=1, column=0, columnspan=2, sticky="ew")
                self._hscroll_visible = True
        elif self._hscroll_visible:
            self.hscroll.grid_remove()
            self._hscroll_visible = False

    def _on_yscroll(self, first: str, last: str) -> None:
        self.vscroll.set(first, last)
        if scroll_visible(first, last):
            if not self._vscroll_visible:
                self.vscroll.grid(row=0, column=1, sticky="ns")
                self._vscroll_visible = True
        elif self._vscroll_visible:
            self.vscroll.grid_remove()
            self._vscroll_visible = False

    def _fit_columns(self, rows: list[tuple[str, str, str, str]]) -> None:
        """自動撐寬欄位至最長內容（超出視窗時由底部水平捲軸承接，對齊 codex-proxy/gui.py）。"""
        pad = round(20 * self._scale)
        for idx, (col, heading) in enumerate(zip(COLUMNS, HEADINGS)):
            min_w = max(
                round(BASE_COL_WIDTHS[col] * self._scale),
                self._head_font.measure(heading) + pad,
            )
            for values in rows:
                w = self._cell_font.measure(values[idx]) + pad
                if w > min_w:
                    min_w = w
            self.tree.column(col, width=min_w, minwidth=min_w, stretch=(col == "email"))

    def _render_table(self) -> None:
        selected = self._selected_email()
        self.tree.delete(*self.tree.get_children())
        rendered_rows: list[tuple[str, str, str, str]] = []
        for idx, acc in enumerate(list(self.accounts)):
            is_active = bool(self.active_email) and acc["email"].lower() == self.active_email.lower()
            values = (
                acc["email"],
                cloud.format_quota_cell(
                    acc.get("q5h_gemini"),
                    acc.get("q5h_claude"),
                    acc.get("q5h_gemini_reset"),
                    acc.get("q5h_claude_reset"),
                    default_cd="\u20075h",
                ),
                cloud.format_quota_cell(
                    acc.get("q7d_gemini"),
                    acc.get("q7d_claude"),
                    acc.get("q7d_gemini_reset"),
                    acc.get("q7d_claude_reset"),
                    default_cd="\u20077d",
                ),
                "使用中" if is_active else "待命",
            )
            rendered_rows.append(values)
            self.tree.insert("", "end", iid=acc["email"], values=values, tags=("even" if idx % 2 == 0 else "odd",))
        self._fit_columns(rendered_rows)
        if selected and self.tree.exists(selected):
            self.tree.selection_set(selected)
            self.tree.focus(selected)

    def _selected_email(self) -> str | None:
        sel = self.tree.selection()
        return sel[0] if sel else None

    def _sync_from_keyring(self) -> None:
        cur = creds.read_current_keyring()
        if not cur or not cur.get("email"):
            self.active_email = ""
            return
        self.active_email = cur["email"]
        cur["credential_user_scope"] = creds.read_user_scope()
        creds.upsert_account(self.accounts, cur, prepend=True)
        creds.save_vault(self.accounts)

    def _set_message(self, text: str, kind: str = "info") -> None:
        self.msg_label.configure(fg=MESSAGE_COLORS.get(kind, FG))
        self.msg_var.set(text)

    def _set_busy(self, busy: bool) -> None:
        """僅在 OAuth 等待中鎖定按鈕；背景刷新額度不鎖按鈕，打開即可秒切。"""
        self.busy = busy
        state = "disabled" if busy else "normal"
        for b in (self.btn_switch, self.btn_import, self.btn_export, self.btn_refresh, self.btn_delete):
            b.configure(state=state)
        self.btn_add.configure(
            text="取消 OAuth" if (busy and self._oauth_cancel is not None) else "OAuth 登入",
            state="disabled" if (busy and self._oauth_cancel is None) else "normal",
        )

    def _set_validation_rows(self, items: list[tuple[str, str]]) -> None:
        self._validation_items = list(items)
        for w in self.validation_frame.winfo_children():
            w.destroy()
        if not items:
            self.validation_frame.pack_forget()
            if self._validation_expanded:
                self._validation_expanded = False
                self.root.update_idletasks()
                target_h = max(self._base_win_h, self.root.winfo_reqheight())
                self.root.geometry(f"{self.root.winfo_width()}x{target_h}")
            return
        for idx, (email, vurl) in enumerate(items):
            row = tk.Frame(self.validation_frame, bg=CARD, height=self._row_h)
            row.pack_propagate(False)
            row.pack(fill="x", pady=(0, self._btn_gap if idx < len(items) - 1 else 0))
            tk.Button(
                row,
                text=f"點擊開啟 {email} 身分驗證 (403)",
                command=lambda u=vurl: webbrowser.open(u),
                bg=CARD,
                fg=ERROR,
                activebackground=SELECTED,
                activeforeground=ERROR,
                relief="flat",
                bd=0,
                highlightthickness=0,
                anchor="w",
                padx=round(10 * self._scale),
                font=(FONT_FAMILY, FONT_SIZE),
                cursor="hand2",
            ).pack(fill="both", expand=True)
        self.validation_frame.pack(fill="x", padx=self._pad_x, pady=(0, self._gap))
        self.root.update_idletasks()
        max_h = max(self._base_win_h, self.root.winfo_screenheight() - 80)
        target_h = min(self.root.winfo_reqheight(), max_h)
        if self.root.winfo_height() < target_h:
            self._validation_expanded = True
            self.root.geometry(f"{self.root.winfo_width()}x{target_h}")

    def _reset_delete_confirm(self) -> None:
        if self._pending_delete is not None:
            self._pending_delete = None
            self.btn_delete.configure(text="刪除帳號", fg=FG)

    def _merge_quota_result(self, updated: dict) -> None:
        """僅在主執行緒呼叫：將背景查詢結果合併回 self.accounts（若帳號已被刪除則略過）。"""
        target = creds.find_account(self.accounts, updated["email"])
        if not target:
            return
        for k in (
            "access_token", "refresh_token", "id_token", "expiry", "expires_in",
            "q5h_gemini", "q5h_claude", "q7d_gemini", "q7d_claude",
            "q5h_gemini_reset", "q5h_claude_reset", "q7d_gemini_reset", "q7d_claude_reset",
        ):
            target[k] = updated.get(k)

    def _poll_queue(self) -> None:
        try:
            while True:
                kind, payload = self.ui_queue.get_nowait()
                if kind == "quota_one":
                    gen, updated = payload
                    if gen == self._quota_gen:
                        self._merge_quota_result(updated)
                        self._render_table()
                elif kind == "quota_done":
                    gen, ok_count, fail_msgs, validation_items = payload
                    if gen == self._quota_gen:
                        creds.save_vault(self.accounts)
                        self._set_validation_rows(validation_items)
                        if not fail_msgs:
                            self._set_message(f"已刷新全部 {ok_count} 個帳號額度。", "ok")
                        elif validation_items:
                            other_fail = len(fail_msgs) - len(validation_items)
                            if other_fail > 0:
                                self._set_message(
                                    f"刷新完成：成功 {ok_count}，{len(validation_items)} 個帳號需要驗證，其他失敗 {other_fail}",
                                    "error",
                                )
                            else:
                                self._set_message(
                                    f"刷新完成：成功 {ok_count}，{len(validation_items)} 個帳號需要驗證",
                                    "error",
                                )
                        else:
                            self._set_message(f"刷新完成：成功 {ok_count}，失敗 {len(fail_msgs)}（{fail_msgs[0]}）", "error")
                elif kind == "oauth_added":
                    added = payload
                    creds.upsert_account(self.accounts, added)
                    creds.save_vault(self.accounts)
                    self._render_table()
                elif kind == "oauth_done":
                    added, msg, level = payload
                    self._oauth_cancel = None
                    self._set_busy(False)
                    if added is not None:
                        creds.upsert_account(self.accounts, added)
                        self._merge_quota_result(added)
                        creds.save_vault(self.accounts)
                    self._render_table()
                    if msg:
                        self._set_message(msg, level)
        except queue.Empty:
            pass
        self.root.after(100, self._poll_queue)

    # ── 按鈕動作 ────────────────────────────────────────────────────────

    def on_switch(self) -> None:
        if self.busy:
            return
        self._reset_delete_confirm()
        email = self._selected_email()
        target = creds.find_account(self.accounts, email) if email else None
        if not target:
            self._set_message("請先點選要切換的帳號。", "info")
            return
        try:
            cur = creds.read_current_keyring()
            if cur and cur.get("email") and creds.find_account(self.accounts, cur["email"]):
                cur["credential_user_scope"] = creds.read_user_scope()
                creds.upsert_account(self.accounts, cur)

            creds.write_account_credentials(target)
            verified = creds.read_current_keyring()
            if not verified or verified.get("refresh_token") != target["refresh_token"]:
                self._set_message("寫入憑證後驗證失敗，請重試。", "error")
                return

            self.active_email = target["email"]
            creds.save_vault(self.accounts)
            self._render_table()
            suffix = "（偵測到 agy 執行中，重開後生效）" if creds.is_agy_running() else ""
            self._set_message(f"已切換至 {target['email']}{suffix}", "ok")
        except Exception as e:
            self._set_message(f"切換失敗：{e}", "error")

    def on_add_oauth(self) -> None:
        self._reset_delete_confirm()
        if self.busy and self._oauth_cancel is not None:
            self._oauth_cancel.set()
            self._set_message("正在取消登入...", "info")
            return
        if self.busy:
            return

        cancel_ev = threading.Event()
        self._oauth_cancel = cancel_ev
        self._set_busy(True)
        self._set_message("已開啟瀏覽器進行 Google 登入，完成後會自動返回...", "info")

        def worker():
            try:
                added = cloud.oauth_login_with_browser(cancel_ev)
                if added is None:
                    self.ui_queue.put(("oauth_done", (None, "已取消登入。", "info")))
                    return
                self.ui_queue.put(("oauth_added", dict(added)))
                cloud.refresh_account_quota(added)
                self.ui_queue.put(("oauth_done", (added, f"已新增帳號：{added['email']}", "ok")))
            except Exception as e:
                self.ui_queue.put(("oauth_done", (None, f"新增帳號失敗：{e}", "error")))

        threading.Thread(target=worker, daemon=True).start()

    def on_import(self) -> None:
        if self.busy:
            return
        self._reset_delete_confirm()
        path = filedialog.askopenfilename(
            title="匯入帳號",
            filetypes=[("帳號資料 (*.json)", "*.json"), ("所有檔案 (*.*)", "*.*")],
        )
        if not path:
            return
        try:
            imported = creds.parse_accounts_json(Path(path).read_text(encoding="utf-8"))
            if not imported:
                self._set_message("檔案中找不到有效的帳號憑證。", "error")
                return
            for acc in imported:
                creds.upsert_account(self.accounts, acc)
            creds.save_vault(self.accounts)
            self._render_table()
            self._set_message(f"已匯入 {len(imported)} 個帳號。", "ok")
        except Exception as e:
            self._set_message(f"匯入失敗：{e}", "error")

    def on_export(self) -> None:
        if self.busy:
            return
        self._reset_delete_confirm()
        if not self.accounts:
            self._set_message("尚無帳號可匯出。", "info")
            return
        path = filedialog.asksaveasfilename(
            title="匯出帳號",
            defaultextension=".json",
            initialfile="agy_accounts_export.json",
            filetypes=[("帳號資料 (*.json)", "*.json"), ("所有檔案 (*.*)", "*.*")],
        )
        if not path:
            return
        try:
            # 匯出為標準 JSON 陣列，同時相容 agy-switch 與 Antigravity-Manager 匯入
            exported = [
                {
                    "email": a["email"],
                    "refresh_token": a["refresh_token"],
                    "access_token": a.get("access_token") or "",
                    "id_token": a.get("id_token") or "",
                    "expiry": a.get("expiry") or "",
                    "auth_method": a.get("auth_method") or "consumer",
                }
                for a in self.accounts
            ]
            Path(path).write_text(json.dumps(exported, indent=2, ensure_ascii=False), encoding="utf-8")
            self._set_message(f"已匯出 {len(exported)} 個帳號。", "ok")
        except Exception as e:
            self._set_message(f"匯出失敗：{e}", "error")

    def on_refresh(self) -> None:
        """背景靜默刷新額度：不鎖按鈕、小併發 max_workers=2、每完成一筆即時更新表格。"""
        if self.busy:
            return
        self._reset_delete_confirm()
        if not self.accounts:
            self._set_message("尚無帳號可刷新。", "info")
            return

        self._quota_gen += 1
        gen = self._quota_gen
        self._set_validation_rows([])
        # 傳入獨立淺拷貝給背景執行緒，所有對 self.accounts 的寫入與存檔皆收斂回主執行緒
        snapshot = [dict(a) for a in self.accounts]
        self._set_message(f"背景刷新額度中（共 {len(snapshot)} 個帳號）...", "info")

        def worker():
            ok_count = 0
            fail_msgs: list[str] = []
            validation_items: list[tuple[str, str]] = []
            lock = threading.Lock()

            def fetch_one(acc_copy: dict) -> None:
                nonlocal ok_count
                if gen != self._quota_gen:
                    return
                ok, err = cloud.refresh_account_quota(acc_copy)
                if gen != self._quota_gen:
                    return
                with lock:
                    if ok:
                        ok_count += 1
                    else:
                        fail_msgs.append(f"{acc_copy['email']}: {err}")
                        vurl = acc_copy.get("_validation_url")
                        if vurl:
                            validation_items.append((acc_copy["email"], vurl))
                self.ui_queue.put(("quota_one", (gen, acc_copy)))

            with ThreadPoolExecutor(max_workers=min(2, len(snapshot))) as pool:
                list(pool.map(fetch_one, snapshot))

            if gen != self._quota_gen:
                return
            self.ui_queue.put(("quota_done", (gen, ok_count, fail_msgs, validation_items)))

        threading.Thread(target=worker, daemon=True).start()

    def on_delete(self) -> None:
        if self.busy:
            return
        email = self._selected_email()
        if not email:
            self._set_message("請先點選要刪除的帳號。", "info")
            return
        if self._pending_delete != email:
            self._pending_delete = email
            self.btn_delete.configure(text="確認刪除", fg=ERROR)
            self._set_message(f"再按一次「確認刪除」即可移除快照：{email}", "error")
            return

        self.accounts = [a for a in self.accounts if a["email"].lower() != email.lower()]
        self._reset_delete_confirm()
        if self._validation_items:
            remaining = [(em, u) for em, u in self._validation_items if em.lower() != email.lower()]
            if len(remaining) != len(self._validation_items):
                self._set_validation_rows(remaining)
        creds.save_vault(self.accounts)
        self._render_table()
        self._set_message(f"已刪除帳號快照：{email}", "ok")
