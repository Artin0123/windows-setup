"""viewexif 設定檔讀寫（config.json，記憶視窗 geometry 與 wrap 狀態）。"""
import json
import os
import re

DEFAULT_WIDTH = 840
DEFAULT_HEIGHT = 640
_HERE = os.path.dirname(os.path.abspath(__file__))
APP_DIR = os.path.dirname(_HERE) if os.path.isfile(_HERE) else _HERE
_GEO_RE = re.compile(r"(\d+)x(\d+)\+?(-?\d+)\+?(-?\d+)")


def parse_geometry(s):
    """解析 Tk geometry 字串，合法且符合最小尺寸時回傳 (w, h, x, y)，否則回傳 None。"""
    if not isinstance(s, str):
        return None
    m = _GEO_RE.fullmatch(s.strip())
    if not m:
        return None
    w, h, x, y = (int(g) for g in m.groups())
    if w < DEFAULT_WIDTH or h < DEFAULT_HEIGHT:
        return None
    return w, h, x, y


def load(path):
    cfg = {"wrap": True}
    if not os.path.exists(path):
        return cfg
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            if isinstance(data.get("wrap"), bool):
                cfg["wrap"] = data["wrap"]
            if parse_geometry(data.get("geometry")):
                cfg["geometry"] = data["geometry"].strip()
    except (OSError, ValueError):
        pass
    return cfg


def save(path, cfg):
    data = {"wrap": bool(cfg.get("wrap", True))}
    if cfg.get("geometry"):
        data["geometry"] = cfg["geometry"]
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
        f.write("\n")
