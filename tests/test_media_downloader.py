"""純邏輯 4 檔的單元測試（docs/media-downloader-tkinter-plan.md §1.5）。

跑法（倉庫根目錄）：python -m unittest discover -s tests -v
直接執行：python tests/test_media_downloader.py
全程無 GUI、無網路；可在無顯示環境執行。
"""
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                "media-downloader"))

import config
import magnet
import parsing
import runner
from parsing import ArgsText, FormatItem


# ==================================================================== Config

class ConfigTests(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="md-cfg-")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def path(self):
        return os.path.join(self.tmp, "config.json")

    def test_default_created_on_first_load(self):
        """首次執行自動建立 config.json（僅 3 鍵、無 BOM），再讀一次完全一致。"""
        p = self.path()
        cfg = config.load(p)
        self.assertTrue(os.path.exists(p))
        self.assertEqual(sorted(cfg), ["engine", "options", "output_dir"])
        self.assertEqual(cfg["output_dir"], "")
        self.assertEqual(cfg["engine"], "ytdlp")
        self.assertEqual(len(cfg["options"]), 7)
        self.assertEqual(cfg["options"][0]["name"], "檔案下載 (aria2c)")
        with open(p, "rb") as f:
            raw = f.read()
        self.assertFalse(raw.startswith(b"\xef\xbb\xbf"))       # 無 BOM
        self.assertEqual(config.load(p), cfg)                   # 讀寫往返穩定

    def test_roundtrip_three_keys(self):
        p = self.path()
        cfg = config.load(p)
        cfg["output_dir"] = "D:\\dl"
        cfg["engine"] = config.ENGINE_ARIA2
        cfg["options"].append({"name": "自訂", "args": "-f 18"})
        config.save(cfg, p)
        cfg2 = config.load(p)
        self.assertEqual(cfg2["output_dir"], "D:\\dl")
        self.assertEqual(cfg2["engine"], "aria2c")
        self.assertEqual(cfg2["options"][-1], {"name": "自訂", "args": "-f 18"})
        self.assertEqual(len(cfg2["options"]), 8)

    def test_save_is_atomic_no_tmp_left(self):
        p = self.path()
        config.save({"output_dir": "x", "engine": "ytdlp", "options": []}, p)
        self.assertFalse(os.path.exists(p + ".tmp"))
        self.assertTrue(os.path.exists(p))

    def test_corrupt_json_falls_back(self):
        p = self.path()
        with open(p, "w", encoding="utf-8") as f:
            f.write("{ 這不是 JSON")
        cfg = config.load(p)
        self.assertEqual(cfg, config.default())

    def test_bad_types_fall_back_per_key(self):
        """讀入端對不合法型態逐鍵回退（非字串的 output_dir、未知 engine、壞選項）。"""
        p = self.path()
        with open(p, "w", encoding="utf-8") as f:
            f.write('{"output_dir": 123, "engine": "telnet", '
                    '"options": [{"name": "ok", "args": "a"}, '
                    '{"name": 5, "args": "b"}, "不是選項"]}')
        cfg = config.load(p)
        self.assertEqual(cfg["output_dir"], "")
        self.assertEqual(cfg["engine"], "ytdlp")
        self.assertEqual(cfg["options"], [{"name": "ok", "args": "a"}])

    def test_pipe_and_quote_option_names(self):
        p = self.path()
        cfg = config.load(p)
        name = 'a|b "quoted" 測試'
        cfg["options"].append({"name": name, "args": '-o "%(title)s.%(ext)s"'})
        config.save(cfg, p)
        cfg2 = config.load(p)
        self.assertEqual(cfg2["options"][-1]["name"], name)
        self.assertEqual(cfg2["options"][-1]["args"], '-o "%(title)s.%(ext)s"')

    def test_resolve_output_dir(self):
        home = os.path.expanduser("~")
        self.assertEqual(config.resolve_output_dir({"output_dir": ""}),
                         os.path.join(home, "Downloads"))
        self.assertEqual(config.resolve_output_dir({"output_dir": "   "}),
                         os.path.join(home, "Downloads"))
        self.assertEqual(config.resolve_output_dir({"output_dir": "D:\\Downloads"}),
                         "D:\\Downloads")                       # 絕對路徑不動
        self.assertEqual(config.resolve_output_dir({"output_dir": "sub dir"}),
                         os.path.normpath(os.path.join(config.BASE_DIR, "sub dir")))
        expanded = config.resolve_output_dir({"output_dir": "%USERPROFILE%\\dl"})
        self.assertEqual(expanded, os.path.normpath(os.path.join(home, "dl")))


# ==================================================================== ArgsText

