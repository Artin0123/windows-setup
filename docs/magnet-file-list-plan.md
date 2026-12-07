# media-downloader 磁力連結檔案清單計畫

> 狀態：**已實作**（第 1～11 步完成；GUI / 需網路的驗證見「9. 測試紀錄」）。
> 最終決定在第 1～8 節；實驗過程與數據全部放在「附錄 A」，實作時不需要讀附錄。
> 實作時請依「7. 實作步驟」逐項勾選。

## 0. 目標

在 `media-downloader.cs` 中，當同時滿足下列條件時，點擊「格式列表」分頁會列出磁力連結內的**檔案清單**（沿用 yt-dlp 的同一個面板 `_gridFormats`）：

1. 連結是磁力連結（以 `magnet:?xt=urn:btih:` 開頭，細節見 4.1）；
2. 目前引擎是 aria2c（`UseAria2 == true` 且 aria2c 已偵測到）。

清單只有兩欄（檔案、大小），可多選，點一下開、再點一下關；選取結果寫進參數列的 `--select-file=…`。

已確認的決定（來自討論）：

- urls 檔支援**多個磁力連結**（可與 http/https 混合）。
- 主畫面「網址」標籤與相關訊息改名為「**連結**」。
- 貼在連結框的內容，aria2c 引擎也能直接下載（不再只吃 urls 檔）。
- 暫存檔放 Windows `%TEMP%`；`dht.dat` 不自訂，用 aria2c 預設位置。

## 1. 現況與接點（已核對程式碼）

| 位置 | 現況 | 本功能的影響 |
| --- | --- | --- |
| `StartListFormats()` | 開頭 `if (_listing \|\| !YtEngineOn) return;`，只會跑 `yt-dlp --list-formats` | 依「磁力 + aria2c 引擎」分流 |
| `RefreshFormatList()` | aria2c 引擎時提示「需要 yt-dlp」，且提示不可點 | 磁力 + aria2c 時改成可點，提示文字改「點擊此處列出檔案」 |
| `OnFormatClicked()` | 依 `Kind` 做「影像 / 音訊互斥」 | 磁力清單改成純開關（各自獨立），需要旁路 |
| `WriteFormatArg()` / `SyncFormatsFromArgs()` | 讀寫 `-f` | 磁力清單改讀寫 `--select-file=` |
| `ParseUrls()` | **只放行 http / https** | 必須放行 `magnet:`，否則 urls 檔裡的磁力會被丟掉 |
| `DownloadWithAria2c()` | 只吃 urls 檔，**不看連結框** | 改用 `GetUrls()`（見 4.6） |
| `UpdateEnabled()` / `OnEngineToggled()` | 引擎切換入口 | 切換時清清單與 `--select-file`（見 4.5） |
| `Tools.Run()` | 逾時 `Kill()` 子程序，stdout / stderr UTF-8 解碼 | 重用來跑 aria2c 取 metadata；環境變數需帶 aria2c 的 PATH（沿用 `_ar.Exe`） |
| `FormatItem` | `Code` + `Cells` + `Kind` | 重用：`Code` = 檔案索引（字串），`Cells` = 兩欄文字 |

## 2. 取得 metadata 的 aria2c 參數（最終版）

```
aria2c --bt-metadata-only=true --bt-save-metadata=true
       --bt-tracker-connect-timeout=3 --bt-tracker-timeout=3
       --bt-tracker=udp://tracker.opentrackr.org:1337/announce,udp://open.stealth.si:80/announce,udp://tracker.torrent.eu.org:451/announce,udp://open.demonii.com:1337/announce,udp://tracker.dler.org:6969/announce
       --show-console-readout=false --download-result=hide --console-log-level=error
       -d <TEMP 暫存資料夾> <magnet>
```

| 參數 | 依據（附錄 A） |
| --- | --- |
| `--bt-metadata-only` / `--bt-save-metadata` | 功能本身。不存檔時 metadata 只留在記憶體，CLI 沒有可讀輸出（A.5） |
| `--bt-tracker-connect-timeout=3` / `--bt-tracker-timeout=3` | 預設 60 秒。A/B：有設 6/8 與 5/8 成功，**完全不設 2/8**（A.7）；第一輪移除也是 0/2 |
| `--bt-tracker=<5 個>` | 移除 → 0/2；這 5 個是 A.6 實測有回應者 |
| `--show-console-readout=false` `--download-result=hide` `--console-log-level=error` | **只為輸出乾淨，不影響速度**。失敗時錯誤訊息框取 stdout 尾端，沒有它們會被進度行與結果表填滿（A.8） |
| `-d <TEMP>` | 只決定 `.torrent` 存放處；`dht.dat` 不受影響（A.8） |

