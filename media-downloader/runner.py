"""工具偵測（shutil.which）+ 同步 run_cmd + build_cmd + DownloadJob（純邏輯模組，不得匯入任何 UI 套件）。

DownloadJob 只管行程與 queue 事件，不曉得 Tk 存在；GUI 以 root.after 輪詢 queue 取事件。
依賴方向：runner → parsing / magnet。
"""
import codecs
import os
import queue
import shutil
import subprocess
import threading

import magnet
import parsing

CREATE_NO_WINDOW = 0x08000000
_DEVNULL = subprocess.DEVNULL


def find_tool(name):
    """全域 PATH 同步秒檢（不跑 --version、不做重新偵測）；回 None = 未安裝。"""
    return shutil.which(name)


def detect_tools():
    """啟動時的 yt-dlp / aria2c / ffmpeg 三件套偵測；回傳 {名稱: 路徑或 None}。"""
    return {"ytdlp": find_tool("yt-dlp"),
            "aria2c": find_tool("aria2c"),
            "ffmpeg": find_tool("ffmpeg")}


def run_cmd(argv, timeout=60, env=None):
    """同步執行一個命令（供 yt-dlp -F 與 aria2c 取磁力 metadata 用），stdout/stderr 以
    UTF-8 寬鬆解碼。回 (started, code, so, se, timed_out)；逾時砍掉行程。"""
    e = dict(os.environ)
    e["PYTHONIOENCODING"] = "utf-8"
    if env:
        e.update(env)
    try:
        p = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                             stdin=_DEVNULL, env=e, creationflags=CREATE_NO_WINDOW)
    except OSError:
        return False, -1, "", "", False
    try:
        so, se = p.communicate(timeout=timeout)
        return (True, p.returncode, so.decode("utf-8", "replace"),
                se.decode("utf-8", "replace"), False)
    except subprocess.TimeoutExpired:
        p.kill()
        try:
            so, se = p.communicate(timeout=5)
        except Exception:
            so, se = b"", b""
        return (True, p.returncode, so.decode("utf-8", "replace"),
                se.decode("utf-8", "replace"), True)


def build_cmd(engine, exe, args, out_dir, batch_file):
    """組下載 argv（不經 cmd shell，無命令注入面）：
      ytdlp ：yt-dlp <參數> [-P out_dir] --batch-file <batch>
              參數列已含 -P/-p/-o/--paths/--output 時不自動補 -P
      aria2c ：aria2c <參數> [--summary-interval=1] -d out_dir -i <batch>
              參數列未指定 --summary-interval 時補 1（非 TTY 下才有週期性 \\r 進度可解析）
    batch_file 不可為空（空連結清單不該走到這裡）。"""
    if not batch_file:
        raise ValueError("batch_file 不可為空")
    argv = [exe] + parsing.split_args(parsing.ArgsText.norm(args))
    if engine == "ytdlp":
        if not parsing.ArgsText.has_output_option(args):
            argv += ["-P", out_dir]
        argv += ["--batch-file", batch_file]
    elif engine == "aria2c":
        if not any(a == "--summary-interval" or a.startswith("--summary-interval=")
                   for a in argv):
            argv += ["--summary-interval=1"]
        argv += ["-d", out_dir, "-i", batch_file]
    else:
        raise ValueError("未知的引擎：%r" % (engine,))
    return argv


def apply_torrent_cache(urls, cache):
    """磁力若已有快取的 .torrent，直接換成檔案路徑交給 aria2c（省去再等 DHT）。
    cache：{infohash: .torrent 路徑}；空集合照原樣回傳清單複本。"""
    out = []
    for u in urls or []:
        h = magnet.info_hash(u)
        out.append(cache.get(h, u) if h and cache else u)
    return out


class DownloadJob:
    """背景執行一個下載行程；stdout/stderr 合流後以二進位串流切成事件丟進 queue。

    事件（GUI 端用 root.after(100, ...) 輪詢）：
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
        """收掉整棵行程樹（含 ffmpeg 等子行程）：taskkill /PID <pid> /T /F。"""
        p = self.proc
        if p is not None and p.poll() is None:
            try:
                subprocess.run(["taskkill", "/PID", str(p.pid), "/T", "/F"],
                               stdout=_DEVNULL, stderr=_DEVNULL,
                               creationflags=CREATE_NO_WINDOW)
            except OSError:
                try:
                    p.kill()
                except OSError:
                    pass

    # ------------------------------------------------------------------

    def _pump(self):
        """讀取 binary 串流、手動切 \\r / \\n、增量 UTF-8 解碼（multibyte 跨讀不破壞）。"""
        dec = codecs.getincrementaldecoder("utf-8")("replace")
        fd = self.proc.stdout.fileno()
        buf = b""
        try:
            while True:
                try:
                    chunk = os.read(fd, 65536)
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
                    if seg:
                        self.queue.put((kind, dec.decode(seg)))
                if len(buf) > 4 * 1024 * 1024:      # 無分隔符暴衝防護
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
