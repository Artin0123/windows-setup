import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "rc"))

import rc  # noqa: E402


class TestRcUnit(unittest.TestCase):
    def test_build_api_url(self):
        self.assertEqual(
            rc.build_api_url("https://api.example.com/v1/"),
            "https://api.example.com/v1/chat/completions",
        )
        self.assertEqual(
            rc.build_api_url("https://api.example.com/v1/chat/completions"),
            "https://api.example.com/v1/chat/completions",
        )
        for bad in (
            "file:///C:/Windows/win.ini",
            "ftp://example.com/v1",
            "not-a-url",
            "https://user:pass@example.com/v1",
        ):
            with self.assertRaises(ValueError):
                rc.build_api_url(bad)
            ok, msg = rc.test_chat_completions(bad, "k", "m")
            self.assertFalse(ok)
            self.assertTrue(msg)

    def test_clean_commit_message(self):
        self.assertEqual(
            rc.clean_commit_message("  feat: add login  "), "feat: add login"
        )
        self.assertEqual(
            rc.clean_commit_message("```text\nfeat: add login\n```"),
            "feat: add login",
        )
        self.assertEqual(
            rc.clean_commit_message("Sure, here is the message:\n```\nfix: typo\n```"),
            "fix: typo",
        )

    def test_render_prompt_preserves_braces_in_diff(self):
        tpl = "B={branch} R={recent} S={stat} D={diff}"
        out = rc.render_prompt(
            tpl, branch="main", recent="- init", stat="a.py", diff="x = {foo}"
        )
        self.assertEqual(out, "B=main R=- init S=a.py D=x = {foo}")

    def test_parse_per_file_diffs(self):
        sample = (
            "diff --git a/foo.py b/foo.py\n"
            "index 111..222 100644\n"
            "--- a/foo.py\n"
            "+++ b/foo.py\n"
            "@@ -1 +1 @@\n"
            "-old\n"
            "+new\n"
            "diff --git a/dir/bar.py b/dir/bar.py\n"
            "index 333..444 100644\n"
            "--- a/dir/bar.py\n"
            "+++ b/dir/bar.py\n"
            "@@ -1 +1 @@\n"
            "-a\n"
            "+b\n"
        )
        parsed = rc.parse_per_file_diffs(sample)
        self.assertEqual([p[0] for p in parsed], ["foo.py", "dir/bar.py"])
        self.assertIn("=== foo.py ===", parsed[0][1])
        self.assertNotIn("index 111..222", parsed[0][1])

    def test_allocate_diff_budget(self):
        self.assertIn("excluded or binary", rc.allocate_diff_budget([], 500))

        # Water-filling: small file stays intact, leftover goes to large file
        out = rc.allocate_diff_budget([("a.py", "a" * 40), ("b.py", "b" * 2000)], 400)
        self.assertLessEqual(len(out), 400)
        self.assertIn("a" * 40, out)
        self.assertIn("b" * 100, out)

        # Tiny budget with many files strictly stays within budget
        many = [(f"f{i}.py", "x" * 100) for i in range(50)]
        tight = rc.allocate_diff_budget(many, 200)
        self.assertLessEqual(len(tight), 200)
        self.assertIn("more file(s)", tight)

    def test_load_and_save_config(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "config.json"
            with mock.patch.object(rc, "CONFIG_PATH", cfg_path):
                default_cfg = rc.load_config()
                self.assertEqual(default_cfg["endpoint"], "")
                self.assertEqual(default_cfg["model"], "")

                rc.save_config(
                    {"endpoint": "https://x.test/v1", "model": "m1", "api_key": "k1"}
                )
                loaded = rc.load_config()
                self.assertEqual(loaded["endpoint"], "https://x.test/v1")
                self.assertEqual(loaded["model"], "m1")
                self.assertEqual(loaded["api_key"], "k1")

    def test_cli_help_and_unknown_args(self):
        with mock.patch.object(sys, "argv", ["rc", "-h"]):
            self.assertEqual(rc.main(), 0)
        with mock.patch.object(sys, "argv", ["rc", "foo"]):
            self.assertEqual(rc.main(), 1)
        with mock.patch.object(sys, "argv", ["rc", "u", "extra"]):
            self.assertEqual(rc.main(), 1)


class _MockUpstreamHandler(BaseHTTPRequestHandler):
    last_payload = None

    def log_message(self, format, *args):
        pass

    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0"))
        body = json.loads(self.rfile.read(length).decode("utf-8"))
        _MockUpstreamHandler.last_payload = body
        resp = json.dumps(
            {"choices": [{"message": {"content": "feat: add sample file"}}]}
        ).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(resp)))
        self.end_headers()
        self.wfile.write(resp)


