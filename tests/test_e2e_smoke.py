"""端對端煙霧測試（opt-in）：設 MD_E2E_TESTS=1 才跑。

需要真實工具（yt-dlp / aria2c 走 PATH）；其中 yt-dlp 兩項需外網，
aria2c 三項只用本機 loopback 伺服器（不對外連網）。
分層對照：MD_PROC_TESTS=1 → 真子行程單元煙霧；MD_E2E_TESTS=1 → 真引擎端對端。
全程單視窗（withdrawn）、訊息框攔截（錯誤訊息記錄供診斷）、逾時自帶現場。
"""
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                "media-downloader"))

import magnet
import parsing
import runner

YT_URL = os.environ.get("MD_E2E_URL", "https://www.youtube.com/watch?v=jNQXAC9IVRw")
# 已知測試種子（docs/media-downloader-plan.md：199 檔含 99 佔位 → 顯示 100）
MAGNET_URL = os.environ.get(
    "MD_E2E_MAGNET",
    "magnet:?xt=urn:btih:0123456789ABCDEF0123456789ABCDEF01234567")


def _serve(content, chunk=None, delay=0.0):
    """本機 loopback HTTP 伺服器；chunk/delay 用來做慢速串流（供取消測試）。"""
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_a):
            pass

        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Length", str(len(content)))
            self.end_headers()
            if chunk:
                for i in range(0, len(content), chunk):
                    self.wfile.write(content[i:i + chunk])
                    time.sleep(delay)
            else:
                self.wfile.write(content)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


@unittest.skipUnless(os.environ.get("MD_E2E_TESTS"),
                     "端對端煙霧：需真實工具與網路，設 MD_E2E_TESTS=1 才跑")
