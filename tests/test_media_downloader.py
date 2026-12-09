"""純邏輯 4 檔的單元測試（docs/media-downloader-tkinter-plan.md §1.5）。

跑法（倉庫根目錄）：python -m unittest discover -s tests -v
直接執行：python tests/test_media_downloader.py
預設全程零子行程、零可見視窗（GUI 測試的視窗都是 withdrawn）；
需要真實子行程的 runner 測試設 MD_PROC_TESTS=1 才跑。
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
from parsing import FormatItem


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
        self.assertEqual(sorted(cfg), ["engine", "fmt_headers", "options", "output_dir"])
        self.assertEqual(cfg["output_dir"], "")
        self.assertEqual(cfg["engine"], "ytdlp")
        self.assertEqual(cfg["fmt_headers"], [])
        self.assertEqual(len(cfg["options"]), 7)
        self.assertEqual(cfg["options"][0]["name"], "檔案下載 (aria2c)")
        with open(p, "rb") as f:
            raw = f.read()
        self.assertFalse(raw.startswith(b"\xef\xbb\xbf"))       # 無 BOM
        self.assertEqual(config.load(p), cfg)                   # 讀寫往返穩定

    def test_roundtrip_four_keys(self):
        p = self.path()
        cfg = config.load(p)
        cfg["output_dir"] = "D:\\dl"
        cfg["engine"] = config.ENGINE_ARIA2
        cfg["options"].append({"name": "自訂", "args": "-f 18"})
        cfg["fmt_headers"] = ["ID", "EXT", "CH", "PROTO", "TBR"]
        config.save(cfg, p)
        cfg2 = config.load(p)
        self.assertEqual(cfg2["output_dir"], "D:\\dl")
        self.assertEqual(cfg2["engine"], "aria2c")
        self.assertEqual(cfg2["options"][-1], {"name": "自訂", "args": "-f 18"})
        self.assertEqual(cfg2["fmt_headers"], ["ID", "EXT", "CH", "PROTO", "TBR"])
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
        """讀入端對不合法型態逐鍵回退（非字串的 output_dir、未知 engine、壞選項、壞表頭）。"""
        p = self.path()
        with open(p, "w", encoding="utf-8") as f:
            f.write('{"output_dir": 123, "engine": "telnet", '
                    '"options": [{"name": "ok", "args": "a"}, '
                    '{"name": 5, "args": "b"}, "不是選項"], '
                    '"fmt_headers": ["ID", 7, null, "", "EXT"]}')
        cfg = config.load(p)
        self.assertEqual(cfg["output_dir"], "")
        self.assertEqual(cfg["engine"], "ytdlp")
        self.assertEqual(cfg["options"], [{"name": "ok", "args": "a"}])
        self.assertEqual(cfg["fmt_headers"], ["ID", "EXT"])   # 非字串 / 空欄位剔除

    def test_pipe_and_quote_option_names(self):
        p = self.path()
        cfg = config.load(p)
        name = 'a|b "quoted" 測試'
        cfg["options"].append({"name": name, "args": '-o "%(title)s.%(ext)s"'})
        config.save(cfg, p)
        cfg2 = config.load(p)
        self.assertEqual(cfg2["options"][-1]["name"], name)
        self.assertEqual(cfg2["options"][-1]["args"], '-o "%(title)s.%(ext)s"')

    def test_empty_lists_stay_empty(self):
        """options / fmt_headers 刪光存空清單 → 讀回也是空（不會復活預設）。"""
        p = self.path()
        cfg = config.load(p)
        cfg["options"] = []
        cfg["fmt_headers"] = []
        config.save(cfg, p)
        cfg2 = config.load(p)
        self.assertEqual(cfg2["options"], [])
        self.assertEqual(cfg2["fmt_headers"], [])

    def test_parse_output_dir(self):
        """輸入體檢：空 → ""；絕對 / 環境變數 → 正規化；相對名稱 → None（擋下）。"""
        home = os.path.expanduser("~")
        self.assertEqual(config.parse_output_dir(""), "")
        self.assertEqual(config.parse_output_dir("  "), "")
        self.assertIsNone(config.parse_output_dir("R"))      # 純名稱：不猜基準
        self.assertIsNone(config.parse_output_dir("a\\b"))
        self.assertEqual(config.parse_output_dir("D:\\x\\..\\y"), "D:\\y")
        self.assertEqual(config.parse_output_dir('"C:\\Users\\artin\\Downloads\\t"'),
                         "C:\\Users\\artin\\Downloads\\t")
        self.assertEqual(config.parse_output_dir("%USERPROFILE%\\dl"),
                         os.path.normpath(os.path.join(home, "dl")))


# ==================================================================== ArgsText

class ArgsTextNormTests(unittest.TestCase):

    def test_norm(self):
        self.assertEqual(parsing.norm("  a\tb\n c   d  "), "a b c d")
        self.assertEqual(parsing.norm(""), "")
        self.assertEqual(parsing.norm(None), "")
        self.assertEqual(parsing.norm("單一"), "單一")

    def test_has_add_remove(self):
        self.assertTrue(parsing.has("-f 18  -x", "-f 18"))
        self.assertFalse(parsing.has("-f 18", "-f 180"))
        self.assertEqual(parsing.add("-x -y", "-f 18"), "-x -y -f 18")
        self.assertEqual(parsing.add("-f 18", "-f 18"), "-f 18")      # 已有不再加
        self.assertEqual(parsing.remove("a -f 18 b -f 18 c", "-f 18"), "a b c")
        self.assertEqual(parsing.remove("-x", ""), "-x")

    def test_remove_keeps_quoted_token_intact(self):
        self.assertEqual(parsing.remove('a --downloader-args "aria2c:-x4" b',
                                          '--downloader-args "aria2c:-x4"'), "a b")

    def test_token_level_matching(self):
        """token 級比對：引號内含空白不誤中、貼近 / = 寫法認得、子字組不誤判。"""
        # 舊子字串比對會誤中：-k2m 只是引號值裡的一段，不是獨立選項
        self.assertFalse(parsing.has('a "b -k2m c" d', "-k2m"))
        self.assertTrue(parsing.has('--downloader-args "aria2c:-x4 -k2m"',
                                     '--downloader-args "aria2c:-x4 -k2m"'))
        # 引號內含空白的 token：移除後重組會自動補引號
        self.assertEqual(parsing.remove('-f 18 --downloader-args "a b" -x',
                                          '--downloader-args "a b"'),
                         '-f 18 -x')

    def test_has_output_option_attached_forms(self):
        """-o"x" / -Pdir / --output= 這些貼近寫法都算指定了輸出位置。"""
        self.assertTrue(parsing.has_output_option('-o"%(title)s.%(ext)s"'))
        self.assertTrue(parsing.has_output_option("-PD:\\dl"))
        self.assertTrue(parsing.has_output_option("--output=x"))
        self.assertFalse(parsing.has_output_option("--output-na-template t"))

    def test_has_option(self):
        """單一選項存在判定：精確 / = / 短選項貼近都算；純前綴不誤判。"""
        self.assertTrue(parsing.has_option("-d D:\\dl", "-d"))
        self.assertTrue(parsing.has_option("-dD:\\dl", "-d"))            # 短選項貼近值
        self.assertTrue(parsing.has_option("--dir=D:\\dl", "--dir"))     # = 寫法
        self.assertTrue(parsing.has_option("--dir D:\\dl", "--dir"))
        self.assertFalse(parsing.has_option("--dirx a", "--dir"))         # 純前綴不誤判
        self.assertFalse(parsing.has_option("-x4", "-d"))
        self.assertFalse(parsing.has_option("", "-d"))

    def test_single_quotes_are_literal_windows(self):
        """Windows 不認單引號：解析與切詞同一套現實，不虚構 Unix 式 quoting。"""
        self.assertEqual(parsing.get_format("-f 'bv'"), "'bv'")
        self.assertEqual(parsing.split_args("-f 'bv'"), ["-f", "'bv'"])


class FormatArgTests(unittest.TestCase):

    def test_get_format(self):
        self.assertEqual(parsing.get_format("-f 18"), "18")
        self.assertEqual(parsing.get_format('--format "140+137"'), "140+137")
        self.assertEqual(parsing.get_format("-f=best"), "best")
        self.assertEqual(parsing.get_format("--no-format"), "")       # 前綴不誤判
        self.assertEqual(parsing.get_format(None), "")

    def test_set_format_replaces_and_moves_first(self):
        self.assertEqual(parsing.set_format("extra --format=18 tail", "140+137"),
                         "-f 140+137 extra tail")                # + 不需引號
        self.assertEqual(parsing.set_format("-x -f sb0 -y", "137"), "-f 137 -x -y")

    def test_set_format_append_when_missing(self):
        self.assertEqual(parsing.set_format("a b", "18"), "-f 18 a b")
        self.assertEqual(parsing.set_format("", "18"), "-f 18")

    def test_set_format_quotes_special(self):
        # 含空白 / & 等字元才加引號；"+" 不用
        self.assertEqual(parsing.set_format("a", "bv+ba/best"), "-f bv+ba/best a")
        self.assertEqual(parsing.set_format("a", "x y&z"), '-f "x y&z" a')

    def test_set_format_empty_removes(self):
        self.assertEqual(parsing.set_format("-f 18 other --x", ""), "other --x")
        self.assertEqual(parsing.set_format("nothing", ""), "nothing")


class SelectFileTests(unittest.TestCase):

    def test_get_set_both_writings(self):
        self.assertEqual(parsing.get_select_file("--select-file=1,3-5,9 -x"), "1,3-5,9")
        self.assertEqual(parsing.get_select_file("--select-file 1-3"), "1-3")
        self.assertEqual(parsing.get_select_file("--no-select"), "")
        self.assertEqual(parsing.set_select_file("-x", "1,3-5,9"), "-x --select-file=1,3-5,9")
        self.assertEqual(parsing.set_select_file("--select-file=2 -x", "1,3"),
                         "--select-file=1,3 -x")

    def test_set_empty_removes(self):
        self.assertEqual(parsing.set_select_file("-a --select-file=1,2 -b", ""),
                         "-a -b")
        self.assertEqual(parsing.set_select_file("-a", ""), "-a")

    def test_expand_selection(self):
        self.assertEqual(parsing.expand_selection("1,3-5,9"), [1, 3, 4, 5, 9])
        self.assertEqual(parsing.expand_selection("2-1"), [])            # 反序忽略
        self.assertEqual(parsing.expand_selection("0"), [])              # 0 無效
        self.assertEqual(parsing.expand_selection("abc,,"), [])
        self.assertEqual(parsing.expand_selection("1 , 2-3"), [1, 2, 3])
        self.assertEqual(parsing.expand_selection(""), [])

    def test_compress_selection(self):
        self.assertEqual(parsing.compress_selection([1, 2, 3, 7, 9, 10]), "1-3,7,9-10")
        self.assertEqual(parsing.compress_selection([5]), "5")
        self.assertEqual(parsing.compress_selection([9, 3, 3, 1]), "1,3,9")  # 去重升冪
        self.assertEqual(parsing.compress_selection([]), "")

    def test_roundtrip_expand_compress(self):
        v = "1-3,7,9-10"
        self.assertEqual(parsing.compress_selection(parsing.expand_selection(v)), v)

    def test_has_output_option(self):
        self.assertTrue(parsing.has_output_option("-P D:\\dl"))
        self.assertTrue(parsing.has_output_option('-o "x.mp4"'))
        self.assertTrue(parsing.has_output_option("--paths=D:\\dl"))
        self.assertFalse(parsing.has_output_option("-f 18 -x"))
        self.assertFalse(parsing.has_output_option("--outputdir x"))     # 前綴不誤判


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
        self.assertEqual(parsing.split_args(r'"C:\dir\"'), [r'C:\dir"'])  # 2n+1 反斜線 + 引號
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

    def test_hex_hash(self):
        h40 = "0123456789ABCDEF0123456789ABCDEF01234567"
        self.assertEqual(magnet.hex_hash(h40), h40.lower())
        self.assertEqual(magnet.hex_hash("A" * 32), "00" * 20)   # 32 base32 → 40 hex
        self.assertEqual(magnet.hex_hash("bad"), "")

    def test_fetch_cache_valid_and_reject_html(self):
        raw = bd([("info", bd([("length", bi(42)), ("name", bs("a.bin"))]))])
        import gzip

        class FakeResp:
            def __init__(self, body, enc=""):
                self._body = body
                self.headers = {"Content-Encoding": enc} if enc else {}

            def read(self, _n=-1):
                return self._body

            def __enter__(self):
                return self

            def __exit__(self, *_a):
                return False

        h = "0123456789abcdef0123456789abcdef01234567"
        with mock.patch("urllib.request.urlopen", return_value=FakeResp(gzip.compress(raw), "gzip")):
            data, ti = magnet.fetch_cache(h)
        self.assertEqual(data, raw)
        self.assertIsNotNone(ti)
        self.assertEqual(ti.visible[0].path, "a.bin")

        with mock.patch("urllib.request.urlopen", return_value=FakeResp(b"<html>404</html>")):
            data, ti = magnet.fetch_cache(h)
        self.assertIsNone(data)
        self.assertIsNone(ti)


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
        self.assertIsNone(magnet.bencode_parse(b"i-0e"))              # -0 不合法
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
                                "--encoding", "utf-8", "--batch-file", "b.txt"])  # 有 -o → 不補 -P

    def test_ytdlp_adds_output_dir(self):
        cmd = runner.build_cmd("ytdlp", "yt-dlp", "--write-thumbnail --skip-download",
                               "D:\\dl", "b.txt")
        self.assertEqual(cmd, ["yt-dlp", "--write-thumbnail", "--skip-download",
                                "--encoding", "utf-8", "-P", "D:\\dl", "--batch-file", "b.txt"])

    def test_ytdlp_downloader_args_split(self):
        cmd = runner.build_cmd("ytdlp", "yt-dlp",
                               'bestvideo+bestaudio/best --downloader aria2c '
                               '--downloader-args "aria2c:-x4 -k2m"',
                               "D:\\dl", "b.txt")
        self.assertEqual(cmd, ["yt-dlp", "bestvideo+bestaudio/best",
                               "--downloader", "aria2c",
                               "--downloader-args", "aria2c:-x4 -k2m",
                               "--encoding", "utf-8",
                               "-P", "D:\\dl", "--batch-file", "b.txt"])

    def test_ytdlp_existing_encoding_not_duplicated(self):
        """使用者參數列已給 --encoding → 不再重複補（尊重其設定）。"""
        cmd = runner.build_cmd("ytdlp", "yt-dlp", "--encoding big5", "D:\\dl", "b.txt")
        self.assertEqual(cmd.count("--encoding"), 1)          # 使用者的保留、不重複補
        cmd = runner.build_cmd("ytdlp", "yt-dlp", "--encoding=cp950",
                               "D:\\dl", "b.txt")
        self.assertEqual(sum(1 for a in cmd
                             if a == "--encoding" or a.startswith("--encoding=")),
                         1)                                   # = 寫法同樣不重複
        self.assertIn("--encoding=cp950", cmd)

    def test_aria2c_summary_interval_appended(self):
        cmd = runner.build_cmd("aria2c", "aria2c", "-x4 -k2m", "D:\\dl", "b.txt")
        self.assertEqual(cmd, ["aria2c", "-x4", "-k2m", "--summary-interval=0",
                               "--enable-color=false", "--seed-time=0",
                               "-d", "D:\\dl", "-i", "b.txt"])

    def test_aria2c_user_dir_not_overridden(self):
        """使用者自帶 -d/--dir → 不再補 -d（同 ytdlp 的 -P 檢查；aria2c 重複 -d 是後者勝）。"""
        cmd = runner.build_cmd("aria2c", "aria2c", "-x4 -d E:\\x", "D:\\dl", "b.txt")
        self.assertEqual(cmd.count("-d"), 1)
        self.assertEqual(cmd[cmd.index("-d") + 1], "E:\\x")
        cmd = runner.build_cmd("aria2c", "aria2c", "--dir=E:\\x", "D:\\dl", "b.txt")
        self.assertNotIn("D:\\dl", cmd)

    def test_aria2c_existing_interval_not_duplicated(self):
        cmd = runner.build_cmd("aria2c", "aria2c", "--summary-interval=5 -x4",
                               "D:\\dl", "b.txt")
        self.assertEqual(cmd, ["aria2c", "--summary-interval=5", "-x4",
                               "--enable-color=false", "--seed-time=0",
                               "-d", "D:\\dl", "-i", "b.txt"])
        cmd = runner.build_cmd("aria2c", "aria2c", "--summary-interval 5 --seed-ratio=2.0",
                               "D:\\dl", "b.txt")
        self.assertNotIn("--summary-interval=0", cmd)
        self.assertNotIn("--seed-time=0", cmd)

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

    def test_find_tool_missing(self):
        self.assertIsNone(runner.find_tool("絕對不存在的工具-xyz-123"))


@unittest.skipUnless(os.environ.get("MD_PROC_TESTS"),
                     "真實子行程測試：設 MD_PROC_TESTS=1 才跑（預設測試零子行程）")
class RunnerProcessTests(unittest.TestCase):
    """run_cmd / DownloadJob 對真實子行程的煙霧測試（不需要網路與 GUI）。
    這裡會真的 spawn python 子行程，故預設跳過，需要時設 MD_PROC_TESTS=1。"""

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

    def test_find_tool_missing_real(self):
        """真實 PATH 上找得到 python（自身所在）：驗證 shutil.which 路徑回傳非空。"""
        self.assertTrue(runner.find_tool("python"))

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
        # 全類共用一顆 root：Tk() 建立與 theme.apply 是每測試的最大成本，
        # 換 App 不換 root（make_app 會先清掉上一個 App 的 widget）
        cls._root = cls.tk.Tk()
        cls._root.withdraw()
        cls.theme.apply(cls._root)

    @classmethod
    def tearDownClass(cls):
        try:
            cls._root.destroy()
        except Exception:
            pass

    def make_app(self, tools, engine="ytdlp"):
        for w in self._root.winfo_children():
            w.destroy()               # 舊 App 的 widget 清乾淨，root 與主題重用
        cfg = {"output_dir": "", "engine": engine,
               "options": [{"name": "o", "args": "-f 18"}]}
        # 雙保險：測試中 config.save 一律攔下，端保不會碰真檔
        with mock.patch.object(config, "save") as save_mock:
            app = self.gui.App(self._root, tools=tools, cfg=cfg)
        save_mock.assert_not_called()
        app.root.update()
        return app

    def test_all_tools_available(self):
        app = self.make_app(self.TOOLS_ALL)
        self.assertEqual(list(app.cb_engine.cget("values")), ["yt-dlp", "aria2c"])
        self.assertFalse(app.cb_engine.instate(["disabled"]))
        self.assertEqual(app.var_engine.get(), "ytdlp")        # 依 cfg
        self.assertEqual(app.var_engine_label.get(), "yt-dlp")
        self.assertFalse(app.btn_download.instate(["disabled"]))

    def test_ytdlp_missing_mock(self):
        """mock：yt-dlp 不可用 → 下拉選單只剩 aria2c 並鎖定，自動改選 aria2c。"""
        app = self.make_app(self.TOOLS_NO_YT)
        self.assertEqual(list(app.cb_engine.cget("values")), ["aria2c"])
        self.assertTrue(app.cb_engine.instate(["disabled"]))
        self.assertEqual(app.var_engine.get(), "aria2c")        # 自動選唯一可用的
        self.assertEqual(app.var_engine_label.get(), "aria2c")
        self.assertEqual(app.cfg["engine"], "aria2c")
        self.assertFalse(app.btn_download.instate(["disabled"]))

    def test_aria2c_missing_mock(self):
        app = self.make_app(self.TOOLS_NO_AR)
        self.assertEqual(list(app.cb_engine.cget("values")), ["yt-dlp"])
        self.assertTrue(app.cb_engine.instate(["disabled"]))
        self.assertEqual(app.var_engine.get(), "ytdlp")
        self.assertEqual(app.var_engine_label.get(), "yt-dlp")

    def test_both_missing_mock(self):
        """mock：兩引擎皆不可用 → 狀態列紅字提示（不彈窗）、下拉與下載禁用。"""
        app = self.make_app(self.TOOLS_NONE)
        self.assertIn("找不到 yt-dlp 與 aria2c", app.var_status.get())   # 狀態列提示
        self.assertIn("yt-dlp", app.txt_log.get("1.0", "end"))       # 日誌也有一筆
        self.assertTrue(app.cb_engine.instate(["disabled"]))
        self.assertEqual(app.var_engine_label.get(), "無引擎")
        self.assertTrue(app.btn_download.instate(["disabled"]))

    def test_engine_switch_persists(self):
        app = self.make_app(self.TOOLS_ALL)
        with mock.patch.object(config, "save") as save_mock:
            app.var_engine_label.set("aria2c")
            app._on_engine_selected()
        self.assertEqual(app.var_engine.get(), "aria2c")
        self.assertEqual(app.cfg["engine"], "aria2c")
        save_mock.assert_not_called()                            # 注入 cfg 不落盤

    def test_default_window_size_equals_min(self):
        """視窗預設尺寸 = 最小尺寸（880×620 邏輯像素，隨縮放等比）。"""
        app = self.make_app(self.TOOLS_ALL)
        app.root.update()
        self.assertEqual((app.root.winfo_width(), app.root.winfo_height()),
                         (self.theme.px(880), self.theme.px(620)))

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

    def test_heading_pad_formula(self):
        """表頭 padding 公式（Tk 9 源碼：儲存格内縮 round(4×level) − clam border 2px）。
        100% 恰回 Tk 8.6 時代的舊校準值 2px。"""
        self.assertEqual(self.theme.heading_pad(1.0), 2)
        self.assertEqual(self.theme.heading_pad(1.25), 3)
        self.assertEqual(self.theme.heading_pad(1.5), 4)
        self.assertEqual(self.theme.heading_pad(2.0), 6)
        self.assertEqual(self.theme.HEAD_PAD,
                         self.theme.heading_pad(self.theme.SCALE))
        # TEXT_INSET（單側内縮）= HEAD_PAD + clam border 2px = round(4×等級)
        self.assertEqual(self.theme.TEXT_INSET, self.theme.HEAD_PAD + 2)

    def test_button_style_uniform(self):
        """所有按鈕統一：同 TButton 樣式、同請求寬度（焦點環已停用——
        被點遠/聚焦的按鈕不得多出一圈内框，全按鈕任何狀態外觀一致）。"""
        from tkinter import ttk
        app = self.make_app(self.TOOLS_ALL)
        app.root.update_idletasks()
        stack = list(app.root.winfo_children())
        btns = []
        while stack:
            w = stack.pop()
            if isinstance(w, ttk.Button):
                btns.append(w)
            stack.extend(w.winfo_children())
        self.assertGreaterEqual(len(btns), 9)   # 下載/儲存/選擇位置/開啓位置/載入
        # 清單/新增/編輯/刪除/清除日誌
        self.assertEqual(len({b.winfo_reqwidth() for b in btns}), 1)
        self.assertEqual({str(b.cget("style")) or "TButton" for b in btns},
                         {"TButton"})   # 没有任何按鈕掛獨立樣式

    def test_stretch_fill_column(self):
        """每張表必有一個 stretch 欄吃餘寬：表頭帶與列底色只畫到欄寬總和
        （源碼 DrawHeadings/DrawItem 以 TreeWidth 為界），没 stretch 欄時
        右緣會露出視窗底色形成斷層。yt-dlp 表選 MORE INFO，没時退最後欄；
        樹模式靠 #0 樹欄（值欄不設）。"""
        app = self.make_app(self.TOOLS_ALL)
        st = lambda c: str(app.tree_formats.column(c, "stretch"))
        # 有 MORE INFO：它 stretch；最後欄（表題留白的單位欄）不 stretch
        app._fmt_setup_columns(["ID", "MORE INFO", "FILESIZE"])
        self.assertEqual(st("c1"), "1")        # MORE INFO 吃餘寬
        self.assertEqual(st("c2"), "0")        # FILESIZE 數字欄
        self.assertEqual(st("c3"), "0")        # 單位欄（最後欄也不接手）
        # 沒有 MORE INFO：退用最後欄（單位欄也得上）——不能没有 stretch 欄
        app._fmt_setup_columns(["ID", "FILESIZE"])
        self.assertEqual(st("c0"), "0")
        self.assertEqual(st("c2"), "1")        # 最後欄接手

    def test_scrollbar_visible_logic(self):
        """捲軸顯示決策（純邏輯，不映射任何視窗就能驗「顯示」分支）。"""
        class FakeWidget:
            def __init__(self, mapped):
                self.mapped = mapped

            def winfo_ismapped(self):
                return self.mapped

        sv = self.theme.scrollbar_visible
        self.assertTrue(sv(FakeWidget(True), "0.0", "0.5"))     # 超過 → 顯示
        self.assertTrue(sv(FakeWidget(True), "0.3", "1.0"))    # 頂端已捲過 → 顯示
        self.assertFalse(sv(FakeWidget(True), "0.0", "1.0"))    # 沒超過 → 隱藏
        self.assertFalse(sv(FakeWidget(False), "0.0", "0.5"))   # 未映射 → 隱藏（分頁未選取）
        self.assertFalse(sv(FakeWidget(False), "0.0", "1.0"))
        self.assertFalse(sv(FakeWidget(True), "垃圾", "也垃"))    # 壞輸入 → 隱藏

    def test_links_box_is_single_line_entry(self):
        """連結框是單行 Entry（不是多行 Text）：清單檔改用路徑指定。"""
        app = self.make_app(self.TOOLS_ALL)
        self.assertIsInstance(app.ent_links, self.tk.Entry)

    def test_scrollbar_autohide_hidden_branch(self):
        """整合（視窗全程 hidden）：withdrawn 下捲軸一律保持隱藏。"""
        app = self.make_app(self.TOOLS_ALL)
        app.log("單行")
        app.root.update()
        self.assertEqual(app.log_sb_y.winfo_manager(), "")


