"""工具偵測（shutil.which）+ 同步 run_cmd + build_cmd + DownloadJob（純邏輯模組，不得匯入任何 UI 套件）。

DownloadJob 只管行程與 queue 事件，不曉得 Tk 存在；GUI 以 root.after 輪詢 queue 取事件。
依賴方向：runner → config / parsing / magnet（引擎字串一律用 config.ENGINE_*，不重複字面值）。
砍行程統一走 kill_tree（taskkill /T /F 收整棵樹）：逾時與取消同一套語義，不留孤兒。
選項存在判定一律 parsing.has_token_option（同一套規則，不各自手寫 any）。
"""
import codecs
import os
import queue
import shutil
import subprocess
import threading
from collections import namedtuple

import config
import magnet
import parsing

CREATE_NO_WINDOW = 0x08000000
_DEVNULL = subprocess.DEVNULL
READ_CHUNK = 65536                 # 串流讀取區塊（64 KiB：syscall 少、切行及時）
STREAM_CAP = 4 * 1024 * 1024       # 無 \r/\n 時的強制切行上限（再大會撐爆 queue 與 UI）


# 同步命令結果（欄位有名，不再靠位置解包猜語意）
CmdResult = namedtuple("CmdResult", "started code stdout stderr timed_out")


def find_tool(name):
    """在 PATH 上找工具的完整路徑（同步、秒回）；None = 未安裝。"""
    return shutil.which(name)


def detect_tools():
    """啟動時的 yt-dlp / aria2c / ffmpeg 三件套偵測；回傳 {名稱: 路徑或 None}。"""
    return {"ytdlp": find_tool("yt-dlp"),
            "aria2c": find_tool("aria2c"),
            "ffmpeg": find_tool("ffmpeg")}


def ensure_encoding(argv):
    """補 --encoding utf-8（下載 build_cmd 與 -F 列格式共用這條規則）：
    PyInstaller 打包的 yt-dlp 無視 PYTHONIOENCODING，會以 ANSI 代碼頁（如 GBK）
    輸出 → 中文日誌亂碼。--encoding 只影響主控台輸出、不影響落地檔名；
    使用者已指定者不加（尊重其設定）。"""
    if parsing.has_token_option(argv, "--encoding"):
        return argv
    return argv + ["--encoding", "utf-8"]


def kill_tree(proc):
    """收掉行程與其整棵子樹（yt-dlp 會掛 aria2c / ffmpeg 子行程）：
    taskkill /PID <pid> /T /F；不在 Windows 或 taskkill 失敗 → 退回 proc.kill()。"""
    try:
        subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                       stdout=_DEVNULL, stderr=_DEVNULL,
                       creationflags=CREATE_NO_WINDOW)
    except OSError:
        pass
    if proc.poll() is None:
        try:
            proc.kill()
        except OSError:
            pass


def run_cmd(argv, timeout):
    """同步執行一個命令（供 yt-dlp -F 與 aria2c 取磁力 metadata 用），stdout/stderr 以
    UTF-8 寬鬆解碼。回 CmdResult(started, code, stdout, stderr, timed_out)；
    逾時砍掉整棵行程樹。timeout 必營：同步命令沒有合理的預設久等，兩個呼叫端各自明訂。"""
    e = dict(os.environ)
    e["PYTHONIOENCODING"] = "utf-8"
    try:
        p = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                             stdin=_DEVNULL, env=e, creationflags=CREATE_NO_WINDOW)
    except OSError:
        return CmdResult(False, -1, "", "", False)
    try:
        so, se = p.communicate(timeout=timeout)
        return CmdResult(True, p.returncode, so.decode("utf-8", "replace"),
                          se.decode("utf-8", "replace"), False)
    except subprocess.TimeoutExpired:
        kill_tree(p)          # 樹狀收尾：只砍直接子行程會留下孫行程孤兒
        try:
            so, se = p.communicate(timeout=5)
        except Exception:
            so, se = b"", b""
        return CmdResult(True, p.returncode, so.decode("utf-8", "replace"),
                         se.decode("utf-8", "replace"), True)


