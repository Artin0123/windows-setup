"""磁力連結判定、大小格式化與 .torrent（bencode）解析（純邏輯模組，不得匯入任何 UI 套件）。

零第三方依賴；.torrent 以自寫 bencode 解析。
"""
import base64
import gzip
import os
import re
import urllib.request

MAX_DEPTH = 64                       # bencode 巢狀深度上限
MAX_BYTES = 20 * 1024 * 1024         # .torrent 上限 20 MB
MAX_KEY_LEN = 512                    # 字典鍵長上限
_INT_RE = re.compile(rb"^(?:0|-?[1-9][0-9]*)$")

# magnet:?xt=urn:btih: + 40 位十六進位或 32 位 base32 的 infohash
# （xt 容許不在第一個參數；urn:btmh: 不算）
_RE = re.compile(
    r"^magnet:\?(?:[^#]*&)?xt=urn:btih:([0-9A-Fa-f]{40}|[A-Za-z2-7]{32})(?:&|$)",
    re.IGNORECASE)

# 取 metadata 的 aria2c 參數（含 tracker 清單；換 tracker 只改這裡。
# 不可加 --enable-dht=false：會讓 UDP tracker 全失效）
META_ARGS = (
    "--bt-metadata-only=true --bt-save-metadata=true"
    " --bt-tracker-connect-timeout=3 --bt-tracker-timeout=3"
    " --bt-tracker=udp://tracker.opentrackr.org:1337/announce,udp://open.stealth.si:80/announce,"
    "udp://tracker.torrent.eu.org:451/announce,udp://open.demonii.com:1337/announce,"
    "udp://tracker.dler.org:6969/announce"
    " --show-console-readout=false --download-result=hide --console-log-level=error")


# 公開 .torrent 快取站（命中可免啟動 aria2c 與等待 DHT；失敗靜默退回 aria2c）
CACHE_URL = "https://itorrents.org/torrent/%s.torrent"


def is_magnet(url):
    """是否為支援的磁力連結（40 hex 或 32 base32 infohash）。"""
    return bool(url) and _RE.match(url.strip()) is not None


def info_hash(url):
    """infohash（統一轉小寫）；不是支援的磁力回 ""。"""
    m = _RE.match((url or "").strip())
    return m.group(1).lower() if m else ""


def hex_hash(h):
    """40 hex 或 32 base32 infohash → 40 碼小寫 hex；無效回 ""。"""
    h = (h or "").strip()
    if len(h) == 40 and re.fullmatch(r"[0-9A-Fa-f]{40}", h):
        return h.lower()
    if len(h) == 32:
        try:
            return base64.b32decode(h.upper()).hex()
        except Exception:
            return ""
    return ""