import queue as queue_mod


class GuiStage3Tests(unittest.TestCase):
    """階段 3 互動：參數管理套用 / 格式選取 / 磁力清單 / 下載流程（mock DownloadJob）。"""

    TOOLS_ALL = {"ytdlp": "C:/x/yt-dlp.exe", "aria2c": "C:/x/aria2c.exe",
                 "ffmpeg": None}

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
        # 全類共用一顆 root：Tk() 建立與 theme.apply 是每測試的最大成本，
        # 換 App 不換 root（make_app 會先清掉上一個 App 的 widget）
        cls._root = cls.tk.Tk()
        cls._root.withdraw()
        cls.theme.apply(cls._root)

    @classmethod
    def tearDownClass(cls):
        try:
            cls._root.destroy()
        except Exception:
            pass

    def make_app(self, engine="ytdlp", links=""):
        prev = getattr(self, "_app", None)
        if prev is not None:
            prev._cancel_poll()      # 共用 root 上殘留的 after 計時器不能帶進下一個測試
        for w in self._root.winfo_children():
            w.destroy()               # 舊 App 的 widget 清乾淨，root 與主題重用
        cfg = {"output_dir": "", "engine": engine,
               "options": [
                   {"name": "僅最佳音訊", "args": "-f bestaudio"},
                   {"name": "最佳視訊和音訊", "args": "bestvideo+bestaudio/best"},
                   {"name": "加速版", "args":
                    'bestvideo+bestaudio/best --downloader aria2c --downloader-args "aria2c:-x4 -k2m"'},
               ]}
        with mock.patch.object(config, "save") as save_mock:
            app = self.gui.App(self._root, tools=self.TOOLS_ALL, cfg=cfg)
        save_mock.assert_not_called()
        self._app = app
        if links:
            app.var_links.set(links)
        app.root.update()
        return app

    # ---------------- 參數管理

    def test_option_toggle_apply_and_cancel(self):
        app = self.make_app()
        app._toggle_option(1)                     # 套用「最佳視訊和音訊」
        self.assertEqual(app.var_args.get(), "bestvideo+bestaudio/best")
        self.assertTrue(app._is_option_on(app.cfg["options"][1]))
        app._toggle_option(1)                     # 再點一次 → 取消套用
        self.assertEqual(app.var_args.get(), "")
        self.assertFalse(app._is_option_on(app.cfg["options"][1]))

    def test_option_toggle_cancel_leaves_no_leftover(self):
        """取消「加速版」不得殘留 --downloader 碎片、更不得越取消越多：
        一般版的 token 序列就存在於加速版字串内，預移其他選項時若只看
        token 子序列會先砍壞加速版的連續序列，之後移除加速版時匹配不到
        而殘留碎片，下农套用又整串接上去——每循環淨增一套參數。"""
        app = self.make_app()
        for _ in range(3):
            app._toggle_option(2)               # 套用加速版
            self.assertEqual(app.var_args.get(), app.cfg["options"][2]["args"])
            app._toggle_option(2)               # 取消 → 必須回到空
            self.assertEqual(app.var_args.get(), "")

    def test_option_toggle_switches_to_most_specific(self):
        app = self.make_app()
        app._toggle_option(2)                     # 先套用加速版（較長、較具體）
        self.assertIn("--downloader-args", app.var_args.get())
        app._toggle_option(1)                     # 改點一般版 → 先移長再套短
        self.assertEqual(app.var_args.get(), "bestvideo+bestaudio/best")
        self.assertFalse(app._is_option_on(app.cfg["options"][2]))
        self.assertTrue(app._is_option_on(app.cfg["options"][1]))

    def test_option_with_format_replaces_f(self):
        app = self.make_app()
        app.var_args.set("-f 18 --write-thumbnail")
        app._toggle_option(0)                     # 「僅最佳音訊」自帶 -f
        self.assertEqual(app.var_args.get(), "-f bestaudio --write-thumbnail")

    def test_option_add_after_edit_no_duplicate(self):
        """編輯中第一顆鈕變「取消」：按了 = 放棄編輯（載入內容不會被當成
        新項目加進去）；放棄後欄位已清空，再填再按才是「新增」。"""
        app = self.make_app()
        app.tree_options.selection_set(app.tree_options.get_children()[0])
        app.on_option_mid()
        n = len(app.cfg["options"])
        self.assertEqual(app.btn_opt_add.cget("text"), "取消")
        app.on_option_add()                     # 編輯中 → 這顆是「取消」
        self.assertEqual(len(app.cfg["options"]), n)          # 沒有加任何項
        self.assertEqual(app.var_opt_name.get(), "")          # 欄位清空
        self.assertIsNone(app.opt_editing)
        self.assertIn("已取消編輯", app.var_opt_hint.get())
        self.assertEqual(app.btn_opt_add.cget("text"), "新增")
        # 放棄後填新內容 → 新增
        app.var_opt_name.set("新項目")
        app.var_opt_args.set("-f bestaudio")
        app.on_option_add()
        self.assertEqual(app.cfg["options"][-1],
                         {"name": "新項目", "args": "-f bestaudio"})
        self.assertEqual(app.btn_opt_mid.cget("text"), "編輯")

    def test_option_save_blocks_duplicate(self):
        """儲存時改成跟其他項完全一樣（名稱+參數）→ 擋下；原樣不變的儲存不擋。"""
        app = self.make_app()
        app.tree_options.selection_set(app.tree_options.get_children()[0])
        app.on_option_mid()
        app.var_opt_name.set("最佳視訊和音訊")
        app.var_opt_args.set("bestvideo+bestaudio/best")     # 與項目 1 完全相同
        app.on_option_mid()                                  # 這次是「儲存」：驗證就擋下
        self.assertIn("相同", app.var_opt_hint.get())
        self.assertEqual(app.cfg["options"][0]["name"], "僅最佳音訊")   # 沒被改掉
        self.assertEqual(app.cfg["options"][0]["args"], "-f bestaudio")
        # 原樣儲存（內容沒變）→ 不擋：按一次就存
        app2 = self.make_app()
        app2.tree_options.selection_set(app2.tree_options.get_children()[0])
        app2.on_option_mid()                                  # 載入項目 0
        app2.on_option_mid()                                  # 按一次「儲存」即存
        self.assertIn("已儲存", app2.var_opt_hint.get())
        self.assertEqual(app2.cfg["options"][0],
                         {"name": "僅最佳音訊", "args": "-f bestaudio"})

    def test_choose_outdir_button(self):
        """「選擇位置」：跳出資料夾選擇視窗，取消不動；確定寫回輸入框並自動儲存。"""
        app = self.make_app()
        self.assertIsNotNone(app.btn_choose_outdir)
        self.assertEqual(app.btn_choose_outdir.cget("text"), "選擇位置")
        self.assertFalse(hasattr(app, "btn_save_outdir"))
        self.assertFalse(hasattr(app, "on_save_path"))
        self.assertFalse(hasattr(app, "btn_default_outdir"))
        self.assertFalse(hasattr(app, "on_fill_default_outdir"))
        app.var_outdir.set("D:\\舊的")
        self.assertEqual(app.cfg["output_dir"], "D:\\舊的")
        # 取消：欄位與設定都不動
        with mock.patch.object(self.gui.filedialog, "askdirectory", return_value="") as ask:
            app.on_choose_outdir()
            ask.assert_called_once()
        self.assertEqual(app.var_outdir.get(), "D:\\舊的")
        self.assertEqual(app.cfg["output_dir"], "D:\\舊的")
        # 確定：正規化寫回輸入框並自動存檔
        picked = "C:/Users/test/Videos"
        expected = os.path.normpath(picked)
        with mock.patch.object(self.gui.filedialog, "askdirectory", return_value=picked) as ask:
            app.on_choose_outdir()
            ask.assert_called_once()
        self.assertEqual(app.var_outdir.get(), expected)
        self.assertEqual(app.cfg["output_dir"], expected)
        self.assertIn("已儲存", app.var_status.get())

    def test_output_dir_autosave_semantics(self):
        """位置欄：未設定就空著（不自動填預設路徑）；文字變化即自動儲存；
        相對名稱不覆蓋 cfg；清空＝回未設定。"""
        app = self.make_app()
        self.assertEqual(app.var_outdir.get(), "")      # 不自動填預設路徑
        self.assertEqual(config.parse_output_dir(app.cfg.get("output_dir") or ""),
                         "")                            # 空未設定：不再 fallback
        self.assertFalse(hasattr(app, "btn_save_outdir"))  # 已移除儲存按鈕
        self.assertFalse(app.ent_outdir.bind("<Return>"))
        # 絕對路徑 → 文字變化自動存回
        app.var_outdir.set("D:\\自訂下載")
        self.assertEqual(app.cfg["output_dir"], "D:\\自訂下載")
        # 帶引號 → 自動移除引號並更新顯示與設定
        app.var_outdir.set(r'"C:\Users\artin\Downloads\Rclone"')
        self.assertEqual(app.var_outdir.get(), r"C:\Users\artin\Downloads\Rclone")
        self.assertEqual(app.cfg["output_dir"], r"C:\Users\artin\Downloads\Rclone")
        # 正斜線 → 不改寫顯示，但底層設定仍會正規化為反斜線路徑
        app.var_outdir.set("C:/Users/artin/Downloads/Rclone")
        self.assertEqual(app.var_outdir.get(), "C:/Users/artin/Downloads/Rclone")
        self.assertEqual(app.cfg["output_dir"], r"C:\Users\artin\Downloads\Rclone")
        # 相對名稱 → 不覆蓋 cfg，欄位留著可以繼續輸入
        app.var_outdir.set("R")
        self.assertEqual(app.cfg["output_dir"], r"C:\Users\artin\Downloads\Rclone")
        self.assertEqual(app.var_outdir.get(), "R")
        # 清空 → 自動存成未設定（下載前會被提示設定）
        app.var_outdir.set("")
        self.assertEqual(app.cfg["output_dir"], "")
        self.assertEqual(app.var_outdir.get(), "")         # 不自動跳出路徑

    def test_download_blocked_on_invalid_outdir_field(self):
        """位置欄有字但不是絕對路徑 → 下載/開啟擋下提示，不靜默用营幕後的舊位置。"""
        app = self.make_app(links="https://a.com/1")
        app.var_outdir.set("D:\\dl")                 # 文字變化自動存好合法位置
        self.assertEqual(app.cfg["output_dir"], "D:\\dl")
        app.var_outdir.set("R")                     # 欄位改成相對路徑
        with mock.patch.object(runner, "DownloadJob") as job_cls:
            app.on_download()
            job_cls.assert_not_called()
        self.assertIn("無效路徑", app.var_status.get())
        self.assertEqual(app.cfg["output_dir"], "D:\\dl")    # cfg 不被蓋
        app.on_open_folder()
        self.assertIn("無效路徑", app.var_status.get())

    def test_list_discarded_when_second_link_appended(self):
        """載入等待期間多貼一個連結 → 收尾門檻（single_link）攔下，結果丟棄。"""
        app = self.make_app(links="https://a.com/1")
        url = "https://a.com/1"
        out = (_ljust_row((9, 6, 12), ("ID", "EXT", "RESOLUTION")) + "\n"
               + "─" * 40 + "\n"
               + _ljust_row((9, 6, 12), ("18", "mp4", "640x360")) + "\n")
        app.fmt_source = url
        app.var_links.set(url + " https://b.com/2")     # 等待期間多貼一個
        app._finish_list_ytdlp(url, True, 0, out, "", False)
        self.assertEqual(app.fmt_items, [])            # 來源變了 → 丟棄
        self.assertNotIn("共", app.var_fmt_status.get())

    def test_bad_outdir_no_popup_status_and_log(self):
        """下載位置建不出來（如 H:\\不存在的路徑）→ 不彈窗：狀態列紅字 + 日誌詳細資訊。"""
        tmp = tempfile.mkdtemp(prefix="md-baddir-")
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        blocker = os.path.join(tmp, "f.txt")
        with open(blocker, "w", encoding="utf-8") as f:     # 檔案卡在中間 → makedirs 必敗
            f.write("x")
        bad = blocker + "\\sub"
        app = self.make_app(links="https://a.com/1")
        app.var_outdir.set(bad)                       # 同步顯示與 cfg（模擬使用者輸入後確認）
        app.cfg["output_dir"] = bad
        with mock.patch.object(runner, "DownloadJob") as job_cls:
            app.on_download()
            job_cls.assert_not_called()              # 沒啟動下載（提示只在狀態列 / 日誌）
        self.assertIn("無法建立下載資料夾", app.var_status.get())
        self.assertIsNone(app.job)
        self.assertIn("無法建立下載資料夾", app.txt_log.get("1.0", "end"))
        self.assertIn(bad, app.txt_log.get("1.0", "end"))   # 日誌有完整路徑
        # 開啟位置同樣只提示不彈窗
        app.on_open_folder()
        self.assertIn("無法開啟位置", app.var_status.get())
        self.assertIn("無法開啟位置", app.txt_log.get("1.0", "end"))

    def test_treeview_alternating_row_tags(self):
        """格式表與參數管理表皆套用 even/odd 斑馬紋標籤（對齊 theme.TREE_ROW / TREE_ALT）。"""
        url = "https://a.com/1"
        app = self.make_app(links=url)
        for tree in (app.tree_formats, app.tree_options):
            self.assertEqual(str(tree.tag_configure("even", "background")), self.gui.theme.TREE_ROW)
            self.assertEqual(str(tree.tag_configure("odd", "background")), self.gui.theme.TREE_ALT)

        opt_rows = app.tree_options.get_children()
        self.assertGreaterEqual(len(opt_rows), 2)
        self.assertEqual(app.tree_options.item(opt_rows[0], "tags"), ("even",))
        self.assertEqual(app.tree_options.item(opt_rows[1], "tags"), ("odd",))

        out = (_ljust_row((9, 6, 12), ("ID", "EXT", "RESOLUTION")) + "\n"
               + "─" * 40 + "\n"
               + _ljust_row((9, 6, 12), ("18", "mp4", "640x360")) + "\n"
               + _ljust_row((9, 6, 12), ("22", "mp4", "1280x720")) + "\n")
        app.fmt_source = url
        app._finish_list_ytdlp(url, True, 0, out, "", False)
        fmt_rows = app.tree_formats.get_children()
        self.assertEqual(len(fmt_rows), 2)
        self.assertEqual(app.tree_formats.item(fmt_rows[0], "tags"), ("even",))
        self.assertEqual(app.tree_formats.item(fmt_rows[1], "tags"), ("odd",))

    def test_option_edit_becomes_save_and_updates(self):
        """「編輯」載入選中列後最右那顆變「儲存」；按一次就存回。沒選取 → 左側提示不彈窗。"""
        app = self.make_app()
        app.tree_options.selection_set(app.tree_options.get_children()[0])
        app.on_option_mid()                      # 載入 → 同一顆變「儲存」、第一顆變「取消」
        self.assertEqual(app.opt_editing, 0)
        self.assertEqual(app.btn_opt_mid.cget("text"), "儲存")
        self.assertEqual(app.btn_opt_add.cget("text"), "取消")
        self.assertEqual(app.btn_opt_act.cget("text"), "刪除")
        self.assertEqual(app.var_opt_args.get(), "-f bestaudio")
        app.var_opt_name.set("改名")
        app.var_opt_args.set("-f 140")
        app.on_option_mid()                      # 編輯中：按一次「儲存」即存回
        self.assertEqual(app.cfg["options"][0], {"name": "改名", "args": "-f 140"})
        self.assertEqual(app.btn_opt_mid.cget("text"), "編輯")
        self.assertEqual(app.btn_opt_act.cget("text"), "刪除")
        self.assertIsNone(app.opt_editing)
        self.assertEqual(app.var_opt_name.get(), "")     # 存完清空
        self.assertIn("已儲存", app.var_opt_hint.get())
        # 沒選取時按「編輯」→ 左側文字提示，不彈窗
        app.tree_options.selection_remove(*app.tree_options.selection())
        app.on_option_mid()
        self.assertIn("選擇要編輯", app.var_opt_hint.get())

    def test_option_add_edit_delete(self):
        app = self.make_app()
        app.var_opt_name.set("自訂")
        app.var_opt_args.set("-f 22")
        app.on_option_add()                     # 新增：一律加新項目並清空
        self.assertEqual(app.cfg["options"][-1], {"name": "自訂", "args": "-f 22"})
        self.assertEqual(app.var_opt_name.get(), "")
        self.assertEqual(app.var_opt_args.get(), "")
        self.assertIn("已新增", app.var_opt_hint.get())
        # 空欄位新增 → 左側提示（不彈窗）
        app.on_option_add()
        self.assertIn("名稱與參數", app.var_opt_hint.get())
        self.assertEqual(len(app.cfg["options"]), 4)
        # 刪除：直接刪，按鈕變「復原」＝可救回
        app.tree_options.selection_set(app.tree_options.get_children()[3])
        app.on_option_act()
        self.assertEqual(len(app.cfg["options"]), 3)
        self.assertIn("已刪除", app.var_opt_hint.get())
        self.assertEqual(app.btn_opt_act.cget("text"), "復原")
        app.on_option_act()                     # 「復原」→ 救回
        self.assertEqual(len(app.cfg["options"]), 4)
        self.assertIn("已復原", app.var_opt_hint.get())
        self.assertEqual(app.btn_opt_act.cget("text"), "刪除")

    def test_delete_button_cancel_in_edit_mode(self):
        """第三顆鈕「刪除」編輯中也能按（直接刪選中列；刪到編輯中的項目 =
        一併離開編輯；刪別列則編輯目標前移不中斷）；放棄編輯由第一顆「取消」
        負責。草稿不受刪除影響。"""
        app = self.make_app()
        self.assertEqual(app.btn_opt_act.cget("text"), "刪除")
        app.var_opt_name.set("草稿")                     # 有草稿 → 刪除照常
        n = len(app.cfg["options"])
        app.tree_options.selection_set(app.tree_options.get_children()[0])
        app.root.update()
        app.on_option_act()                           # 刪除 → 立即生效
        self.assertEqual(len(app.cfg["options"]), n - 1)
        self.assertEqual(app.var_opt_name.get(), "草稿")   # 草稿不動
        self.assertEqual(app.btn_opt_act.cget("text"), "復原")
        app.on_option_act()                           # 「復原」→ 救回
        self.assertEqual(len(app.cfg["options"]), n)
        # 編輯載入 → 第一顆變「取消」；按了放棄編輯
        app.tree_options.selection_set(app.tree_options.get_children()[0])
        app.on_option_mid()
        self.assertEqual(app.btn_opt_add.cget("text"), "取消")
        self.assertEqual(app.btn_opt_act.cget("text"), "刪除")
        app.on_option_add()                           # 編輯中第一顆是「取消」
        self.assertEqual(app.var_opt_name.get(), "")
        self.assertIsNone(app.opt_editing)
        self.assertIn("已取消編輯", app.var_opt_hint.get())
        self.assertEqual(app.btn_opt_act.cget("text"), "刪除")
        # 編輯中刪別列 → 編輯目標前移、編輯不中斷
        app.on_option_mid()                           # 載入項目 0 進編輯
        app.tree_options.selection_set(app.tree_options.get_children()[1])
        app.root.update()
        app.on_option_act()                           # 刪掉項目 1（非編輯目標）
        self.assertEqual(app.opt_editing, 0)          # 編輯目標不動
        self.assertEqual(app.var_opt_name.get(), "僅最佳音訊")   # 編輯不中斷
        self.assertEqual(len(app.cfg["options"]), n - 1)
        # 編輯中刪到編輯目標 → 一併離開編輯
        app.tree_options.selection_set(app.tree_options.get_children()[0])
        app.root.update()
        app.on_option_act()
        self.assertIsNone(app.opt_editing)
        self.assertEqual(app.var_opt_name.get(), "")
        self.assertEqual(len(app.cfg["options"]), n - 2)

    def test_delete_undo(self):
        """「刪除」直接刪（已套用參數一併移除）、按鈕變「復原」；按「復原」
        救回：項目回原索引、已套用參數補回；進編輯時收起來，放棄編輯後還在。"""
        app = self.make_app()
        app.tree_options.selection_set(app.tree_options.get_children()[0])
        app.root.update()
        n = len(app.cfg["options"])
        app._toggle_option(0)                    # 先套用項目 0（刪除要一併移除參數）
        self.assertIn("bestaudio", app.var_args.get())
        app.on_option_act()                      # 刪除 → 立即生效
        self.assertEqual(len(app.cfg["options"]), n - 1)
        self.assertNotIn("bestaudio", app.var_args.get())   # 已套用參數移除
        self.assertEqual(app.btn_opt_act.cget("text"), "復原")
        self.assertIn("已刪除", app.var_opt_hint.get())
        app.on_option_act()                      # 這時是「復原」→ 救回
        self.assertEqual(len(app.cfg["options"]), n)
        self.assertEqual(app.cfg["options"][0],
                         {"name": "僅最佳音訊", "args": "-f bestaudio"})
        self.assertIn("bestaudio", app.var_args.get())       # 參數補回
        self.assertEqual(app.btn_opt_act.cget("text"), "刪除")
        self.assertIn("已復原", app.var_opt_hint.get())
        # 再刪後進編輯 → 「復原」收起來（編輯中第三顆是「刪除」）；
        # 放棄編輯後「復原」還在，救回的是最後刪的那個
        app.on_option_act()                      # 再刪（第 0 列是剛剛復原且仍套用的）
        self.assertEqual(len(app.cfg["options"]), n - 1)
        app.tree_options.selection_set(app.tree_options.get_children()[0])
        app.on_option_mid()                      # 「編輯」→ 载入編輯
        self.assertEqual(app.btn_opt_act.cget("text"), "刪除")   # 編輯中無「復原」
        app.on_option_add()                      # 第一顆「取消」放棄編輯
        self.assertEqual(app.btn_opt_act.cget("text"), "復原")   # 復原還在
        app.on_option_act()                      # 「復原」→ 救回
        self.assertEqual(len(app.cfg["options"]), n)
        self.assertIsNone(app._undo_del)
        self.assertIn("已復原", app.var_opt_hint.get())

    # ---------------- 格式選取

    @staticmethod
    def _load_fake_formats(app):
        items = [parsing.FormatItem("18", ["18", "mp4", "640x360"], 0),
                 parsing.FormatItem("137", ["137", "mp4", "1280x720"], 1),
                 parsing.FormatItem("160", ["160", "mp4", "256x144"], 1),
                 parsing.FormatItem("140", ["140", "m4a", "audio only"], 2)]
        app._fmt_setup_columns(["ID", "EXT", "RESOLUTION"])
        app.tree_formats.delete(*app.tree_formats.get_children())
        for i, it in enumerate(items):
            app.tree_formats.insert("", "end", iid=str(i), values=it.cells)
        app.fmt_items = items
        app.fmt_codes = set()
        app.fmt_magnet = False
        app.fmt_source = app.first_link()

    def test_format_toggle_video_plus_audio(self):
        app = self.make_app(links="https://a.com/1")
        self._load_fake_formats(app)
        app._toggle_format(1)                     # 純視訊 137
        self.assertEqual(app.var_args.get(), "-f 137")
        app._toggle_format(3)                     # 純音訊 140 → 疊加
        self.assertEqual(app.var_args.get(), "-f 137+140")
        app._toggle_format(2)                     # 同類切換 160
        self.assertEqual(app.var_args.get(), "-f 160+140")
        app._toggle_format(0)                     # 影音合一 → 單選
        self.assertEqual(app.var_args.get(), "-f 18")
        app._toggle_format(0)                     # 再點 → 取消
        self.assertEqual(app.var_args.get(), "")

    def test_args_edit_syncs_format_highlight(self):
        app = self.make_app(links="https://a.com/1")
        self._load_fake_formats(app)
        app.var_args.set("-f 137+140 --write-subs")   # 手改參數列 → 高亮同步
        self.assertEqual(app.fmt_codes, {"137", "140"})
        self.assertEqual(len(app.tree_formats.selection()), 2)

    def test_links_change_resets_formats(self):
        app = self.make_app(links="https://a.com/1")
        self._load_fake_formats(app)
        app._set_args("-f 137 --select-file=1,3")
        app.var_links.set("https://b.com/2")           # 來源變了（write 回呼同步觸發）
        self.assertEqual(app.fmt_items, [])
        self.assertEqual(parsing.get_select_file(app.var_args.get()), "")

    # ---------------- 連結框：單行 / 清單檔模式

    def test_dark_entry_paste_takes_first_nonempty_line(self):
        """單行 dark_entry 貼上多行時只取第一個非空行；單行則放行原生貼上。"""
        import theme
        app = self.make_app(links="old")
        app.ent_links.select_range(0, "end")
        ev = type("E", (), {"widget": app.ent_links})()
        with mock.patch.object(app.ent_links, "clipboard_get",
                               return_value="\r\n  https://a.com/1  \r\nhttps://b.com/2"):
            self.assertEqual(theme._paste_first_line(ev), "break")
        self.assertEqual(app.var_links.get(), "https://a.com/1")
        with mock.patch.object(app.ent_links, "clipboard_get", return_value="plain"):
            self.assertIsNone(theme._paste_first_line(ev))

    def test_batch_paste_downloads_every_entry(self):
        """貼上剪貼簿：依每行內容原樣傳入（不過濾 # 也不去重），按下載照原序寫進 batch。"""
        out_tmp = tempfile.mkdtemp(prefix="md-out-")
        self.addCleanup(shutil.rmtree, out_tmp, ignore_errors=True)
        app = self.make_app(engine="aria2c")
        app.var_outdir.set(out_tmp)
        clip = ("# 註解保留\r\n"
                "https://a.com/1\r\n"
                "https://a.com/1\r\n"
                "magnet:?xt=urn:btih:" + "0" * 40 + "\r\n")
        with mock.patch.object(app.root, "clipboard_get", return_value=clip):
            app.on_batch_paste()
        self.assertEqual(app.btn_batch.cget("text"), "清除")
        self.assertEqual(app.urls(), ["# 註解保留", "https://a.com/1", "https://a.com/1",
                                      "magnet:?xt=urn:btih:" + "0" * 40])

        class FakeJob:
            argvs = []

            def __init__(self, argv):
                self.argv = argv
                self.queue = queue_mod.Queue()
                FakeJob.argvs.append(argv)

            def start(self):
                return True

            def cancel(self):
                pass

        with mock.patch.object(runner, "DownloadJob", FakeJob):
            app.on_download()
            batch = FakeJob.argvs[-1][-1]
            with open(batch, "rb") as f:
                content = f.read()
            self.assertEqual(content,
                             ("# 註解保留\r\n"
                              "https://a.com/1\r\n"
                              "https://a.com/1\r\n"
                              "magnet:?xt=urn:btih:" + "0" * 40 + "\r\n"
                              ).encode("utf-8"))
            app.job.queue.put(("done", 0))
            app._poll_job()
        self.assertIsNone(app.job)
        self.assertFalse(os.path.exists(batch))

    def test_ytdlp_numeric_split(self):
        """只有位元組大小（FILESIZE）拆「數字｜單位」；TBR/VBR/ABR/ASR 整欄靠左原樣。
        没空白的 49.78MiB / 500k 也切得開；切不出數字的照原欄；表頭序列與
        儲存格展開互為鏡像；顯示層塞的是拆過的 values。"""
        split = self.gui._split_num_unit
        self.assertEqual(split("49.78MiB"), ("49.78", "MiB"))
        self.assertEqual(split("500k"), ("500", "k"))
        self.assertEqual(split("3.43 MiB"), ("3.43", "MiB"))    # 有空白也行
        self.assertEqual(split(""), ("", ""))
        self.assertEqual(split("unknown"), ("unknown", ""))    # 沒數字 → 不拆
        heads = ["ID", "FILESIZE", "TBR", "VBR", "ABR", "ASR"]
        cells = ["140", "3.43MiB", "129k", "131k", "128k", "44100Hz"]
        self.assertEqual(
            self.gui._expand_numeric_cells(heads, cells),
            ["140", "129k", "131k", "128k", "44100Hz", "3.43", "MiB"])
        self.assertEqual(
            [h for h, _ in self.gui._numeric_columns(heads)],
            ["ID", "TBR", "VBR", "ABR", "ASR", "FILESIZE", ""])
        # 顯示層：FILESIZE 移到最右（檔案總管制式）再拆（3.43 | MiB）；
        # TBR 等照原生順序整欄靠左原樣
        app = self.make_app(links="https://a.com/1")
        url = "https://a.com/1"
        W = (9, 6, 10, 8, 8, 8, 8)
        out = (_ljust_row(W, ("ID", "EXT", "FILESIZE", "TBR", "VBR", "ABR",
                              "ASR")) + "\n"
               + "─" * 40 + "\n"
               + _ljust_row(W, ("18", "mp4", "3.43MiB", "500k", "131k", "128k",
                                "44.1kHz")) + "\n")
        app.fmt_source = url
        app._finish_list_ytdlp(url, True, 0, out, "", False)
        v = app.tree_formats.set(app.tree_formats.get_children("")[0])
        self.assertEqual(v["c2"], "500k")     # TBR：整欄原樣靠左（原生順序）
        self.assertEqual(v["c6"], "3.43")     # FILESIZE 數字欄（移到最右）
        self.assertEqual(v["c7"], "MiB")      # FILESIZE 單位欄（最末）
        # 配對欄間隔一致：F→數字 = 一個標準欄間隔；表題完整可見（兩側内縮 2×TEXT_INSET）；
        # 單位欄 = 內容+間隔、無下限
        f = app._ui_font
        self.assertEqual(app.tree_formats.column("c6", "width"),
                         max(f.measure("3.43") + self.gui.COL_PAD,
                             f.measure("FILESIZE") + 2 * self.theme.TEXT_INSET))
        self.assertEqual(app.tree_formats.column("c7", "width"),
                         f.measure("MiB") + self.gui.COL_PAD)

    def test_torrent_tree_rows(self):
        """磁力檔案樹（純邏輯）：資料夾獨立一列（子孫合計）、檔案以 ancestors
        標明歸屬（Treeview 原生縮排用，不用字符拼樹）；順序 = 首次出現、同資料夾收成連續區塊。"""
        def ent(i, path, n):
            return magnet.TorrentEntry(i, path, n, False)
        rows = self.gui._torrent_tree_rows([
            ent(1, "top.mkv", 300),
            ent(2, "d1/f3.mkv", 100),
            ent(3, "d1/d2/f1.mkv", 40),
            ent(4, "d1/d2/f2.mkv", 60),
            ent(5, "d1/x.srt", 10),
        ])
        self.assertEqual(rows, [
            (False, "1", "top.mkv", "300", "B", ()),
            (True, None, "d1", "210", "B", ()),
            (False, "2", "f3.mkv", "100", "B", ("d1",)),
            (True, None, "d2", "100", "B", ("d1",)),
            (False, "3", "f1.mkv", "40", "B", ("d1", "d2")),
            (False, "4", "f2.mkv", "60", "B", ("d1", "d2")),
            (False, "5", "x.srt", "10", "B", ("d1",)),
        ])
        # 混單位：數字與單位各自成欄——靠「數字欄靠右、單位欄靠左」對齊
        #（比例字體下單欄字符補寬永遠對不齊）
        rows = self.gui._torrent_tree_rows([
            ent(1, "a.bin", 418),
            ent(2, "b.bin", 8079),            # 7.9 KiB
            ent(3, "c.bin", 1149763647),     # 1.07 GiB
        ])
        self.assertEqual([(r[3], r[4]) for r in rows],
                         [("418", "B"), ("7.9", "KiB"), ("1.07", "GiB")])

    def test_magnet_tree_display_and_selection(self):
        """樹狀磁力清單：資料夾列不可選（點了沒反應）；檔案列寫入的
        仍是原始 --select-file 索引（與顯示位置無關）。"""
        h = "5e" * 20
        url = "magnet:?xt=urn:btih:" + h.upper()
        info = bd([("name", bs("root")),
                   ("files", bl([
                       bd([("length", bi(100)),
                           ("path", bl([bs("root"), bs("a.mkv")]))]),
                       bd([("length", bi(200)),
                           ("path", bl([bs("root"), bs("sub"), bs("b.mkv")]))]),
                   ]))])
        ti = magnet.torrent_info(bd([("info", info)]))
        app = self.make_app(engine="aria2c", links=url)
        app.fmt_source = url
        app._finish_list_magnet(url, ti, False, 0, "")
        # 原生樹：Path 走 #0 樹欄；sub 是 parent（不可選）、b.mkv 掛在底下
        show = str(app.tree_formats.cget("show"))
        self.assertIn("tree", show)
        self.assertIn("headings", show)
        self.assertEqual(app.tree_formats.heading("#0", "text"), "Path")
        self.assertEqual(app.tree_formats.item("0", "text"), "a.mkv")
        self.assertEqual(app.tree_formats.item("d0", "text"), "sub")
        self.assertEqual(list(app.tree_formats.get_children("d0")), ["1"])
        self.assertEqual(app.tree_formats.item("1", "text"), "b.mkv")
        self.assertEqual(app.tree_formats.set("d0")["c0"], "200")   # 數字欄
        self.assertEqual(app.tree_formats.set("d0")["c1"], "B")    # 單位欄
        f = app._ui_font
        self.assertEqual(app.tree_formats.column("c0", "width"),
                         max(f.measure("200") + self.gui.COL_PAD,
                             f.measure("Length") + 2 * self.theme.TEXT_INSET))
        self.assertEqual(app.tree_formats.column("c1", "width"),
                         f.measure("B") + self.gui.COL_PAD)
        self.assertEqual([it.code for it in app.fmt_items], ["1", "2"])   # 原始索引
        app._toggle_format(1)                    # 點 b.mkv → --select-file=原始索引 2
        self.assertEqual(parsing.get_select_file(app.var_args.get()), "2")
        ev = mock.Mock()
        with mock.patch.object(app.tree_formats, "identify_row", return_value="d0"):
            app._on_formats_click(ev)            # 資料夾列：點了沒反應
        self.assertEqual(app.fmt_codes, {"2"})

    def test_batch_paste_lifecycle(self):
        """貼上剪貼簿：空剪貼簿提示、單行直接填入連結框、多行進批量模式（清單停用）、再點或輸入清除。"""
        app = self.make_app()
        with mock.patch.object(app.root, "clipboard_get", return_value="   \r\n  "):
            app.on_batch_paste()
        self.assertIn("空的", app.var_status.get())
        with mock.patch.object(app.root, "clipboard_get", return_value="https://a.com/1"):
            app.on_batch_paste()
        self.assertEqual(app.var_links.get(), "https://a.com/1")
        self.assertEqual(app.btn_batch.cget("text"), "貼上剪貼簿")
        with mock.patch.object(app.root, "clipboard_get",
                               return_value="https://a.com/1\nhttps://b.com/2"):
            app.on_batch_paste()
        self.assertEqual(app.btn_batch.cget("text"), "清除")
        self.assertEqual(app.var_links.get(), "")
        with mock.patch.object(app, "_load_formats_ytdlp") as lf:
            app.on_load_list()
            lf.assert_not_called()
        self.assertIn("批量模式", app.var_fmt_status.get())
        # 在連結框打字自動退出批量模式
        app.var_links.set("https://c.com/3")
        self.assertEqual(app.btn_batch.cget("text"), "貼上剪貼簿")
        self.assertEqual(app.urls(), ["https://c.com/3"])
        # 再載入後點按鈕清除
        with mock.patch.object(app.root, "clipboard_get",
                               return_value="https://a.com/1\nhttps://b.com/2"):
            app.on_batch_paste()
        app.on_batch_paste()
        self.assertEqual(app.btn_batch.cget("text"), "貼上剪貼簿")
        self.assertEqual(app.urls(), [])

    def test_load_list_gates(self):
        """只有單行直接輸入恰好一個連結才能列格式：空 / 多連結 / 多行 → 提示不彈窗。"""
        app = self.make_app()
        app.on_load_list()
        self.assertEqual(app.var_fmt_status.get(), "請先輸入連結")
        app.var_links.set("https://a.com/1 https://b.com/2")   # 多連結 → 擋
        app.on_load_list()
        self.assertIn("多個連結", app.var_fmt_status.get())
        app.var_links.set('"https://a.com/1"')      # 剝標準引號後照常放行
        with mock.patch.object(app, "_load_formats_ytdlp") as lf:
            app.on_load_list()
            lf.assert_called_once_with("https://a.com/1")
        # aria2c 引擎：單一磁力 → 走磁力流程；非磁力 → 提示需要 yt-dlp
        app2 = self.make_app(engine="aria2c",
                             links="magnet:?xt=urn:btih:" + "0" * 40)
        with mock.patch.object(app2, "_load_magnet") as lm:
            app2.on_load_list()
            lm.assert_called_once_with("magnet:?xt=urn:btih:" + "0" * 40)
        app2.var_links.set("https://x.com/1")
        app2.on_load_list()
        self.assertEqual(app2.var_fmt_status.get(), "需要 yt-dlp（格式列表）")

    # ---------------- 磁力清單

    def test_engine_switch_never_auto_fetches(self):
        """切引擎不自動抓清單（要列什麼一律手按「載入清單」），狀態不被覆寫。"""
        def pick(app, label):
            app.var_engine_label.set(label)
            app._on_engine_selected()

        app = self.make_app(engine="ytdlp",
                            links="magnet:?xt=urn:btih:" + "0" * 40)
        with mock.patch.object(app, "_load_magnet") as lm, \
             mock.patch.object(app, "_load_formats_ytdlp") as lf:
            pick(app, "aria2c")
            lm.assert_not_called()
            lf.assert_not_called()
        self.assertEqual(app.cfg["engine"], "aria2c")
        self.assertEqual(app.var_fmt_status.get(), "尚未載入")
        heads = ([app.tree_formats.heading("#0", "text")] +
                 [app.tree_formats.heading(c, "text")
                  for c in app.tree_formats["columns"]])
        self.assertEqual(heads, ["Path", "Length", ""])
        with mock.patch.object(app, "_load_magnet") as lm, \
             mock.patch.object(app, "_load_formats_ytdlp") as lf:
            pick(app, "yt-dlp")
            lm.assert_not_called()
            lf.assert_not_called()
        app2 = self.make_app(engine="ytdlp", links="https://a.com/1")
        with mock.patch.object(app2, "_load_magnet") as lm2, \
             mock.patch.object(app2, "_load_formats_ytdlp") as lf2:
            pick(app2, "aria2c")
            lm2.assert_not_called()
            lf2.assert_not_called()
        self.assertEqual(app2.var_fmt_status.get(), "尚未載入")

    def test_columns_locked_no_drag_or_resize(self):
        """欄位鎖定：表頭不能拖曳調換順序、分隔線不能拖曳改欄寬；資料列不攔。"""
        app = self.make_app()
        for tree in (app.tree_formats, app.tree_options):
            self.assertTrue(tree.bind("<Button-1>"))       # 兩張表都綁了
        ev = mock.Mock()
        ev.widget = app.tree_formats
        with mock.patch.object(app.tree_formats, "identify_region",
                               return_value="heading"):
            self.assertEqual(app._lock_columns(ev), "break")
        with mock.patch.object(app.tree_formats, "identify_region",
                               return_value="separator"):
            self.assertEqual(app._lock_columns(ev), "break")   # 分隔線：不能拖寬
        with mock.patch.object(app.tree_formats, "identify_region",
                               return_value="cell"):
            self.assertIsNone(app._lock_columns(ev))       # 列區域不攔
        for tree in (app.tree_formats, app.tree_options):   # 懸浮游標也攔
            self.assertTrue(tree.bind("<Motion>"))
        with mock.patch.object(app.tree_formats, "identify_region",
                               return_value="separator"):
            self.assertEqual(app._lock_columns_motion(ev), "break")
        with mock.patch.object(app.tree_formats, "identify_region",
                               return_value="cell"):
            self.assertIsNone(app._lock_columns_motion(ev))

    def test_column_alignment_rules(self):
        """對齊（檔案總管制式）：表頭與內容一律靠左，唯數值欄的數字靠右、
        單位靠左；磁力 Path 靠左 / Length 靠右。"""
        app = self.make_app(links="https://a.com/1")
        app._fmt_setup_columns(["ID", "FILESIZE", "MORE INFO"])
        col = lambda c, opt: str(app.tree_formats.column(c, opt))   # Tk 9 回傳 Tcl 物件
        head = lambda c: str(app.tree_formats.heading(c, "anchor"))
        # 顯示順序：FILESIZE 移到最右 → ID、MORE INFO、FILESIZE、單位欄
        self.assertEqual(col("c0", "anchor"), "w")          # ID：靠左
        self.assertEqual(col("c1", "anchor"), "w")          # MORE INFO：靠左
        self.assertEqual(col("c2", "anchor"), "e")          # FILESIZE 數字欄靠右（最右）
        self.assertEqual(col("c3", "anchor"), "w")          # FILESIZE 單位欄靠左
        self.assertEqual(head("c0"), "w")                   # 表頭靠左（儲存格也靠左）
        self.assertEqual(head("c2"), "w")                   # 表頭靠左（儲存格靠右）
        self.assertEqual(str(app.tree_formats.heading("c3", "text")), "")  # 單位欄表頭留白
        self.assertEqual(str(app.tree_formats.heading("c2", "text")), "FILESIZE")
        # 磁力表：Path 走 #0 樹欄（靠左）、Length 靠右（aria2c -S 的原生字彙）
        app2 = self.make_app(engine="aria2c")
        show = str(app2.tree_formats.cget("show"))
        self.assertIn("tree", show)
        self.assertIn("headings", show)
        self.assertEqual(app2.tree_formats.heading("#0", "text"), "Path")
        self.assertEqual(str(app2.tree_formats.heading("#0", "anchor")), "w")
        self.assertEqual(str(app2.tree_formats.column("#0", "anchor")), "w")
        self.assertEqual([app2.tree_formats.heading(c, "text")
                          for c in app2.tree_formats["columns"]],
                         ["Length", ""])                     # 單位欄表頭留白
        self.assertEqual(str(app2.tree_formats.column("c0", "anchor")), "e")   # 數字靠右
        self.assertEqual(str(app2.tree_formats.column("c1", "anchor")), "w")   # 單位靠左
        self.assertEqual(str(app2.tree_formats.heading("c0", "anchor")),
                         "w")                               # 表頭一律靠左（儲存格仍靠右）
        # 參數管理表：欄位置左，表頭也靠左（Tk 預設表頭置中——必須明確覆寫）
        app3 = self.make_app()
        self.assertEqual(str(app3.tree_options.column("args", "anchor")), "w")
        self.assertEqual(str(app3.tree_options.heading("args", "anchor")), "w")
        self.assertEqual(str(app3.tree_options.heading("name", "anchor")), "w")

    def test_columns_autofit_to_widest_row(self):
        """欄寬 = max(表頭, 所有資料列) 的文字寬（顯示的最大那行為主），有下限防塌陷。"""
        app = self.make_app(links="https://a.com/1")
        app._fmt_setup_columns(["ID", "EXT"])
        app.tree_formats.delete(*app.tree_formats.get_children())
        app.tree_formats.insert("", "end", values=["18", "mp4"])
        longv = "很長的欄位內容" * 8
        app.tree_formats.insert("", "end", values=["137", longv])
        app._autofit_columns(app.tree_formats)
        f, pad, floor = app._ui_font, self.gui.COL_PAD, self.gui.COL_MIN
        self.assertEqual(app.tree_formats.column("c0", "width"),
                         max(max(f.measure("ID"), f.measure("18"),
                                 f.measure("137")) + pad, floor))
        self.assertEqual(app.tree_formats.column("c1", "width"),
                         f.measure(longv) + pad)          # 最寬那行決定
        # 清空後重設 → 縮回表頭寬（下限）；minwidth 同步鎖住（stretch 欄不會被壓扁）
        app.tree_formats.delete(*app.tree_formats.get_children())
        app._autofit_columns(app.tree_formats)
        self.assertEqual(app.tree_formats.column("c0", "width"),
                         max(f.measure("ID") + pad, floor))
        for c in app.tree_formats["columns"]:
            w = app.tree_formats.column(c, "width")
            self.assertEqual(app.tree_formats.column(c, "minwidth"), w)   # 防 Tk 壓縮截斷

    def test_horizontal_scrollbars_attached(self):
        """兩張表都接了底部水平捲軸；內容沒超過可視範圍時自動隱藏。"""
        app = self.make_app()
        for tree, sb in ((app.tree_formats, app.fmt_sb_x),
                         (app.tree_options, app.opt_sb_x)):
            self.assertEqual(sb.winfo_manager(), "grid")     # 初始已排版
            script = tree.cget("xscrollcommand")   # attach_scroll 接上的回呼
            self.assertTrue(script)
            app.root.tk.call(script, 0.0, 1.0)      # 內容沒超過可視範圍
            self.assertEqual(sb.winfo_manager(), "")   # withdrawn 未映射 → 隱藏

    def test_fmt_headers_saved_and_used_as_default(self):
        """yt-dlp 實際表頭（含 CH / PROTO 等多出的欄）記進 config，
        之後啟動 / 切引擎的預設欄位就是它，不再是寫死的後備清單。"""
        # 無紀錄：後備欄位
        app = self.make_app(links="https://a.com/1")
        heads = [app.tree_formats.heading(c, "text")
                 for c in app.tree_formats["columns"]]
        # 數值欄拆「數字｜單位」兩欄（單位欄表頭留白）：與後備清單的展開版一致
        exp_fmt = [h for h, _ in self.gui._numeric_columns(self.gui.FMT_HEADERS)]
        self.assertEqual(heads, exp_fmt)
        # 載入成功 → 記住實際表頭（樣本需像真 -F 一樣靠 padding 對齊欄位）
        url = "https://a.com/1"
        W = (9, 6, 12, 5, 4, 8, 10, 9, 8, 14)
        names = ("ID", "EXT", "RESOLUTION", "FPS", "CH", "TBR",
                 "VCODEC", "ACODEC", "PROTO", "MORE INFO")
        out = (_ljust_row(W, names) + "\n" + "─" * 60 + "\n"
               + _ljust_row(W, ("18", "mp4", "640x360", "24", "2", "500k",
                                "avc1", "mp4a", "https", "medium")) + "\n")
        app.fmt_source = url
        app._finish_list_ytdlp(url, True, 0, out, "", False)
        self.assertEqual(app.cfg["fmt_headers"],
                         ["ID", "EXT", "RESOLUTION", "FPS", "CH", "TBR",
                          "VCODEC", "ACODEC", "PROTO", "MORE INFO"])
        heads = [app.tree_formats.heading(c, "text")
                 for c in app.tree_formats["columns"]]
        self.assertEqual(heads,
                         [h for h, _ in self.gui._numeric_columns(app.cfg["fmt_headers"])])
        # 換新 app（模擬下次啟動）：預設欄位 = 紀錄的表頭
        app2 = self.make_app(engine="ytdlp", links="https://b.com/2")
        app2.cfg["fmt_headers"] = app.cfg["fmt_headers"]   # 模擬從 config 讀入
        app2._fmt_columns_for_engine()
        heads = [app2.tree_formats.heading(c, "text")
                 for c in app2.tree_formats["columns"]]
        self.assertEqual(heads,
                         [h for h, _ in self.gui._numeric_columns(app.cfg["fmt_headers"])])
        self.assertNotEqual(heads, exp_fmt)                     # 不是後備清單
        # 切到 aria2c 再切回：仍是紀錄的表頭
        app2.var_engine_label.set("aria2c")
        app2._on_engine_selected()
        app2.var_engine_label.set("yt-dlp")
        app2._on_engine_selected()
        heads = [app2.tree_formats.heading(c, "text")
                 for c in app2.tree_formats["columns"]]
        self.assertEqual(heads,
                         [h for h, _ in self.gui._numeric_columns(app.cfg["fmt_headers"])])

    def test_format_columns_follow_engine(self):
        """欄位跟引擎走：aria2c → #0 樹欄 Path + Length、yt-dlp → 格式表欄位。
        啟動、引擎切換、連結變更三條路都依引擎設定。"""
        def heads_of(app):
            return ([app.tree_formats.heading("#0", "text")] +
                    [app.tree_formats.heading(c, "text")
                     for c in app.tree_formats["columns"]])

        magnet_url = "magnet:?xt=urn:btih:" + "0" * 40
        app = self.make_app(engine="aria2c", links=magnet_url)
        self.assertEqual(heads_of(app), ["Path", "Length", ""])   # 啟動即依引擎
        exp_path = max(app._ui_font.measure("Path") + self.gui.COL_PAD,
                       self.gui.COL_MIN)             # 空表：#0 欄寬 = 表頭寬（有下限）
        self.assertEqual(app.tree_formats.column("#0", "width"), exp_path)
        # 塞資料模擬磁力清單，切回 yt-dlp → 清空、還原格式表欄位（不自動載入）
        app.tree_formats.insert("", "end", iid="0", text="a.mkv",
                                values=["1 KiB"])
        app.fmt_magnet = True
        app.fmt_items = [parsing.FormatItem("1", ["a.mkv", "1 KiB"], -1)]
        with mock.patch.object(app, "_load_formats_ytdlp") as lf:
            app.var_engine_label.set("yt-dlp")
            app._on_engine_selected()
            lf.assert_not_called()
        self.assertEqual(heads_of(app)[1:],
                         [h for h, _ in self.gui._numeric_columns(self.gui.FMT_HEADERS)])
        self.assertEqual(len(app.tree_formats.get_children("")), 0)
        self.assertEqual(app.var_fmt_status.get(), "尚未載入")
        self.assertFalse(app.fmt_magnet)
        # 再切到 aria2c：欄位變 Path/Length，但磁力連結在也不自動抓（手按才載）
        with mock.patch.object(app, "_load_magnet") as lm:
            app.var_engine_label.set("aria2c")
            app._on_engine_selected()
            lm.assert_not_called()
        self.assertEqual(heads_of(app), ["Path", "Length", ""])
        self.assertEqual(app.tree_formats.column("#0", "width"), exp_path)  # 重設後同樣自動調整
        # 連結變更 → 重置，欄位仍依引擎（此時 aria2c → Path/Length）
        app.var_links.set("https://b.com/2")
        self.assertEqual(heads_of(app), ["Path", "Length", ""])
        # ytdlp 引擎下連結變更 → 格式表欄位（同一條重置路徑反向驗）
        app2 = self.make_app(engine="ytdlp", links="https://a.com/1")
        app2._fmt_setup_columns(self.gui.MAGNET_HEADERS,
                                aligns=self.gui.MAGNET_ALIGNS, tree_mode=True)
        app2.var_links.set("https://b.com/2")
        self.assertEqual(heads_of(app2)[1:],
                         [h for h, _ in self.gui._numeric_columns(self.gui.FMT_HEADERS)])

    def test_magnet_finish_populates_and_select_file(self):
        h = "5e" * 20
        url = "magnet:?xt=urn:btih:" + h.upper()
        info = bd([("name", bs("root")),
                   ("files", bl([bd([("length", bi(100)),
                                      ("path", bl([bs("root"), bs("a.mkv")]))]),
                                  bd([("length", bi(200)),
                                      ("path", bl([bs("root"), bs("pad.bin")])),
                                      ("attr", bs("p"))])]))])
        ti = magnet.torrent_info(bd([("info", info)]))
        app = self.make_app(engine="aria2c", links=url)
        app._set_args("--select-file=1,2")            # 上份清單的殘留選取
        app.fmt_source = url                           # _load_magnet 的紀錄
        app._finish_list_magnet(url, ti, False, 0, "")
        self.assertTrue(app.fmt_magnet)
        self.assertEqual(len(app.fmt_items), 1)         # 佔位檔隱藏
        self.assertEqual(app.fmt_items[0].code, "1")
        iid = app.tree_formats.get_children("")[0]
        self.assertEqual(app.tree_formats.item(iid, "text"), "a.mkv")
        self.assertIn("共 1 個檔案", app.var_fmt_status.get())
        self.assertEqual(parsing.get_select_file(app.var_args.get()), "")
        app._toggle_format(0)                            # 純開關 → 寫 --select-file
        self.assertEqual(parsing.get_select_file(app.var_args.get()), "1")

    # ---------------- 下載執行

    def test_download_blocked_when_outdir_unset(self):
        """位置未設定 → 不下載：狀態列提示（不彈窗），没有隱含 fallback。"""
        app = self.make_app(links="https://a.com/1")
        self.assertEqual(app.var_outdir.get(), "")
        with mock.patch.object(runner, "DownloadJob") as job_cls:
            app.on_download()
            job_cls.assert_not_called()              # 沒啟動下載
        self.assertIn("位置未設定", app.var_status.get())
        self.assertIsNone(app.job)
        # 開啟位置同樣提示
        app.on_open_folder()
        self.assertIn("位置未設定", app.var_status.get())
        # 透過「選擇位置」選好資料夾之後就能下載
        chosen = os.path.join(os.path.expanduser("~"), "Downloads")
        with mock.patch.object(self.gui.filedialog, "askdirectory", return_value=chosen):
            app.on_choose_outdir()

        class FakeJob:
            def __init__(self, argv):
                self.queue = queue_mod.Queue()
                self.queue.put(("done", 0))

            def start(self):
                return True

            def cancel(self):
                pass

        with mock.patch.object(runner, "DownloadJob", FakeJob):
            app.on_download()
            # fake job 的 done 事件會被同步收掉 → 「下載完成」證明真的啟動了
            self.assertEqual(app.var_status.get(), "下載完成")
            self.assertIsNone(app.job)

    def test_download_two_press_confirm(self):
        """確認類情境免彈窗：第一次按「下載」只提示，第二次才真的下載。"""
        class FakeJob:
            def __init__(self, argv):
                self.queue = queue_mod.Queue()
                self.queue.put(("done", 0))

            def start(self):
                return True

            def cancel(self):
                pass

        out_tmp = tempfile.mkdtemp(prefix="md-out-")
        self.addCleanup(shutil.rmtree, out_tmp, ignore_errors=True)
        # 情境 1：缺 ffmpeg 仍要合併（-f 含 +）
        app = self.make_app(links="https://a.com/1")   # TOOLS_ALL 的 ffmpeg = None
        app.var_outdir.set(out_tmp)
        app.var_args.set("-f worstvideo+worstaudio")
        with mock.patch.object(runner, "DownloadJob", FakeJob):
            app.on_download()                          # 第一次：只提示
            self.assertIn("ffmpeg", app.var_status.get())
            self.assertIsNone(app.job)
            app.on_download()                          # 第二次：真的下載
            self.assertEqual(app.var_status.get(), "下載完成")
            self.assertIsNone(app._dl_confirm)         # 確認狀態已清
        # 情境 2：多磁力 + --select-file（全域選項）
        m1 = "magnet:?xt=urn:btih:" + "0" * 40
        m2 = "magnet:?xt=urn:btih:" + "1" * 40
        app2 = self.make_app(engine="aria2c", links=m1 + " " + m2)
        app2.var_outdir.set(out_tmp)
        app2.var_args.set("--select-file=1")
        with mock.patch.object(runner, "DownloadJob", FakeJob):
            app2.on_download()
            self.assertIn("--select-file", app2.var_status.get())
            self.assertIsNone(app2.job)
            app2.on_download()
            self.assertEqual(app2.var_status.get(), "下載完成")

    def test_download_flow_with_fake_job(self):
        class FakeJob:
            argvs = []

            def __init__(self, argv):
                self.argv = argv
                self.queue = queue_mod.Queue()
                self.queue.put(("line", "hello"))
                self.queue.put(("status", "42%"))
                self.queue.put(("done", 0))
                FakeJob.argvs.append(argv)

            def start(self):
                return True

            def cancel(self):
                pass

        app = self.make_app(links="https://a.com/1")
        out_tmp = tempfile.mkdtemp(prefix="md-out-")
        self.addCleanup(shutil.rmtree, out_tmp, ignore_errors=True)
        app.var_outdir.set(out_tmp)                    # 位置必須明確設定才會下載
        with mock.patch.object(runner, "DownloadJob", FakeJob):
            app.on_download()
        # 事件全部消化：日誌、狀態、收尾
        self.assertIsNone(app.job)
        self.assertEqual(app.var_status.get(), "下載完成")
        self.assertEqual(app.btn_download.cget("text"), "下載")
        self.assertIn("hello", app.txt_log.get("1.0", "end"))
        argv = FakeJob.argvs[-1]
        self.assertEqual(argv[0], "C:/x/yt-dlp.exe")
        self.assertIn("--batch-file", argv)
        self.assertFalse(os.path.exists(argv[-1]))     # batch 暫存檔已刪

    def test_download_aria2c_uses_torrent_cache(self):
        class FakeJob:
            argvs = []

            def __init__(self, argv):
                self.queue = queue_mod.Queue()
                FakeJob.argvs.append(argv)

            def start(self):
                return True

            def cancel(self):
                pass

        h = "5e" * 20
        url = "magnet:?xt=urn:btih:" + h
        cached = os.path.join(tempfile.gettempdir(), "md-test-cache.torrent")
        app = self.make_app(engine="aria2c", links=url + " https://b.com/2")
        app.torrent_cache[h] = cached
        out_tmp = tempfile.mkdtemp(prefix="md-out-")
        self.addCleanup(shutil.rmtree, out_tmp, ignore_errors=True)
        app.var_outdir.set(out_tmp)                    # 位置必須明確設定才會下載
        with mock.patch.object(runner, "DownloadJob", FakeJob):
            app.on_download()                        # 啟動後未結束：batch 還在
            batch = FakeJob.argvs[-1][-1]
            with open(batch, "rb") as f:
                content = f.read()                   # 磁力換快取 .torrent、http 原樣
            self.assertEqual(content,
                             (cached + "\r\nhttps://b.com/2\r\n").encode("utf-8"))
            app.job.queue.put(("done", 0))
            app._poll_job()                          # 模擬下一個輪詢 tick → 收尾刪檔
        self.assertIsNone(app.job)
        self.assertIsNone(app._poll_after)           # 沒有殘留的輪詢計時器
        self.assertFalse(os.path.exists(batch))
        self.assertEqual(app.var_status.get(), "下載完成")

    def test_download_cancel_path(self):
        class FakeJob:
            def __init__(self, argv):
                self.argv = argv
                self.queue = queue_mod.Queue()
                self.cancelled = False

            def start(self):
                return True

            def cancel(self):
                self.cancelled = True
                self.queue.put(("done", 1))

        app = self.make_app(links="https://a.com/1")
        out_tmp = tempfile.mkdtemp(prefix="md-out-")
        self.addCleanup(shutil.rmtree, out_tmp, ignore_errors=True)
        app.var_outdir.set(out_tmp)                    # 位置必須明確設定才會下載
        with mock.patch.object(runner, "DownloadJob", FakeJob):
            app.on_download()
            self.assertEqual(app.btn_download.cget("text"), "取消")
            app.on_download()                            # 下載中 → 這顆就是取消
            app._poll_job()                             # 模擬輪詢 tick 收 done 事件
        self.assertTrue(app.job is None)
        self.assertIsNone(app._poll_after)           # 沒有殘留的輪詢計時器
        self.assertEqual(app.var_status.get(), "已取消")
        self.assertEqual(app.btn_download.cget("text"), "下載")


if __name__ == "__main__":
    unittest.main(verbosity=2)
