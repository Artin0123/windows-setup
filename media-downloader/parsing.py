"""參數字串、Windows 參數切分、暫存清單檔與 yt-dlp 格式表解析（純邏輯模組，不得匯入任何 UI 套件）。

不匯入其他業務模組。
"""
import os
import re
import subprocess
import tempfile
import unicodedata
import uuid

_OUT_TOKENS = ("-P", "--paths", "-o", "--output")
MAX_SELECT_SPAN = 100000


def norm(s):
    """連續空白合併成單一空格並去頭尾。"""
    return " ".join(s.split()) if s else ""


def tokens(args):
    """參數字串 → token tuple（Windows MSVCRT 切詞）。"""
    return tuple(split_args(norm(args)))


def contains(hay, needle):
    """needle 是否為 hay 的連續子序列（token 級；needle 空 → False）。"""
    n = len(needle)
    if not n or len(hay) < n:
        return False
    return any(hay[i:i + n] == needle for i in range(len(hay) - n + 1))


def has(args, opt):
    return contains(tokens(args), tokens(opt))


def add(args, opt):
    if has(args, opt):
        return norm(args)
    return norm((args or "") + " " + opt)


def remove(args, opt):
    """移除 opt 的所有出現處（token 級），以 MSVCRT 規則重組。"""
    want = tokens(opt)
    if not want:
        return norm(args)
    toks = tokens(args)
    n = len(want)
    out, i = [], 0
    while i < len(toks):
        if toks[i:i + n] == want:
            i += n
            continue
        out.append(toks[i])
        i += 1
    return subprocess.list2cmdline(out)


def _quote_fmt(code):
    return '"%s"' % code if re.search(r"[\s&<>|^]", code) else code


def _join_tokens(toks):
    return subprocess.list2cmdline(toks) if toks else ""


def get_format(args):
    toks = tokens(args)
    for i, t in enumerate(toks):
        if t in ("-f", "--format"):
            return toks[i + 1].strip() if i + 1 < len(toks) else ""
        if t.startswith("-f="):
            return t[3:].strip()
        if t.startswith("--format="):
            return t[9:].strip()
    return ""


def set_format(args, code):
    """code 為空 → 移除 -f；否則取代既有 -f（沒有就附加在最前）。"""
    toks = tokens(args)
    rest, i, found = [], 0, False
    n = len(toks)
    while i < n:
        t = toks[i]
        if not found and t in ("-f", "--format"):
            found = True
            i += 2
            continue
        if not found and (t.startswith("-f=") or t.startswith("--format=")):
            found = True
            i += 1
            continue
        rest.append(t)
        i += 1
    tail = _join_tokens(rest)
    if not code:
        return tail
    head = "-f " + _quote_fmt(code)
    return (head + " " + tail).strip()


def move_format_first(args):
    """-f 永遠在最前。"""
    toks = tokens(args)
    fmt_part, rest, i, found = None, [], 0, False
    n = len(toks)
    while i < n:
        t = toks[i]
        if not found and t in ("-f", "--format"):
            found = True
            if i + 1 < n:
                fmt_part = t + " " + _quote_fmt(toks[i + 1])
                i += 2
            else:
                rest.append(t)
                i += 1
            continue
        if not found and (t.startswith("-f=") or t.startswith("--format=")):
            found = True
            eq = t.index("=")
            fmt_part = t[:eq + 1] + _quote_fmt(t[eq + 1:])
            i += 1
            continue
        rest.append(t)
        i += 1
    if not fmt_part:
        return _join_tokens(rest)
    tail = _join_tokens(rest)
    return (fmt_part + " " + tail).strip()


def get_select_file(args):
    """讀 --select-file 的值（= 與空白兩種寫法都認；沒有回 ""）。"""
    toks = tokens(args)
    for i, t in enumerate(toks):
        if t == "--select-file":
            return toks[i + 1].strip('"') if i + 1 < len(toks) else ""
        if t.startswith("--select-file="):
            return t[len("--select-file="):].strip('"')
    return ""


def set_select_file(args, value):
    """value 為空 → 移除；否則原位取代第一個 --select-file（沒有就附加在列尾）。"""
    out, done, i = [], False, 0
    toks = tokens(args)
    n = len(toks)
    while i < n:
        t = toks[i]
        if t == "--select-file":
            if not done and value:
                out.append("--select-file=" + value)
                done = True
            i += 2
            continue
        if t.startswith("--select-file="):
            if not done and value:
                out.append("--select-file=" + value)
                done = True
            i += 1
            continue
        out.append(t)
        i += 1
    if value and not done:
        out.append("--select-file=" + value)
    return subprocess.list2cmdline(out)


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
                a, b = int(p[:dash]), int(p[dash + 1:])
            except ValueError:
                continue
            if a >= 1 and b >= a and b - a <= MAX_SELECT_SPAN:
                res.extend(range(a, b + 1))
        else:
            try:
                n = int(p)
            except ValueError:
                continue
            if n >= 1:
                res.append(n)
    return res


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


def has_token_option(toks, name):
    """token 序列是否含選項 name（--name / --name=值 / 短選項貼近 -dx）。"""
    tok = name + "="
    short = len(name) == 2
    for t in toks:
        if t == name or t.startswith(tok) or (short and t.startswith(name)):
            return True
    return False


def has_option(args, name):
    """args 是否含選項 name（token 級）。"""
    return has_token_option(tokens(args), name)


def has_output_option(args):
    """參數列是否已指定輸出位置（-P / --paths / -o / --output）。"""
    toks = tokens(args)
    return any(has_token_option(toks, n) for n in _OUT_TOKENS)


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


def write_batch_file(urls, path=None, dir=None):
    """把連結寫成暫存清單檔（UTF-8 無 BOM、CRLF、一行一個）。
    path 未指定 → dir 之下（GUI 傳 pid 暫存夾，享有 on_close / atexit /
    啟動掃描三層清理；都不給才退 %TEMP% 根目錄）。
    yt-dlp 用 --batch-file 讀、aria2c 用 -i 讀；磁力的 & 不會經過命令列解析。"""
    if path is None:
        path = os.path.join(dir or tempfile.gettempdir(),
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
