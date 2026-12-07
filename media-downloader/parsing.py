"""參數字串、Windows 參數切分、連結解析與 yt-dlp 格式表解析（純邏輯模組，不得匯入任何 UI 套件）。

依賴方向：parsing → magnet（ParseUrls 需要 IsMagnet）；不匯入其他業務模組。
"""
import os
import re
import tempfile
import unicodedata
import uuid
from urllib.parse import urlsplit

import magnet

# -f / --format（比對時需「行首或空白在前」；Python 不容許可變寬度 lookbehind，改用雙分支）
_FMT_RE = re.compile(
    r"""(?:(?<=\A)|(?<=\s))(?:-f|--format)(?:\s+|=)(?:"[^"]*"|'[^']*'|\S+)""")
# --select-file（aria2c 的檔案索引選取；磁力清單用，支援 = 與空白兩種寫法）
_SEL_RE = re.compile(
    r"""(?:(?<=\A)|(?<=\s))--select-file(?:\s+|=)(?:"[^"]*"|'[^']*'|\S+)""")
# 會指定輸出位置的參數（有這些就不自動補 -P）
_OUT_RE = re.compile(r"""(?:(?<=\A)|(?<=\s))(?:-P|--paths|-o|--output)(?:\s|=)""")


class ArgsText:
    """參數列字串處理（語義沿用 C# 版 media-downloader.ArgsText）。"""

    @staticmethod
    def norm(s):
        """連續空白（含換行 / Tab）合併成一個空格並去頭尾。"""
        if not s:
            return ""
        return " ".join(s.split())

    @staticmethod
    def has(args, opt):
        o = ArgsText.norm(opt)
        if not o:
            return False
        return (" " + ArgsText.norm(args) + " ").find(" " + o + " ") >= 0

    @staticmethod
    def add(args, opt):
        if ArgsText.has(args, opt):
            return ArgsText.norm(args)
        return ArgsText.norm((args or "") + " " + opt)

    @staticmethod
    def remove(args, opt):
        o = " " + ArgsText.norm(opt) + " "
        if o.strip() == "":
            return ArgsText.norm(args)
        a = " " + ArgsText.norm(args) + " "
        i = a.find(o)
        while i >= 0:
            a = a[:i] + " " + a[i + len(o):]
            i = a.find(o)
        return ArgsText.norm(a)

    # -------------------------------------------------- -f（yt-dlp 格式）

    @staticmethod
    def get_format(args):
        m = _FMT_RE.search(args or "")
        if not m:
            return ""
        v = re.sub(r"^(?:-f|--format)(?:\s+|=)", "", m.group(0))
        return v.strip('"\'').strip()

    @staticmethod
    def set_format(args, code):
        """code 為空 → 移除 -f；否則取代既有 -f（沒有就附加在最前）。"""
        args = args or ""
        rep = ""
        if code:
            c = '"%s"' % code if re.search(r"[\s&<>|^]", code) else code
            rep = "-f " + c
        if _FMT_RE.search(args):
            r = _FMT_RE.sub(rep, args, count=1)
            return ArgsText.move_format_first(r)
        return ArgsText.norm(args) if not rep else ArgsText.norm(rep + " " + args)

    @staticmethod
    def move_format_first(args):
        """-f 永遠在最前。"""
        args = args or ""
        m = _FMT_RE.search(args)
        if not m:
            return ArgsText.norm(args)
        return ArgsText.norm(m.group(0) + " " + args[:m.start()] + args[m.end():])

    # -------------------------------------------------- --select-file（磁力挑檔）

    @staticmethod
    def get_select_file(args):
        m = _SEL_RE.search(args or "")
        if not m:
            return ""
        v = re.sub(r"^--select-file(?:\s+|=)", "", m.group(0))
        return v.strip('"\'').strip()

    @staticmethod
    def set_select_file(args, value):
        """value 為空 → 移除參數；否則取代（沒有就附加）。"""
        args = args or ""
        rep = "--select-file=" + value if value else ""
        if _SEL_RE.search(args):
            return ArgsText.norm(_SEL_RE.sub(rep, args, count=1))
        if not rep:
            return ArgsText.norm(args)
        return ArgsText.norm(args + " " + rep)

    @staticmethod
    def expand_selection(v):
        """"1,3-5,9" → [1,3,4,5,9]（升冪）；無效片段忽略。"""
        res = []
        for part in (v or "").split(","):
            p = part.strip()
            if not p:
                continue
            dash = p.find("-")
            if dash > 0:
                try:
                    a = int(p[:dash])
                    b = int(p[dash + 1:])
                except ValueError:
                    continue
                if a >= 1 and b >= a and b - a <= 100000:
                    res.extend(range(a, b + 1))
            else:
                try:
                    n = int(p)
                except ValueError:
                    continue
                if n >= 1:
                    res.append(n)
        return res

    @staticmethod
    def compress_selection(nums):
        """[1,2,3,7,9,10] → "1-3,7,9-10"（升冪、連續區間壓縮、去重）。"""
        s = sorted(set(nums))
        if not s:
            return ""
        parts = []
        start = prev = s[0]
        for n in s[1:]:
            if n == prev + 1:
                prev = n
                continue
            parts.append(str(start) if start == prev else "%d-%d" % (start, prev))
            start = prev = n
        parts.append(str(start) if start == prev else "%d-%d" % (start, prev))
        return ",".join(parts)

    @staticmethod
    def has_output_option(args):
        return _OUT_RE.search(args or "") is not None


