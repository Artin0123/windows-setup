"""config.json 讀寫（純邏輯模組，不得匯入任何 UI 套件）。

只存 3 個鍵：output_dir / engine / options。原子寫入（.tmp → os.replace）。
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
    {"name": "檔案下載 (aria2c)",
     "args": '-o "%(title)s.%(ext)s" -x4 -k2m --max-tries=2 --connect-timeout=5 --timeout=5'},
    {"name": "僅最佳音訊", "args": "-f bestaudio"},
    {"name": "最佳視訊和音訊", "args": "bestvideo+bestaudio/best"},
    {"name": "最佳視訊和音訊 (+ aria2c)",
     "args": 'bestvideo+bestaudio/best --downloader aria2c --downloader-args "aria2c:-x4 -k2m"'},
    {"name": "1080p mp4 視訊 + 最佳音訊",
     "args": "bestvideo[format_note*=1080p][ext=mp4]+bestaudio"},
    {"name": "下載縮圖", "args": "--write-thumbnail --skip-download"},
    {"name": "下載所有字幕", "args": "--write-all-subs --skip-download"},
]


def default():
    """預設設定（深複製，改了不會污染 DEFAULT_OPTIONS）。"""
    return {"output_dir": "", "engine": ENGINE_YTDLP,
            "options": [{"name": o["name"], "args": o["args"]} for o in DEFAULT_OPTIONS]}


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
    return _merge(data)


def save(cfg, path=None):
    """原子寫入：先寫 config.json.tmp，再 os.replace 抵達（不會出現半成品）。"""
    p = path or CONFIG_FILE
    data = {
        "output_dir": str(cfg.get("output_dir", "") or ""),
        "engine": cfg.get("engine") if cfg.get("engine") in ENGINES else ENGINE_YTDLP,
        "options": [{"name": o.get("name", ""), "args": o.get("args", "")}
                    for o in (cfg.get("options") or []) if isinstance(o, dict)],
    }
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.write("\n")
    os.replace(tmp, p)


def resolve_output_dir(cfg):
    """下載位置：空 → <使用者目錄>\\Downloads；否則展開環境變數後以本程式目錄為基準解析。"""
    s = (cfg.get("output_dir") or "").strip()
    if not s:
        return os.path.join(os.path.expanduser("~"), "Downloads")
    s = os.path.expandvars(s)
    try:
        return os.path.normpath(os.path.join(BASE_DIR, s))
    except (OSError, ValueError):
        return s


def _merge(data):
    """把讀入的 JSON 體檢成 3 鍵結構（不合法的鍵值回退預設）。"""
    cfg = default()
    if not isinstance(data, dict):
        return cfg
    if isinstance(data.get("output_dir"), str):
        cfg["output_dir"] = data["output_dir"]
    if data.get("engine") in ENGINES:
        cfg["engine"] = data["engine"]
    opts = data.get("options")
    if isinstance(opts, list):
        clean = [{"name": o["name"], "args": o["args"]} for o in opts
                 if isinstance(o, dict) and isinstance(o.get("name"), str)
                 and isinstance(o.get("args"), str)]
        if clean:
            cfg["options"] = clean
    return cfg
