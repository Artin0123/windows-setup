"""viewexif 單元測試（parsing / config / exiftool / Viewer）。

跑法：python -m unittest tests/test_viewexif.py -v
"""
import importlib.util
import os
import shutil
import subprocess
import tempfile
import tkinter as tk
import unittest
from unittest import mock

_VIEWEXIF_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "viewexif"
)


def _load(name):
    spec = importlib.util.spec_from_file_location(
        f"_viewexif_{name}", os.path.join(_VIEWEXIF_DIR, f"{name}.py")
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


config = _load("config")
exiftool = _load("exiftool")
parsing = _load("parsing")
viewer = _load("viewer")


class ParsingTests(unittest.TestCase):
    @staticmethod
    def _plain(lines):
        return "\r\n".join(("  " * lv + txt) for lv, txt, _ in lines)

    def test_format_value_cases(self):
        self.assertEqual(
            self._plain(parsing.format_value('{"a":{"b":{}}}')),
            '{\r\n  "a": {\r\n    "b": {}\r\n  }\r\n}',
        )
        self.assertEqual(
            self._plain(parsing.format_value("[1,2]")),
            "[\r\n  1,\r\n  2\r\n]",
        )
        self.assertEqual(self._plain(parsing.format_value("a\n\nb")), "a\r\nb")
        self.assertEqual(self._plain(parsing.format_value("{ not json")), "{ not json")
        self.assertEqual(self._plain(parsing.format_value('"a\\nb"')), '"a\\nb"')
        self.assertEqual(self._plain(parsing.format_value("01")), "01")
        self.assertEqual(len(parsing.format_value("  ")), 0)
        self.assertEqual(
            self._plain(parsing.format_value('line-1\n{"a":1}\nline-3')),
            'line-1\r\n{\r\n  "a": 1\r\n}\r\nline-3',
        )
        self.assertEqual(
            self._plain(parsing.format_value('text-1: {"a":1}')),
            'text-1: {"a":1}',
        )

    def test_build_rows(self):
        raw = '[{"FileName":"a.jpg","Keywords":["x","y"],"Comment":"{\\"prompts\\":\\"a\\",\\"metadata\\":{\\"prompts\\":\\"b\\"}}"}]'
        rows = parsing.build_rows(raw)
        self.assertIsNotNone(rows)
        self.assertEqual(len(rows), 3)
        self.assertEqual(rows[0], ("FileName", [(0, "a.jpg", False)]))
        self.assertEqual(rows[1][0], "Keywords")
        self.assertEqual(self._plain(rows[1][1]), '[\r\n  "x",\r\n  "y"\r\n]')
        self.assertEqual(rows[2][0], "Comment")
        comment_txt = self._plain(rows[2][1])
        self.assertIn('"prompts": "a",', comment_txt)
        self.assertIn('"prompts": "b"', comment_txt)

        self.assertIsNone(parsing.build_rows("{}"))
        self.assertIsNone(parsing.build_rows("[]"))
        self.assertIsNone(parsing.build_rows("not json"))


class CfgTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="viewexif-cfg-")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_roundtrip_and_boundaries(self):
        p = os.path.join(self.tmp, "config.json")
        c1 = {"wrap": False, "geometry": "900x700+-8+100"}
        config.save(p, c1)

        with open(p, "rb") as f:
            self.assertFalse(f.read().startswith(b"\xef\xbb\xbf"))

        self.assertEqual(config.load(p), c1)
        self.assertEqual(config.parse_geometry("900x700-8+100"), (900, 700, -8, 100))

        config.save(p, {})
        self.assertEqual(config.load(p), {"wrap": True})

        with open(p, "w", encoding="utf-8") as f:
            f.write('{"wrap": "nope", "geometry": "100x100+0+0"}')
        self.assertEqual(config.load(p), {"wrap": True})


class ExiftoolTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="viewexif-et-")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_prefers_local_exiftool_and_handles_errors(self):
        local_et = os.path.join(self.tmp, "exiftool.exe")
        with open(local_et, "w", encoding="utf-8") as f:
            f.write("")

        with mock.patch.object(exiftool.subprocess, "run") as m_run:
            m_run.return_value = mock.Mock(stdout='[{"FileName":"a.png"}]')
            out, err = exiftool.run_exiftool("a.png", self.tmp)
            self.assertIsNone(err)
            self.assertEqual(out, '[{"FileName":"a.png"}]')
            self.assertEqual(m_run.call_args[0][0][0], local_et)

        with mock.patch.object(exiftool.subprocess, "run", side_effect=subprocess.TimeoutExpired("et", 30)):
            out, err = exiftool.run_exiftool("a.png", self.tmp)
            self.assertIsNone(out)
            self.assertIn("30 秒", err)

        with mock.patch.object(exiftool.subprocess, "run", side_effect=OSError("not found")):
            out, err = exiftool.run_exiftool("a.png", self.tmp)
            self.assertIsNone(out)
            self.assertIn("無法啟動", err)

        with mock.patch.object(exiftool.subprocess, "run", return_value=mock.Mock(stdout="   ")):
            out, err = exiftool.run_exiftool("a.png", self.tmp)
            self.assertIsNone(out)
            self.assertIn("沒有輸出", err)


class ViewerTests(unittest.TestCase):
    def setUp(self):
        self.root = tk.Tk()
        self.root.withdraw()
        viewer.apply_scrollbar_theme(self.root)
        self.rows = parsing.build_rows(
            '[{"FileName":"sample_long_path_without_spaces.jpg",'
            '"Description":"hello world, foo bar baz",'
            '"Nested":{"alpha":1,"beta":2}}]'
        )
        self.viewer = viewer.Viewer(self.root, self.rows)
        self.viewer.pack(fill="both", expand=True)

    def tearDown(self):
        self.root.destroy()

    def test_content_and_wrap_toggle(self):
        keys = self.viewer.key_text.get("1.0", "end-1c")
        vals = self.viewer.val_text.get("1.0", "end-1c")
        self.assertIn("FileName", keys)
        self.assertIn("sample_long_path_without_spaces.jpg", vals)
        self.assertIn('"alpha": 1,', vals)
        self.assertEqual(self.viewer.val_text.cget("wrap"), "word")

        self.viewer.wrap_btn.invoke()
        self.assertFalse(self.viewer.wrap)
        self.assertEqual(self.viewer.val_text.cget("wrap"), "none")
        self.assertEqual(self.viewer.wrap_btn.cget("fg"), viewer.WRAP_OFF_FG)
        self.root.geometry("300x300")
        self.root.update()
        self.viewer._scroll_to_x(40)
        self.assertGreater(self.viewer.scroll_x, 0)

        self.viewer.wrap_btn.invoke()
        self.assertTrue(self.viewer.wrap)
        self.assertEqual(self.viewer.val_text.cget("wrap"), "word")
        self.assertEqual(self.viewer.wrap_btn.cget("fg"), viewer.WRAP_ON_FG)
        self.root.update()
        self.assertEqual(self.viewer.val_text.winfo_width(), self.viewer.val_viewport.winfo_width())

        # 選取尾端空白與換行應被 _trim_sel 修剪到最後一個非空白字元
        vt = self.viewer.val_text
        vt.tag_add("sel", "1.0", "2.0")
        self.viewer._trim_sel(vt)
        self.assertEqual(vt.get("sel.first", "sel.last"), "sample_long_path_without_spaces.jpg")


class IconAndAppIdTests(unittest.TestCase):
    def test_apply_window_icon_checks_file_exists(self):
        fake_root = mock.Mock()
        viewer.apply_window_icon(fake_root, os.path.join(_VIEWEXIF_DIR, "__nonexistent__.ico"))
        fake_root.iconbitmap.assert_not_called()

        with tempfile.NamedTemporaryFile(suffix=".ico", delete=False) as f:
            ico_path = f.name
        try:
            viewer.apply_window_icon(fake_root, ico_path)
            fake_root.iconbitmap.assert_called_once_with(default=ico_path)
        finally:
            os.remove(ico_path)

    def test_set_app_id_sets_unique_aumid(self):
        import ctypes
        import sys

        sys.path.insert(0, _VIEWEXIF_DIR)
        try:
            viewexif_main = _load("main")
        finally:
            sys.path.pop(0)

        viewexif_main._set_app_id()
        p = ctypes.c_wchar_p()
        hr = ctypes.windll.shell32.GetCurrentProcessExplicitAppUserModelID(ctypes.byref(p))
        self.assertEqual(hr, 0)
        self.assertEqual(p.value, "Artin0123.windows-setup.viewexif")


if __name__ == "__main__":
    unittest.main()
