# media-downloader Tkinter 重寫計畫（最終極簡定稿）

> 狀態：實作中（階段 1：純邏輯 4 檔 + 60 項單元測試全綠；
> 階段 2：theme.py / gui.py 深色骨架 / main.py 完成；
> 階段 3：互動、非同步任務與下載執行完成（83 項測試全綠 + 真機 yt-dlp / 磁力
> 端到端煙霧測試 PASS：格式列表 24 種、下載管線完成、磁力 100 檔含快取與暫存清理）。
> 下一步：階段 4 圖示建置、C# 啟動器與驗收。）
> 前置計畫：`docs/media-downloader-plan.md`（C# WinForms 版，已完成）。

核心原則：**零第三方依賴（純 Python 3 標準庫、不需 venv）；保留完整雙引擎能力（yt-dlp 影音 + aria2c 直鏈批量與磁力挑檔）；只做標準深色配色，不做圓角與自繪控制項；徹底去蕪存菁，不留歷史相容與冗餘功能**。

核心架構決策：

1. **扁平多檔案**：全部 `.py` 模組直接放在 `media-downloader/` 根目錄，不拆 `core/`、`ui/` 子資料夾、不寫 `__init__.py`。
2. **極簡 JSON 設定（`config.json`）**：只存 3 個鍵（`output_dir`、`engine`、`options`），以 `json` + 原子寫入（`os.replace`）管理。字型固定 `"Microsoft YaHei" 11`（全 UI 一致，含表頭；間距與欄寬隨顯示縮放等比）；外部工具全面走全域 `PATH`（`shutil.which` 同步秒檢，不跑 `--version`、不做重新偵測）。
3. **單視窗・3 分頁**：**主視窗是唯一常駐視窗**，移除「設定」分頁與「開啟設定檔」按鈕，只留 **格式列表｜參數管理｜下載日誌** 3 個分頁。平常操作不跳出 cmd、notepad 或自製 `Toplevel`。唯一允許的例外：
   * **錯誤提示與防呆確認**：`tkinter.messagebox`（原生淺色可接受；包含啟動時 `yt-dlp` 與 `aria2c` 皆找不到之錯誤提示、下載錯誤，以及「無 ffmpeg 合併/轉檔確認」「多磁力 `--select-file` 確認」兩處 `askyesno`）；
   * **使用者主動要求的總管動作**：「開啟資料夾」按鈕。

---

## 一、目標架構與檔案規劃

### 1.1 目錄結構

```
media-downloader/
├── main.py                      # 入口：DPI 感知、建 root、套主題、開主視窗（約 25 行）
├── media-downloader.cs          # 極簡 C# 啟動器（約 26 行，CreateNoWindow 啟動 python.exe）；
│                                # 拖進 csc-build.cmd 直接編成 media-downloader.exe
├── media-downloader.svg         # 圖示原始檔（以 rect + line 繪製深色下載圖示）
├── build_icon.py                # 獨立自包含的純標準庫 SVG → 多解析度 .ico 轉檔腳本
├── media-downloader.ico         # 由 build_icon.py 產出；csc-build.cmd 自動 /win32icon 嵌入，並供視窗 iconbitmap 使用
│
├── config.py                    # [純邏輯] config.json 讀寫（僅 output_dir / engine / options，約 65 行）
├── parsing.py                   # [純邏輯] ArgsText（Windows split_args / -f / --select-file）
│                                #          + ParseUrls（消毒寫無 BOM batch 暫存檔）+ ParseFormats（約 160 行）
├── magnet.py                    # [純邏輯] Magnet（判定 / infohash / FormatSize）
│                                #          + Bencode（深度上限 64、20 MB）+ TorrentInfo（約 150 行）
├── runner.py                    # [純邏輯] 同步工具偵測（shutil.which）+ run_cmd() + build_cmd()
│                                #          + DownloadJob（Popen binary 串流 / queue / taskkill 取消）（約 140 行）
│
├── theme.py                     # [UI] 固定 Microsoft YaHei 11（含表頭）、色板、clam 樣式、DWM 深色標題列、
│                                #      dark_entry / dark_text 工廠、Treeview 動態行高（約 100 行）
└── gui.py                       # [UI] 主視窗 + 3 分頁（格式列表 / 參數管理 / 下載日誌）+ 底部單行進度列（約 400 行）

tests/
└── test_media_downloader.py     # 放在倉庫根路徑 tests/；unittest 涵蓋純邏輯 4 檔全部單元測試
```

