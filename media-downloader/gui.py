"""主視窗：頂部連結 / 參數（列尾引擎切換鈕）/ 位置 + 3 分頁 Notebook + 底部單行進度狀態列。

單視窗紀律：本檔不得建立任何 Toplevel，也不得使用 messagebox——
所有提示一律走底部狀態列（_set_status）與下載日誌，確認類用「再按一次」兩段式。
跨執行緒紀律：背景執行緒禁碰任何 Tk 元件——拉取結果一律 root.after(0, ...) 回
主執行緒並包 try/except TclError（關窗後的殘餘回呼直接吞掉）。
測試可經 tools / cfg 參數注入假環境（cfg 注入時不落盤）。
"""
import atexit
import ctypes
import os
import queue
import re
import shutil
from collections import deque
import tempfile
import threading
import tkinter as tk
import tkinter.font as tkfont
from tkinter import ttk

import config
import magnet
import parsing
import runner
import theme

LOG_MAX_LINES = 3000       # 下載日誌行數上限（防長任務卡頓）
EDGE = theme.px(16)        # 視窗邊距（隨顯示縮放）
GAP = theme.px(12)         # 列 / 區塊間距
POLL_MS = 100              # 下載事件輪詢間隔
FMT_HEADERS = ["ID", "EXT", "RESOLUTION", "FPS", "CH", "FILESIZE", "TBR",
               "PROTO", "VCODEC", "VBR", "ACODEC", "ABR", "ASR", "MORE INFO"]
# yt-dlp -F 實測表頭（首啟無紀錄時的後備；載入清單後以 cfg["fmt_headers"] 為準）
# 磁力檔案表的欄名：跟隨 aria2c -S 的原生字彙（idx|path/length），不自譯
MAGNET_HEADERS = ("Path", "Length", "")   # 單位欄併在 Length 旁，表頭留白
MAGNET_ALIGNS = ("w", "e", "w")                 # #0 Path 靠左；數字欄靠右、單位欄靠左
# 拆「數字｜單位」兩欄的表頭：只有位元組大小（yt-dlp FILESIZE；磁力 Length
# 走 MAGNET_*）——TBR/VBR/ABR/ASR 的值域單一，整欄靠左即可，拆了反而多留白欄
_SPLIT_HEADERS = frozenset(("FILESIZE",))
COL_PAD = theme.px(26)      # 自動欄寬：内容外另加的留白（實測校準：Tk 儲存格內縮 + 表頭與内容的視覺餘裕；改前先目測比對）
COL_MIN = theme.px(60)      # 自動欄寬下限（避免空欄塌成一線）
ERR_TAIL_CHARS = 900       # 失敗訊息只引尾端 N 字（夠看到原因、不淹沒日誌）
MSG_NO_OUTDIR = "位置未設定：請輸入下載位置或按「填入預設」"   # 下載 / 開啓位置同一套文案
# 這些選項會觸發合併 / 轉檔（缺 ffmpeg 時下載前需確認；token 級判定，
# 引號內的值不誤中——不再對原始字串掃 regex）
_FFMPEG_OPTS = ("-x", "--extract-audio", "--merge-output-format",
                "--recode-video", "--embed-thumbnail")
RADIO_GAP = theme.px(20)   # 引擎切換鈕之間的區隔（參數列尾，刻意比 GAP 寬）

_TEMP_PREFIX = "media-downloader-"   # 磁力 .torrent 暫存夾名（後接 pid）
_TEMP_SWEPT = False                  # 啟動掃描只做一次（每行程）
_KERNEL32 = None                     # 惰性載入（OpenProcess 查 pid 存活用）


def _sweep_stale_temp():
    """啟動時清掉 %TEMP% 裡「已死 pid」的 media-downloader-<pid> 暫存夾
    （當機 / 被工作管理員收掉的殘留——on_close 與 atexit 都救不到那條路）。"""
    global _TEMP_SWEPT
    if _TEMP_SWEPT:
        return
    _TEMP_SWEPT = True
    tmp = tempfile.gettempdir()
    try:
        names = os.listdir(tmp)
    except OSError:
        return
    for name in names:
        if not name.startswith(_TEMP_PREFIX):
            continue
        tail = name[len(_TEMP_PREFIX):]
        if tail.startswith("batch-"):
            # 舊版寫在 %TEMP% 根目錄的 batch 暫存檔（當機殘留；現已寫進 pid 目錄）
            try:
                os.remove(os.path.join(tmp, name))
            except OSError:
                pass
            continue
        if not tail.isdigit() or int(tail) == os.getpid() or _pid_alive(int(tail)):
            continue                     # 自己 / 別的活著實例：不動
        shutil.rmtree(os.path.join(tmp, name), ignore_errors=True)


def _pid_alive(pid):
    """Windows 行程是否活著（另一個實例的快取別誤刪）：OpenProcess 查得到
    或被拒絕存取 → 當活著；查無此 pid → 已死可清。判斷不了 → 保守當活著。"""
    global _KERNEL32
    if _KERNEL32 is None:
        _KERNEL32 = ctypes.WinDLL("kernel32", use_last_error=True)
    try:
        h = _KERNEL32.OpenProcess(0x1000, False, pid)   # PROCESS_QUERY_LIMITED_INFORMATION
    except Exception:
        return True
    if not h:
        return ctypes.get_last_error() == 5           # ACCESS_DENIED → 別人的活行程
    _KERNEL32.CloseHandle(h)
    return True


def _torrent_tree_rows(entries):
    """TorrentEntry 清單 → 樹狀顯示列（純邏輯，供測試直接驅動）。
    資料夾獨立一列（大小 = 子孫檔案合計），檔案列以 ancestors（祖先資料夾
    名 tuple）標明歸屬——縮排交給 Treeview 原生的 parent/child 呈現。
    大小拆成數字與單位兩欄（Length 欄的内容）：比例字體下單欄用字符補寬
    永遠對不齊，靠「數字欄靠右、單位欄靠左」兩欄分工才是像素級對齊。
    順序 = 原始檔案首次出現的位置，同一資料夾收成連續區塊。
    回 [(is_dir, code, name, num, unit, ancestors)]；資料夾列 code = None（不可選取）。"""
    root = {"dirs": {}, "files": {}, "order": []}
    for e in entries:
        segs = e.path.split("/")
        node = root
        for s in segs[:-1]:
            if s not in node["dirs"]:
                node["dirs"][s] = {"dirs": {}, "files": {}, "order": []}
                node["order"].append(("d", s))
            node = node["dirs"][s]
        if segs[-1] not in node["files"]:
            node["files"][segs[-1]] = e
            node["order"].append(("f", segs[-1]))

    def dir_total(node):
        return sum(f.length for f in node["files"].values()) + \
            sum(dir_total(d) for d in node["dirs"].values())

    rows = []

    def render(node, anc):
        for kind, name in node["order"]:
            if kind == "f":
                e = node["files"][name]
                num, unit = magnet.format_size(e.length).rsplit(" ", 1)
                rows.append((False, str(e.index), name, num, unit, anc))
            else:
                child = node["dirs"][name]
                num, unit = magnet.format_size(dir_total(child)).rsplit(" ", 1)
                rows.append((True, None, name, num, unit, anc))
                render(child, anc + (name,))

    render(root, ())
    return rows


def _split_num_unit(cell):
    """yt-dlp 數值欄 → (數字, 單位)。yt-dlp 的輸出常没空白（49.78MiB、500k、
    44.1kHz），以「數字/標點 → 字母」的邊界切開；切不出數字 → (原字串, "")。"""
    s = (cell or "").strip()
    m = re.match(r"^([\d.,]+)\s*([A-Za-z]*)$", s)
    if not m or not m.group(1):
        return s, ""
    return m.group(1), m.group(2)


def _display_order(headers):
    """顯示順序：位元組大小（FILESIZE）移到最右——檔案總管制式（大小欄
    在最後；磁力 Length 同位）。其餘欄保持 yt-dlp 原生順序；cfg["fmt_headers"]
    記錄的仍是原生順序，重排只發生在顯示層。回傳 index 序列（兩段拼接）。"""
    return ([i for i, h in enumerate(headers) if h not in _SPLIT_HEADERS]
            + [i for i, h in enumerate(headers) if h in _SPLIT_HEADERS])


def _expand_numeric_cells(headers, cells):
    """儲存格依 _numeric_columns 的顯示順序與拆欄規則同步展開
    （FILESIZE 移到最右 + 數值欄拆數字/單位）。"""
    out = []
    for i in _display_order(headers):
        h, v = headers[i], cells[i]
        if h in _SPLIT_HEADERS:
            num, unit = _split_num_unit(v)
            out += [num, unit]
        else:
            out.append(v)
    return out