class ArgsTextNormTests(unittest.TestCase):

    def test_norm(self):
        self.assertEqual(ArgsText.norm("  a\tb\n c   d  "), "a b c d")
        self.assertEqual(ArgsText.norm(""), "")
        self.assertEqual(ArgsText.norm(None), "")
        self.assertEqual(ArgsText.norm("單一"), "單一")

    def test_has_add_remove(self):
        self.assertTrue(ArgsText.has("-f 18  -x", "-f 18"))
        self.assertFalse(ArgsText.has("-f 18", "-f 180"))
        self.assertEqual(ArgsText.add("-x -y", "-f 18"), "-x -y -f 18")
        self.assertEqual(ArgsText.add("-f 18", "-f 18"), "-f 18")      # 已有不再加
        self.assertEqual(ArgsText.remove("a -f 18 b -f 18 c", "-f 18"), "a b c")
        self.assertEqual(ArgsText.remove("-x", ""), "-x")

    def test_remove_keeps_quoted_token_intact(self):
        self.assertEqual(ArgsText.remove('a --downloader-args "aria2c:-x4" b',
                                          '--downloader-args "aria2c:-x4"'), "a b")


class FormatArgTests(unittest.TestCase):

    def test_get_format(self):
        self.assertEqual(ArgsText.get_format("-f 18"), "18")
        self.assertEqual(ArgsText.get_format('--format "140+137"'), "140+137")
        self.assertEqual(ArgsText.get_format("-f=best"), "best")
        self.assertEqual(ArgsText.get_format("--no-format"), "")       # 前綴不誤判
        self.assertEqual(ArgsText.get_format(None), "")

    def test_set_format_replaces_and_moves_first(self):
        self.assertEqual(ArgsText.set_format("extra --format=18 tail", "140+137"),
                         "-f 140+137 extra tail")                # + 不需引號
        self.assertEqual(ArgsText.set_format("-x -f sb0 -y", "137"), "-f 137 -x -y")

    def test_set_format_append_when_missing(self):
        self.assertEqual(ArgsText.set_format("a b", "18"), "-f 18 a b")
        self.assertEqual(ArgsText.set_format("", "18"), "-f 18")

    def test_set_format_quotes_special(self):
        # 含空白 / & 等字元才加引號；"+" 不用
        self.assertEqual(ArgsText.set_format("a", "bv+ba/best"), "-f bv+ba/best a")
        self.assertEqual(ArgsText.set_format("a", "x y&z"), '-f "x y&z" a')

    def test_set_format_empty_removes(self):
        self.assertEqual(ArgsText.set_format("-f 18 other --x", ""), "other --x")
        self.assertEqual(ArgsText.set_format("nothing", ""), "nothing")


class SelectFileTests(unittest.TestCase):

    def test_get_set_both_writings(self):
        self.assertEqual(ArgsText.get_select_file("--select-file=1,3-5,9 -x"), "1,3-5,9")
        self.assertEqual(ArgsText.get_select_file("--select-file 1-3"), "1-3")
        self.assertEqual(ArgsText.get_select_file("--no-select"), "")
        self.assertEqual(ArgsText.set_select_file("-x", "1,3-5,9"), "-x --select-file=1,3-5,9")
        self.assertEqual(ArgsText.set_select_file("--select-file=2 -x", "1,3"),
                         "--select-file=1,3 -x")

    def test_set_empty_removes(self):
        self.assertEqual(ArgsText.set_select_file("-a --select-file=1,2 -b", ""),
                         "-a -b")
        self.assertEqual(ArgsText.set_select_file("-a", ""), "-a")

    def test_expand_selection(self):
        self.assertEqual(ArgsText.expand_selection("1,3-5,9"), [1, 3, 4, 5, 9])
        self.assertEqual(ArgsText.expand_selection("2-1"), [])            # 反序忽略
        self.assertEqual(ArgsText.expand_selection("0"), [])              # 0 無效
        self.assertEqual(ArgsText.expand_selection("abc,,"), [])
        self.assertEqual(ArgsText.expand_selection("1 , 2-3"), [1, 2, 3])
        self.assertEqual(ArgsText.expand_selection(""), [])

    def test_compress_selection(self):
        self.assertEqual(ArgsText.compress_selection([1, 2, 3, 7, 9, 10]), "1-3,7,9-10")
        self.assertEqual(ArgsText.compress_selection([5]), "5")
        self.assertEqual(ArgsText.compress_selection([9, 3, 3, 1]), "1,3,9")  # 去重升冪
        self.assertEqual(ArgsText.compress_selection([]), "")

    def test_roundtrip_expand_compress(self):
        v = "1-3,7,9-10"
        self.assertEqual(ArgsText.compress_selection(ArgsText.expand_selection(v)), v)

    def test_has_output_option(self):
        self.assertTrue(ArgsText.has_output_option("-P D:\\dl"))
        self.assertTrue(ArgsText.has_output_option('-o "x.mp4"'))
        self.assertTrue(ArgsText.has_output_option("--paths=D:\\dl"))
        self.assertFalse(ArgsText.has_output_option("-f 18 -x"))
        self.assertFalse(ArgsText.has_output_option("--outputdir x"))     # 前綴不誤判


