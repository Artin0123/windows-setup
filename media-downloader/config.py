"""config.json 讀寫（純邏輯模組，不得匯入任何 UI 套件）。

只存 4 個鍵：output_dir / engine / options / fmt_headers（yt-dlp 上次實際解析的表頭，
當預設欄位用）。原子寫入（.tmp → os.replace）。
讀檔與存檔共用 normalize 同一套體檢規則（不會兩頭漂移）；
options / fmt_headers 是空清單就照存——使用者刪光不會在下次啟動時復活預設。
基準目錄以本檔所在位置定位，不依賴 os.getcwd()（從捷徑啟動也不會跑偏）。
"""
import json
import os

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CONFIG_FILE = os.path.join(BASE_DIR, "config.json")

ENGINE_YTDLP = "ytdlp"
ENGINE_ARIA2 = "aria2c"
ENGINES = (ENGINE_YTDLP, ENGINE_ARIA2)

DEFAULT_OPTIONS = [
    {"name": "檔案下載 (aria2c)", "engine": ENGINE_ARIA2,
     "args": '-o "%(title)s.%(ext)s" -x4 -k2m --max-tries=2 --connect-timeout=5 --timeout=5'},
    {"name": "僅最佳音訊", "engine": ENGINE_YTDLP, "args": "-f bestaudio"},
    {"name": "最佳視訊和音訊", "engine": ENGINE_YTDLP,
     "args": "bestvideo+bestaudio/best"},
    {"name": "最佳視訊和音訊 (+ aria2c)", "engine": ENGINE_YTDLP,
     "args": 'bestvideo+bestaudio/best --downloader aria2c --downloader-args "aria2c:-x4 -k2m"'},
    {"name": "1080p mp4 視訊 + 最佳音訊", "engine": ENGINE_YTDLP,
     "args": "bestvideo[format_note*=1080p][ext=mp4]+bestaudio"},
    {"name": "下載縮圖", "engine": ENGINE_YTDLP,
     "args": "--write-thumbnail --skip-download"},
    {"name": "下載所有字幕", "engine": ENGINE_YTDLP,
     "args": "--write-all-subs --skip-download"},
]


def default():
    """預設設定（深複製，改了不會污染 DEFAULT_OPTIONS）。
    選項含 engine 歸屬："" = 通用、ytdlp / aria2c = 只在該引擎下可套用。"""
    return {"output_dir": "", "engine": ENGINE_YTDLP,
            "options": [dict(o) for o in DEFAULT_OPTIONS],
            "fmt_headers": []}    # yt-dlp 實際表頭（載入清單後記下，下次當預設）


def load(path=None):
    """讀 config.json：不存在 → 落盤預設並回傳（首次執行自動建立）；
    損壞 / 非 JSON → 回預設（不覆寫，下次儲存時自然修復）。"""
    p = path or CONFIG_FILE
    try:
        with open(p, "r", encoding="utf-8-sig") as f:
            data = json.load(f)
    except (OSError, ValueError):
        if not os.path.exists(p):          # 首次執行自動建立（含測試指定的路徑）
            try:
                save(default(), p)
            except OSError:
                pass
        return default()
    return normalize(data)


def save(cfg, path=None):
    """原子寫入：先寫 config.json.tmp，再 os.replace 抵達（不會出現半成品）。
    存前先過 normalize——與載入同一套規則，不會讀寫兩頭漂移。"""
    p = path or CONFIG_FILE
    data = normalize(cfg)
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.write("\n")
    os.replace(tmp, p)


def default_output_dir():
    """未設定時的下載位置：<使用者目錄>\\Downloads。"""
    return os.path.join(os.path.expanduser("~"), "Downloads")


def parse_output_dir(s):
    """使用者輸入 → 絕對路徑：空 → ""；展開環境變數後必須是絕對路徑。
    相對名稱（如 R）不猜基準、不默默建夾——回 None 表示不合法，由 UI 提示擋下。"""
    s = (s or "").strip()
    if not s:
        return ""
    s = os.path.expandvars(s)
    if not os.path.isabs(s):
        return None
    try:
        return os.path.normpath(s)
    except (OSError, ValueError):
        return s


def normalize(data):
    """任意外來 dict → 標準 4 鍵結構（讀檔與存檔共用同一套體檢規則）。
    鍵存在才覆蓋：options / fmt_headers 可以是空清單（使用者刪光就存空，
    下次啟動不會復活預設）；沒有這個鍵或型態不對才回退預設。"""
    cfg = default()
    if not isinstance(data, dict):
        return cfg
    if isinstance(data.get("output_dir"), str):
        cfg["output_dir"] = data["output_dir"]
    if data.get("engine") in ENGINES:
        cfg["engine"] = data["engine"]
    opts = data.get("options")
    if isinstance(opts, list):
        cfg["options"] = [
            {"name": o["name"], "args": o["args"],
             "engine": o["engine"] if o.get("engine") in ENGINES else ""}
            for o in opts
            if isinstance(o, dict) and isinstance(o.get("name"), str)
            and isinstance(o.get("args"), str)]
    hs = data.get("fmt_headers")
    if isinstance(hs, list):
        cfg["fmt_headers"] = [h for h in hs if isinstance(h, str) and h.strip()]
    return cfg