class E2ESmokeTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        try:
            import tkinter as tk
            r = tk.Tk()
            r.destroy()
        except Exception:
            raise unittest.SkipTest("無顯示環境，跳過端對端煙霧")
        import gui
        import theme
        cls.tk, cls.gui = tk, gui
        cls.tools = runner.detect_tools()

    def setUp(self):
        self.out = tempfile.mkdtemp(prefix="md-e2e-out-")
        self.addCleanup(shutil.rmtree, self.out, True)
        root = self.tk.Tk()
        root.withdraw()
        self.root = root
        self.addCleanup(self._quiet_destroy, root)
        # cfg 注入（不落盤）；gui 已全面零彈窗（提示走狀態列/日誌），
        # msgs 保留為空清單供既有「不該有提示」斷言。
        self.msgs = []
        self.app = self.gui.App(root, tools=self.__class__.tools,
                                cfg={"output_dir": self.out, "engine": "ytdlp",
                                     "options": [], "fmt_headers": []})

    @staticmethod
    def _quiet_destroy(root):
        try:
            root.destroy()
        except Exception:
            pass

    # ------------------------------------------------------------ 工具

    def run_until(self, cond, timeout, what):
        """mainloop 驅動直到條件成立；回傳是否及時成立（訊息框內容附在逾時訊息）。"""
        state = {"ok": False}

        def check():
            if cond():
                state["ok"] = True
                self.root.quit()
            elif time.time() > check.deadline:
                self.root.quit()
            else:
                self.root.after(50, check)

        check.deadline = time.time() + timeout
        self.root.after(50, check)
        self.root.mainloop()
        return state["ok"]

    def assert_done(self, what, timeout=120):
        ok = self.run_until(lambda: self.app.job is None, timeout, what)
        self.assertTrue(ok, "%s 逾時（%ds）｜彈窗：%s｜狀態：%s｜日誌尾：\n%s"
                         % (what, timeout, self.msgs[-3:], self.app.var_status.get(),
                            self.log_tail()))

    def log_tail(self, n=6):
        return "\n".join(self.app.txt_log.get("1.0", "end").strip().split("\n")[-n:])

    def need(self, tool):
        if not self.__class__.tools.get(tool):
            self.skipTest("未安裝 %s（PATH 找不到）" % tool)

    def set_engine(self, engine):
        self.app.var_engine.set(engine)
        self.app.on_engine_change()

    # ------------------------------------------------------------ aria2c（loopback，不對外連網）

    def test_aria2c_local_download_e2e(self):
        """真 aria2c 行程：loopback 下載 → 檔案落地、batch 暫存檔收尾刪除。"""
        self.need("aria2c")
        content = os.urandom(64 * 1024)
        server = _serve(content)
        self.addCleanup(server.shutdown)
        self.set_engine("aria2c")
        self.app.var_links.set("http://127.0.0.1:%d/f.bin" % server.server_address[1])

        batch = {}
        orig = parsing.write_batch_file

        def record(urls):
            path = orig(urls)
            batch["path"] = path
            return path

        with mock.patch.object(parsing, "write_batch_file", record):
            self.app.on_download()
        self.assert_done("aria2c 下載", 60)
        self.assertEqual(self.app.var_status.get(), "下載完成")
        file = os.path.join(self.out, "f.bin")
        self.assertTrue(os.path.exists(file), "下載檔案未落地：%s" % file)
        self.assertEqual(os.path.getsize(file), len(content))
        self.assertFalse(os.path.exists(batch["path"]), "batch 暫存檔未刪除")

    def test_cancel_kills_process_tree_e2e(self):
        """下載中按「取消」→ taskkill 收掉真 aria2c 行程樹、狀態「已取消」。"""
        self.need("aria2c")
        content = os.urandom(8 * 1024 * 1024)
        server = _serve(content, chunk=256 * 1024, delay=0.25)   # ~1MB/s，夠時間取消
        self.addCleanup(server.shutdown)
        self.set_engine("aria2c")
        self.app.var_links.set("http://127.0.0.1:%d/slow.bin" % server.server_address[1])
        self.app.on_download()
        ok = self.run_until(
            lambda: self.app.var_status.get() not in ("下載中…", "就緒"), 20, "進度出現")
        self.assertTrue(ok, "沒等到任何進度輸出｜日誌尾：\n%s" % self.log_tail())
        self.app.on_download()                                    # 這顆按鈕這時是「取消」
        self.assert_done("取消", 30)
        self.assertEqual(self.app.var_status.get(), "已取消")
        self.assertEqual(self.app.btn_download.cget("text"), "下載")

    def test_close_cleans_temp_e2e(self):
        """關窗 → %TEMP%\\media-downloader-<pid>\\ 整夾刪除。"""
        os.makedirs(self.app._temp_root, exist_ok=True)
        with open(os.path.join(self.app._temp_root, "x.torrent"), "wb") as f:
            f.write(b"dummy")
        self.app.on_close()
        self.assertFalse(os.path.exists(self.app._temp_root), "關窗未清暫存夾")

    # ------------------------------------------------------------ 磁力（需外網 DHT）

    def test_magnet_list_and_cache_e2e(self):
        """真 aria2c 取 metadata → bencode 解析 100 檔；重載走快取不再連網。"""
        self.need("aria2c")
        self.set_engine("aria2c")
        self.app.var_links.set(MAGNET_URL)
        self.app.on_load_list()
        if not self.run_until(lambda: not self.app._loading, 150, "磁力 metadata"):
            self.skipTest("DHT 逾時（可能沒有來源），稍後再試")
        self.assertFalse(self.msgs, "不該有彈窗：%s" % self.msgs)
        self.assertTrue(self.app.fmt_magnet, "未進入磁力清單模式｜狀態：%s" %
                       self.app.var_fmt_status.get())
        self.assertEqual(len(self.app.fmt_items), 100,     # 已知種子：199 − 99 佔位
                        "清單數不符（種子內容變了？）｜%s" % self.app.var_fmt_status.get())
        self.assertIn("共 100 個檔案", self.app.var_fmt_status.get())
        h = magnet.info_hash(MAGNET_URL)
        self.assertTrue(os.path.exists(self.app.torrent_cache.get(h, "")), "快取 .torrent 不存在")

        # 快取命中：重載不得再呼叫 run_cmd（不連網、秒開）
        calls = []
        orig = runner.run_cmd

        def rec(*a, **kw):
            calls.append(a)
            return orig(*a, **kw)

        with mock.patch.object(runner, "run_cmd", rec):
            self.app.on_load_list()
            ok = self.run_until(lambda: not self.app._loading, 15, "快取重載")
        self.assertTrue(ok, "快取重載逾時")
        self.assertEqual(calls, [], "快取命中仍連網")
        self.assertEqual(len(self.app.fmt_items), 100)

        # 挑檔 → --select-file 壓縮寫入（code 是 torrent 原始索引：佔位檔也占號）
        picked = [int(self.app.fmt_items[i].code) for i in (0, 1, 2)]
        self.app._toggle_format(0)
        self.app._toggle_format(1)
        self.app._toggle_format(2)
        self.assertEqual(parsing.ArgsText.get_select_file(self.app.var_args.get()),
                         parsing.ArgsText.compress_selection(picked))

    # ------------------------------------------------------------ yt-dlp（需外網）

    def test_ytdlp_download_simulate_e2e(self):
        """真 yt-dlp 行程走完整 DownloadJob 串流：\\r 進狀態列、\\n 進日誌、綠色完成。"""
        self.need("ytdlp")
        self.app.var_links.set(YT_URL)
        self.app._set_args("-f worstvideo+worstaudio --simulate")
        self.app.on_download()
        self.assert_done("yt-dlp 下載（simulate）", 180)
        self.assertEqual(self.app.var_status.get(), "下載完成")
        self.assertFalse(self.msgs, "不該有彈窗：%s" % self.msgs)
        self.assertIn("▶", self.app.txt_log.get("1.0", "end"))

    def test_ytdlp_format_list_e2e(self):
        """真 yt-dlp -F → 表格載入 → 疊選寫 -f、殘留 -f 清除。"""
        self.need("ytdlp")
        self.app.var_links.set(YT_URL)
        self.app._set_args("-f 18 extra")                   # 驗證載入後清殘留
        self.app.on_load_list()
        ok = self.run_until(lambda: not self.app._loading, 90, "yt-dlp -F")
        self.assertTrue(ok, "-F 逾時｜彈窗：%s" % self.msgs[-3:])
        self.assertFalse(self.msgs, "解析失敗：%s" % self.msgs)
        self.assertFalse(self.app.fmt_magnet)
        self.assertTrue(len(self.app.fmt_items) > 10,
                        "格式數异常（%d）｜%s" % (len(self.app.fmt_items),
                                                self.app.var_fmt_status.get()))
        vids = [i for i, it in enumerate(self.app.fmt_items) if it.kind == 1]
        auds = [i for i, it in enumerate(self.app.fmt_items) if it.kind == 2]
        self.assertTrue(vids and auds, "沒有純影/純音格式")
        self.app._toggle_format(vids[0])
        self.app._toggle_format(auds[0])
        f = parsing.ArgsText.get_format(self.app.var_args.get())
        self.assertTrue(f.startswith(self.app.fmt_items[vids[0]].code) and "+" in f,
                        "疊選未寫入 -f：%r" % f)
        self.assertIn("extra", self.app.var_args.get())     # 其他參數保留


if __name__ == "__main__":
    unittest.main(verbosity=2)