class SplitArgsTests(unittest.TestCase):
    """Windows 風格 split_args（禁 shlex：posix 會吃反斜線或留引號）。"""

    def test_backslash_path_preserved(self):
        self.assertEqual(parsing.split_args(r'C:\path\dir -f 18'),
                         [r"C:\path\dir", "-f", "18"])

    def test_quoted_value_with_spaces(self):
        self.assertEqual(parsing.split_args('--downloader-args "aria2c:-x4 -k2m"'),
                         ["--downloader-args", "aria2c:-x4 -k2m"])

    def test_escaped_quote_and_trailing_backslashes(self):
        self.assertEqual(parsing.split_args('"a \\" b"'), ['a " b'])   # \" → 字面引號
        self.assertEqual(parsing.split_args(r'"C:\dir\"'), ['C:\dir"'])  # 2n+1 反斜線 + 引號
        self.assertEqual(parsing.split_args(r'"C:\dir\\"'), ['C:\dir\\'])      # 2n 反斜線 + 引號
        self.assertEqual(parsing.split_args(r'"C:\dir"'), [r'C:\dir'])           # 結尾 0 反斜線

    def test_plain_and_empty(self):
        self.assertEqual(parsing.split_args("  -x4   -k2m "), ["-x4", "-k2m"])
        self.assertEqual(parsing.split_args(""), [])
        self.assertEqual(parsing.split_args("   "), [])
        self.assertEqual(parsing.split_args('a"b c"d'), ["ab cd"])
        self.assertEqual(parsing.split_args("-o %(title)s.%(ext)s"),
                         ["-o", "%(title)s.%(ext)s"])


# ==================================================================== ParseUrls

class ParseUrlsTests(unittest.TestCase):

    def test_filter_dedup_comments(self):
        text = ("# 註解行\n"
                "https://a.com/1\n"
                "HTTPS://A.COM/1\n"                    # 去重（不分大小寫）
                "http://b.com/x?y=1\n"
                "ftp://c.com\n"                        # 非 http(s) 丟棄
                "javascript:alert(1)\n"
                "magnet:?xt=urn:btih:0123456789ABCDEF0123456789ABCDEF01234567\n"
                "不是連結\n")
        self.assertEqual(parsing.parse_urls(text), [
            "https://a.com/1",
            "http://b.com/x?y=1",
            "magnet:?xt=urn:btih:0123456789ABCDEF0123456789ABCDEF01234567"])

    def test_comment_token_ignored(self):
        # "#" 註解以 token 為單位：井號開頭的整個 token 忽略，同列後續 token 不受影響
        self.assertEqual(parsing.parse_urls("#https://a.com/1 https://b.com/2"),
                         ["https://b.com/2"])

    def test_quote_sanitized(self):
        self.assertEqual(parsing.parse_urls('https://x/"evil'),
                         ["https://x/%22evil"])

    def test_magnet_requires_valid_hash(self):
        bad = "magnet:?xt=urn:btih:" + "a" * 39        # 39 位 → 無效
        self.assertEqual(parsing.parse_urls(bad), [])

    def test_write_batch_file_no_bom(self):
        tmp = tempfile.mkdtemp(prefix="md-batch-")
        try:
            p = parsing.write_batch_file(["https://a.com/1",
                                          "magnet:?xt=urn:btih:" + "0" * 40],
                                         path=os.path.join(tmp, "list.txt"))
            with open(p, "rb") as f:
                raw = f.read()
            self.assertFalse(raw.startswith(b"\xef\xbb\xbf"))       # 無 BOM
            self.assertEqual(raw.decode("utf-8"),
                             "https://a.com/1\r\nmagnet:?xt=urn:btih:" + "0" * 40 + "\r\n")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_write_batch_file_default_temp_path(self):
        p = parsing.write_batch_file(["https://a.com/1"])
        try:
            self.assertTrue(os.path.dirname(p), tempfile.gettempdir())
            self.assertIn("media-downloader-batch-", os.path.basename(p))
        finally:
            os.remove(p)


# ==================================================================== ParseFormats

def _ljust_row(widths, cells):
    return "".join(c.ljust(w) for c, w in zip(cells, widths)).rstrip()