### 1.2 模組邊界規則

1. **純邏輯 4 檔（`config.py`、`parsing.py`、`magnet.py`、`runner.py`）嚴禁 `import tkinter`**：只准標準庫，測試全程可在無顯示環境執行。`runner.py` 的 `DownloadJob` 只管行程與 `queue.Queue` 事件，不曉得 Tk 存在。
2. **單向依賴**：`gui.py` 匯入 `theme.py` 與純邏輯模組；`theme.py` 不匯入業務邏輯；純邏輯維持單向依賴（`config` / `magnet` / `parsing` → `runner`）。
3. **單視窗紀律**：`gui.py` 內**不得建立任何 `Toplevel`**；所有 `messagebox` 統一從 `gui.py` 發出。
4. **直接頂層匯入**（`import config, parsing, magnet, runner`），無相對匯入、無需安裝套件。

### 1.3 `config.json` 結構（僅 3 個鍵）

與 `main.py` 同目錄（首次執行自動建立，原子寫入 `config.json.tmp` → `os.replace`）：

```json
{
  "output_dir": "",
  "engine": "ytdlp",
  "options": [
    { "name": "檔案下載 (aria2c)", "args": "-o \"%(title)s.%(ext)s\" -x4 -k2m --max-tries=2 --connect-timeout=5 --timeout=5" },
    { "name": "僅最佳音訊", "args": "-f bestaudio" },
    { "name": "最佳視訊和音訊", "args": "bestvideo+bestaudio/best" },
    { "name": "最佳視訊和音訊 (+ aria2c)", "args": "bestvideo+bestaudio/best --downloader aria2c --downloader-args \"aria2c:-x4 -k2m\"" },
    { "name": "1080p mp4 視訊 + 最佳音訊", "args": "bestvideo[format_note*=1080p][ext=mp4]+bestaudio" },
    { "name": "下載縮圖", "args": "--write-thumbnail --skip-download" },
    { "name": "下載所有字幕", "args": "--write-all-subs --skip-download" }
  ]
}
```

### 1.4 介面與互動定案

1. **工具偵測與引擎切換（零設定頁、零背景偵測）**
   * 啟動時以 `shutil.which("yt-dlp")`、`shutil.which("aria2c")`、`shutil.which("ffmpeg")` 同步秒檢（< 1 ms），不跑 `--version`、不做「重新偵測」。
   * 若 `yt-dlp` 與 `aria2c` **兩者皆未安裝**，直接跳 `messagebox.showerror` 告知錯誤並禁用下載。
   * 頂部操作列直接放 `yt-dlp` / `aria2c` 兩個單選鈕（RadioButton）：能勾選就代表可用；未安裝的那個直接禁用並標示 `✘`。`ffmpeg` 僅在需要合併或轉檔且未安裝時彈 `messagebox.askyesno` 提醒。
2. **連結輸入（固定多行框）**
   * 頂部連結區固定為 3～4 行高的 `dark_text()`（帶細捲軸），一行就是單行、多行就是批量。
   * 支援 `#` 註解行忽略、去重、只留 `http(s)` 與 `magnet`、`"` 消毒為 `%22`。格式列表固定取第一條有效連結。
   * **完全移除 `urls` 檔磁碟同步與外部編輯器**。