刻意**不加**的參數（皆無證據或與預設相同）：`--no-conf`、`--summary-interval=0`（實測無效）、`--bt-tracker-interval`、`--dht-entry-point`、`--enable-dht`（預設 true，**但任何情況都不可設成 false**：關掉 DHT 會讓 UDP tracker 全失效）、`--enable-peer-exchange`、`--bt-enable-lpd`、`--bt-max-peers`、`--max-overall-download-limit`、`--dht-file-path`。

實作規則：

- 全部參數集中在**一個常數** `MagnetMetaArgs`（含 tracker 清單），日後換 tracker 只改一處。
- 逾時 **60 秒**（`Tools.Run`），超時顯示「取得磁力資訊逾時（可能沒有來源）」，使用者可再按一次重試。**不做自動重試**（A.9：實測沒有更好）。
- 速度無法靠參數固定（同參數 4.8 ～ 40 秒）：UI 顯示「取得磁力資訊中（通常 5～30 秒）」。
- `dht.dat` 沿用預設 `C:\Users\<你>\.cache\aria2\dht.dat`：持久、與平常下載共用、暖啟動成功率較高（A.7）。**被逾時 `Kill()` 的 aria2c 不會存檔**，逾時只是最後手段。
- 錯誤訊息框要過濾含 `DHT routing table` 的行（`dht.dat` 首次不存在時即使 `error` 等級也會印一條無害錯誤）。

## 3. 資料流程

```
點擊提示區 ─▶ StartListFormats()
                 ├─ 第一個連結是磁力 + aria2c 引擎 ─▶ StartListMagnet()
                 │     ① 取 infohash，檢查 %TEMP%\media-downloader\magnet\<hash>\ 有無 .torrent（有 → ③）
                 │     ② 跑 aria2c（第 2 節的參數），.torrent 寫入該資料夾
                 │     ③ 讀 .torrent，bencode 解析 → 檔案清單（含屬性過濾，見 4.3）
                 │     ④ 載入面板（兩欄）
                 └─ 否則 ─▶ 既有 yt-dlp 流程（不變）
```

## 4. 設計細節

### 4.1 磁力偵測與連結清單

- `IsMagnet(string url)`（`internal static`，供 SelfTest）：`^magnet:\?(?:[^#]*&)?xt=urn:btih:([0-9A-Fa-f]{40}|[A-Za-z2-7]{32})(?:&|$)`，不分大小寫。
  - 標準寫法 `magnet:?xt=urn:btih:` 開頭必過；同時容許 `xt` 不在第一個參數。
  - 40 位十六進位與 32 位 base32 的 infohash 都接受；`urn:btmh:` 等不算。
- 格式列表只處理 `GetUrls()` 的**第一個連結**（與 yt-dlp 行為一致）；下載則全部交給 aria2c。
- `ParseUrls()` 放行 `magnet:`（用 `IsMagnet` 判斷，不再要求能被 `Uri` 解析成 http/https）；`SanitizeUrl` 照舊把 `"` 轉 `%22`。
- 標籤與訊息改名：主畫面標籤「網址」→「連結」；「已從 urls 檔載入 N 個網址」→「…N 個連結」；「請先輸入網址」→「請先輸入連結」；urls 檔空白提示一併改。內部名稱（`ParseUrls`、`GetUrls`、`UrlsPath`）不改。

### 4.2 暫存檔（`%TEMP%`）

- 根目錄：`Path.Combine(Path.GetTempPath(), "media-downloader", "magnet")`，其下以 **infohash 字串（統一轉小寫）** 為子資料夾名。路徑只含 `[0-9a-z]`，不受磁力 `dn` 中文或特殊字元影響。
- 取檔：資料夾內「第一個非空 `*.torrent`」（不硬寫檔名；目前 aria2c 存成 `<小寫 infohash>.torrent`）。
- 快取：已有可解析的 `.torrent` 就直接重用，**同一個磁力重複點擊不再連網**；解析失敗（bencode 壞掉）則刪掉該資料夾重抓。
- 清理：
  - 啟動時刪除超過 24 小時未修改的子資料夾（`try/catch` 吞掉所有例外，不影響啟動）；
  - 視窗關閉時**不**主動刪（下載視窗是獨立程序，可能還在用；與既有 `WriteBatchFile` 策略一致）。
- 只有 `.torrent` 放 TEMP；不在 exe 旁邊建暫存檔。