class ParseFormatsTests(unittest.TestCase):

    W = (9, 6, 12, 5, 4, 8, 10, 9, 10, 14)

    def sample(self):
        names = ("ID", "EXT", "RESOLUTION", "FPS", "CH", "TBR",
                 "FILESIZE", "VCODEC", "ACODEC", "MORE INFO")
        hdr = _ljust_row(self.W, names)
        sep = "─" * 60
        rows = [
            ("sb0", "mhtml", "48x27", "1", "", "0k", "0", "images", "images",
             "storyboard"),                                   # storyboard 跳過
            ("140", "m4a", "audio only", "", "", "129k", "3.43MiB", "unknown",
             "mp4a.40.2", "medium,orig"),                     # 純音訊
            ("160", "mp4", "256x144", "12", "", "110k", "2.73MiB", "avc1",
             "unknown", "video only"),                        # 純視訊
            ("137", "mp4", "1280x720", "24", "", "2000k", "49.78MiB", "avc1",
             "unknown", "video only"),
            ("18", "mp4", "640x360", "24", "", "500k", "12.45MiB", "avc1",
             "mp4a.40.2", "medium"),                          # 影音合一；CH 整欄空 → 剔除
        ]
        lines = ["[info] Listing available formats...", hdr, sep]
        lines += [_ljust_row(self.W, r) for r in rows]
        lines.append("[info] done")
        return "\n".join(lines)

    def test_parse(self):
        headers, items = parsing.parse_formats(self.sample())
        # CH 整欄皆空 → 剔除；FPS 有值 → 保留；MORE INFO → MORE_INFO → MORE INFO
        self.assertEqual(headers, ["ID", "EXT", "RESOLUTION", "FPS", "TBR",
                                   "FILESIZE", "VCODEC", "ACODEC", "MORE INFO"])
        self.assertEqual([i.code for i in items], ["140", "160", "137", "18"])
        self.assertEqual([i.kind for i in items],
                         [FormatItem.KIND_AUDIO, FormatItem.KIND_VIDEO,
                          FormatItem.KIND_VIDEO, FormatItem.KIND_COMBINED])
        self.assertEqual(items[0].cells,
                         ["140", "m4a", "audio only", "", "129k", "3.43MiB",
                          "unknown", "mp4a.40.2", "medium,orig"])
        self.assertEqual(items[3].cells,
                         ["18", "mp4", "640x360", "24", "500k", "12.45MiB",
                          "avc1", "mp4a.40.2", "medium"])

    def test_no_header(self):
        self.assertEqual(parsing.parse_formats("yt-dlp: command not found"), ([], []))
        self.assertEqual(parsing.parse_formats(""), ([], []))
        self.assertEqual(parsing.parse_formats(None), ([], []))

    def test_id_only_rows_kept(self):
        out = ("ID  EXT\n"
               "──────\n"
               "18  mp4\n")
        headers, items = parsing.parse_formats(out)
        self.assertEqual(headers, ["ID", "EXT"])
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].code, "18")


# ==================================================================== Magnet / Bencode

class MagnetTests(unittest.TestCase):

    def test_is_magnet(self):
        good = ["magnet:?xt=urn:btih:0123456789ABCDEF0123456789ABCDEF01234567",
                "MAGNET:?XT=URN:BTIH:" + "0123456789ABCDEF0123456789ABCDEF01234567",
                "magnet:?dn=x&xt=urn:btih:0123456789abcdef0123456789abcdef01234567",
                "magnet:?xt=urn:btih:" + "A" * 32,            # base32
                "magnet:?xt=urn:btih:0123456789ABCDEF0123456789ABCDEF01234567&"]  # 尾隨 & 合法
        for u in good:
            self.assertTrue(magnet.is_magnet(u), u)
        bad = ["magnet:?xt=urn:btmh:" + "9" * 64,            # btmh 不算
               "http://a.com/",
               "magnet:?xt=urn:btih:" + "5" * 39,            # 39 位
               "magnet:?xt=urn:btih:" + "5" * 41,            # 41 位
               "urn:btih:" + "5" * 40,
               "", None]
        for u in bad:
            self.assertFalse(magnet.is_magnet(u), repr(u))

    def test_info_hash(self):
        u = "magnet:?xt=urn:btih:0123456789ABCDEF0123456789ABCDEF01234567"
        self.assertEqual(magnet.info_hash(u), "0123456789abcdef0123456789abcdef01234567")
        self.assertEqual(magnet.info_hash("https://a.com/"), "")

    def test_format_size(self):
        self.assertEqual(magnet.format_size(0), "0 B")
        self.assertEqual(magnet.format_size(418), "418 B")
        self.assertEqual(magnet.format_size(8079), "7.9 KiB")
        self.assertEqual(magnet.format_size(1149763647), "1.07 GiB")
        self.assertEqual(magnet.format_size(-5), "0 B")
        self.assertEqual(magnet.format_size(1024), "1.0 KiB")


def bs(s):
    b = s.encode("utf-8") if isinstance(s, str) else s
    return b"%d:" % len(b) + b


def bi(n):
    return b"i%de" % n


def bl(items):
    return b"l" + b"".join(items) + b"e"


def bd(pairs):
    return b"d" + b"".join(bs(k) + v for k, v in pairs) + b"e"