def build_cmd(engine, exe, args, out_dir, batch_file):
    """組下載 argv（不經 cmd shell，無命令注入面）：
      ytdlp ：yt-dlp <參數> [-P out_dir] --batch-file <batch>
              參數列已含 -P/-p/-o/--paths/--output 時不自動補 -P
      aria2c ：aria2c <參數> [--summary-interval=0] [--enable-color=false] [--seed-time=0] [-d out_dir] -i <batch>
              停用多行摘要洗版、ANSI 色碼與 BT 下載完後的持續做種
    batch_file 不可為空（空連結清單不該走到這裡）。"""
    if not batch_file:
        raise ValueError("batch_file 不可為空")
    argv = [exe] + parsing.split_args(parsing.norm(args))
    if engine == config.ENGINE_YTDLP:
        argv = ensure_encoding(argv)
        if not parsing.has_output_option(args):
            argv += ["-P", out_dir]
        argv += ["--batch-file", batch_file]
    elif engine == config.ENGINE_ARIA2:
        if not parsing.has_token_option(argv, "--summary-interval"):
            argv += ["--summary-interval=0"]
        if not parsing.has_token_option(argv, "--enable-color"):
            argv += ["--enable-color=false"]
        if not (parsing.has_token_option(argv, "--seed-time")
                or parsing.has_token_option(argv, "--seed-ratio")):
            argv += ["--seed-time=0"]       # BT 下載完就結束，不無限期留著做種
        if (parsing.has_token_option(argv, "--select-file")
                and not parsing.has_token_option(argv, "--bt-remove-unselected-file")):
            argv += ["--bt-remove-unselected-file=true"]
        if not (parsing.has_token_option(argv, "-d")
                or parsing.has_token_option(argv, "--dir")):
            argv += ["-d", out_dir]     # 使用者自帶 -d/--dir 就不覆蓋（aria2c 重複 -d 是後者勝）
        argv += ["-i", batch_file]
    else:
        raise ValueError("未知的引擎：%r" % (engine,))
    return argv


def apply_torrent_cache(urls, cache):
    """磁力若已有快取的 .torrent，直接換成檔案路徑交給 aria2c（省去再等 DHT）。
    cache：{infohash: .torrent 路徑}；None / 空集合照原樣回傳清單複本。"""
    cache = cache or {}
    out = []
    for u in urls or []:
        h = magnet.info_hash(u)
        out.append(cache.get(h, u) if h else u)
    return out


class DownloadJob:
    """背景執行一個下載行程；stdout/stderr 合流後以二進位串流切成事件丟進 queue。

    事件（GUI 端以 root.after 定時輪詢；間隔由 GUI 決定）：
      ("line",   text)  \\n 結尾的完整行 → 進「下載日誌」分頁
      ("status", text)  \\r 分隔的進行中片段 → 底部單行進度狀態列
      ("done",   code)  行程結束（被 taskkill 收掉時 code 為其結束碼）"""

    def __init__(self, argv):
        self.argv = list(argv)
        self.queue = queue.Queue()
        self.proc = None
        self._thread = None

    @property
    def running(self):
        return self.proc is not None and self.proc.poll() is None

    def start(self):
        """啟動行程；成功回 True。注入 PYTHONUNBUFFERED=1 / PYTHONIOENCODING=utf-8
        （yt-dlp 在非 TTY 的輸出不緩衝）。"""
        env = dict(os.environ)
        env["PYTHONUNBUFFERED"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"
        try:
            self.proc = subprocess.Popen(
                self.argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                stdin=_DEVNULL, env=env, creationflags=CREATE_NO_WINDOW)
        except OSError:
            self.proc = None
            return False
        self._thread = threading.Thread(target=self._pump, daemon=True)
        self._thread.start()
        return True

    def cancel(self):
        """收掉整棵行程樹（含 ffmpeg 等子行程）——與 run_cmd 逾時同一套 kill_tree。"""
        if self.proc is not None and self.proc.poll() is None:
            kill_tree(self.proc)

    # ------------------------------------------------------------------

    def _pump(self):
        """讀取 binary 串流、手動切 \\r / \\n、增量 UTF-8 解碼（multibyte 跨讀不破壞）。"""
        dec = codecs.getincrementaldecoder("utf-8")("replace")
        fd = self.proc.stdout.fileno()
        buf = b""
        try:
            while True:
                try:
                    chunk = os.read(fd, READ_CHUNK)
                except OSError:
                    break
                if not chunk:
                    break
                buf += chunk
                while True:
                    r = buf.find(b"\r")
                    nl = buf.find(b"\n")
                    if r < 0 and nl < 0:
                        break
                    if r >= 0 and (nl < 0 or r < nl):
                        if buf[r + 1:r + 2] == b"\n":       # \r\n = 完整行（Windows 換行）
                            kind, seg, buf = "line", buf[:r], buf[r + 2:]
                        else:                                # 裸 \r = 進度片段（覆寫同位置）
                            kind, seg, buf = "status", buf[:r], buf[r + 1:]
                    else:
                        kind, seg, buf = "line", buf[:nl], buf[nl + 1:]
                    if seg.strip():
                        self.queue.put((kind, dec.decode(seg)))
                if len(buf) > STREAM_CAP:         # 無分隔符暴衝防護
                    self.queue.put(("line", dec.decode(buf)))
                    buf = b""
        finally:
            if buf:
                self.queue.put(("line", dec.decode(buf)))
            try:
                code = self.proc.wait()
            except Exception:
                code = -1
            self.queue.put(("done", code))
