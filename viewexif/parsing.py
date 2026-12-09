"""JSON 與 ExifTool 中繼資料格式化。"""
import json


def _json_lines(obj):
    out = []
    for ln in json.dumps(obj, indent=2, ensure_ascii=False).splitlines():
        stripped = ln.lstrip(" ")
        out.append(((len(ln) - len(stripped)) // 2, stripped))
    return out


def format_value(text0):
    """整段去空白後若為合法 JSON 物件/陣列則縮排格式化，否則保留原文並去掉空行。"""
    text = text0.strip()
    if not text:
        return []
    if text[0] in ("{", "["):
        try:
            node = json.loads(text)
            if isinstance(node, (dict, list)):
                return _json_lines(node)
        except ValueError:
            pass
    return [(0, p.rstrip()) for p in text.splitlines() if p.strip()]


def build_rows(raw_json):
    """解析 exiftool -j 的 JSON 輸出並回傳 [(key, [(lv, text), ...]), ...]；格式不符回傳 None。"""
    try:
        root = json.loads(raw_json)
    except ValueError:
        return None
    if not isinstance(root, list) or not root or not isinstance(root[0], dict):
        return None
    rows = []
    for k, v in root[0].items():
        if isinstance(v, (dict, list)):
            lines = _json_lines(v)
        elif v is None:
            lines = [(0, "null")]
        elif isinstance(v, bool):
            lines = [(0, "true" if v else "false")]
        else:
            lines = format_value(str(v))
        rows.append((k, lines))
    return rows