class BencodeTests(unittest.TestCase):

    def test_basic_types(self):
        self.assertEqual(magnet.bencode_parse(bi(5)), 5)
        self.assertEqual(magnet.bencode_parse(b"i-5e"), -5)
        self.assertEqual(magnet.bencode_parse(bs("spam")), b"spam")
        self.assertEqual(magnet.bencode_parse(bl([bi(1), bs("a")])), [1, b"a"])
        d = magnet.bencode_parse(bd([("a", bi(1)), ("b", bs("x"))]))
        self.assertEqual(d, {"a": 1, "b": b"x"})

    def test_nested(self):
        data = bd([("outer", bl([bd([("inner", bi(7))])]))])
        self.assertEqual(magnet.bencode_parse(data),
                         {"outer": [{"inner": 7}]})

    def test_guards(self):
        good = bd([("a", bi(1))])
        self.assertIsNone(magnet.bencode_parse(good[:-1]))            # 截斷
        self.assertIsNone(magnet.bencode_parse(b"d3:abc"))            # 字串宣告超過資料
        self.assertIsNone(magnet.bencode_parse(b"-3:abc"))            # 負長度
        self.assertIsNone(magnet.bencode_parse(b"i05e"))              # 前導零
        self.assertIsNone(magnet.bencode_parse(b"i" + b"9" * 40 + b"e"))   # 溢位
        self.assertIsNone(magnet.bencode_parse(b"999999999999:a"))    # 超大宣告長度
        self.assertIsNone(magnet.bencode_parse(bytes(21 * 1024 * 1024)))   # > 20 MB
        self.assertIsNone(magnet.bencode_parse(b""))                  # 空
        deep = b"l" * 70 + b"e" * 70
        self.assertIsNone(magnet.bencode_parse(deep))                 # 深度 > 64
        ok = b"l" * 64 + b"e" * 64
        self.assertIsNotNone(magnet.bencode_parse(ok))                # 深度 64 恰可過
        self.assertIsNone(magnet.bencode_parse(good + b"x"))          # 尾端雜訊


class TorrentInfoTests(unittest.TestCase):

    def file(self, length, path, attr=None, use_utf8_path=False):
        d = [("length", bi(length))]
        if use_utf8_path:
            d.append(("path.utf-8", bl([bs(p) for p in path])))
        else:
            d.append(("path", bl([bs(p) for p in path])))
        if attr is not None:
            d.append(("attr", bs(attr)))
        return bd(d)

    def multi_torrent(self):
        info = bd([
            ("name", bs("root")),
            ("files", bl([
                self.file(100, ["root", "pad.bin"], attr="p"),           # BEP47 旗標 → 隱藏
                self.file(200, ["root", ".pad", "1"]),                   # .pad 路徑 → 隱藏
                self.file(300, ["root", "_____padding_file_0"]),         # BitComet 舊式 → 隱藏
                self.file(400, ["root", "real.mkv"], attr="h"),          # h 屬性 → 照常顯示
                self.file(500, ["root", "link"], attr="l"),               # 符號連結 → 隱藏
                self.file(600, ["root", "_____padding_file_x"], attr="x"),  # 有 attr 無 p → 顯示
                self.file(700, ["root", "中文檔.mkv"], use_utf8_path=True),  # path.utf-8 優先
            ]))])
        return bd([("info", info)])

    def test_multi_file(self):
        ti = magnet.torrent_info(self.multi_torrent())
        self.assertIsNotNone(ti)
        self.assertEqual(ti.root, "root")
        self.assertEqual(ti.name, "root")
        self.assertEqual(ti.total_length, 100 + 200 + 300 + 400 + 500 + 600 + 700)
        self.assertEqual(len(ti.entries), 7)
        self.assertEqual([e.index for e in ti.entries], [1, 2, 3, 4, 5, 6, 7])
        self.assertEqual([e.hidden for e in ti.entries],
                         [True, True, True, False, True, False, False])
        self.assertEqual([e.path for e in ti.visible],
                         ["real.mkv", "_____padding_file_x", "中文檔.mkv"])
        self.assertEqual(ti.visible[2].length, 700)

    def test_single_file(self):
        info = bd([("name", bs("single.mkv")), ("length", bi(123))])
        ti = magnet.torrent_info(bd([("info", info)]))
        self.assertEqual(ti.root, "")
        self.assertEqual(ti.total_length, 123)
        self.assertEqual(len(ti.entries), 1)
        self.assertEqual((ti.entries[0].index, ti.entries[0].path,
                          ti.entries[0].length, ti.entries[0].hidden),
                         (1, "single.mkv", 123, False))

    def test_all_hidden_is_failure(self):
        info = bd([("name", bs("r")), ("files", bl([self.file(1, ["r", "a"], attr="p")]))])
        self.assertIsNone(magnet.torrent_info(bd([("info", info)])))

    def test_bad_structures(self):
        self.assertIsNone(magnet.torrent_info(b"not a torrent"))
        self.assertIsNone(magnet.torrent_info(bd([("nope", bi(1))])))          # 無 info
        info = bd([("name", bs("r")), ("files", bl([bi(1)]))])                 # files 元素非字典
        self.assertIsNone(magnet.torrent_info(bd([("info", info)])))
        info = bd([("name", bs("r")),                                          # length 負值
                   ("files", bl([bd([("length", bi(-5)),
                                     ("path", bl([bs("a")]))])]))])
        self.assertIsNone(magnet.torrent_info(bd([("info", info)])))

    def test_gbk_fallback_and_file_read(self):
        gbk_name = "簡中檔名.mkv".encode("gbk")
        info = bd([("name", bs("root")),
                   ("files", bl([bd([("length", bi(50)),
                                      ("path", bl([bs("root"), bs(gbk_name)]))])]))])
        data = bd([("info", info)])
        tmp = tempfile.mkdtemp(prefix="md-torrent-")
        try:
            p = os.path.join(tmp, "t.torrent")
            with open(p, "wb") as f:
                f.write(data)
            ti = magnet.torrent_info_file(p)
            self.assertEqual(ti.entries[0].path, "簡中檔名.mkv")
            self.assertIsNone(magnet.torrent_info_file(os.path.join(tmp, "沒有.torrent")))
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


