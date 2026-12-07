"""主視窗：頂部連結 / 引擎 / 參數 / 路徑 + 3 分頁 Notebook + 底部單行進度狀態列。

單視窗紀律：本檔不得建立任何 Toplevel；所有 messagebox 統一從本檔發出。
互動分界：版面、引擎可用態、純本地行為已接通；格式載入、磁力解析、下載執行
等外部互動為階段 3 實作（見各 stub）。測試可經 tools / cfg 參數注入假環境。
"""
import os
import tkinter as tk
from tkinter import ttk, messagebox

import config
import runner
import theme

LOG_MAX_LINES = 3000       # 下載日誌行數上限（防長任務卡頓）
EDGE = theme.px(12)        # 視窗邊距（隨顯示縮放）
GAP = theme.px(8)           # 列 / 區塊間距


class App:

    def __init__(self, root, tools=None, cfg=None):
        self.root = root
        root.title("媒體下載器")
        root.minsize(theme.px(880), theme.px(620))
        root.geometry("%dx%d" % (theme.px(940), theme.px(660)))
        # cfg 注入（測試用）時不落盤，避免動到真的 config.json
        self._persist = cfg is None
        self.cfg = cfg if cfg is not None else config.load()
        self.tools = tools if tools is not None else runner.detect_tools()

        # ----- 執行期狀態（階段 3 使用）
        self.fmt_headers = []             # 格式列表表頭
        self.fmt_items = []               # parsing.FormatItem 清單
        self.fmt_codes = set()            # 已選的格式 ID / 檔案索引
        self.fmt_magnet = False           # 磁力檔案清單模式
        self.fmt_source = ""              # 清單來源連結（改變即作廢）
        self.torrent_cache = {}           # {infohash: .torrent 路徑}
        self.job = None                  # runner.DownloadJob
        self.opt_editing = None           # 參數管理編輯中的選項名稱（更新模式）

        # ----- 頂部操作列（引擎單選鈕 + 下載鈕）
        top = ttk.Frame(root)
        top.grid(row=0, column=0, columnspan=3, sticky="ew",
                 padx=EDGE, pady=(EDGE, GAP))
        top.columnconfigure(1, weight=1)
        ttk.Label(top, text="連結").grid(row=0, column=0)
        radios = ttk.Frame(top)
        radios.grid(row=0, column=1, sticky="e")
        self.var_engine = tk.StringVar(value=self.cfg.get("engine"))
        self.rb_ytdlp = ttk.Radiobutton(radios, text="yt-dlp", value=config.ENGINE_YTDLP,
                                       variable=self.var_engine,
                                       command=self.on_engine_change)
        self.rb_ytdlp.grid(row=0, column=0, padx=(0, theme.px(16)))
        self.rb_aria2c = ttk.Radiobutton(radios, text="aria2c", value=config.ENGINE_ARIA2,
                                        variable=self.var_engine,
                                        command=self.on_engine_change)
        self.rb_aria2c.grid(row=0, column=1, padx=(0, theme.px(16)))
        self.btn_download = ttk.Button(top, text="下載", command=self.on_download)
        self.btn_download.grid(row=0, column=2)

        # ----- 連結輸入（固定 4 行高的 dark_text；一行單一、多行批量）
        links = ttk.Frame(root)
        links.grid(row=1, column=0, columnspan=3, sticky="ew", padx=EDGE, pady=(0, GAP))
        links.rowconfigure(0, weight=1)
        links.columnconfigure(0, weight=1)
        self.txt_links = theme.dark_text(links, height=4)
        self.txt_links.grid(row=0, column=0, sticky="nsew")
        self.sb_links_y = ttk.Scrollbar(links, orient="vertical",
                                        command=self.txt_links.yview)
        self.sb_links_y.grid(row=0, column=1, sticky="ns")
        theme.attach_scroll(self.txt_links, self.sb_links_y)
        self.sb_links_x = ttk.Scrollbar(links, orient="horizontal",
                                        command=self.txt_links.xview)
        self.sb_links_x.grid(row=1, column=0, sticky="ew")
        theme.attach_scroll(self.txt_links, self.sb_links_x, horizontal=True)

        # ----- 參數列
        ttk.Label(root, text="參數").grid(row=2, column=0, sticky="w",
                                          padx=(EDGE, GAP), pady=(0, GAP))
        root.columnconfigure(1, weight=1)
        self.var_args = tk.StringVar()
        self.ent_args = theme.dark_entry(root, textvariable=self.var_args)
        self.ent_args.grid(row=2, column=1, sticky="ew", pady=(0, GAP))
        self.btn_save_args = ttk.Button(root, text="儲存", command=self.on_save_args)
        self.btn_save_args.grid(row=2, column=2, sticky="e",
                                padx=(GAP, EDGE), pady=(0, GAP))

        # ----- 路徑列
        ttk.Label(root, text="位置").grid(row=3, column=0, sticky="w",
                                          padx=(EDGE, GAP), pady=(0, GAP))
        self.var_outdir = tk.StringVar(value=self.cfg.get("output_dir", ""))
        self.ent_outdir = theme.dark_entry(root, textvariable=self.var_outdir)
        self.ent_outdir.grid(row=3, column=1, sticky="ew", pady=(0, GAP))
        self.btn_folder = ttk.Button(root, text="開啟資料夾", command=self.on_open_folder)
        self.btn_folder.grid(row=3, column=2, sticky="e",
                             padx=(GAP, EDGE), pady=(0, GAP))

        # ----- 3 分頁
        self.notebook = ttk.Notebook(root)
        self.notebook.grid(row=4, column=0, columnspan=3, sticky="nsew",
                           padx=EDGE, pady=(0, EDGE))
        root.rowconfigure(4, weight=1)
        self.tab_formats = self._build_tab_formats()
        self.tab_options = self._build_tab_options()
        self.tab_log = self._build_tab_log()
        self.notebook.add(self.tab_formats, text="格式列表")
        self.notebook.add(self.tab_options, text="參數管理")
        self.notebook.add(self.tab_log, text="下載日誌")

        # ----- 底部單行進度狀態列（常駐；點擊 → 下載日誌分頁；高度不跳動）
        self.var_status = tk.StringVar(value="就緒")
        self.lbl_status = tk.Label(root, textvariable=self.var_status, anchor="w",
                                   bg=theme.PANEL, fg=theme.DIM, font=theme.FONT,
                                   padx=theme.px(10), pady=theme.px(4), cursor="hand2")
        self.lbl_status.grid(row=5, column=0, columnspan=3, sticky="ew")
        self.lbl_status.bind("<Button-1>",
                             lambda e: self.notebook.select(self.tab_log))

        self._refill_options()
        self._apply_tools()
        theme.apply_dark_titlebar(root)
        root.protocol("WM_DELETE_WINDOW", self.on_close)

    # ================================================== 引擎可用態

    def _apply_tools(self):
        """啟動同步偵測結果套到單選鈕：能勾選 = 可用；未安裝 → 禁用 + ✘。
        兩引擎皆缺 → 跳錯誤提示並禁用下載；只有一個 → 自動選它（存回 config）。"""
        yt = bool(self.tools.get("ytdlp"))
        ar = bool(self.tools.get("aria2c"))
        self.rb_ytdlp.configure(text="yt-dlp" if yt else "yt-dlp ✘",
                                state="normal" if yt else "disabled")
        self.rb_aria2c.configure(text="aria2c" if ar else "aria2c ✘",
                                 state="normal" if ar else "disabled")
        if not yt and not ar:
            self.btn_download.configure(state="disabled")
            messagebox.showerror(
                "媒體下載器",
                "找不到 yt-dlp 與 aria2c。\n請至少安裝其中一個並加入 PATH 後再啟動。")
            return
        if yt and ar:
            if self.var_engine.get() not in config.ENGINES:
                self.var_engine.set(config.ENGINE_YTDLP)
        else:
            self.var_engine.set(config.ENGINE_YTDLP if yt else config.ENGINE_ARIA2)
        if self.cfg.get("engine") != self.var_engine.get():
            self.cfg["engine"] = self.var_engine.get()
            self._save_cfg()

    def _save_cfg(self):
        """cfg 來自 config.load()（非測試注入）才落盤。"""
        if self._persist:
            try:
                config.save(self.cfg)
            except OSError as ex:
                self.log("無法儲存設定：%s" % ex)

    # ================================================== 分頁 1：格式列表

    def _build_tab_formats(self):
        f = ttk.Frame(self.notebook, padding=GAP)
        f.rowconfigure(1, weight=1)
        f.columnconfigure(0, weight=1)
        top = ttk.Frame(f)
        top.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, GAP))
        top.columnconfigure(1, weight=1)
        self.btn_load_list = ttk.Button(top, text="載入清單", command=self.on_load_list)
        self.btn_load_list.grid(row=0, column=0)
        self.var_fmt_status = tk.StringVar(value="尚未載入")
        ttk.Label(top, textvariable=self.var_fmt_status, style="Dim.TLabel"
                  ).grid(row=0, column=1, sticky="w", padx=(GAP, 0))
        self.tree_formats = ttk.Treeview(f, show="headings", selectmode="none",
                                         columns=self._fmt_columns())
        self._fmt_headings(self.tree_formats, self._fmt_columns())
        self.tree_formats.grid(row=1, column=0, sticky="nsew")
        self.fmt_sb_y = ttk.Scrollbar(f, orient="vertical", command=self.tree_formats.yview)
        self.fmt_sb_y.grid(row=1, column=1, sticky="ns")
        theme.attach_scroll(self.tree_formats, self.fmt_sb_y)
        return f

    @staticmethod
    def _fmt_columns():
        """初始欄（載入清單後依實際表頭重設）。"""
        return ("ID", "EXT", "RESOLUTION", "FPS", "TBR",
                "FILESIZE", "VCODEC", "ACODEC", "MORE INFO")

    @staticmethod
    def _fmt_headings(tree, cols):
        for c in cols:
            tree.heading(c, text=c.replace("_", " "))
            tree.column(c, width=theme.px(90), anchor="w", stretch=(c == "MORE INFO"))

    # ================================================== 分頁 2：參數管理

    def _build_tab_options(self):
        f = ttk.Frame(self.notebook, padding=GAP)
        f.rowconfigure(0, weight=1)
        f.columnconfigure(0, weight=1)
        self.tree_options = ttk.Treeview(f, show="headings", selectmode="browse",
                                         columns=("name", "args"))
        self.tree_options.heading("name", text="名稱")
        self.tree_options.heading("args", text="參數")
        self.tree_options.column("name", width=theme.px(230), anchor="w", stretch=False)
        self.tree_options.column("args", width=theme.px(520), anchor="w", stretch=True)
        self.tree_options.grid(row=0, column=0, sticky="nsew")
        self.opt_sb_y = ttk.Scrollbar(f, orient="vertical", command=self.tree_options.yview)
        self.opt_sb_y.grid(row=0, column=1, sticky="ns")
        theme.attach_scroll(self.tree_options, self.opt_sb_y)

        # 內嵌編輯列：名稱 + 參數（選中按「編輯」才進入更新模式；否則為新增）
        edit = ttk.Frame(f)
        edit.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(GAP, 0))
        edit.columnconfigure(1, weight=1)
        edit.columnconfigure(3, weight=3)
        ttk.Label(edit, text="名稱").grid(row=0, column=0, padx=(0, GAP))
        self.var_opt_name = tk.StringVar()
        theme.dark_entry(edit, textvariable=self.var_opt_name
                         ).grid(row=0, column=1, sticky="ew", padx=(0, GAP))
        ttk.Label(edit, text="參數").grid(row=0, column=2, padx=(0, GAP))
        self.var_opt_args = tk.StringVar()
        theme.dark_entry(edit, textvariable=self.var_opt_args
                         ).grid(row=0, column=3, sticky="ew")
        btns = ttk.Frame(f)
        btns.grid(row=2, column=0, columnspan=2, sticky="e", pady=(GAP, 0))
        ttk.Button(btns, text="新增", command=self.on_option_add
                   ).grid(row=0, column=0, padx=(0, GAP))
        ttk.Button(btns, text="編輯", command=self.on_option_edit
                   ).grid(row=0, column=1, padx=(0, GAP))
        ttk.Button(btns, text="刪除", command=self.on_option_delete
                   ).grid(row=0, column=2)
        return f

    def _refill_options(self):
        """依 cfg["options"] 重填參數管理表。"""
        self.tree_options.delete(*self.tree_options.get_children())
        for o in self.cfg.get("options", []):
            self.tree_options.insert("", "end", values=(o["name"], o["args"]))

    # ================================================== 分頁 3：下載日誌

    def _build_tab_log(self):
        f = ttk.Frame(self.notebook, padding=GAP)
        f.rowconfigure(0, weight=1)
        f.columnconfigure(0, weight=1)
        self.txt_log = theme.dark_text(f, state="disabled")
        self.txt_log.grid(row=0, column=0, sticky="nsew")
        self.log_sb_y = ttk.Scrollbar(f, orient="vertical", command=self.txt_log.yview)
        self.log_sb_y.grid(row=0, column=1, sticky="ns")
        theme.attach_scroll(self.txt_log, self.log_sb_y)
        self.log_sb_x = ttk.Scrollbar(f, orient="horizontal", command=self.txt_log.xview)
        self.log_sb_x.grid(row=1, column=0, sticky="ew")
        theme.attach_scroll(self.txt_log, self.log_sb_x, horizontal=True)
        ttk.Button(f, text="清除日誌", command=self.clear_log
                   ).grid(row=2, column=0, sticky="e", pady=(GAP, 0))
        return f

    def log(self, text):
        """加一筆日誌（自動換行；超過 LOG_MAX_LINES 砍最舊的）。"""
        self.txt_log.configure(state="normal")
        self.txt_log.insert("end", text.rstrip("\r\n") + "\n")
        lines = int(self.txt_log.index("end-1c").split(".")[0])
        if lines > LOG_MAX_LINES:
            self.txt_log.delete("1.0", "%d.0" % (lines - LOG_MAX_LINES))
        self.txt_log.see("end")
        self.txt_log.configure(state="disabled")

    def clear_log(self):
        self.txt_log.configure(state="normal")
        self.txt_log.delete("1.0", "end")
        self.txt_log.configure(state="disabled")

    # ================================================== 純本地動作

    def on_open_folder(self):
        """開啟下載資料夾（使用者主動要求的總管動作；不存在則先建立）。"""
        self.save_path()
        path = config.resolve_output_dir(self.cfg)
        try:
            os.makedirs(path, exist_ok=True)
            os.startfile(path)
        except OSError as ex:
            messagebox.showerror("媒體下載器", "無法開啟資料夾：\n%s" % ex)

    def save_path(self):
        """路徑有變動時存回 config.json。"""
        t = self.var_outdir.get().strip()
        if t == self.cfg.get("output_dir", ""):
            return
        self.cfg["output_dir"] = t
        self._save_cfg()

    def on_close(self):
        """關窗前：先存路徑（階段 3 另須先取消任務並清 %TEMP% 暫存夾）。"""
        self.save_path()
        self.root.destroy()

    # ================================================== 階段 3 實作（stub）

    def on_engine_change(self):
        """引擎切換：目前只負責把選擇存回 config.json；
        階段 3 另須清格式清單與 --select-file。"""
        self.cfg["engine"] = self.var_engine.get()
        self._save_cfg()

    def on_download(self):
        """下載 / 取消分流（階段 3：DownloadJob + taskkill 取消）。"""
        pass

    def on_load_list(self):
        """載入格式清單：yt-dlp -F 或磁力 + aria2c 的 TorrentInfo（階段 3）。"""
        pass

    def on_save_args(self):
        """頂部「儲存」：跳到參數管理分頁並預填編輯列（階段 3）。"""
        pass

    def on_option_add(self):
        """新增選項（階段 3）。"""
        pass

    def on_option_edit(self):
        """選中列進入更新模式（階段 3）。"""
        pass

    def on_option_delete(self):
        """刪除選中列（階段 3）。"""
        pass
