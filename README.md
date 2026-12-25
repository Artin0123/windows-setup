# windows-setup

個人 Windows 環境配置腳本與可攜式小工具集（PowerShell + `.NET Framework` `csc.exe` + Python / Tkinter + AutoHotkey v2）。

> **注意**：本 repo 內的安裝與系統腳本（`install-tools.ps1`、`launcher.ahk`、`ffmpeg.cs`、`shell-env.ps1`、`windows-optimize*.ps1`、`rc/rc.cs`）皆配合個人路徑與使用習慣撰寫。若要單獨使用裡面的小工具，建議參考下表直接編譯或複製對應資料夾。

---

## 內容一覽

### 獨立小工具

| 工具                | 說明                               | 外部相依（需在 `PATH` 中）                  | 備註                                                              |
| ------------------- | ---------------------------------- | ------------------------------------------- | ----------------------------------------------------------------- |
| `media-downloader/` | 影音／磁力連結下載器 GUI           | `python`、`yt-dlp`、`aria2c`、選用 `ffmpeg` | 只有使用合併／轉檔參數時才需要 `ffmpeg`                           |
| `viewexif/`         | 雙欄圖片中繼資料檢視器             | `python`、`exiftool`                        | 支援拖放圖片或命令列帶入路徑                                      |
| `rclone-operator/`  | Rclone 傳輸與刪除操作介面          | `rclone`                                    | 編譯後產出 `rclone-transfer.exe`、`rclone-delete.exe`             |
| `rc/`               | AI 自動生成 Git Commit CLI         | `python`、`git`                             | 指令：`rc`（提交）、`rc u`（復原）、`rc web`（設定頁）、`rc -h`   |
| `agy-switch/`       | Antigravity (`agy`) 帳號切換器 GUI | `python`                                    | 免 venv、支援瀏覽器 OAuth（PKCE）、檔案匯入與 5h／7d 雙池額度查詢 |
| `scroll-fix/`       | 滑鼠滾輪防回彈托盤工具             | `AutoHotkey v2`（僅打包時需要）             | 編譯為單檔 `scroll-fix.exe` 手動啟動；設定檔 `.ini` 與可選日誌 `.log` 存放於同目錄 |
| `usnfind/`          | 免提權 NTFS 即時檔案搜尋工具       | 無（純 `.NET Framework 4.x` 原生執行檔）    | `FileIdBothDirectoryInfo` 全量掃描 ＋ 免權限 USN 追補；支援檔案總管右鍵選單與 `"路徑" 關鍵字` 搜尋 |
| `smart-robocopy/`   | 檔案總管智慧分流複製工具           | `AutoHotkey v2`（僅打包時需要）             | 超過 10 檔改用 `robocopy`，其餘走原生；編譯為單檔 `smart-robocopy.exe` 並註冊開機排程 |
| `ime-tip/`          | 極簡輸入法狀態底線提示             | 無（純 `.NET Framework 4.x` 原生執行檔）    | 橘／藍／紫雙階自適應底線＋無底線備援三色游標；編譯為單檔 `ime-tip.exe` 並註冊開機排程 |

### 建置與系統腳本

- **`csc-build.cmd`**：免安裝 VS 的 `.NET Framework 4.x` (`csc.exe`) 編譯包裝腳本，會自動偵測並嵌入同名 `.ico`。
- **`svg2ico.cs`**：將 `.svg` 批次轉為多尺寸 Windows `.ico`（16～256 px）。
- **`ahk2exe.cs`**：獨立建置工具，自動偵測 AutoHotkey v2 並透過 Win32 Resource API 將 `.ahk` 腳本打包為單檔 `.exe`（支援 `--icon <icon.ico>` 嵌入自訂圖示，免安裝官方 Ahk2Exe）。
- **`launcher.ahk`**：無黑窗開機啟動腳本（`install-tools.ps1` 會透過 `ahk2exe.cs` 打包為單檔 `launcher.exe` 並註冊開機排程 `Rclone-Startup`），自動偵測 Scoop 路徑並掛載 `rclone`。
- **`ffmpeg.cs`**：借用 Scoop 底下 `kdenlive` 內附 `ffmpeg.exe` 的 shim。
- **`install-tools.ps1`**：個人用一鍵編譯、產生圖示、部署各工具（含 `rc` 腳本、`rc.exe`／`ffmpeg.exe` shim、第三方免安裝工具 `jarfix`／`Argus`／`ZoomIt64`，與外部 `codex-proxy`、`airasr`）並註冊一般權限開機排程（`Rclone-Startup`、`Smart-Robocopy`、`Ime-Tip`）的腳本。
- **`shell-env.ps1` / `windows-optimize*.ps1`**：終端環境（PowerShell／Git Bash 設定與 venv 自動啟動等）與系統最佳化腳本（`windows-optimize.ps1` 為免管理員使用者設定、`windows-optimize-admin.ps1` 為需提權系統最佳化）。

---

## 單獨編譯方式

1. （選用）編譯 `svg2ico.cs` 並執行以生成各資料夾的 `.ico`：
   ```cmd
   csc-build.cmd svg2ico.cs
   svg2ico.exe
   ```
2. 使用 `csc-build.cmd` 編譯對應工具（執行期依賴 Python 的 GUI 工具在部署時會將 `*.py` 打包為同名 `.zip`，本機開發則直接讀取同資料夾 `main.py`）：
   - **media-downloader**：`csc-build.cmd media-downloader\media-downloader.cs`
   - **viewexif**：`csc-build.cmd viewexif\viewexif.cs`
   - **rclone-operator**：`csc-build.cmd rclone-operator\rclone-operator.cs rclone-operator\rclone-core.cs rclone-operator\rclone-native.cs`
   - **usnfind**：`csc-build.cmd usnfind\usnfind.cs usnfind\usnfind-index.cs usnfind\usnfind-ntfs.cs usnfind\usnfind-native.cs`
   - **ime-tip**：`csc-build.cmd ime-tip\ime-tip.cs`
   - **smart-robocopy**：先以 `csc-build.cmd exe ahk2exe.cs` 編譯打包工具，再執行 `ahk2exe.exe smart-robocopy\smart-robocopy.ahk smart-robocopy.exe --icon smart-robocopy\smart-robocopy.ico`
   - **scroll-fix**：同上，執行 `ahk2exe.exe scroll-fix\scroll-fix.ahk scroll-fix.exe --icon scroll-fix\scroll-fix.ico`
   - **agy-switch**：`csc-build.cmd agy-switch\agy-switch.cs`
   - **rc**：`csc-build.cmd exe rc\rc.cs` 編譯出 `rc.exe` 轉發 shim（預設轉發到 `%USERPROFILE%\uwu\portable-tools\rc\rc.py`，`install-tools.ps1` 會將其放入 `<scoop>\shims` 並同步 `rc\rc.py` 與 `rc\web\`；若要單獨放到其他路徑，可透過 `RC_SCRIPT` 環境變數指定 `rc.py` 路徑或直接以 `python rc\rc.py` 執行）