# ==================================================================== DownloadCmd / Runner

class BuildCmdTests(unittest.TestCase):

    def test_ytdlp(self):
        cmd = runner.build_cmd("ytdlp", "yt-dlp", '-f 18 -o "x.%(ext)s"',
                               "D:\\dl", "b.txt")
        self.assertEqual(cmd, ["yt-dlp", "-f", "18", "-o", "x.%(ext)s",
                                "--batch-file", "b.txt"])        # 有 -o → 不補 -P

    def test_ytdlp_adds_output_dir(self):
        cmd = runner.build_cmd("ytdlp", "yt-dlp", "--write-thumbnail --skip-download",
                               "D:\\dl", "b.txt")
        self.assertEqual(cmd, ["yt-dlp", "--write-thumbnail", "--skip-download",
                                "-P", "D:\\dl", "--batch-file", "b.txt"])

    def test_ytdlp_downloader_args_split(self):
        cmd = runner.build_cmd("ytdlp", "yt-dlp",
                               'bestvideo+bestaudio/best --downloader aria2c '
                               '--downloader-args "aria2c:-x4 -k2m"',
                               "D:\\dl", "b.txt")
        self.assertEqual(cmd, ["yt-dlp", "bestvideo+bestaudio/best",
                               "--downloader", "aria2c",
                               "--downloader-args", "aria2c:-x4 -k2m",
                               "-P", "D:\\dl", "--batch-file", "b.txt"])

    def test_aria2c_summary_interval_appended(self):
        cmd = runner.build_cmd("aria2c", "aria2c", "-x4 -k2m", "D:\\dl", "b.txt")
        self.assertEqual(cmd, ["aria2c", "-x4", "-k2m", "--summary-interval=1",
                               "-d", "D:\\dl", "-i", "b.txt"])

    def test_aria2c_existing_interval_not_duplicated(self):
        cmd = runner.build_cmd("aria2c", "aria2c", "--summary-interval=5 -x4",
                               "D:\\dl", "b.txt")
        self.assertEqual(cmd, ["aria2c", "--summary-interval=5", "-x4",
                               "-d", "D:\\dl", "-i", "b.txt"])
        cmd = runner.build_cmd("aria2c", "aria2c", "--summary-interval 5",
                               "D:\\dl", "b.txt")
        self.assertNotIn("--summary-interval=1", cmd)

    def test_guards(self):
        with self.assertRaises(ValueError):
            runner.build_cmd("ytdlp", "yt-dlp", "", "D:\\dl", "")     # 空 batch 防護
        with self.assertRaises(ValueError):
            runner.build_cmd("gopher", "g", "", "D:\\dl", "b.txt")    # 未知引擎

    def test_apply_torrent_cache(self):
        magnet_url = "magnet:?xt=urn:btih:0123456789ABCDEF0123456789ABCDEF01234567"
        cache = {"0123456789abcdef0123456789abcdef01234567": "C:\\t\\hash.torrent"}
        urls = ["https://a.com/1", magnet_url,
                "magnet:?xt=urn:btih:" + "0" * 40]
        out = runner.apply_torrent_cache(urls, cache)
        self.assertEqual(out[0], "https://a.com/1")                     # http 原樣
        self.assertEqual(out[1], "C:\\t\\hash.torrent")                # 快取命中 → 換路徑
        self.assertEqual(out[2], urls[2])                              # 沒快取原樣
        self.assertEqual(runner.apply_torrent_cache([], cache), [])    # 空集合防護
        self.assertEqual(runner.apply_torrent_cache(urls, None), urls) # 無快取表原樣