### 4.3 檔案屬性識別（不用檔名正則當主判斷）

實測證據：測試磁力的 `.torrent` 內，99 個佔位檔都帶 `4:attr1:p`（BEP 47 padding 旗標），而 `aria2c -S` 輸出**完全不顯示 `attr`**。所以改解析 `.torrent` 本體才拿得到真正屬性。

- 解析：自寫約 80 行的 bencode 讀取器（C# 5 相容、無第三方）：字典 / 清單 / 整數 / 位元組字串；上限防呆（巢狀深度、字串長度、總大小，例如 `.torrent` > 20 MB 直接拒絕）。
- 單檔 / 多檔：
  - `info.files` 存在 → 多檔；每個元素讀 `length`、`path`（優先 `path.utf-8`）、`attr`。
  - 只有 `info.length` → 單檔；名稱取 `info.name`（優先 `name.utf-8`），索引 1。
- **佔位檔識別（命中其一就隱藏）**：
  1. `attr` 含字元 `p`（BEP 47 標準旗標）← 主判斷；
  2. 路徑第一層為 `.pad`（BEP 47 建議的佔位路徑）；
  3. 舊版 BitComet 相容：該檔**沒有 `attr` 欄位**且檔名以 `_____padding_file_` 開頭。有 `attr` 時不走這條，所以只影響老舊 torrent。
- 其他屬性：`h`（隱藏）、`x`（可執行）→ **照常顯示**（qBittorrent、Transmission 也顯示）；`l`（符號連結）不含實際內容 → **隱藏**。
- **索引一律用 `files` 陣列的原始順序（從 1 開始，包含被隱藏的佔位檔）**。實測 `aria2c -S` 的 `idx` 與此一致（1～199，佔位檔也佔號），而 `--select-file` 用的正是這個索引。因此畫面上的索引可能不連續（1、3、5…），這是正確的。
- 路徑編碼：優先 `path.utf-8`；否則嚴格 UTF-8 解碼，失敗改用 GBK（code page 936），再失敗用系統 ANSI。
- 顯示路徑：去掉多檔 torrent 共同的根資料夾（`info.name`），以相對路徑顯示（如 `subdir/sample.txt`），分隔符統一為 `/`。根資料夾名稱與統計（共 N 個檔案、合計 X）放進狀態文字，避免每列重複。
- 大小：二進位單位、一位小數、數值與單位之間有空格：`7.9 KiB`、`1.07 GiB`、`418 B`（取代 aria2c 的 `7.8KiB (8,079)`）。
- 順序：保持 torrent 內順序（與索引一致）。
- 隱藏佔位檔後若 0 個檔案 → 視為解析失敗，顯示訊息。

### 4.4 `aria2c -S` 的角色（後備）

主路徑不使用。僅在 bencode 解析失敗時作為後備：

- 呼叫 `aria2c -S <torrent>`，逐列解析：`^\s*(\d+)\|(.+)$`（索引、路徑），下一行 `^\s*\|\s*(.+?)\s*\(([\d,]+)\)` 取位元組數（用括號內的精確值再自行格式化）；
- 沒有 `attr` 可用，只能套用 4.3 的第 3 條（檔名規則）；
- 面板狀態文字標示「（無法辨識佔位檔屬性）」；
- 處理 `./` 前綴與根資料夾的方式同 4.3。

### 4.5 面板與互動

- 欄位：`檔案`、`大小`（`_fmtHeaders = {"檔案","大小"}`）。索引不顯示（`Code` 仍是索引）。
- `FormatItem.Kind = -1` 表示「磁力檔案」；`OnFormatClicked()` 遇到 `Kind == -1` 走純開關：已選 → 移除，否則加入；不做互斥。
- `WriteFormatArg()`：磁力模式寫 `--select-file=1,3,5-7`（升冪、連續區間壓縮）；沒選取就移除該參數（aria2c 預設下載全部）。
- `ArgsText.GetSelectFile / SetSelectFile`：支援 `--select-file=…` 與 `--select-file …` 兩種寫法；`SyncFormatsFromArgs()` 磁力模式改比對 `--select-file`，讓手動改參數列時面板高亮同步。
- 磁力模式下參數列的 `-f` 不受影響（互不干擾）。
- **清單的來源連結**：載入時記下 `_fmtSourceLink`（第一個連結）。以下情況連結改變就 `ResetFormats()` 並移除參數列中的 `--select-file`：
  - 連結框文字改變（既有 `TextChanged`）；
  - **urls 檔編輯器關閉後**（`CloseEditorSession()`）第一個連結變了——既有程式碼在 urls 檔啟用時不會重置，這是需要補的洞。