def _numeric_columns(headers):
    """yt-dlp 表頭 → (表頭, 儲存格 anchor) 序列：位元組大小（FILESIZE）
    拆成「數字（e）｜單位（w）」兩欄並移到最右——比例字體下單欄補寬對不齊，
    兩欄分工才是像素級對齊；單位欄表頭留白。
    其餘欄（含 TBR/VBR/ABR/ASR）一律靠左（檔案總管制式：標題與內容都靠左）。"""
    headers = [headers[i] for i in _display_order(headers)]
    out = []
    for h in headers:
        if h in _SPLIT_HEADERS:
            out.append((h, "e"))
            out.append(("", "w"))
        else:
            out.append((h, "w"))
    return out


class App:

    def __init__(self, root, tools=None, cfg=None):
        self.root = root
        root.title("媒體下載器")
        min_w, min_h = theme.px(880), theme.px(620)
        root.minsize(min_w, min_h)          # 最小尺寸
        root.geometry("%dx%d" % (min_w, min_h))   # 預設 = 最小
        # cfg 注入（測試用）時不落盤，避免動到真的 config.json
        self._persist = cfg is None
        self.cfg = cfg if cfg is not None else config.load()
        self.tools = tools if tools is not None else runner.detect_tools()

        # ----- 執行期狀態
        self._ui_font = tkfont.Font(root=root, family=theme.FONT_FAMILY,
                                     size=theme.FONT_SIZE)   # 自動欄寬量測用（與表格同字體）
        self.fmt_items = []               # parsing.FormatItem 清單（目前分頁內容）
        self.fmt_codes = set()            # 已選的格式 ID / 檔案索引
        self.fmt_magnet = False           # 磁力檔案清單模式
        self.fmt_source = ""              # 清單來源連結（改變即作廢）
        self._fmt_roles = ()              # 格式表值欄角色（num/unit/norm；欄寬公式用）
        self.torrent_cache = {}           # {infohash: .torrent 路徑}（單次執行期）
        self.job = None
        self._batch_file = None
        self._poll_after = None           # 排程中的輪詢計時器（結束/關窗要取消）
        self._cancelling = False
        self._loading = False             # 格式清單載入中
        self._updating = False            # 程式改參數列時的回呼防護
        self.opt_editing = None           # 參數管理編輯中的選項索引（更新模式）
        self._undo_del = None             # 剛刪除可復原的選項 (idx, item, was_on)：
                                          # 按「復原」救回；再刪即換成最新的
        self._dl_confirm = None          # 下載確認中：待確認的情境（再按一次下載才繼續；
                                        #   連結 / 參數一變就作廢重算）
        self._links_clean = ""           # 連結框最後一次合法單行内容（多行貼上退回用）
        self._args_clean = ""            # 參數列同上
        self._urls_memo = (None, [], "")  # urls() 備忘：(鍵, 連結, 讀檔錯誤)——唯一事實；
                                          #   錯誤由 _urls_err 屬性讀出，不另存一份
        # 磁力 .torrent 暫存：%TEMP%\media-downloader-<pid>\。三層清理：
        #   on_close（關窗立即清）→ atexit（非 on_close 的結束路徑，如直接 destroy）
        #   → 啟動時 _sweep_stale_temp（當機 / 被砍的殘留；前兩層救不到那條路）
        _sweep_stale_temp()
        self._temp_root = os.path.join(tempfile.gettempdir(),
                                       "media-downloader-%d" % os.getpid())
        atexit.register(shutil.rmtree, self._temp_root, True)

        # ----- 頂部操作列（連結輸入 + 下載鈕同一列；引擎切換鈕在參數列尾）
        top = ttk.Frame(root)
        top.grid(row=0, column=0, columnspan=3, sticky="ew",
                 padx=EDGE, pady=(EDGE, GAP))
        top.columnconfigure(1, weight=1)
        ttk.Label(top, text="連結").grid(row=0, column=0)
        # 連結輸入（單行：直接連結，或清單檔路徑如 C:/path/to/files.txt）
        self.var_links = tk.StringVar()
        self.ent_links = theme.dark_entry(top, textvariable=self.var_links)
        self.ent_links.grid(row=0, column=1, sticky="ew", padx=(GAP, GAP))
        self.var_links.trace_add("write", self._on_links_modified)
        self.btn_download = ttk.Button(top, text="下載", command=self.on_download)
        self.btn_download.grid(row=0, column=2)

        # ----- 參數列（輸入框吃滿 + 列尾緊貼引擎切換鈕：跨 1+2 欄的行框架内
        # 自己排——root 第 2 欄的寬度被位置列按鈕撐開，直接 grid 會留大空隙）
        ttk.Label(root, text="參數").grid(row=2, column=0, sticky="w",
                                          padx=(EDGE, GAP), pady=(0, GAP))
        root.columnconfigure(1, weight=1)
        self.var_args = tk.StringVar()
        self.var_args.trace_add("write", self._on_args_changed)
        argsrow = ttk.Frame(root)
        argsrow.grid(row=2, column=1, columnspan=2, sticky="ew", pady=(0, GAP))
        argsrow.columnconfigure(0, weight=1)
        self.ent_args = theme.dark_entry(argsrow, textvariable=self.var_args)
        self.ent_args.grid(row=0, column=0, sticky="ew", padx=(0, GAP))
        radios = ttk.Frame(argsrow)
        radios.grid(row=0, column=1, sticky="e", padx=(0, EDGE))
        self.var_engine = tk.StringVar(
            value=self.cfg.get("engine") if self.cfg.get("engine") in config.ENGINES
            else config.ENGINE_YTDLP)   # 注入 / 手改的壞值在這裡一次擋下
        self.rb_ytdlp = ttk.Radiobutton(radios, text="yt-dlp", value=config.ENGINE_YTDLP,
                                       variable=self.var_engine,
                                       command=self.on_engine_change)
        self.rb_ytdlp.grid(row=0, column=0, padx=(0, RADIO_GAP))
        self.rb_aria2c = ttk.Radiobutton(radios, text="aria2c", value=config.ENGINE_ARIA2,
                                         variable=self.var_engine,
                                         command=self.on_engine_change)
        self.rb_aria2c.grid(row=0, column=1)

        # ----- 路徑列（未設定 = 空 = 系統 Downloads；有「儲存」按鈕明確確認）
        ttk.Label(root, text="位置").grid(row=3, column=0, sticky="w",
                                          padx=(EDGE, GAP), pady=(0, GAP))
        self.var_outdir = tk.StringVar(value=(self.cfg.get("output_dir") or "").strip())
        self.ent_outdir = theme.dark_entry(root, textvariable=self.var_outdir)
        self.ent_outdir.grid(row=3, column=1, sticky="ew", pady=(0, GAP))
        self.ent_outdir.bind("<Return>", self._on_outdir_return)
        outbtns = ttk.Frame(root)
        outbtns.grid(row=3, column=2, sticky="e", padx=(GAP, EDGE), pady=(0, GAP))
        self.btn_save_outdir = ttk.Button(outbtns, text="儲存", command=self.on_save_path)
        self.btn_save_outdir.grid(row=0, column=0, padx=(0, GAP))
        self.btn_default_outdir = ttk.Button(outbtns, text="填入預設",
                                             command=self.on_fill_default_outdir)
        self.btn_default_outdir.grid(row=0, column=1, padx=(0, GAP))
        self.btn_folder = ttk.Button(outbtns, text="開啟位置", command=self.on_open_folder)
        self.btn_folder.grid(row=0, column=2)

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
        self._fmt_columns_for_engine()   # 啟動時欄位就依引擎設定（cfg 可能記成 aria2c）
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
            self._set_status("找不到 yt-dlp 與 aria2c：請至少安裝一個並加入 PATH", theme.ERR)
            self.log("✖ 找不到 yt-dlp 與 aria2c。請至少安裝其中一個並加入 PATH 後重新啟動。")
            return
        if not (yt and ar):              # 只剩一個 → 自動選它（var 建立時已保證是合法引擎）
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

    def _ensure_temp_root(self):
        """確保 %TEMP%\\media-downloader-<pid> 存在（batch / .torrent 暫存
        共用同一個 pid 目錄——三層清理蓋得到，不會在 %TEMP% 根目錄漏檔）。"""
        try:
            os.makedirs(self._temp_root, exist_ok=True)
        except OSError:
            pass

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
        self.tree_formats = ttk.Treeview(f, show="headings", selectmode="none")
        self._fmt_setup_columns(FMT_HEADERS)
        self.tree_formats.grid(row=1, column=0, sticky="nsew")
        self.fmt_sb_y = ttk.Scrollbar(f, orient="vertical", command=self.tree_formats.yview)
        self.fmt_sb_y.grid(row=1, column=1, sticky="ns")
        theme.attach_scroll(self.tree_formats, self.fmt_sb_y)
        self.fmt_sb_x = ttk.Scrollbar(f, orient="horizontal", command=self.tree_formats.xview)
        self.fmt_sb_x.grid(row=2, column=0, sticky="ew")
        theme.attach_scroll(self.tree_formats, self.fmt_sb_x, horizontal=True)
        self.tree_formats.bind("<Button-1>", self._lock_columns)
        self.tree_formats.bind("<Motion>", self._lock_columns_motion)
        self.tree_formats.bind("<ButtonRelease-1>", self._on_formats_click)
        return f

    def _fmt_setup_columns(self, headers, aligns=None, tree_mode=False):
        """依實際表頭重設欄（yt-dlp 依 -F 輸出；磁力固定 Path/Length）。
        tree_mode=True（磁力）：Path 走 Treeview 原生的 #0 樹欄（真實
        parent/child 縮排與展開箭頭），Length 拆「數字｜單位」兩欄。
        yt-dlp 表：位元組大小（FILESIZE）拆「數字｜單位」並移到最右——
        數字靠右、單位靠左；其餘欄（含 TBR/VBR/ABR/ASR）一律靠左。
        表頭一律靠左（跨欄置中在 Treeview 無原生支援，不硬做）。
        欄寬交給 _autofit_columns 依內容調整（最寬那行為主）。"""
        if tree_mode:
            self.tree_formats.configure(show="tree headings")
            self.tree_formats.heading("#0", text=headers[0], anchor="w")
            self.tree_formats.column("#0", anchor=aligns[0], stretch=True)
            disp = list(zip(headers[1:], aligns[1:]))
        else:
            self.tree_formats.configure(show="headings")
            disp = _numeric_columns(headers)
        # 值欄角色（欄寬公式用）：磁力表固定 Length 拆「數字｜單位」；
        # yt-dlp 表只有 FILESIZE 拆。角色在這裡一次記下，_autofit_columns
        # 不再以「表頭空白」回頭猜測（兩處知識一旦不同步就會套錯公式）。
        roles = []
        for h, _anchor in disp:
            if h in _SPLIT_HEADERS:
                roles += ["num", "unit"]
            else:
                roles.append("norm")
        self._fmt_roles = ("num", "unit") if tree_mode else tuple(roles)
        cols = ["c%d" % i for i in range(len(disp))]
        self.tree_formats.configure(columns=cols)
        # 填滿餘寬的欄（stretch）：餘寬若没被任何欄吃掉，表頭帶與列底色只畫到
        # 欄寬總和（源碼 DrawHeadings/DrawItem 都以 TreeWidth 為界），右緣會
        # 露出視窗底色形成斷層——所以一定要有一個 stretch 欄。yt-dlp 表選
        # MORE INFO（原生最末欄，細節欄），没有時退用最後欄；樹模式的 #0
        # 樹欄已是 stretch（Path 吃餘寬），值欄不設。
        heads = [h for h, _ in disp]
        fill = heads.index("MORE INFO") if "MORE INFO" in heads else len(heads) - 1
        for i, (c, (h, anchor)) in enumerate(zip(cols, disp)):
            self.tree_formats.heading(c, text=h, anchor="w")   # 表頭一律靠左
            self.tree_formats.column(c, anchor=anchor,
                                     stretch=(not tree_mode and i == fill))
        self._autofit_columns(self.tree_formats)

    @staticmethod
    def _lock_columns(event):
        """欄位鎖定：表頭不能拖曳調換順序（Tk 支援時攔下）、分隔線不能拖曳改欄寬
        （欄寬一律由 _autofit_columns 依內容決定，手改會被下次重填蓋掉）。
        只攔 Button-1 的表頭 / 分隔線區域；資料列點擊走 ButtonRelease 不受影響。"""
        if event.widget.identify_region(event.x, event.y) in ("heading", "separator"):
            return "break"
        return None

    @staticmethod
    def _lock_columns_motion(event):
        """懸浮在表頭 / 分隔線上不出現伸縮游標（↔）：欄位已鎖定，
        游標不該暗示可拖（break 掉 class binding 對 -cursor 的設定）。"""
        if event.widget.identify_region(event.x, event.y) in ("heading", "separator"):
            return "break"
        return None

    def _tree_indent(self):
        """樹欄每層縮排寬度（樣式的 indent，如 "15p"；取不到時保守用 15）。"""
        v = str(ttk.Style(self.root).lookup("Treeview", "indent") or "15")
        digits = "".join(ch for ch in v if ch.isdigit())
        return int(digits) if digits else 15

    def _autofit_columns(self, tree):
        """欄寬 = max(表頭, 所有資料列) 的文字寬度（顯示的最大那行為主）。
        同步設 minwidth：Tk 對 stretch 欄在總寬超過表格時會往下壓到 minwidth
        （預設 20px → 最後一欄被壓扁截斷）；設成内容寬就壓不動，超寬交給水平捲軸。
        「數字｜單位」配對欄：間隔要與一般欄一致——數字欄寬 = 數字 + 一個標準
        欄間隔；表題以完整可見為準（Tk 9 表頭文字兩側内縮 = 2×TEXT_INSET），
        不得裁切。單位欄寬 = 內容 + 一個標準欄間隔、不設下限（下限會造出冗餘空白）。
        樹模式（#0 樹欄）：另加縮排深度 × indent——原生縮排佔的寬度要算進去，
        否則深層檔名會被截。配對欄身分由 _fmt_setup_columns 記在 _fmt_roles，
        不以「表頭空白」猜測；資料以每列一次 item() 取回（比逐欄 tree.set
        少一個數量級的 Tcl 往返）。"""
        rows = []                     # 每列一次 item() 呼叫拿齊 text + values
        stack = deque(tree.get_children(""))   # 含子孫（樹模式的值欄要量全部）
        while stack:
            iid = stack.popleft()             # deque：O(1) 出列（list.pop(0) 是 O(n)）
            rows.append((iid, tree.item(iid)))
            stack.extend(tree.get_children(iid))

        if "tree" in str(tree.cget("show")):
            indent = self._tree_indent()
            w = self._ui_font.measure(tree.heading("#0", "text") or "")
            for iid, item in rows:
                depth, p = 0, tree.parent(iid)
                while p:
                    depth += 1
                    p = tree.parent(p)
                w = max(w, depth * indent
                        + self._ui_font.measure(item.get("text") or ""))
            w = max(w + COL_PAD, COL_MIN)
            tree.column("#0", width=w, minwidth=w)

        cols = list(tree["columns"])
        roles = self._fmt_roles if tree is self.tree_formats else ()
        for i, c in enumerate(cols):
            role = roles[i] if i < len(roles) else "norm"
            head_w = self._ui_font.measure(tree.heading(c, "text") or "")
            data_w = 0
            for _iid, item in rows:
                vals = item.get("values") or ()
                v = vals[i] if i < len(vals) else None
                data_w = max(data_w, self._ui_font.measure("" if v is None else str(v)))
            if role == "num":
                # 數字欄：與前欄的間隔 = 一個標準欄間隔；表題兩側内縮 2×TEXT_INSET
                # 也要完整放得下（少給會裁字）
                w = max(data_w + COL_PAD, head_w + 2 * theme.TEXT_INSET)
            elif role == "unit":
                # 單位欄：內容 + 一個標準欄間隔，不設下限
                w = data_w + COL_PAD
            else:
                w = max(max(head_w, data_w) + COL_PAD, COL_MIN)
            tree.column(c, width=w, minwidth=w)

    def _on_formats_click(self, event):
        iid = self.tree_formats.identify_row(event.y)
        if iid and iid.isdigit():      # 資料夾列（d 開頭的 iid）不可選：點了沒反應
            self._toggle_format(int(iid))

    def _toggle_format(self, idx):
        """磁力檔案（kind -1）純開關；其他：影音合一單選、純影/純音同類切換、
        不同類以 + 疊加（-f 永遠在最前）。"""
        f = self.fmt_items[idx]
        sel = self.fmt_codes
        if f.kind == parsing.FormatItem.KIND_MAGNET:
            if f.code in sel:            # 磁力檔案是純開關：點一下切換選取
                sel.remove(f.code)
            else:
                sel.add(f.code)
        elif f.code in sel:
            sel.remove(f.code)
        else:
            if f.kind == parsing.FormatItem.KIND_COMBINED:
                sel.clear()
            else:
                sel.difference_update(
                    it.code for it in self.fmt_items
                    if it.kind in (parsing.FormatItem.KIND_COMBINED, f.kind))
            sel.add(f.code)
        self._write_format_arg()
        self._refresh_fmt_selection()

    def _write_format_arg(self):
        """選取結果寫進參數列：yt-dlp → -f v+a（kind 排序，純影在前）；磁力 → --select-file。"""
        a = self.var_args.get()
        if self.fmt_magnet:
            nums = sorted(int(c) for c in self.fmt_codes if c.isdigit())
            a = parsing.ArgsText.set_select_file(
                a, parsing.ArgsText.compress_selection(nums) if nums else "")
        else:
            chosen = sorted((it for it in self.fmt_items if it.code in self.fmt_codes),
                            key=lambda it: it.kind)
            a = parsing.ArgsText.set_format(a, "+".join(it.code for it in chosen))
        self._set_args(a)

    def _refresh_fmt_selection(self):
        self.tree_formats.selection_set(
            [str(i) for i, it in enumerate(self.fmt_items) if it.code in self.fmt_codes])

    def _fmt_columns_for_engine(self):
        """欄位配置跟引擎走：aria2c 只可能載磁力檔案清單 → Path/Length（aria2c 原生字彙）；
        yt-dlp → 上次實際解析的表頭（cfg["fmt_headers"]），没紀錄才用後備欄位。"""
        if self.var_engine.get() == config.ENGINE_ARIA2:
            self._fmt_setup_columns(MAGNET_HEADERS, aligns=MAGNET_ALIGNS,
                                    tree_mode=True)
        else:
            self._fmt_setup_columns(self.cfg.get("fmt_headers") or FMT_HEADERS)

    def _reset_formats(self):
        """清單作廢（連結變了 / 引擎切了）：清面板、選取與選取狀態，
        欄位依引擎重設（aria2c → Path/Length、yt-dlp → 格式表欄位），移除 --select-file。"""
        self.fmt_items = []
        self.fmt_codes = set()
        self.fmt_magnet = False
        self.fmt_source = ""
        self.tree_formats.delete(*self.tree_formats.get_children())
        self._fmt_columns_for_engine()
        self.var_fmt_status.set("尚未載入")
        self._set_args(parsing.ArgsText.set_select_file(self.var_args.get(), ""))

    # -------------------------------------------------- 載入清單（背景拉取）

    def on_load_list(self):
        """載入清單：只有「直接輸入恰好一個連結」才能列格式；
        清單檔路徑與多個連結一律不提供（提示寫在狀態列，不彈窗）。
        多行貼上在輸入時已整份退回（見 _on_links_modified）。"""
        if self._loading:
            return
        exe = self.tools.get("ytdlp" if self.var_engine.get() == config.ENGINE_YTDLP
                             else "aria2c")
        if not exe:
            self.var_fmt_status.set("引擎不可用")
            return
        url = self.single_link()
        if not url:                     # 列不出來的原因逐一提示（不彈窗）
            text = self.var_links.get().strip()
            if not text:
                self.var_fmt_status.set("請先輸入連結")
            elif self.links_file():
                self.var_fmt_status.set("清單檔模式：不可列出格式")
            else:
                self.var_fmt_status.set("多個連結：不可列出格式")
            return
        if self.var_engine.get() == config.ENGINE_ARIA2:
            if magnet.is_magnet(url):
                self._load_magnet(url)
            else:
                self.var_fmt_status.set("需要 yt-dlp（格式列表）")
            return
        if magnet.is_magnet(url):
            self.var_fmt_status.set("磁力連結需要 aria2c 引擎")
            return
        self._load_formats_ytdlp(url)

    def _begin_load(self, url, status):
        """載入清單共用前置：禁鈕、記下來源連結（收尾時比對用）、狀態列提示。"""
        self._loading = True
        self.btn_load_list.state(["disabled"])
        self.fmt_source = url
        self.var_fmt_status.set(status)

    def _spawn(self, work):
        """把拉取工作丢到背景執行緒（daemon：關窗不必等它收尾）。"""
        threading.Thread(target=work, daemon=True).start()

    def _load_done(self, url, engine=None):
        """載入收尾共用：還原按鈕；等待期間連結 / 引擎變了 → 回 False（結果丟棄）。
        門檻與啟動同一套（single_link）：多貼了一個連結也算「來源變了」。"""
        self._loading = False
        self.btn_load_list.state(["!disabled"])
        if self.fmt_source != url or self.single_link() != url:
            return False
        return engine is None or self.var_engine.get() == engine

    def _load_formats_ytdlp(self, url):
        self._begin_load(url, "列出格式中…")

        def work():
            started, code, so, se, timed_out = runner.run_cmd(
                runner.ensure_encoding([self.tools["ytdlp"], "--list-formats",
                                        "--playlist-items", "1", url]),
                timeout=120)               # ensure_encoding 同 build_cmd：防 ANSI 亂碼
            self._post(lambda: self._finish_list_ytdlp(
                url, started, code, so, se, timed_out))

        self._spawn(work)

    def _finish_list_ytdlp(self, url, started, code, so, se, timed_out):
        if not self._load_done(url):
            return                      # 等待期間連結或引擎變了 → 捨棄結果
        if not started:
            self.var_fmt_status.set("無法啟動 yt-dlp")
            return
        if timed_out:
            self.var_fmt_status.set("列出格式逾時，可再點一次重試")
            return
        headers, items = parsing.parse_formats(so)
        if not items:
            msg = (se or so or "").strip()
            self.var_fmt_status.set("解析格式失敗（結束碼 %s），詳見日誌" % code)
            self.log("✖ 解析格式失敗（結束碼 %s）：\n  %s" % (code, msg[-ERR_TAIL_CHARS:]))
            return
        if list(headers) != list(self.cfg.get("fmt_headers") or []):
            self.cfg["fmt_headers"] = list(headers)   # 記住實際表頭，下次當預設欄位
            self._save_cfg()
        self._fmt_setup_columns(headers)
        self.tree_formats.delete(*self.tree_formats.get_children())
        for i, it in enumerate(items):
            self.tree_formats.insert(
                "", "end", iid=str(i),
                values=_expand_numeric_cells(headers, it.cells))   # 數值欄拆數字/單位
        self._autofit_columns(self.tree_formats)   # 欄寬依實際內容調整
        self.fmt_items = items
        self.fmt_codes = set()
        self.fmt_magnet = False
        self.fmt_source = url
        self.var_fmt_status.set("共 %d 個格式" % len(items))
        self._accept_list_args(magnet_mode=False)   # 殘留 -f 清除（收尾共用）

    def _load_magnet(self, url):
        self._begin_load(url, "取得磁力資訊中…（通常 5～30 秒）")
        exe = self.tools["aria2c"]
        h = magnet.info_hash(url)

        def work():
            torrent = self.torrent_cache.get(h)
            ti = magnet.torrent_info_file(torrent) if torrent else None
            err, timed_out, code = "", False, 0
            if ti is None:
                # 沒有快取或快取壞掉 → 重新抓一份（aria2c 會直接覆寫 <hash>.torrent）
                self._ensure_temp_root()
                argv = ([exe] + parsing.split_args(magnet.META_ARGS)
                        + ["-d", self._temp_root, url])
                started, code, so, se, timed_out = runner.run_cmd(argv, timeout=60)
                torrent = os.path.join(self._temp_root, h + ".torrent")
                ti = (magnet.torrent_info_file(torrent)
                      if started and os.path.exists(torrent) else None)
                if ti is not None:
                    self.torrent_cache[h] = torrent     # 快取命中後不必再等 DHT
                elif not timed_out:
                    err = self._filter_dht_noise((so or "").strip() or se)[-ERR_TAIL_CHARS:]
            self._post(lambda: self._finish_list_magnet(url, ti, timed_out, code, err))

        self._spawn(work)

    @staticmethod
    def _filter_dht_noise(s):
        """過濾 dht.dat 首次不存在時的無害錯誤行。"""
        out = [ln for ln in (s or "").replace("\r", "").split("\n")
               if ln.strip() and "DHT routing table" not in ln]
        return "\n".join(out)

    def _accept_list_args(self, magnet_mode):
        """清單換了來源：移除上一份清單殘留的選取（-f / --select-file）並讓
        使用者知道（欄位內容有變）；選取同步清空。兩個載入收尾共用同一套。"""
        if magnet_mode:
            what = "--select-file"
            stale = parsing.ArgsText.get_select_file(self.var_args.get())
            self._set_args(parsing.ArgsText.set_select_file(self.var_args.get(), ""))
        else:
            what = "-f"
            stale = parsing.ArgsText.get_format(self.var_args.get())
            self._set_args(parsing.ArgsText.set_format(self.var_args.get(), ""))
        if stale:
            self.log("已清除先前的 %s %s（清單來源已換）" % (what, stale))
        self._refresh_fmt_selection()

    def _finish_list_magnet(self, url, ti, timed_out, code, err):
        if not self._load_done(url, engine=config.ENGINE_ARIA2):
            return                      # 等待期間連結或引擎變了 → 捨棄結果
        if ti is not None and ti.visible:
            self._fmt_setup_columns(MAGNET_HEADERS, aligns=MAGNET_ALIGNS,
                                    tree_mode=True)
            self.tree_formats.delete(*self.tree_formats.get_children(""))
            # 原生樹狀：資料夾是 parent（iid=d*，不可選；open=True 全展開），
            # 檔案掛在所属資料夾底下；fmt_items 只收檔案——選取寫入的
            # --select-file 仍是原始索引，與樹中位置無關；Length 拆數字/單位兩欄
            self.fmt_items = []
            dir_iids = {(): ""}
            dir_n = 0
            for is_dir, code, name, num, unit, anc in _torrent_tree_rows(ti.visible):
                if is_dir:
                    iid = "d%d" % dir_n
                    dir_n += 1
                    self.tree_formats.insert(dir_iids[anc], "end", iid=iid,
                                             text=name, values=(num, unit),
                                             open=True)
                    dir_iids[anc + (name,)] = iid
                    continue
                self.fmt_items.append(parsing.FormatItem(
                    code, [name, num, unit], parsing.FormatItem.KIND_MAGNET))
                self.tree_formats.insert(dir_iids[anc], "end",
                                         iid=str(len(self.fmt_items) - 1),
                                         text=name, values=(num, unit))
            self._autofit_columns(self.tree_formats)   # 欄寬依實際檔名（含縮排深度）
            self.fmt_codes = set()
            self.fmt_magnet = True
            self.fmt_source = url
            stat = (ti.root + " ｜ " if ti.root else "")
            stat += "共 %d 個檔案、合計 %s（未選取 = 下載全部）" % (
                len(self.fmt_items), magnet.format_size(ti.total_length))
            self.var_fmt_status.set(stat)
            self._accept_list_args(magnet_mode=True)   # 殘留 --select-file 清除
            return
        if timed_out:
            self.var_fmt_status.set("取得磁力資訊逾時（可能沒有來源），可再點一次重試")
            return
        self.var_fmt_status.set("取得磁力資訊失敗（結束碼 %s），詳見日誌" % code)
        self.log("✖ 取得磁力資訊失敗（結束碼 %s）：\n  %s"
                 % (code, err if err else "沒有輸出。"))

    # ================================================== 分頁 2：參數管理

    def _build_tab_options(self):
        f = ttk.Frame(self.notebook, padding=GAP)
        f.rowconfigure(2, weight=1)         # 表格吃剩餘高（按鈕列與編輯列在上方）
        f.columnconfigure(0, weight=1)

        # 按鈕列（左上）：新增（編輯中變「取消」）/ 編輯（編輯中變「儲存」）/
        # 刪除（刪除後變「復原」）——詳見 _update_opt_btns；右邊文字提示（取代彈窗）
        btns = ttk.Frame(f)
        btns.grid(row=0, column=0, sticky="ew", pady=(0, GAP))
        btns.columnconfigure(1, weight=1)
        box = ttk.Frame(btns)
        box.grid(row=0, column=0, sticky="w")
        self.btn_opt_add = ttk.Button(box, text="新增", command=self.on_option_add)
        self.btn_opt_add.grid(row=0, column=0, padx=(0, GAP))
        self.btn_opt_mid = ttk.Button(box, text="編輯", command=self.on_option_mid)
        self.btn_opt_mid.grid(row=0, column=1, padx=(0, GAP))
        self.btn_opt_act = ttk.Button(box, text="刪除", command=self.on_option_act)
        self.btn_opt_act.grid(row=0, column=2)
        self.var_opt_hint = tk.StringVar(value="")
        ttk.Label(btns, textvariable=self.var_opt_hint, style="Dim.TLabel"
                  ).grid(row=0, column=1, sticky="w", padx=(GAP, 0))

        # 內嵌編輯列（按鈕列下方）：名稱 + 參數（「編輯」載入選中列後同一顆變
        # 「儲存」、「新增」變「取消」；放棄編輯後再按才是新增）
        edit = ttk.Frame(f)
        edit.grid(row=1, column=0, sticky="ew", pady=(0, GAP))
        edit.columnconfigure(1, weight=1)
        edit.columnconfigure(3, weight=3)
        ttk.Label(edit, text="名稱").grid(row=0, column=0, padx=(0, GAP))
        self.var_opt_name = tk.StringVar()
        self.ent_opt_name = theme.dark_entry(edit, textvariable=self.var_opt_name)
        self.ent_opt_name.grid(row=0, column=1, sticky="ew", padx=(0, GAP))
        ttk.Label(edit, text="參數").grid(row=0, column=2, padx=(0, GAP))
        self.var_opt_args = tk.StringVar()
        self.ent_opt_args = theme.dark_entry(edit, textvariable=self.var_opt_args)
        self.ent_opt_args.grid(row=0, column=3, sticky="ew")

        self.tree_options = ttk.Treeview(f, show="headings", selectmode="browse",
                                         columns=("name", "args"))
        self.tree_options.heading("name", text="名稱", anchor="w")
        self.tree_options.heading("args", text="參數", anchor="w")
        self.tree_options.column("name", anchor="w", stretch=False)
        self.tree_options.column("args", anchor="w", stretch=True)
        self.tree_options.tag_configure("on", background=theme.OPT_ON)
        self.tree_options.grid(row=2, column=0, sticky="nsew")
        self.opt_sb_y = ttk.Scrollbar(f, orient="vertical", command=self.tree_options.yview)
        self.opt_sb_y.grid(row=2, column=1, sticky="ns")
        theme.attach_scroll(self.tree_options, self.opt_sb_y)
        self.opt_sb_x = ttk.Scrollbar(f, orient="horizontal", command=self.tree_options.xview)
        self.opt_sb_x.grid(row=3, column=0, sticky="ew")
        theme.attach_scroll(self.tree_options, self.opt_sb_x, horizontal=True)
        self.tree_options.bind("<Button-1>", self._lock_columns)
        self.tree_options.bind("<Motion>", self._lock_columns_motion)
        self.tree_options.bind("<ButtonRelease-1>", self._on_options_click)
        return f

    def _refill_options(self):
        """依 cfg["options"] 重填參數管理表（已套用的選項高亮；保留選取列）。"""
        t = self.tree_options
        kept = [t.index(s) for s in t.selection()]
        t.delete(*t.get_children())
        children = []
        for o in self.cfg.get("options", []):
            children.append(t.insert("", "end", values=(o["name"], o["args"]),
                                      tags=("on",) if self._is_option_on(o) else ()))
        t.selection_set([children[i] for i in kept if i < len(children)])
        self._autofit_columns(t)          # 欄寬依實際內容調整（名稱/參數最寬那行為主）

    def _refresh_option_tags(self):
        """只更新參數管理表的「已套用」高亮（參數列變動時用：
        不重建列、不重算欄寬——手改參數每敲一鍵都走這裡，不能整表重填）。"""
        t = self.tree_options
        opts = self.cfg["options"]
        for iid in t.get_children():
            i = t.index(iid)
            t.item(iid, tags=("on",) if i < len(opts) and self._is_option_on(opts[i])
                   else ())

    def _is_option_on(self, o, cur=None):
        """已套用判定（token 級）：選項 token 序列連續出現在參數列中，且沒有
        「更長且包含它」的其他選項也套用著（最具體者優先，避免一般版與加速版同時亮）。
        cur 可指定要判定的參數字串（預設讀參數列現值）。"""
        if cur is None:
            cur = self.var_args.get()
        cur = parsing.ArgsText.tokens(cur)
        want = parsing.ArgsText.tokens(o["args"])
        if not parsing.ArgsText.contains(cur, want):
            return False
        for p in self.cfg["options"]:
            pt = parsing.ArgsText.tokens(p["args"])
            if p is not o and len(pt) > len(want) \
                    and parsing.ArgsText.contains(pt, want) \
                    and parsing.ArgsText.contains(cur, pt):
                return False
        return True

    def _on_options_click(self, event):
        iid = self.tree_options.identify_row(event.y)
        if iid:
            self._toggle_option(self.tree_options.index(iid))

    def _toggle_option(self, idx):
        """單擊 = 套用／取消套用：先移其他已套用（長的先移），再切換自己。"""
        o = self.cfg["options"][idx]
        a = self.var_args.get()
        was_on = self._is_option_on(o)
        # 預移其他「已套用」選項（長的先移）：必須用 _is_option_on 判定，不能只看
        # token 子序列——一般版的 token 就存在於加速版字串内，只看子序列會先砍壞
        # 加速版的連續序列，之後移除加速版時匹配不到、殘留 --downloader 碎片
        for p in sorted(self.cfg["options"],
                        key=lambda p: -len(parsing.ArgsText.tokens(p["args"]))):
            if p is not o and self._is_option_on(p, a):
                a = parsing.ArgsText.remove(a, p["args"])
        if was_on:
            a = parsing.ArgsText.remove(a, o["args"])
        else:
            if parsing.ArgsText.get_format(o["args"]):
                a = parsing.ArgsText.set_format(a, "")
            a = parsing.ArgsText.move_format_first(parsing.ArgsText.add(a, o["args"]))
        # 裸 set（不走 _set_args 的 _updating 防護）：這裡必須讓 _on_args_changed 的
        # trace 跑到，參數管理高亮才會同步；防護版會把 trace 擋掉。
        self.var_args.set(parsing.ArgsText.norm(a))

    def _hint(self, text):
        """參數管理左側文字提示（取代彈窗）。"""
        self.var_opt_hint.set(text)

    def _exit_edit_mode(self):
        """離開編輯模式：按鈕標題交回 _update_opt_btns 依狀態還原。"""
        self.opt_editing = None
        self._update_opt_btns()

    def _save_option(self, name, args, idx=None):
        """新增（idx=None）/ 覆寫（idx=指定）一個選項：驗證、存檔、清編輯列。
        回傳 None = 成功；字串 = 擋下原因（提示用）。新增與儲存共用同一套流程。"""
        if not name or not args:
            return "名稱與參數都要填寫"
        if any(o["name"] == name and o["args"] == args
               for i, o in enumerate(self.cfg["options"]) if i != idx):
            return "已有相同的項目「%s」" % name
        item = {"name": name, "args": args}
        if idx is None:
            self.cfg["options"].append(item)
        else:
            self.cfg["options"][idx] = item
        self._save_cfg()
        self.var_opt_name.set("")
        self.var_opt_args.set("")
        return None

    def on_option_add(self):
        """第一顆鈕兩個名：編輯中 =「取消」放棄編輯（清欄＋離開編輯模式，
        項目不動）；平時 =「新增」把欄位內容存成新項目，與既有項目完全相同
        （名稱 + 參數）則擋下，避免重複存入。"""
        if self.opt_editing is not None:            # 編輯中 → 這顆是「取消」
            self._exit_edit_mode()
            self.var_opt_name.set("")
            self.var_opt_args.set("")
            self._hint("已取消編輯")
            return
        name = self.var_opt_name.get().strip()
        err = self._save_option(name, parsing.ArgsText.norm(self.var_opt_args.get()))
        if err:
            self._hint("%s，沒有新增" % err)
            return
        self._hint("已新增「%s」" % name)
        self._refill_options()

    def on_option_mid(self):
        """中間那顆兩個名：編輯中 =「儲存」——按一次就存回（重複項擋下）；
        平時 =「編輯」載入選中列進入編輯模式（第一顆變「取消」）。"""
        if self.opt_editing is not None:               # 這顆是「儲存」
            name = self.var_opt_name.get().strip()
            err = self._save_option(name,
                                    parsing.ArgsText.norm(self.var_opt_args.get()),
                                    self.opt_editing)
            if err:
                self._hint("%s，沒有儲存" % err)
                return
            self._exit_edit_mode()
            self._hint("已儲存「%s」" % name)
            self._refill_options()
            return
        sel = self.tree_options.selection()
        if not sel:
            self._hint("請先在清單中選擇要編輯的項目")
            return
        idx = self.tree_options.index(sel[0])
        o = self.cfg["options"][idx]
        self.opt_editing = idx
        self.var_opt_name.set(o["name"])
        self.var_opt_args.set(o["args"])
        self._update_opt_btns()
        self._hint("正在編輯「%s」，完成後按「儲存」" % o["name"])
        self.ent_opt_name.focus_set()
        self.ent_opt_name.select_range(0, "end")

    def _update_opt_btns(self):
        """三顆鈕標題同步：編輯中＝「取消｜儲存｜刪除」；刪除後（可復原）＝
        「新增｜編輯｜復原」；平時＝「新增｜編輯｜刪除」。"""
        editing = self.opt_editing is not None
        self.btn_opt_add.configure(text="取消" if editing else "新增")
        self.btn_opt_mid.configure(text="儲存" if editing else "編輯")
        self.btn_opt_act.configure(text="復原" if self._undo_del and not editing
                                  else "刪除")

    def on_option_act(self):
        """第三顆鈕兩個名：刪除後 =「復原」把剛刪的項目救回（原索引、已
        套用參數補回；編輯中收起來，放棄編輯後可按）；平時（含編輯中）=
        「刪除」直接刪除選中項（已套用參數一併移除；刪到編輯中的項目 =
        一併離開編輯）。"""
        if self.opt_editing is None and self._undo_del is not None:
            idx, item, was_on = self._undo_del     # 這顆是「復原」
            self._undo_del = None
            self.cfg["options"].insert(min(idx, len(self.cfg["options"])), item)
            if was_on:
                a = self.var_args.get()
                if parsing.ArgsText.get_format(item["args"]):
                    a = parsing.ArgsText.set_format(a, "")
                a = parsing.ArgsText.move_format_first(
                    parsing.ArgsText.add(a, item["args"]))
                # 裸 set（不走 _set_args 防護）：讓 _on_args_changed 的 trace 跑到，
                # 參數管理高亮才會同步
                self.var_args.set(parsing.ArgsText.norm(a))
            self._save_cfg()
            self._refill_options()
            self._update_opt_btns()
            self._hint("已復原「%s」" % item["name"])
            return
        sel = self.tree_options.selection()
        if not sel:
            self._hint("請先在清單中選擇要刪除的項目")
            return
        idx = self.tree_options.index(sel[0])
        o = self.cfg["options"][idx]
        was_on = self._is_option_on(o)
        if was_on:
            self._set_args(parsing.ArgsText.remove(self.var_args.get(), o["args"]))
        del self.cfg["options"][idx]
        self._save_cfg()
        self._undo_del = (idx, o, was_on)
        if self.opt_editing is not None:           # 刪到編輯目標：狀態跟上
            if self.opt_editing == idx:
                self._exit_edit_mode()
                self.var_opt_name.set("")
                self.var_opt_args.set("")
            elif self.opt_editing > idx:
                self.opt_editing -= 1              # 前面少一項，編輯目標前移
        self._refill_options()
        self._update_opt_btns()
        if self.opt_editing is None:
            self._hint("已刪除「%s」，可按「復原」救回" % o["name"])
        else:                                      # 編輯中：復原鈕收著，提示不提
            self._hint("已刪除「%s」" % o["name"])

    # ================================================== 分頁 3：下載日誌

    def _build_tab_log(self):
        f = ttk.Frame(self.notebook, padding=GAP)
        f.rowconfigure(1, weight=1)         # 日誌本文吃剩餘高（清除鈕在上方）
        f.columnconfigure(0, weight=1)
        ttk.Button(f, text="清除日誌", command=self.clear_log
                   ).grid(row=0, column=0, sticky="w", pady=(0, GAP))
        self.txt_log = theme.dark_text(f, state="disabled")
        self.txt_log.grid(row=1, column=0, sticky="nsew")
        self.log_sb_y = ttk.Scrollbar(f, orient="vertical", command=self.txt_log.yview)
        self.log_sb_y.grid(row=1, column=1, sticky="ns")
        theme.attach_scroll(self.txt_log, self.log_sb_y)
        self.log_sb_x = ttk.Scrollbar(f, orient="horizontal", command=self.txt_log.xview)
        self.log_sb_x.grid(row=2, column=0, sticky="ew")
        theme.attach_scroll(self.txt_log, self.log_sb_x, horizontal=True)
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

    # ================================================== 連結 / 參數列變動

    # 成對包覆引號（含貼上常見的智慧引號）
    _QUOTE_PAIRS = (("\"", "\""), ("'", "'"), ("\u201c", "\u201d"), ("\u2018", "\u2019"))

    @staticmethod
    def _path_candidates(text):
        """路徑容錯候選（原樣優先）：原樣 → 逐層剝成對引號 → 反斜線反轉義（\\→\）。
        正反斜線 Windows API 本就通吃，不互換；只產生候選、由呼叫端依序嘗試，
        所以正常路徑（含 UNC 開頭 \\server\\share）不會被誤改，
        而 JSON/Python 字串轉義出的雙反斜線會在反轉義候選命中。"""
        out = []
        seen = set()

        def add(s):
            if s and s not in seen:
                seen.add(s)
                out.append(s)

        t = (text or "").strip()
        add(t)
        q = t
        while len(q) >= 2 and (q[0], q[-1]) in App._QUOTE_PAIRS:
            q = q[1:-1].strip()
            add(q)
        for c in list(out):                    # 每個候選再派生反轉義版本（\\→\）
            add(c.replace("\\\\", "\\"))
        return out

    def links_file(self):
        """連結框內容是清單檔路徑 → 回傳實際存在的路徑（容錯：引號 / 雙反斜線）；
        不是檔案 → None。"""
        for c in self._path_candidates(self.var_links.get()):
            if os.path.isfile(c):
                return c
        return None

    def urls(self):
        """單行連結框的解析：內容是存在的檔案路徑（如 C:/path/to/files.txt）
        → 讀檔內的連結清單；否則直接當連結字串解析（可空白分隔多個）。
        被引號包住的整段連結也先剝引號再試。
        結果備忘（連結框每敲一鍵、收尾比對都會叫這裡，不能每次重讀檔）：
        清單檔以 (路徑, mtime, 大小) 為鍵——檔案換內容自動失效；stat 失敗時退
        (路徑,) 為鍵（型別刻意不同於 stat 鍵，永不誤中）；直接解析以輸入文字
        為鍵（純函數，永不過期）。備忘三元組 (鍵, 連結, 錯誤) 是唯一事實：
        錯誤由 _urls_err 屬性讀出，不另存一份手動同步。"""
        text = self.var_links.get()
        p = self.links_file()
        if p:
            key = None
            try:
                st = os.stat(p)
                key = (p, st.st_mtime_ns, st.st_size)
            except OSError:
                pass
            if key is not None and self._urls_memo[0] == key:
                return self._urls_memo[1]
            try:
                with open(p, "r", encoding="utf-8-sig", errors="replace") as f:
                    res, err = parsing.parse_urls(f.read()), ""
            except OSError as ex:
                res, err = [], "無法讀取清單檔：%s" % ex
            self._urls_memo = (key if key is not None else (p,), res, err)
            return res
        if self._urls_memo[0] == text:
            return self._urls_memo[1]
        for c in self._path_candidates(text):
            res = parsing.parse_urls(c)
            if res:
                self._urls_memo = (text, res, "")
                return res
        self._urls_memo = (text, [], "")
        return []

    @property
    def _urls_err(self):
        """最近一次 urls() 的讀檔錯誤（下載時提示用；讀 _urls_memo 第三欄，
        urls() 剛跑完時必與本次輸入一致——不再另存一份靠紀律同步）。"""
        return self._urls_memo[2]

    def first_link(self):
        u = self.urls()
        return u[0] if u else ""

    def single_link(self):
        """可列清單的來源連結：直接輸入且恰好一個連結才回傳它；
        清單檔路徑、多連結、空輸入一律回 ""（與 on_load_list 同一門檻）。"""
        text = self.var_links.get().strip()
        if not text or self.links_file():
            return ""
        urls = self.urls()
        return urls[0] if len(urls) == 1 else ""

    def _on_links_modified(self, *_):
        """StringVar 的 write 回呼。單行 Entry 紀律：多行貼上整份退回——
        換行不是空白，不把使用者的輸入重寫成另一個樣子；只有外圍的
        換行 / 空白會修剪（複製連結常帶尾換行）。退回時狀態列指路清單檔。
        之後：來源連結變了 → 清單作廢、移除 --select-file；下載確認作廢。
        沒載入任何清單時走輕量路徑——不解析連結（urls() 會打磁碟），
        只同步欄位與清 aria2c 殘留的 --select-file。"""
        if self._reject_multiline(self.var_links, self._links_clean,
                                 "已忽略多行貼上：多筆連結請存成 .txt，再輸入清單檔路徑"):
            return          # set 再觸發本回呼一次，之後走正常流程
        self._links_clean = self.var_links.get()
        self._dl_confirm = None
        if not self.fmt_items and not self.fmt_source:
            a = self.var_args.get()
            if parsing.ArgsText.get_select_file(a):
                self._set_args(parsing.ArgsText.set_select_file(a, ""))
            self._fmt_columns_for_engine()
            return
        if self.first_link() != self.fmt_source:
            self._reset_formats()

    def _reject_multiline(self, var, clean, msg):
        """單行 Entry 紀律（連結 / 參數兩框共用同一套）：多行貼上整份退回——
        換行不是空白，不把使用者的輸入重寫成另一個樣子；只有外圍的換行 /
        空白會修剪（複製連結常帶尾換行）。退回時狀態列提示（msg）。
        回 True = 已重設 var（write 回呼會再跑一次，之後走正常流程）。"""
        text = var.get()
        if "\r" not in text and "\n" not in text:
            return False
        t = text.strip()
        if "\r" in t or "\n" in t:        # 換行在中間：單行框放不下，整份退回
            var.set(clean)
            self._set_status(msg, theme.ERR)
        else:                            # 只有外圍換行 / 空白 → 修剪後照收
            var.set(t)
        return True

    def _set_args(self, text):
        """程式改參數列（防護回呼；使用者手改不走這裡）。
        參數語意變了 → 下載確認情境作廢（下次下載重新評估）。"""
        self._dl_confirm = None
        self._updating = True
        try:
            self.var_args.set(text)
        finally:
            self._updating = False

    def _on_args_changed(self, *_):
        """使用者手改參數列：高亮同步跟著變（參數管理只換 tag，不重建表格）；
        下載確認情境一併作廢。多行貼上整份退回（同連結框：換行不是空白）。"""
        if self._updating:
            self._args_clean = self.var_args.get()   # 程式寫入必為單行，照樣記下
            return
        if self._reject_multiline(self.var_args, self._args_clean,
                                 "已忽略多行貼上：參數列是單行"):
            return          # set 再觸發本回呼一次，之後走正常流程
        self._args_clean = self.var_args.get()
        self._dl_confirm = None
        if self.fmt_items:
            if self.fmt_magnet:
                want = {str(n) for n in parsing.ArgsText.expand_selection(
                    parsing.ArgsText.get_select_file(self.var_args.get()))}
            else:
                want = {c for c in parsing.ArgsText.get_format(self.var_args.get()).split("+") if c}
            self.fmt_codes = {it.code for it in self.fmt_items if it.code in want}
            self._refresh_fmt_selection()
        self._refresh_option_tags()

    def on_engine_change(self):
        """引擎切換：存回 config、清格式清單與 --select-file；
        欄位依引擎重設（aria2c → Path/Length、yt-dlp → 格式表欄位）。
        不自動抓清單——要列什麼一律手按「載入清單」。"""
        self.cfg["engine"] = self.var_engine.get()
        self._save_cfg()
        self._reset_formats()

    # ================================================== 下載執行（一次一個任務）

    def on_download(self):
        if self.job is not None:        # 下載中 → 這顆按鈕就是「取消」
            self._cancelling = True
            self._set_status("正在取消…", theme.DIM)
            self.job.cancel()           # taskkill /PID <pid> /T /F 收整棵行程樹
            return
        engine = self.var_engine.get()
        exe = self.tools.get("ytdlp" if engine == config.ENGINE_YTDLP else "aria2c")
        if not exe:
            self._set_status("選取的引擎不可用", theme.ERR)
            return
        urls = self.urls()
        if not urls:
            if self._urls_err:                     # 指了清單檔卻讀不了：講清楚，不只說「請先輸入」
                self._set_status(self._urls_err, theme.ERR)
                self.log("✖ " + self._urls_err)
            else:
                self._set_status("請先輸入連結或清單檔路徑", theme.ERR)
            return
        args = parsing.ArgsText.norm(self.var_args.get())

        # 需確認的情境：第一次按下 → 狀態列提示，再按一次才真的開始（免彈窗）
        confirm = None
        if engine == config.ENGINE_YTDLP:
            # 合併 / 轉檔需要 ffmpeg：缺裝時提示確認（防呆）
            fmt = parsing.ArgsText.get_format(args)
            needs = ("+" in fmt or any(
                parsing.ArgsText.has_option(args, o) for o in _FFMPEG_OPTS))
            if needs and not self.tools.get("ffmpeg"):
                confirm = ("ffmpeg",
                           "未偵測到 ffmpeg，合併/轉檔可能失敗；再按一次「下載」繼續")
        elif (parsing.ArgsText.get_select_file(args)
                and sum(1 for u in urls if magnet.is_magnet(u)) > 1):
            # --select-file 是全域選項，會套用到 -i 檔內每一個 BT 下載
            confirm = ("select-file",
                       "--select-file 會套用到所有磁力連結；再按一次「下載」繼續")
        if confirm and self._dl_confirm != confirm[0]:
            self._dl_confirm = confirm[0]
            self._set_status(confirm[1], theme.ERR)
            return
        self._dl_confirm = None

        out_dir = self.save_path()
        if out_dir is None:            # 欄位有字但不是絕對路徑 → 擋下（不靜默用舊位置）
            self._set_status("「%s」不是絕對路徑，已中止下載"
                             % self.var_outdir.get().strip(), theme.ERR)
            return
        if not out_dir:
            self._set_status(MSG_NO_OUTDIR, theme.ERR)
            return
        try:
            os.makedirs(out_dir, exist_ok=True)
        except OSError as ex:
            self._set_status("無法建立下載資料夾，已中止（詳見下載日誌）", theme.ERR)
            self.log("✖ 無法建立下載資料夾：%s\n  %s" % (out_dir, ex))
            return

        # 磁力若已有快取 .torrent → 直接換成檔案路徑交給 aria2c（省去再等 DHT）
        dl_urls = (runner.apply_torrent_cache(urls, self.torrent_cache)
                   if engine == config.ENGINE_ARIA2 else urls)
        self._ensure_temp_root()          # batch 與 .torrent 同一個 pid 目錄
        try:
            batch = parsing.write_batch_file(dl_urls, dir=self._temp_root)
        except OSError as ex:
            self._set_status("無法建立連結清單暫存檔（詳見下載日誌）", theme.ERR)
            self.log("✖ 無法建立連結清單暫存檔：%s" % ex)
            return
        try:
            argv = runner.build_cmd(engine, exe, args, out_dir, batch)
        except ValueError as ex:
            try:
                os.remove(batch)
            except OSError:
                pass
            self._set_status(str(ex), theme.ERR)
            return

        job = runner.DownloadJob(argv)
        if not job.start():
            try:
                os.remove(batch)
            except OSError:
                pass
            self._set_status("無法啟動 %s" % exe, theme.ERR)
            return
        self.job = job
        self._batch_file = batch
        self._cancelling = False
        self.btn_download.configure(text="取消")
        self._set_status("下載中…", theme.DIM)
        self.log("▶ " + " ".join(argv))
        self._poll_job()

    def _poll_job(self):
        """輪詢 DownloadJob 的事件 queue（\\n → 日誌、\\r → 底部狀態列）。"""
        self._cancel_poll()             # 手動叫起時取消排程中的計時器；計時器自己觸發時是 no-op
        job = self.job
        if job is None:
            return
        try:
            while True:
                kind, val = job.queue.get_nowait()
                if kind == "line":
                    self.log(val)
                elif kind == "status":
                    self._set_status(val, theme.DIM)
                elif kind == "done":
                    self._job_done(val)
                    return
        except queue.Empty:
            pass
        self._poll_after = self.root.after(POLL_MS, self._poll_job)

    def _cancel_poll(self):
        """取消排程中的輪詢計時器（結束/取消/關窗時；避免殘留 after 觸發已销毀視窗）。"""
        if self._poll_after is not None:
            try:
                self.root.after_cancel(self._poll_after)
            except tk.TclError:
                pass
            self._poll_after = None

    def _job_done(self, code):
        """結束（含取消）：收尾狀態列綠/紅、恢復按鈕、刪該次 batch 暫存檔。"""
        self._cancel_poll()
        self.job = None
        batch, self._batch_file = self._batch_file, None
        if batch:
            try:
                os.remove(batch)
            except OSError:
                pass
        cancelled, self._cancelling = self._cancelling, False
        self.btn_download.configure(text="下載")
        if cancelled:
            self._set_status("已取消", theme.DIM)
            self.log("■ 已取消")
        elif code == 0:
            self._set_status("下載完成", theme.OK)
            self.log("■ 下載完成")
        else:
            self._set_status("下載失敗（結束碼 %s）" % code, theme.ERR)
            self.log("■ 下載失敗（結束碼 %s）" % code)

    def _set_status(self, text, color):
        self.var_status.set(text)
        self.lbl_status.configure(fg=color)

    # ================================================== 純本地動作

    def on_open_folder(self):
        """開啟下載資料夾（使用者主動要求的總管動作；不存在則先建立）。"""
        path = self.save_path()
        if path is None:              # 欄位有字但不是絕對路徑 → 不開营幕後的舊位置
            self._set_status("「%s」不是絕對路徑，無法開啟"
                             % self.var_outdir.get().strip(), theme.ERR)
            return
        if not path:
            self._set_status(MSG_NO_OUTDIR, theme.ERR)
            return
        try:
            os.makedirs(path, exist_ok=True)
            os.startfile(path)
        except OSError as ex:
            self._set_status("無法開啟位置（詳見下載日誌）", theme.ERR)
            self.log("✖ 無法開啟位置：%s\n  %s" % (path, ex))

    def on_fill_default_outdir(self):
        """「填入預設」：把位置欄填成系統 Downloads——只填欄位不存檔，
        確認與其他欄位一致：一律走「儲存」按鈕 / Enter。"""
        p = config.default_output_dir()
        self.var_outdir.set(p)
        self._set_status("已填入預設位置，按「儲存」確認：%s" % p, theme.DIM)

    def _on_outdir_return(self, _event=None):
        """Enter = 按「儲存」；回 "break" 止住 Tk 的後續預設處理。"""
        self.on_save_path()
        return "break"

    def on_save_path(self):
        """位置「儲存」（按鈕 / Enter）：絕對路徑或空才收；相對名稱提示擋下；
        存回 config 並在狀態列回報實際生效位置。"""
        raw = self.var_outdir.get().strip()
        t = config.parse_output_dir(raw)
        if t is None:                                  # 相對名稱 → 擋下
            self._set_status("「%s」不是絕對路徑，已忽略" % raw, theme.ERR)
            return
        if t == (self.cfg.get("output_dir") or ""):
            self._set_status("位置未變更", theme.DIM)
            return
        self.cfg["output_dir"] = t
        self._save_cfg()
        if t:
            self._set_status("已儲存下載位置：%s" % t, theme.DIM)
        else:
            self._set_status("已儲存：位置未設定（下載前請設定或按「填入預設」）", theme.DIM)

    def save_path(self):
        """路徑確認（下載 / 開啓位置 / 關窗）：欄位内容合法就同步存回 config；
        不動顯示（欄位只顯示使用者輸入或已存值，不自動填預設路徑）。
        回傳實際生效的下載位置（"" = 未設定；欄位空 → 回 cfg 的生效值，
        config 可能被手改成相對路徑，那種回 None 擋下）；欄位有字但不合法
        （相對路徑）→ 回 None 且 cfg 不動——下載 / 開啓位置會擋下提示，
        不靜默改用营幕後的舊位置（欄位寫什麼就必須是什麼）。"""
        raw = self.var_outdir.get()
        t = config.parse_output_dir(raw)
        if raw.strip() and t is None:      # 有字但不是絕對路徑：不採用也不覆蓋
            return None
        if t is not None:
            if t != (self.cfg.get("output_dir") or ""):
                self.cfg["output_dir"] = t
                self._save_cfg()
            return t
        return config.parse_output_dir(self.cfg.get("output_dir") or "")

    def on_close(self):
        """關窗前：先收下載行程樹、取消輪詢、刪 %TEMP% 暫存夾、存路徑。"""
        self._cancel_poll()
        if self.job is not None:
            self.job.cancel()
        self.save_path()
        shutil.rmtree(self._temp_root, ignore_errors=True)
        self.root.destroy()

    # ================================================== 跨執行緒回主執行緒

    def _post(self, fn):
        """背景執行緒把 UI 更新排回主執行緒；關窗後的殘餘回呼靜默吞掉。
        （主事件迴圈運行中跨執行緒 after 是安全的；mainloop 沒跑時的拒絕也吞掉）"""
        try:
            self.root.after(0, self._safe(fn))
        except (tk.TclError, RuntimeError):
            pass

    @staticmethod
    def _safe(fn):
        def run():
            try:
                fn()
            except tk.TclError:
                pass
        return run