def fetch_cache(h, timeout=3):
    """向公開 .torrent 快取站抓取 metadata；命中並通過解析回 (bytes, TorrentInfo)，否則 (None, None)。"""
    hh = hex_hash(h)
    if not hh:
        return None, None
    req = urllib.request.Request(
        CACHE_URL % hh.upper(),
        headers={"User-Agent": "Mozilla/5.0", "Accept-Encoding": "gzip"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = r.read(MAX_BYTES + 1)
        if len(data) > MAX_BYTES:
            return None, None
        if data[:2] == b"\x1f\x8b":
            data = gzip.decompress(data)
        ti = torrent_info(data)
        return (data, ti) if ti is not None else (None, None)
    except Exception:
        return None, None


def format_size(n):
    """二進位單位、數值與單位之間有空格：0 B、418 B、7.9 KiB、1.07 GiB（GiB 以上兩位小數）。"""
    n = int(n)
    if n < 0:
        n = 0
    if n < 1024:
        return "%d B" % n
    v = n / 1024.0
    units = ("KiB", "MiB", "GiB", "TiB", "PiB")
    u = 0
    while u < len(units) - 1 and v >= 1024.0:
        v /= 1024.0
        u += 1
    return ("%.2f %s" if u >= 2 else "%.1f %s") % (v, units[u])


# ------------------------------------------------------------------ bencode
# 型別對應：整數 → int；字串 → bytes；清單 → list；字典 → dict（鍵 str）。回 None = 解析失敗。

def bencode_parse(data):
    """解析 bytes；不合法、截斷、超限一律回 None（不丟例外）。"""
    if not isinstance(data, (bytes, bytearray)) or not data or len(data) > MAX_BYTES:
        return None
    value, pos = _decode(bytes(data), 0, 0)
    if pos < 0:
        return None
    while pos < len(data):                     # 尾端只允許空白
        if data[pos] not in b" \n\r\t":
            return None
        pos += 1
    return value


def _decode(d, pos, depth):
    """回 (值, 新位置)；失敗回 (None, -1)。"""
    if depth > MAX_DEPTH or pos >= len(d):
        return None, -1
    c = d[pos]
    if c == 0x69:                              # 'i' 整數 i…e
        e = d.find(b"e", pos + 1)
        if e < 0:
            return None, -1
        n = _parse_int(d[pos + 1:e])
        if n is None:
            return None, -1
        return n, e + 1
    if c in (0x6C, 0x64):                      # 'l' 清單 / 'd' 字典
        is_dict = c == 0x64
        pos += 1
        coll = {} if is_dict else []
        while True:
            if pos >= len(d):
                return None, -1
            if d[pos] == 0x65:                 # 'e' 收尾
                pos += 1
                break
            if is_dict:
                k, pos = _decode(d, pos, depth + 1)
                if pos < 0 or not isinstance(k, bytes) or len(k) > MAX_KEY_LEN:
                    return None, -1
                v, pos = _decode(d, pos, depth + 1)
                if pos < 0:
                    return None, -1
                coll[k.decode("utf-8", "replace")] = v
            else:
                v, pos = _decode(d, pos, depth + 1)
                if pos < 0:
                    return None, -1
                coll.append(v)
        return coll, pos
    if 0x30 <= c <= 0x39:                     # 數字開頭：字串 <長度>:<位元組>
        colon = d.find(b":", pos)
        if colon < 0:
            return None, -1
        ln = _parse_int(d[pos:colon])
        if ln is None or ln < 0 or ln > MAX_BYTES:
            return None, -1
        start = colon + 1
        if len(d) - start < ln:
            return None, -1
        return d[start:start + ln], start + ln
    return None, -1


def _parse_int(raw):
    """解析 ASCII 整數（禁前導零、禁 -0）；不合法回 None。"""
    return int(raw) if _INT_RE.match(raw) else None


# ------------------------------------------------------------------ .torrent 檔案清單

class TorrentEntry:
    """files 陣列的一個檔案；index 為原始序號（1 起，含被隱藏的佔位檔）＝ --select-file 用的索引。"""
    __slots__ = ("index", "path", "length", "hidden")

    def __init__(self, index, path, length, hidden):
        self.index = index
        self.path = path
        self.length = length
        self.hidden = hidden


class TorrentInfo:
    __slots__ = ("root", "name", "total_length", "entries")

    def __init__(self):
        self.root = ""        # 多檔 torrent 共同的根資料夾（單檔為 ""）
        self.name = ""        # info.name
        self.total_length = 0  # 含被隱藏的佔位檔
        self.entries = []

    @property
    def visible(self):
        return [e for e in self.entries if not e.hidden]


def torrent_info(data):
    """bytes → TorrentInfo；結構不合、佔位檔隱藏後 0 個檔案等一律回 None。"""
    root = bencode_parse(data)
    if not isinstance(root, dict):
        return None
    info = root.get("info")
    if not isinstance(info, dict):
        return None

    ti = TorrentInfo()
    name_b = _get_bytes(info, "name.utf-8")
    if name_b is None:
        name_b = _get_bytes(info, "name")
    ti.name = _decode_bytes(name_b) if name_b is not None else ""

    files = info.get("files")
    if isinstance(files, list):
        elems, lens, attrs, has_attr = [], [], [], []
        for o in files:
            if not isinstance(o, dict):
                return None
            ln = o.get("length")
            if not isinstance(ln, int) or ln < 0:
                return None
            path = o.get("path.utf-8")
            if not isinstance(path, list):
                path = o.get("path")
            if not isinstance(path, list) or not path:
                return None
            segs = []
            for el in path:
                if not isinstance(el, bytes):
                    return None
                segs.append(_decode_bytes(el))
            attr = _get_bytes(o, "attr")
            elems.append(segs)
            lens.append(ln)
            attrs.append(_decode_bytes(attr) if attr is not None else "")
            has_attr.append(attr is not None)

        # 共同根：全部檔案都有 ≥2 段且第一段相同 → 顯示時去掉
        common = elems[0][0] if elems else None
        if common is not None:
            for segs in elems:
                if len(segs) < 2 or segs[0] != common:
                    common = None
                    break
        ti.root = common or ""

        for k, segs0 in enumerate(elems):
            segs = segs0[1:] if ti.root else segs0
            e = TorrentEntry(k + 1, "/".join(segs), lens[k],
                             _is_hidden(attrs[k], has_attr[k], segs))
            ti.total_length += e.length
            ti.entries.append(e)
    else:
        ln = info.get("length")
        if not isinstance(ln, int) or ln < 0:
            return None
        ti.entries.append(TorrentEntry(1, ti.name, ln, False))
        ti.total_length = ln

    for e in ti.entries:
        if not e.hidden:                 # 隱藏佔位檔後 0 個檔案 → 視為解析失敗
            return ti
    return None


def torrent_info_file(path):
    """讀 .torrent 檔 → TorrentInfo；讀不到回 None。"""
    try:
        with open(path, "rb") as f:
            data = f.read()
    except OSError:
        return None
    return torrent_info(data)


def _is_hidden(attr, has_attr, segs):
    """佔位檔識別（命中其一就隱藏）：
      1. attr 含 p（BEP 47 padding）或 l（符號連結，不含實際內容）← 主判斷
      2. 路徑第一層為 .pad（BEP 47 建議的佔位路徑）
      3. 舊版 BitComet 相容：沒有 attr 且檔名以 _____padding_file_ 開頭
    其他屬性（h 隱藏、x 可執行）照常顯示。"""
    if has_attr:
        if "p" in attr or "l" in attr:
            return True
    elif segs and segs[-1].startswith("_____padding_file_"):
        return True
    if segs and segs[0] == ".pad":
        return True
    return False


def _get_bytes(d, key):
    v = d.get(key)
    return v if isinstance(v, bytes) else None


def _decode_bytes(b):
    """路徑編碼：優先嚴格 UTF-8，失敗改 GBK（code page 936），再失敗 latin-1。"""
    if b is None:
        return ""
    try:
        return b.decode("utf-8")
    except UnicodeDecodeError:
        pass
    try:
        return b.decode("gbk")
    except UnicodeDecodeError:
        pass
    return b.decode("latin-1")