3. **3 個分頁 + 底部單行進度列**
   * **分頁 1「格式列表」**：頂部放一顆「載入清單」按鈕 + 狀態提示（如磁力根資料夾與檔案統計），下方固定為同一個 `Treeview`（不再做空白提示標籤與表格的覆蓋切換）。
     * yt-dlp 模式：影音合一互斥、純影+純音以 `+` 疊加、`-f` 永遠在最前。
     * 磁力 + aria2c 模式：純 `Bencode` + `TorrentInfo` 解析（砍掉 `aria2c -S` 後備）；以單次執行期記憶體 `dict` 快取已抓回的 `.torrent`（存於 `%TEMP%\media-downloader-<pid>\`），多選同步 `--select-file`；下載時若快取已有 `.torrent` 可直接交給 `aria2c` 省去再等 DHT；關窗（`WM_DELETE_WINDOW` / `atexit`）順手刪除整個 `%TEMP%\media-downloader-<pid>\`。
   * **分頁 2「參數管理」**：**單擊**表格列 = 套用／取消套用到頂部參數列；選中後按「編輯」鈕才載入下方內嵌編輯列（名稱 + 參數）進入更新模式；未選中編輯時填寫直接按「新增」；「刪除」移除選中列。頂部參數列的「儲存」鈕直接切到此分頁、預填目前參數進編輯列並把游標停在「名稱」欄（不彈窗、不自動命名）。
   * **分頁 3「下載日誌」**：唯讀 `dark_text()`（上限 3,000 行防長任務卡頓）+「清除日誌」鈕。
   * **底部單行進度狀態列**：常駐顯示 `\r` 即時進度與完成綠/紅狀態，點擊可直接切到「下載日誌」分頁；視窗高度永遠不跳動。
4. **下載執行（不做排隊）**
   * 一次只跑一個任務；下載中「下載」按鈕直接變「取消」，點擊以 `taskkill /PID <pid> /T /F` 收掉整棵行程樹；關窗前同樣先取消。
   * 路徑有變動時在按「下載」「開啟資料夾」或關窗時存回 `config.json`。結束或取消後在 `finally` 刪除該次 batch 暫存檔。

### 1.5 單元測試規劃（`tests/test_media_downloader.py`）

跑法（在倉庫根目錄下）：`python -m unittest discover -s tests -v`（測試檔頂部自動將 `media-downloader/` 加入 `sys.path`，直接執行 `python tests/test_media_downloader.py` 亦可）。預設全程零子行程、零視窗事件（GUI 測試的視窗在 `tk.Tk()` 後立即 withdraw；捲軸「顯示」分支以純邏輯 `theme.scrollbar_visible` 驗證，不映射視窗）；需要真實 spawn 子行程的 runner 測試設 `MD_PROC_TESTS=1` 才跑。
端對端煙霧（`tests/test_e2e_smoke.py`）：設 `MD_E2E_TESTS=1` 才跑，需真實工具（aria2c 三項用本機 loopback 伺服器、不對外連網；yt-dlp 兩項與磁力一項需外網）——真引擎拉取/下載/取消收行程樹/快取命中不連網/關窗清暫存夾全鏈驗證，逾時自帶彈窗與日誌尾現場。

| 測試組 | 對象模組 | 涵蓋案例 |
|---|---|---|
| Config | `config` | 預設建立、3 鍵讀寫往返、損壞 JSON 回退、含 `|` / 引號的選項名稱、`resolve_output_dir` |
| ArgsText & SplitArgs | `parsing` | Norm / Add / Remove / `-f` 置前與取代 / `--select-file` 展開壓縮 / Windows 風格 `split_args()`（含 `C:\path\dir` 反斜線與 `--downloader-args "aria2c:-x4 -k2m"`） |
| ParseUrls | `parsing` | 註解行、去重、非 http(s)/magnet 過濾、`"` 消毒為 `%22`、寫 batch 檔無 BOM |
| ParseFormats | `parsing` | 跳過分隔線/storyboard、Kind 判定、表頭、整欄空剔除 |
| Magnet & Bencode | `magnet` | hex/base32/btmh/邊界長度判定、FormatSize、Bencode 防護（截斷/深度 64/負長度/20 MB 上限/溢位）、單檔與多檔 TorrentInfo 及隱藏佔位過濾 |
| DownloadCmd | `runner` | `build_cmd()` 兩引擎 argv 組裝、`--summary-interval=1` 條件附加、快取 `.torrent` 替換、空集合防護 |