class TestRcIntegration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mock_server = ThreadingHTTPServer(("127.0.0.1", 0), _MockUpstreamHandler)
        cls.mock_port = cls.mock_server.server_address[1]
        cls.mock_thread = threading.Thread(
            target=cls.mock_server.serve_forever, daemon=True
        )
        cls.mock_thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.mock_server.shutdown()
        cls.mock_server.server_close()

    def _git(self, cwd: Path, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            ["git", *args],
            cwd=cwd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=True,
        )

    def test_commit_undo_and_subdir_context(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo"
            repo.mkdir()
            self._git(repo, "init")
            self._git(repo, "config", "user.email", "test@example.com")
            self._git(repo, "config", "user.name", "Test User")

            (repo / "root.py").write_text("x = 1\n", encoding="utf-8")
            sub = repo / "sub"
            sub.mkdir()
            (sub / "child.py").write_text("y = 2\n", encoding="utf-8")

            cfg_path = Path(tmp) / "config.json"
            prev_cwd = os.getcwd()
            try:
                os.chdir(sub)
                with mock.patch.object(rc, "CONFIG_PATH", cfg_path):
                    rc.save_config(
                        {
                            "endpoint": f"http://127.0.0.1:{self.mock_port}/v1",
                            "api_key": "test-key",
                            "model": "test-model",
                        }
                    )
                    # Running from subdirectory still sees root.py in diff
                    prompt = rc.collect_staged_context(rc.DEFAULT_PROMPT)
                    self.assertIsNotNone(prompt)
                    self.assertIn("root.py", prompt)
                    self.assertIn("sub/child.py", prompt)
                    self.assertLessEqual(len(prompt), rc.MAX_PROMPT_CHARS)

                    # Full commit flow
                    self.assertEqual(rc.cmd_commit(), 0)
                    self.assertEqual(
                        _MockUpstreamHandler.last_payload["max_tokens"], 512
                    )
                    msg = self._git(repo, "log", "-1", "--pretty=%s").stdout.strip()
                    self.assertEqual(msg, "feat: add sample file")

                    # Undo initial commit (update-ref -d HEAD) keeps files staged
                    self.assertEqual(rc.cmd_undo(), 0)
                    staged = self._git(repo, "diff", "--cached", "--name-only").stdout
                    self.assertIn("root.py", staged)

                    # Commit twice, then undo second commit (reset --soft HEAD~1)
                    self.assertEqual(rc.cmd_commit(), 0)
                    (repo / "root.py").write_text("x = 2\n", encoding="utf-8")
                    self.assertEqual(rc.cmd_commit(), 0)
                    self.assertEqual(rc.cmd_undo(), 0)
                    count = self._git(
                        repo, "rev-list", "--count", "HEAD"
                    ).stdout.strip()
                    self.assertEqual(count, "1")
            finally:
                os.chdir(prev_cwd)

    def test_web_config_handler(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "config.json"
            with mock.patch.object(rc, "CONFIG_PATH", cfg_path):
                web_server = ThreadingHTTPServer(("127.0.0.1", 0), rc.WebConfigHandler)
                port = web_server.server_address[1]
                t = threading.Thread(target=web_server.serve_forever, daemon=True)
                t.start()
                try:
                    base = f"http://127.0.0.1:{port}"
                    # GET /api/config & /favicon.svg
                    with urllib.request.urlopen(f"{base}/api/config") as r:
                        data = json.loads(r.read().decode("utf-8"))
                        self.assertIn("config", data)
                    with urllib.request.urlopen(f"{base}/favicon.svg") as r:
                        self.assertIn(
                            "image/svg+xml", r.headers.get("Content-Type", "")
                        )
                        self.assertIn(b"<svg", r.read())

                    # POST /api/config with cross-origin is rejected with 403
                    req_bad = urllib.request.Request(
                        f"{base}/api/config",
                        data=b"{}",
                        headers={
                            "Content-Type": "application/json",
                            "Origin": "https://evil.example",
                        },
                        method="POST",
                    )
                    with self.assertRaises(urllib.error.HTTPError) as ctx:
                        urllib.request.urlopen(req_bad)
                    self.assertEqual(ctx.exception.code, 403)

                    # POST /api/test against mock upstream
                    payload = json.dumps(
                        {
                            "endpoint": f"http://127.0.0.1:{self.mock_port}/v1",
                            "api_key": "k",
                            "model": "m",
                        }
                    ).encode("utf-8")
                    req_test = urllib.request.Request(
                        f"{base}/api/test",
                        data=payload,
                        headers={"Content-Type": "application/json"},
                        method="POST",
                    )
                    with urllib.request.urlopen(req_test) as r:
                        res = json.loads(r.read().decode("utf-8"))
                        self.assertTrue(res["ok"])
                        self.assertIn("連線成功（", res["message"])
                        self.assertIn("ms）", res["message"])
                finally:
                    web_server.shutdown()
                    web_server.server_close()

    def test_recent_commits_limited_to_three(self):
        self.assertEqual(rc.MAX_RECENT_COMMITS, 3)
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo"
            repo.mkdir()
            self._git(repo, "init")
            self._git(repo, "config", "user.email", "test@example.com")
            self._git(repo, "config", "user.name", "Test User")

            for i in range(1, 6):
                (repo / "f.txt").write_text(f"v{i}\n", encoding="utf-8")
                self._git(repo, "add", "f.txt")
                self._git(repo, "commit", "-m", f"commit-{i}")

            (repo / "f.txt").write_text("v6\n", encoding="utf-8")
            prev_cwd = os.getcwd()
            try:
                os.chdir(repo)
                prompt = rc.collect_staged_context(rc.DEFAULT_PROMPT)
                self.assertIsNotNone(prompt)
                self.assertIn("- commit-5", prompt)
                self.assertIn("- commit-4", prompt)
                self.assertIn("- commit-3", prompt)
                self.assertNotIn("- commit-2", prompt)
                self.assertNotIn("- commit-1", prompt)
            finally:
                os.chdir(prev_cwd)


@unittest.skipUnless(sys.platform == "win32", "rc.exe shim 僅適用於 Windows")
class TestRcShim(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cs_copy = Path(cls._tmp.name) / "rc.cs"
        shutil.copyfile(ROOT / "rc" / "rc.cs", cs_copy)
        res = subprocess.run(
            ["cmd", "/c", str(ROOT / "csc-build.cmd"), "/nopause", "exe", str(cs_copy)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        if res.returncode != 0:
            cls._tmp.cleanup()
            raise AssertionError(f"csc-build.cmd 編譯失敗:\n{res.stdout}\n{res.stderr}")
        cls.exe = cs_copy.with_suffix(".exe")
        if not cls.exe.is_file():
            cls._tmp.cleanup()
            raise AssertionError(f"編譯後找不到 {cls.exe}")

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def _run_shim(self, args, script_path: Path):
        env = os.environ.copy()
        env["RC_SCRIPT"] = str(script_path)
        return subprocess.run(
            [str(self.exe), *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
        )

    def test_forwards_help_and_unknown_args(self):
        repo_rc_py = ROOT / "rc" / "rc.py"

        r_help = self._run_shim(["-h"], repo_rc_py)
        self.assertEqual(r_help.returncode, 0)
        self.assertIn("Usage:", r_help.stdout)

        r_bad = self._run_shim(["u", "extra"], repo_rc_py)
        self.assertEqual(r_bad.returncode, 1)
        self.assertIn("Unknown argument: u extra", r_bad.stderr)

    def test_missing_script_returns_error(self):
        missing_py = Path(self._tmp.name) / "missing_rc.py"
        r = self._run_shim(["-h"], missing_py)
        self.assertEqual(r.returncode, 1)
        self.assertIn("rc shim:", r.stderr)


if __name__ == "__main__":
    unittest.main()