- 引擎切換（`OnEngineToggled`）：清空面板與 `_fmtLoaded`，並移除 `--select-file`。
- `RefreshFormatList()` 狀態文字：
  - 磁力 + aria2c：「點擊此處列出檔案\r\n（磁力連結；通常 5～30 秒）」
  - 解析中：「取得磁力資訊中…」（沿用 `_listing`）
  - 非磁力 + aria2c：維持「需要 yt-dlp」。

### 4.6 下載串接

- `DownloadWithAria2c()` 改用 `GetUrls()`（urls 檔優先，否則連結框），把連結寫進 `%TEMP%` 的暫存 `-i` 檔（做法同 `WriteBatchFile`），**磁力含 `&`，不能放進 cmd 命令列**。這是已確認的行為變更。
- `--select-file=…` 在參數列內，會被原樣帶到 aria2c 命令列。
- **多個 BT 項目的陷阱**：`--select-file` 是全域選項，會套用到 `-i` 檔內**每一個** BT 下載。因此下載前，若參數列有 `--select-file` 且連結中 BT 項目（磁力）超過 1 個，跳出確認：「--select-file 會套用到所有磁力連結，確定繼續？」（是 / 否）。
- 驗證點（T-F3）：aria2c 對「磁力 + `--select-file`」的行為（先取 metadata 再依索引篩選）。若實測不符，退路是改傳快取的 `.torrent`（索引相同）。

## 5. 明確不做

- 不做樹狀目錄 / 展開收合（需求是平面兩欄）。
- 不做「全選 / 全不選」按鈕（沒選取 = 全部下載，是 aria2c 預設）。
- 不在 yt-dlp 引擎下處理磁力（yt-dlp 不支援）。
- 不把 `--bt-*` 參數放進 ini；只放常數。
- 不自動重試、不自訂 `dht.dat`。
- 不改 `file-dl.cs`。

## 6. 功能測試

### 6.1 純函數自我測試（新增到 `test/media-downloader.selftest.cs`，不需網路）

測資策略：torrent 一律用**測試碼內組字串（bencode 組裝輔助函式）**產生，不放二進位檔進 repo；僅 S12 的 `aria2c -S` 文字以字串常數內嵌（取 10 筆）。

| 編號 | 對象 | 案例 | 期望 |
| --- | --- | --- | --- |
| S1 | `IsMagnet` | `magnet:?xt=urn:btih:0123456789ABCDEF0123456789ABCDEF01234567` | true |
| S2 | `IsMagnet` | 大寫 `MAGNET:?XT=URN:BTIH:…`、`xt` 不在第一個參數 | true |
| S3 | `IsMagnet` | base32（32 字元）infohash | true |
| S4 | `IsMagnet` | `urn:btmh:`、`http://…`、hash 長度 39 / 41、空字串、null | 全部 false |
| S5 | `ParseUrls` | urls 檔含 magnet、http、ftp、重複 magnet、`#` 註解 | magnet 與 http 保留、ftp 丟棄、去重（既有「ftp 過濾」測試維持通過） |
| S6 | bencode 讀取器 | 多檔：含 `attr=p`、`.pad`、BitComet 舊式（無 attr）、`path.utf-8`；另含「有 attr 但不含 p 且檔名像 padding」 | 前三種隱藏；最後一種**不隱藏**；索引為原始序號 |
| S7 | bencode 讀取器 | 單檔（只有 `info.length`） | 1 列，名稱正確 |
| S8 | bencode 讀取器 | 壞資料：截斷、巢狀過深、負長度、超大宣告長度 | 回傳失敗，不丟例外 |
| S9 | 編碼 | `path` 為 GBK、無 `path.utf-8` | 正確解出中文 |
| S10 | 大小格式 | 0、418、8079、1149763647 | `0 B`、`418 B`、`7.9 KiB`、`1.07 GiB` |
| S11 | `ArgsText` | `Set/GetSelectFile`：`1,3,4,5,9` ↔ `--select-file=1,3-5,9`；`=` 與空白兩種寫法；空集合移除參數 | 往返一致 |
| S12 | 後備解析 | 內嵌的 `aria2c -S` 輸出 | 索引 / 路徑 / 位元組數正確；佔位檔以檔名規則隱藏 |
| S13 | 選取壓縮 | `{1,2,3,7,9,10}` | `1-3,7,9-10` |