---

## 二、分階段實作路線

### 階段 0：保留基線
* 根目錄舊版 `media-downloader.cs`、`media-downloader.exe`、`media-downloader.ini` 全部不動，新舊版各自在目錄內並存，驗收完畢再決定歸檔。

### 階段 1：純邏輯 4 檔 + 單元測試（每檔寫完即跑綠）
1. `config.py`（`config.json` 3 鍵讀寫）→ Config 測試組。
2. `magnet.py`（`Magnet` + `Bencode` + `TorrentInfo`）→ Magnet & Bencode 測試組。
3. `parsing.py`（`ArgsText` + `split_args` + `ParseUrls` + `ParseFormats`）→ ArgsText / ParseUrls / ParseFormats 測試組。
4. `runner.py`（`shutil.which` 偵測 + `run_cmd` + `build_cmd` + `DownloadJob`）→ DownloadCmd 測試組。
5. 全部測試寫在根目錄 `tests/test_media_downloader.py`；驗收紀律：`rg -n "tkinter" media-downloader/config.py media-downloader/parsing.py media-downloader/magnet.py media-downloader/runner.py` 必須零結果。

### 階段 2：`theme.py` + `gui.py` 深色骨架 + `main.py`
* `theme.py`：固定 `"Microsoft YaHei" 11`（全 UI 一致，含表頭）、色板、`style.theme_use("clam")`、所有 `ttk` 深色樣式、`dark_entry()` / `dark_text()` 工廠、`apply_dark_titlebar(root)`、`root.iconbitmap(default=ico)` 載入同目錄 `media-downloader.ico`、依字體 `linespace` 動態算 `Treeview` rowheight。
* `gui.py`：頂部多行連結框 + 引擎單選鈕 + 下載/取消鈕 + 參數行 + 路徑行 + 3 分頁 `ttk.Notebook` + 底部單行進度狀態列；全程 `grid()`，零 `Toplevel`。