class RunnerProcessTests(unittest.TestCase):
    """run_cmd / DownloadJob 的本機行程煙霧測試（不需要網路與 GUI）。"""

    def _drain(self, job, timeout=10):
        events = []
        import time
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                ev = job.queue.get(timeout=0.2)
            except Exception:
                if not job.running and not job._thread.is_alive():
                    break
                continue
            events.append(ev)
            if ev[0] == "done":
                break
        return events

    def test_find_tool_missing(self):
        self.assertIsNone(runner.find_tool("絕對不存在的工具-xyz-123"))

    def test_run_cmd_ok(self):
        started, code, so, se, timed_out = runner.run_cmd(
            [sys.executable, "-c", "print('hi')"], timeout=15)
        self.assertTrue(started)
        self.assertEqual(code, 0)
        self.assertIn("hi", so)
        self.assertFalse(timed_out)

    def test_run_cmd_missing_exe(self):
        started = runner.run_cmd(["絕對不存在-xyz"], timeout=5)[0]
        self.assertFalse(started)

    def test_run_cmd_timeout_kills(self):
        started, code, so, se, timed_out = runner.run_cmd(
            [sys.executable, "-c", "import time; time.sleep(60)"], timeout=0.5)
        self.assertTrue(started)
        self.assertTrue(timed_out)
        self.assertNotEqual(code, 0)

    def test_download_job_events(self):
        job = runner.DownloadJob(
            [sys.executable, "-c",
             "import sys; sys.stdout.write('prog\\r'); print('done')"])
        self.assertTrue(job.start())
        events = self._drain(job)
        kinds = [(k, v) for k, v in events if k != "done"]
        self.assertIn(("status", "prog"), kinds)          # \r 片段 → status
        self.assertIn(("line", "done"), kinds)            # \n 完整行 → line
        self.assertEqual(events[-1], ("done", 0))
        self.assertFalse(job.running)

    def test_download_job_utf8_multibyte(self):
        job = runner.DownloadJob([sys.executable, "-c", "print('中文abc')"])
        self.assertTrue(job.start())
        events = self._drain(job)
        self.assertIn(("line", "中文abc"), [(k, v) for k, v in events])

    def test_download_job_cancel(self):
        job = runner.DownloadJob([sys.executable, "-c", "import time; time.sleep(60)"])
        self.assertTrue(job.start())
        self.assertTrue(job.running)
        job.cancel()
        events = self._drain(job, timeout=15)
        self.assertEqual(events[-1][0], "done")
        self.assertFalse(job.running)

    def test_download_job_start_failure(self):
        job = runner.DownloadJob(["絕對不存在-xyz"])
        self.assertFalse(job.start())
        self.assertFalse(job.running)


# ==================================================================== GUI（需顯示環境）