### 6.2 資料樣本（用已知磁力驗證，需網路）

測試磁力：`magnet:?xt=urn:btih:0123456789ABCDEF0123456789ABCDEF01234567`（總長 1,149,763,647 B、199 個檔案、其中 99 個佔位檔）。

| 編號 | 步驟 | 期望 |
| --- | --- | --- |
| T-D1 | 用第 2 節的參數取 metadata | 60 秒內產生 `01234567…4567.torrent`（約 90 KB），結束碼 0 |
| T-D2 | 解析該 `.torrent` | 顯示 **100** 列（199 − 99），無任何 `_____padding_file_` 項目 |
| T-D3 | 對照 `aria2c -S` 的 199 筆與 `attr=p` 索引集合 | 與「被隱藏的索引」逐一相等 |
| T-D4 | 取任一未隱藏列（如索引 1：`sample.txt`，11 KiB） | 索引、路徑、大小都與 `aria2c -S` 相同 |
| T-D5 | 清單合計大小（含隱藏的佔位檔）= 1,149,763,647 B | 合計一致 |

### 6.3 GUI 與流程測試

| 編號 | 場景 | 期望 |
| --- | --- | --- |
| T-F1 | aria2c 引擎 + 貼上測試磁力 + 點格式列表 | 顯示「取得磁力資訊中…」，之後出現兩欄清單（100 列） |
| T-F2 | 點選 3 列再點其中 1 列 | 剩 2 列高亮；參數列出現 `--select-file=…`；取消全部後該參數消失 |
| T-F3 | 選 1 個小檔後按下載（下載完成該檔後中止） | 目標資料夾**只**出現該檔，不含其他檔 |
| T-F4 | 同一磁力再點一次格式列表 | 不再連網（秒開）；暫存資料夾無新增 |
| T-F5 | 手動改參數列的 `--select-file=…` | 面板高亮同步更新 |
| T-F6 | 改連結 / 切換成 yt-dlp 引擎 | 清單消失；`--select-file` 被移除；yt-dlp 流程如常 |
| T-F7 | yt-dlp 引擎 + 磁力 | 不進入磁力流程，行為與現在相同 |
| T-F8 | aria2c 引擎 + 一般 http 連結 | 面板仍顯示「需要 yt-dlp」，不誤判 |
| T-F9 | 離線 / 無來源的磁力（如 infohash 全 0） | 60 秒後顯示逾時訊息；aria2c 子程序已被砍掉（工作管理員無殘留）；`_listing` 恢復；訊息不含 `DHT routing table` 行 |
| T-F10 | 連結框貼磁力、不用 urls 檔，aria2c 引擎按下載 | 以暫存 `-i` 檔下載；磁力的 `&` 不會被 cmd 吃掉 |
| T-F11 | urls 檔內 2 個磁力（或磁力 + http 混合） | 格式列表只處理第一個；下載兩個都交給 aria2c |
| T-F12 | 磁力含中文 `dn=` 與特殊字元（`&`、`%`、空白） | 暫存路徑正常；沒有命令注入 |
| T-F13 | TEMP 子資料夾超過 24 小時 | 下次啟動被清除；清理失敗不影響啟動 |
| T-F14 | 兩份不同磁力連續點 | 各用各的資料夾，清單不混 |
| T-F15 | 清單已載入後，用「批量輸入」改 urls 檔第一個連結再關閉編輯器 | 清單被重置、`--select-file` 被移除 |
| T-F16 | 參數列有 `--select-file` 且連結有 2 個磁力，按下載 | 跳出確認；選「否」不啟動下載 |
| T-F17 | 主畫面與各訊息 | 不再出現「網址」字樣（改為「連結」） |

### 6.4 參數回歸（`test/magnet-params-bench.ps1`）

腳本現有 Round 1（整組消融）與 Round 2（DHT 組拆分）。實作時新增 **Round 3**：變體 = 第 2 節最終版、你的原版全套參數；`-Runs 10`。

| 編號 | 內容 | 通過標準 |
| --- | --- | --- |
| T-P1 | 最終版 10 次（暖啟動：共用預設 `dht.dat`） | ≥ 8/10 成功、最大 < 60 秒（冷啟動實測僅約 5～6/10，不作為門檻） |
| T-P2 | 與原版全套參數同跑 10 次 | 最終版成功率不低於原版 |
| T-P3 | 暖啟動連跑 5 次 | 中位數約 10 秒 |
| T-P4 | 換一支**沒有 tracker** 的磁力（只有 infohash） | 觀察 DHT 單獨是否足夠；不足再評估補回 `--dht-entry-point` |