def split_args(s):
    """Windows 風格（MSVCRT）參數切分；禁用 shlex.split：
    posix=True 會吃掉路徑反斜線、posix=False 會保留外層引號。
      - 引號外：反斜線照字面、空白切 token
      - 引號內：2n 個反斜線 + 引號 → n 個反斜線（引號視跳脫與否）"""
    args = []
    buf = []
    i, n = 0, len(s or "")
    has_token = False
    while i < n:
        ch = s[i]
        if ch.isspace():
            if buf or has_token:
                args.append("".join(buf))
                buf = []
                has_token = False
            i += 1
            continue
        has_token = True
        if ch == '"':
            i += 1
            while i < n:
                if s[i] == '"':
                    i += 1
                    break
                if s[i] == "\\":
                    j = i
                    while j < n and s[j] == "\\":
                        j += 1
                    k = j - i
                    if j < n and s[j] == '"':
                        buf.append("\\" * (k // 2))
                        if k % 2:                     # 2n+1 個反斜線 + 引號 → n 個反斜線 + 字面引號
                            buf.append('"')
                            i = j + 1
                        else:                          # 2n 個 → n 個反斜線，引號留給下一輪收尾
                            i = j
                        continue
                    buf.append("\\" * k)
                    i = j
                    continue
                buf.append(s[i])
                i += 1
            continue
        buf.append(ch)
        i += 1
    if buf or has_token:
        args.append("".join(buf))
    return args


def sanitize_url(u):
    """連結裡的雙引號一律轉 %22（合法網址本來就不含裸引號；防命令列引號配對被破壞）。"""
    return (u or "").replace('"', "%22")


def parse_urls(text):
    """連結清單：一行一個（或以空白分隔）、# 開頭為註解、只留 http(s) 與 magnet、
    去重（不分大小寫）、雙引號消毒。"""
    out = []
    seen = set()
    if text and text[0] == "\ufeff":
        text = text[1:]
    for raw in (text or "").split():
        u = sanitize_url(raw)
        if not u or u.startswith("#"):
            continue
        if magnet.is_magnet(u):
            key = u.lower()
            if key not in seen:
                seen.add(key)
                out.append(u)
            continue
        try:
            p = urlsplit(u)
        except ValueError:
            continue
        if p.scheme not in ("http", "https") or not p.netloc:
            continue
        key = u.lower()
        if key not in seen:
            seen.add(key)
            out.append(u)
    return out


def write_batch_file(urls, path=None):
    """把連結寫成 %TEMP% 暫存清單檔（UTF-8 無 BOM、CRLF、一行一個）。
    yt-dlp 用 --batch-file 讀、aria2c 用 -i 讀；磁力的 & 不會經過命令列解析。"""
    if path is None:
        path = os.path.join(tempfile.gettempdir(),
                            "media-downloader-batch-" + uuid.uuid4().hex + ".txt")
    with open(path, "w", encoding="utf-8", newline="") as f:
        for u in urls:
            f.write(u + "\r\n")
    return path


# ------------------------------------------------------------------ yt-dlp -F 表格解析

class FormatItem:
    """一列格式（或磁力檔案）：code = 格式 ID；磁力清單 = 檔案索引（--select-file 用）。"""
    KIND_COMBINED = 0     # 影音合一
    KIND_VIDEO = 1        # 純視訊
    KIND_AUDIO = 2        # 純音訊
    KIND_MAGNET = -1      # 磁力檔案（純開關，不互斥）

    __slots__ = ("code", "cells", "kind")

    def __init__(self, code, cells, kind=KIND_COMBINED):
        self.code = code
        self.cells = cells
        self.kind = kind


def parse_formats(output):
    """解析 yt-dlp -F 輸出 → (headers, items)；找不到表頭回 ([], [])。
    依表頭文字位置切欄：欄與欄之間一定有一個「全部列皆為空白」的位置；
    整欄皆空的欄位（ID 除外）剔除。"""
    headers, items = [], []
    lines = (output or "").replace("\r", "").split("\n")
    h = -1
    for i, ln in enumerate(lines):
        if re.match(r"^\s*ID\s+EXT\b", ln):
            h = i
            break
    if h < 0:
        return headers, items

    start = h + 1
    if start < len(lines) and re.match(r"^[^A-Za-z0-9]{5,}$", lines[start]):
        start += 1                      # 表頭下的分隔線

    raws = []
    for ln in lines[start:]:
        t = ln.rstrip()
        ts = t.strip()
        if not ts or ts.startswith("["):             # 空行與 [info]/[download] 等訊息行
            continue
        if "storyboard" in t.lower():
            continue
        raws.append(t)
    if not raws:
        return headers, items

    hdr = _clean(lines[h]).rstrip().replace("MORE INFO", "MORE_INFO")
    names, idx, ends = [], [], []
    for m in re.finditer(r"\S+", hdr):
        names.append(m.group(0).replace("_", " "))
        idx.append(m.start())
        ends.append(m.end())
    rows = [_clean(r) for r in raws]

    max_len = max([len(hdr)] + [len(r) for r in rows])
    blank = []
    for p in range(max_len + 1):
        b = p >= len(hdr) or hdr[p] == " "
        if b:
            for r in rows:
                if p < len(r) and r[p] != " ":
                    b = False
                    break
        blank.append(b)

    n = len(names)
    bound = [0] * (n + 1)
    for c in range(1, n):
        pos = idx[c]
        for p in range(idx[c] - 1, ends[c - 1] - 1, -1):
            if blank[p]:
                pos = p + 1
                break
        bound[c] = pos
    bound[n] = max_len + 1

    cells_all = []
    for r in rows:
        cs = []
        for c in range(n):
            a = min(bound[c], len(r))
            b = min(bound[c + 1], len(r))
            cs.append(r[a:b].strip())
        cells_all.append(cs)

    keep = []
    for c in range(n):
        if c == 0 or any(cells_all[k][c] for k in range(len(rows))):
            keep.append(c)                 # 整欄皆空的欄位（ID 除外）不顯示
    headers = [names[c] for c in keep]

    for k, r in enumerate(raws):
        if not cells_all[k][keep[0]]:
            continue
        low = r.lower()
        kind = (FormatItem.KIND_AUDIO if "audio only" in low
                else FormatItem.KIND_VIDEO if "video only" in low
                else FormatItem.KIND_COMBINED)
        cells = [cells_all[k][c] for c in keep]
        items.append(FormatItem(cells[0], cells, kind))
    return headers, items


def _clean(s):
    """把分隔線、「約略」符號、亂碼字元換成空白（長度不變，欄位位置不會位移）。"""
    out = []
    for ch in s:
        bad = ch in "|~\ufffd"
        if not bad and ord(ch) > 127:
            cat = unicodedata.category(ch)
            bad = cat in ("Sm", "So", "Sk", "Sc", "Co", "Cn")
        out.append(" " if bad else ch)
    return "".join(out)