### 階段 3：接通互動、非同步任務與下載執行
1. 啟動同步偵測 `yt-dlp` / `aria2c` / `ffmpeg`；兩引擎皆缺彈錯誤，否則設定單選鈕可用態與初始引擎。
2. 格式列表分頁：「載入清單」鈕觸發背景拉取，yt-dlp 影音互斥/疊加（`-f` 置前）與磁力 + aria2c（記憶體快取、多選同步 `--select-file`）。
3. 參數管理分頁：單擊套用/取消、選中按「編輯」載入下方編輯列更新、頂部「儲存」跳頁預填。
4. 下載執行：`DownloadJob` binary 串流 → queue → `root.after(100, ...)` 更新底部狀態列與日誌分頁；下載中按鈕變「取消」；關窗先收行程樹並刪 `%TEMP%\media-downloader-<pid>\`。

### 階段 4：圖示建置、`media-downloader.cs` 啟動器與驗收
* 建立 `media-downloader/media-downloader.svg`（以 `rect` + `line` 繪製深色下載圖示）與自包含的 `media-downloader/build_icon.py`（純標準庫渲染 `16/32/48/64/256` 多解析度 PNG 打包成 `media-downloader.ico`，無任何外部路徑依賴），執行 `python build_icon.py` 產出圖示。
* 寫約 26 行的 `media-downloader/media-downloader.cs`：
  * 以 `FileName = "python.exe"`、`UseShellExecute = false`、`CreateNoWindow = true` 直接無黑窗啟動同目錄 `main.py`；找不到時 `MessageBox.Show` 提示。
  * 拖進 `csc-build.cmd` 直接產出 `media-downloader/media-downloader.exe` 並自動 `/win32icon` 嵌入同目錄 `media-downloader.ico`。
* 端到端人工驗收：
  * [ ] `media-downloader.exe` 檔案圖示與主視窗標題列／工作列圖示皆正確顯示（由 `media-downloader.svg` 轉換）
  * [ ] 首次執行自動建立 `config.json`（僅 3 鍵），設定與參數增刪改正常落盤
  * [ ] 全程單視窗（不含 cmd / notepad / Toplevel，僅錯誤與防呆確認使用 `messagebox`）
  * [ ] 引擎單選鈕正常切換，缺裝引擎呈現禁用 + `✘`；兩者皆缺時跳錯誤提示
  * [ ] 下載進度：`\r` 刷新底部單行狀態列、`\n` 進「下載日誌」分頁（上限 3,000 行）、取消能收掉 ffmpeg 子行程並刪 batch 暫存檔
  * [ ] 雙引擎：yt-dlp 影片格式疊選下載 + aria2c 多行圖片 URL 批量下載 + 磁力連結挑檔下載（記憶體快取命中、關窗清暫存夾）
  * [ ] 高 DPI 縮放下 Treeview 中文不被切邊、深色標題列生效

---

## 三、關鍵技術避坑清單

1. **`ttk` 深色必切 `clam`**：Windows 預設 `vista` / `xpnative` 會無視背景色；`theme.py` 開頭必須 `style.theme_use("clam")`。
2. **深色輸入框游標與選區**：原生 `tk.Entry` / `tk.Text` 必須統一經 `dark_entry()` / `dark_text()` 工廠設定 `insertbackground`、`selectbackground`、`disabledbackground`。
3. **深色標題列與高 DPI**：`SetProcessDpiAwareness(1)` 必須在 `tk.Tk()` **之前**呼叫；`DwmSetWindowAttribute`（ID 20）在建窗後呼叫（舊系統靜默忽略）；`Treeview` rowheight 依字體 `metrics("linespace") + padding` 動態計算防中文切邊。
4. **跨執行緒更新 UI 嚴格走主執行緒**：子執行緒禁碰任何 Tk 元件；下載串流走 `queue.Queue` + `root.after(100, ...)`，格式/磁力拉取走 `root.after(0, ...)` 並包 `try/except tk.TclError`。
5. **Windows 參數切分禁用 `shlex.split`**：`posix=True` 吃掉路徑反斜線、`posix=False` 保留外層引號；統一用 `parsing.py` 自寫的 Windows 風格 `split_args()`。
6. **Binary pipe 切 `\r` / `\n` 與非 TTY 緩衝**：`Popen` 必須 `text=False`，用 `os.read` 讀 bytes 手動切 `b"\r"` / `b"\n"` 並增量 UTF-8 解碼；注入 `PYTHONUNBUFFERED=1`、`PYTHONIOENCODING=utf-8`，aria2c 未指定時補 `--summary-interval=1`。
7. **無黑窗與行程樹回收**：全部子行程 `CREATE_NO_WINDOW`；取消用 `taskkill /PID <pid> /T /F`（同樣 `CREATE_NO_WINDOW`）；關窗先 `cancel()` 並刪除 `%TEMP%\media-downloader-<pid>\`。
8. **batch 暫存檔無 BOM**：`parsing.py` 寫給 `--batch-file` / `-i` 的暫存檔必須用無 BOM 的 `encoding="utf-8"`。
9. **基準目錄不依賴 `os.getcwd()`**：`config.py` 直接以 `os.path.dirname(os.path.abspath(__file__))` 定位 `config.json`，從捷徑啟動也不會跑偏。