## 7. 實作步驟

- [x] 1. `IsMagnet`、`ParseUrls` 放行 magnet（S1–S5）
- [x] 2. `ArgsText.GetSelectFile / SetSelectFile` 與選取壓縮（S11、S13）
- [x] 3. bencode 讀取器 + 檔案清單建置（屬性過濾、編碼、大小格式）（S6–S10）
- [x] 4. `aria2c -S` 後備解析（S12）
- [x] 5. `MagnetMetaArgs` 常數、暫存資料夾、快取與清理（T-F13）
- [x] 6. `StartListFormats()` 分流與 `StartListMagnet()`（含逾時、錯誤訊息過濾）
- [x] 7. `RefreshFormatList()` / `OnFormatClicked()` / `WriteFormatArg()` / `SyncFormatsFromArgs()` 磁力分支
- [x] 8. `_fmtSourceLink` 重置邏輯（連結框、urls 檔編輯器關閉、引擎切換）
- [x] 9. `DownloadWithAria2c()` 改用 `GetUrls()` + 暫存 `-i` 檔 + 多磁力 `--select-file` 確認
- [x] 10. 標籤與訊息「網址」→「連結」
- [x] 11. `test/magnet-params-bench.ps1` 新增 Round 3
- [x] 12. 依第 6 節逐項跑測試，結果記在本文件底部（見「9. 測試紀錄」）
- [x] 13. 檔頭註解與 `docs/media-downloader-plan.md` 追加「調整 15：磁力連結檔案清單」

實作差異備註（與原計畫不同處）：

- 大小格式：GiB / TiB 用兩位小數（`1.07 GiB`）、KiB / MiB 一位小數（`7.9 KiB`），其餘依計畫。
  原計畫寫「一位小數」但 S10 的期望值 `1.07 GiB` 需要兩位，以期望值為準。
- 「狀態文字」實作為清單上方的一列 `_lblFmtStatus`（根資料夾、共 N 個檔案、合計大小、
  後備解析提示），yt-dlp 清單不顯示。
- `Tools.Run()` 新增多載回報逾時（`out bool timedOut`），供「取得磁力資訊逾時」訊息判斷；
  原簽名不變。
- 磁力清單載入完成時會清掉殘留的 `--select-file`（避免上一份清單的選取套到新清單）。

建置與測試指令（沿用既有）：

- 主程式：`csc-build.cmd /nopause media-downloader.cs`（C# 5、.NET Framework 4.x 語法）
- 自我測試：`csc-build.cmd test/media-downloader.selftest.cs media-downloader.cs` → `media-downloader-selftest.exe --selftest`

## 8. 風險與已知限制

- **耗時不穩**：同參數 4.8 ～ 40 秒；UI 必須有明確的「解析中」與逾時訊息。
- 取 metadata 期間關閉視窗：`Tools.Run` 在背景執行緒，aria2c 最多再活 60 秒後被砍；不額外做取消機制（影響小）。
- 檔案很多的 torrent（上千檔）：沿用 `GridList`，需確認載入與重繪順暢（T-F1 以 100 列測，另補一個大型 torrent 的單機測試）。
- 部分 torrent 檔名不合法（Windows 保留字、結尾句點）：只影響下載落地，清單照原樣顯示。
- tracker 清單會過期（A.6 只代表當下）：集中在 `MagnetMetaArgs`，需要時只改一處。

## 9. 測試紀錄

### 9.1 純函數自我測試（6.1，不需網路）— 2026-11-12

`csc-build.cmd test\media-downloader.selftest.cs media-downloader.cs` →
`media-downloader-selftest.exe --selftest`：**74 項全數通過（結束碼 0）**。
S1–S13 全部 PASS；另修好一個既有測試 bug（「Config 讀取 useAria2」：調整 13 後 ini 鍵已改為
`engine`，測試資料沒跟上，改寫 `engine = aria2c` 後通過）。

### 9.1.1 代碼審核修正 — 2026-11-12

- `TempDirFor / FindCachedTorrent / DeleteTempDir`：infohash 為空時直接返回（防禦，不在
  `%TEMP%` 根目錄建檔／刪檔）。
- `TorrentInfo.Read`：檔案 `length` 上限 2⁵⁴（≈16 PB），避免惡意 torrent 讓 `TotalLength`
  加總溢出。