class GuiAppTests(unittest.TestCase):
    """App 骨架：引擎可用態（含 mock 不可用情境）、分頁切換穩定、捲軸自動隱藏。
    無顯示環境自動整組跳過；注入 cfg 時絕不會寫到真的 config.json。"""

    TOOLS_ALL = {"ytdlp": "C:/x/yt-dlp.exe", "aria2c": "C:/x/aria2c.exe",
                 "ffmpeg": None}
    TOOLS_NO_YT = {"ytdlp": None, "aria2c": "C:/x/aria2c.exe", "ffmpeg": None}
    TOOLS_NO_AR = {"ytdlp": "C:/x/yt-dlp.exe", "aria2c": None, "ffmpeg": None}
    TOOLS_NONE = {"ytdlp": None, "aria2c": None, "ffmpeg": None}

    @classmethod
    def setUpClass(cls):
        try:
            import tkinter as tk
            r = tk.Tk()
            r.destroy()
        except Exception:
            raise unittest.SkipTest("無顯示環境，跳過 GUI 測試")
        import gui
        import theme
        cls.tk, cls.gui, cls.theme = tk, gui, theme

    def make_app(self, tools, engine="ytdlp"):
        root = self.tk.Tk()
        self.theme.apply(root)
        cfg = {"output_dir": "", "engine": engine,
               "options": [{"name": "o", "args": "-f 18"}]}
        # 雙保險：測試中 config.save 一律攔下，端保不會碰真檔
        with mock.patch.object(config, "save") as save_mock:
            app = self.gui.App(root, tools=tools, cfg=cfg)
        save_mock.assert_not_called()
        self.addCleanup(root.destroy)
        app.root.update()
        return app

    def test_all_tools_available(self):
        app = self.make_app(self.TOOLS_ALL)
        self.assertEqual(app.rb_ytdlp.cget("text"), "yt-dlp")
        self.assertEqual(app.rb_aria2c.cget("text"), "aria2c")
        self.assertFalse(app.rb_ytdlp.instate(["disabled"]))
        self.assertEqual(app.var_engine.get(), "ytdlp")        # 依 cfg
        self.assertFalse(app.btn_download.instate(["disabled"]))

    def test_ytdlp_missing_mock(self):
        """mock：yt-dlp 不可用 → 單選鈕禁用 + ✘，自動改選 aria2c。"""
        app = self.make_app(self.TOOLS_NO_YT)
        self.assertTrue(app.rb_ytdlp.instate(["disabled"]))
        self.assertIn("✘", app.rb_ytdlp.cget("text"))
        self.assertFalse(app.rb_aria2c.instate(["disabled"]))
        self.assertNotIn("✘", app.rb_aria2c.cget("text"))
        self.assertEqual(app.var_engine.get(), "aria2c")        # 自動選唯一可用的
        self.assertEqual(app.cfg["engine"], "aria2c")
        self.assertFalse(app.btn_download.instate(["disabled"]))

    def test_aria2c_missing_mock(self):
        app = self.make_app(self.TOOLS_NO_AR)
        self.assertTrue(app.rb_aria2c.instate(["disabled"]))
        self.assertIn("✘", app.rb_aria2c.cget("text"))
        self.assertEqual(app.var_engine.get(), "ytdlp")

    def test_both_missing_mock(self):
        """mock：兩引擎皆不可用 → 錯誤提示一次、兩鈕禁用 ✘、下載禁用。"""
        with mock.patch.object(self.gui.messagebox, "showerror") as err:
            app = self.make_app(self.TOOLS_NONE)
        err.assert_called_once()                                # 啟動錯誤提示
        self.assertIn("yt-dlp", err.call_args[0][1])
        self.assertTrue(app.rb_ytdlp.instate(["disabled"]))
        self.assertTrue(app.rb_aria2c.instate(["disabled"]))
        self.assertIn("✘", app.rb_ytdlp.cget("text"))
        self.assertIn("✘", app.rb_aria2c.cget("text"))
        self.assertTrue(app.btn_download.instate(["disabled"]))

    def test_engine_switch_persists(self):
        app = self.make_app(self.TOOLS_ALL)
        with mock.patch.object(config, "save") as save_mock:
            app.rb_aria2c.invoke()
        self.assertEqual(app.var_engine.get(), "aria2c")
        self.assertEqual(app.cfg["engine"], "aria2c")
        save_mock.assert_not_called()                            # 注入 cfg 不落盤

    def test_tab_switch_no_resize(self):
        """切換分頁不改變視窗大小（高度永遠不跳動）。"""
        app = self.make_app(self.TOOLS_ALL)
        size0 = (app.root.winfo_width(), app.root.winfo_height())
        for tab in (app.tab_options, app.tab_log, app.tab_formats):
            app.notebook.select(tab)
            app.root.update()
            self.assertEqual(
                (app.root.winfo_width(), app.root.winfo_height()), size0)

    def test_font_fixed_11(self):
        """字型固定 Microsoft YaHei 11（不隨顯示縮放放大，與 C# 版同一標準）。"""
        self.assertEqual(self.theme.FONT_SIZE, 11)
        self.assertEqual(self.theme.FONT_FAMILY, "Microsoft YaHei")

    def test_notebook_tab_no_shrink_on_select(self):
        """分頁標籤選中前後 padding 一致（clam 預選 selected 會縮小，必須覆寫掉）。"""
        from tkinter import ttk
        app = self.make_app(self.TOOLS_ALL)
        style = ttk.Style(app.root)
        default = style.lookup("TNotebook.Tab", "padding")
        selected = style.lookup("TNotebook.Tab", "padding", ["selected"])
        active = style.lookup("TNotebook.Tab", "padding", ["active"])
        self.assertEqual(selected, self.theme.TAB_PAD)
        self.assertEqual(default, self.theme.TAB_PAD)
        self.assertEqual(active, self.theme.TAB_PAD)

    def test_treeview_heading_font_follows_theme(self):
        """表頭字體必須跟主題一致（clam 內建 TkHeadingFont 較小，會蓋過 "." 的預設）。"""
        from tkinter import ttk
        app = self.make_app(self.TOOLS_ALL)
        style = ttk.Style(app.root)
        res = style.lookup("Treeview.Heading", "font")
        self.assertIn("Microsoft YaHei", res)
        self.assertIn(str(self.theme.FONT_SIZE), res.split())
        self.assertEqual(style.lookup("Treeview", "font"), res)  # 與資料列同一套

    def test_scrollbar_autohide(self):
        """捲軸只在內容超過可視範圍時出現。"""
        app = self.make_app(self.TOOLS_ALL)
        self.assertEqual(app.sb_links_y.winfo_manager(), "")     # 空內容 → 隱藏
        self.assertEqual(app.sb_links_x.winfo_manager(), "")
        app.txt_links.insert("1.0", "\n".join("行 %d" % i for i in range(200)))
        app.root.update()
        self.assertEqual(app.sb_links_y.winfo_manager(), "grid")   # 超過高度 → 顯示
        app.txt_links.delete("1.0", "end")
        app.txt_links.insert("1.0", "x" * 5000)                 # 只超過寬度
        app.root.update()
        self.assertEqual(app.sb_links_x.winfo_manager(), "grid")
        self.assertEqual(app.sb_links_y.winfo_manager(), "")    # 高度沒超過 → 直向仍隱藏

    def test_log_scrollbar_autohide(self):
        app = self.make_app(self.TOOLS_ALL)
        app.notebook.select(app.tab_log)
        app.root.update()
        app.log("單行")
        app.root.update()
        self.assertEqual(app.log_sb_y.winfo_manager(), "")    # 沒超過高度 → 隱藏
        for i in range(200):
            app.log("行 %d" % i)
        app.root.update()
        self.assertEqual(app.log_sb_y.winfo_manager(), "grid")  # 超過 → 顯示


if __name__ == "__main__":
    unittest.main(verbosity=2)