- `StartListMagnet` 背景執行緒包頂層 try/catch（ThreadPool 未捕捉例外會終結程序）。
- 引擎翻轉的清理收斂為 `ClearFormatsAndSelectFile()`，並讓「重新偵測」自動翻轉引擎時
  （`ApplyDetect`）同樣清掉格式清單與 `--select-file`（原先只有勾選框路徑會清）。

### 9.2 需網路 / GUI 的驗證（6.2、6.3、6.4）— 待人工執行

- 6.2（T-D1～T-D5）：需連網抓測試磁力的 metadata。
- 6.3（T-F1～T-F17）：GUI 操作流程，需人工點擊驗證。
- 6.4（T-P1～T-P4）：`powershell -ExecutionPolicy Bypass -File test\magnet-params-bench.ps1 -Round 3 -Runs 10`
  （腳本已加 Round 3：暖啟動對照「最終版」vs「原版全套」）。

---

## 附錄 A：實驗紀錄（僅供查證，實作不需要讀）

測試環境：aria2 1.37.0、Windows、磁力 `01234567…4567`（1.07 GiB、199 檔）。腳本：`test/magnet-params-bench.ps1`（Round 1、2）；A.6 以後的實驗為一次性腳本，結果記錄於此。
通用方法：每次執行用全新資料夾；冷啟動 = 獨立的 `--dht-file-path`；暖啟動 = 共用同一個 `dht.dat`；量測啟動到 `<infohash>.torrent` 出現且 aria2c 結束的秒數；45 秒沒結束算失敗。**所有實驗樣本都很小、變異很大，只能用來拿掉無證據的參數，不能證明某參數更好。**

### A.1 aria2c 預設值（`aria2c -h#…` 核對）

| 選項 | 預設值 / 說明 |
| --- | --- |
| `--enable-peer-exchange` | `true` |
| `--enable-dht` | `-h` 未印預設；官方手冊 true；說明寫明「同時啟用 UDP tracker 支援」 |
| `--bt-enable-lpd` | `false`（僅探索同網段） |
| `--max-overall-download-limit` | `0` |
| `--bt-tracker-timeout` / `--bt-tracker-connect-timeout` | `60` / `60` |
| `--dht-file-path` | `C:/Users/artin/.cache/aria2/dht.dat`（該檔已存在，11 KB） |
| `aria2.conf` | 預設路徑 `~/.config/aria2/aria2.conf`，本機不存在 |

### A.2 第一輪：整組消融（每組 2 次，冷啟動）

| 變體 | 成功 | 平均（秒） |
| --- | --- | --- |
| 全部（使用者原版） | 2/2 | 30.0（25.5、34.4） |
| 只有 core | 0/2 | 逾時 |
| 全部 − DHT 組（dht / pex / lpd） | 0/2 | 逾時 |
| 全部 − peers 組（`bt-max-peers=0`、限速 0） | 2/2 | 8.6 |
| 全部 − tracker 逾時組 | 0/2 | 逾時 |
| 全部 − DHT entry points | 2/2 | 11.5 |
| 全部 − tracker 清單 | 0/2 | 逾時 |
| core + tracker 清單 | 1/2 | 8.3 |
| core + entry points | 0/2 | 逾時 |
| core + tracker 清單 + entry points | 0/2 | 逾時 |
| core + tracker 清單 + tracker 逾時 | 2/2 | 16.4 |
| core + 清單 + entry + 逾時 | 1/2 | 5.7 |

### A.3 第二輪：把 DHT 組拆開（每組 5 次，冷啟動）

| 變體 | 成功 | 平均（秒） | 範圍 |
| --- | --- | --- | --- |
| core + 逾時 + 清單（候選最小） | 5/5 | 20.9 | 4.8 – 33.2 |
| 候選 + lpd | 4/5 | 12.1 | 4.9 – 27.8 |
| 候選 + pex | 4/5 | 21.7 | 13 – 30.5 |
| 候選 + dht + pex + lpd | 2/5 | 7.4 | 5.3 – 9.6 |
| 候選 + dht + pex + lpd + entry points | 4/5 | 13.6 | 4.8 – 29.2 |

### A.4 A.2 / A.3 的解讀

- 同一組參數耗時可從 4.8 秒跳到 33 秒，5 次平均的差異不足以區分 dht / pex / lpd / entry points 的貢獻。
- 移除就失敗：tracker 清單（0/2）、tracker 逾時（0/2）。
- 與預設相同或無證據：pex、下載限速 0、`bt-max-peers=0`（移除後 2/2 且更快）、lpd。
- 第一輪「− DHT 組」0/2 與第二輪不一致（候選最小未明寫 dht 也 5/5），視為雜訊。

### A.5 能否不存到 TEMP？ → 不能

- `aria2c -S magnet:…` 報 `This file is neither Torrent nor Metalink file`。
- `--bt-save-metadata=false` 能完成（13 秒），但 metadata 只在記憶體（`[MEMORY][METADATA]`），資料夾是空的。
- 唯一不落地的做法是常駐 aria2c RPC 再 `getFiles`，複雜度遠高於一個約 90 KB 的暫存檔，且需求本來就指定 TEMP。

### A.6 10 個 tracker 的存活（各自單獨測、8 秒窗口、單次樣本，只代表當時這台機器與網路）

| tracker | 結果 |
| --- | --- |
| udp opentrackr.org:1337 | 有回應，50 peers |
| udp open.stealth.si:80 | 有回應，50 peers |
| udp tracker.torrent.eu.org:451 | 有回應，50 peers |
| udp open.demonii.com:1337 | 有回應，50 peers |
| udp tracker.dler.org:6969 | 有回應，30 peers |
| http opentrackr.org:1337 | 有回應，但與第一列是同一台伺服器 → 重複 |
| udp exodus.desync.com:6969 | 8 秒內無回應 |
| udp tracker.moeking.me:6969 | 8 秒內無回應 |
| udp explodie.org:6969 | 8 秒內無回應 |
| https tracker.tamersunion.org:443 | DNS 解析失敗（`no data`） |

- 日誌顯示一次正常執行只實際連線第一個 tracker；清單行為像依序備援，後面的只在前面失敗時才有用。
- 關閉 DHT（`--enable-dht=false`）時所有 UDP tracker 報 `udp is not supported yet`。

### A.7 `dht.dat`、逾時與 interval

冷 / 暖啟動（每組 6 次）：

| 組合 | 結果（秒；FAIL = 45 秒內沒完成） |
| --- | --- |
| 冷：僅 1 個 tracker | 26.8、8.6、FAIL、FAIL、40.2、FAIL |
| 冷：純 DHT（無 tracker、2 entry points） | 6 次全 FAIL |
| 冷：10 tracker | 31.2、FAIL、28.2、8.9、8.8、FAIL |
| 暖：10 tracker | 11.7、16.5、3.2、8.6、30.3、10.1（6/6） |
| 暖：僅 1 個 tracker | FAIL、4.9、FAIL、4.9、3.3、3.4 |

暖啟動 A/B（每組先預熱一次，再各跑 8 次）：

| 變體 | 結果（秒） | 成功 |
| --- | --- | --- |
| F：逾時(3,3) + `interval=5` | 9、25.6、FAIL、4.1、FAIL、9.2、29.2、43.2 | 6/8 |
| G：逾時(3,3)，無 interval | 34.4、FAIL、5.7、9.9、FAIL、40.7、6.7、FAIL | 5/8 |
| H：完全不設逾時 | FAIL、FAIL、FAIL、7.3、FAIL、8、FAIL、FAIL | 2/8 |

- 暖啟動成功率較高；純 DHT 冷啟動不行（DHT 只能輔助 tracker）。
- 逾時參數有用（H 明顯較差）；`interval=5` 無可見差異。
- entry points 播種：全新 `dht.dat`，有 entry points 4.9 秒 / 168 bytes；無 entry points 8.1 秒 / 112 bytes（單次，只能說明沒有它們檔案也會寫入）。
- `dht.dat` 不放 TEMP：會被 24 小時清理與系統清理工具刪掉，等於每次冷啟動。

### A.8 輸出乾淨度與 `-d`

- `-d <TEMP>` 資料夾內只有 `<infohash>.torrent`；預設 `dht.dat` 的修改時間照樣更新 → 兩者互不相關。
- stdout 大小：完全不加 1273 B；`--summary-interval=0 --console-log-level=error --download-result=hide` 437 B（**進度行仍在**）；`--show-console-readout=false --download-result=hide --console-log-level=error` 只剩空白。
- `dht.dat` 路徑不存在時，即使 `error` 等級也印一條 `Exception caught while loading DHT routing table`，但仍能成功取得 `.torrent`（無害）。

### A.9 速度能固定嗎？ → 不能靠參數

- 每個 tracker 都回 30～50 個 peers，快慢差在後續連線（連到的 peer 是否有 metadata），不在 peers 數量。
- 「12 秒沒完成就砍掉重來（最多 4 次）」：10 次只有 5 次成功，不比單次長等待好（砍掉會丟掉已建立的連線與 DHT 進度，連續 announce 也可能被限流）→ 不採用。
