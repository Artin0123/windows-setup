"""agy-switch 單元測試（零副作用，不修改本機憑證庫或帳號快照）。"""

from __future__ import annotations

import base64
from datetime import datetime, timedelta, timezone
import hashlib
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

_AGY_DIR = Path(__file__).resolve().parent.parent / "agy-switch"
sys.path.insert(0, str(_AGY_DIR))

import cloud
import creds

# 以獨立模組名載入 agy-switch/gui.py，避免 unittest discover 時與 media-downloader/gui.py 搶 sys.modules["gui"]
_gui_spec = importlib.util.spec_from_file_location("agy_switch_gui", _AGY_DIR / "gui.py")
assert _gui_spec and _gui_spec.loader
gui = importlib.util.module_from_spec(_gui_spec)
_gui_spec.loader.exec_module(gui)


class TestAgySwitch(unittest.TestCase):
    def test_format_quota_cell(self):
        self.assertEqual(cloud.format_quota_cell(90, 100), "90% / 100%")
        self.assertEqual(cloud.format_quota_cell(90, None), "90% / -")
        self.assertEqual(cloud.format_quota_cell(None, 80), "- / 80%")
        self.assertEqual(cloud.format_quota_cell(None, None), "")

        now = datetime(2026, 12, 11, 12, 0, 0, tzinfo=timezone.utc)
        r2h = (now + timedelta(hours=2, minutes=10)).strftime("%Y-%m-%dT%H:%M:%SZ")
        r4d = (now + timedelta(days=4, hours=12)).strftime("%Y-%m-%dT%H:%M:%SZ")
        self.assertEqual(cloud.format_quota_cell(90, 95, r2h, r4d, now=now), "90% (\u20072h) / 95% (\u20074d)")
        self.assertEqual(cloud.format_quota_cell(90, None, r4d, None, default_cd="\u20077d", now=now), "90% (\u20074d) / -")
        self.assertEqual(cloud.format_quota_cell(100, 100, "", "", default_cd="\u20075h", now=now), "100% (\u20075h) / 100% (\u20075h)")
        self.assertEqual(cloud.format_quota_cell(100, None, "", "", default_cd="\u20077d", now=now), "100% (\u20077d) / -")

    def test_format_countdown(self):
        now = datetime(2026, 12, 11, 12, 0, 0, tzinfo=timezone.utc)
        iso = lambda **kw: (now + timedelta(**kw)).strftime("%Y-%m-%dT%H:%M:%SZ")
        self.assertEqual(cloud.format_countdown(iso(days=6, hours=23, minutes=59, seconds=30), now), "\u20077d")
        self.assertEqual(cloud.format_countdown(iso(days=6, hours=23, minutes=58), now), "\u20076d")
        self.assertEqual(cloud.format_countdown(iso(days=4, hours=12), now), "\u20074d")
        self.assertEqual(cloud.format_countdown(iso(hours=4, minutes=58), now), "\u20074h")
        self.assertEqual(cloud.format_countdown(iso(hours=12, minutes=5), now), "12h")
        self.assertEqual(cloud.format_countdown(iso(minutes=59, seconds=30), now), "\u20071h")
        self.assertEqual(cloud.format_countdown(iso(minutes=58, seconds=30), now), "59m")
        self.assertEqual(cloud.format_countdown(iso(seconds=1), now), "\u20071m")
        self.assertEqual(cloud.format_countdown(iso(seconds=-10), now), "")
        self.assertEqual(cloud.format_countdown("", now), "")

    def test_make_pkce(self):
        verifier, challenge = cloud.make_pkce()
        self.assertEqual(len(verifier), 43)
        self.assertEqual(len(challenge), 43)
        self.assertNotIn("=", verifier)
        self.assertNotIn("=", challenge)
        expected = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).decode("ascii").rstrip("=")
        self.assertEqual(challenge, expected)

    def test_parse_accounts_json_formats(self):
        # 1. agy / Keyring 巢狀格式
        nested = json.dumps({
            "auth_method": "consumer",
            "id_token_email": "a@example.com",
            "token": {"access_token": "at1", "refresh_token": "rt1", "expiry": "2026-12-12T00:00:00Z"},
        })
        res1 = creds.parse_accounts_json(nested)
        self.assertEqual(len(res1), 1)
        self.assertEqual(res1[0]["email"], "a@example.com")
        self.assertEqual(res1[0]["refresh_token"], "rt1")

        # 2. Antigravity-Manager 匯出陣列格式（expiry_timestamp）
        am_export = json.dumps([
            {
                "email": "b@example.com",
                "token": {"access_token": "at2", "refresh_token": "rt2", "expiry_timestamp": 1765497600},
            }
        ])
        res2 = creds.parse_accounts_json(am_export)
        self.assertEqual(len(res2), 1)
        self.assertEqual(res2[0]["email"], "b@example.com")
        self.assertTrue(res2[0]["expiry"].endswith("Z"))

        # 3. agy-switch vault 格式
        vault = json.dumps({"accounts": [{"email": "c@example.com", "refresh_token": "rt3", "q5h_gemini": 88}]})
        res3 = creds.parse_accounts_json(vault)
        self.assertEqual(len(res3), 1)
        self.assertEqual(res3[0]["q5h_gemini"], 88)

        # 4. 壞 JSON 不拋錯
        self.assertEqual(creds.parse_accounts_json("{broken"), [])

    def test_upsert_account(self):
        accounts = [{"email": "a@example.com", "access_token": "old", "refresh_token": "rt1"}]
        creds.upsert_account(accounts, {"email": "A@example.com", "access_token": "new", "refresh_token": "rt2"})
        self.assertEqual(len(accounts), 1)
        self.assertEqual(accounts[0]["access_token"], "new")
        self.assertEqual(accounts[0]["refresh_token"], "rt2")

        creds.upsert_account(accounts, {"email": "first@example.com", "refresh_token": "rt0"}, prepend=True)
        self.assertEqual(accounts[0]["email"], "first@example.com")

    def test_scroll_visible(self):
        self.assertFalse(gui.scroll_visible("0.0", "1.0"))
        self.assertTrue(gui.scroll_visible("0.0", "0.8"))
        self.assertTrue(gui.scroll_visible("0.1", "1.0"))
        self.assertFalse(gui.scroll_visible("bad", "1.0"))

    def test_native_readonly_probes(self):
        self.assertIsInstance(creds.is_agy_running(), bool)
        cur = creds.read_current_keyring()
        self.assertTrue(cur is None or isinstance(cur, dict))

    def test_parse_accounts_json_dedup_and_bad_expires_in(self):
        raw = json.dumps([
            {"email": "dup@example.com", "refresh_token": "rt1", "expires_in": "not-a-number"},
            {"email": "DUP@example.com", "refresh_token": "rt2"},
        ])
        parsed = creds.parse_accounts_json(raw)
        self.assertEqual(len(parsed), 1)
        self.assertEqual(parsed[0]["refresh_token"], "rt1")
        self.assertEqual(parsed[0]["expires_in"], 3599)

    def test_vault_roundtrip_and_write_credentials_mocked(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            fake_vault = tmp_path / ".agy-switch" / "accounts.json"
            sample = [{"email": "u@example.com", "refresh_token": "rt1", "access_token": "at1", "expiry": "2026-12-12T00:00:00Z"}]
            with mock.patch.object(creds, "VAULT_PATH", fake_vault):
                creds.save_vault(sample)
                loaded = creds.load_vault()
                self.assertEqual(len(loaded), 1)
                self.assertEqual(loaded[0]["email"], "u@example.com")
                self.assertIsInstance(json.loads(fake_vault.read_text(encoding="utf-8")), list)

            fake_advapi = mock.Mock()
            fake_advapi.CredWriteW.return_value = True
            with mock.patch.object(creds, "HOME_DIR", tmp_path), \
                 mock.patch.object(creds, "_advapi32", fake_advapi), \
                 mock.patch.object(creds, "_user_scope_path", return_value=tmp_path / "scope"):
                creds.write_account_credentials(sample[0])
                fake_advapi.CredWriteW.assert_called_once()
                self.assertTrue((tmp_path / ".gemini" / "antigravity-cli" / "antigravity-oauth-token").is_file())
                self.assertTrue((tmp_path / ".gemini" / "oauth_creds.json").is_file())
                self.assertEqual(
                    json.loads((tmp_path / ".gemini" / "google_accounts.json").read_text(encoding="utf-8"))["active"],
                    "u@example.com",
                )

    def test_refresh_access_token(self):
        acc = {"refresh_token": "rt1", "access_token": "old"}
        with mock.patch.object(cloud, "resolve_client_secret", return_value="dummy-secret"):
            with mock.patch.object(cloud, "_post_form", return_value={"access_token": "new_at", "expires_in": 3600}):
                self.assertTrue(cloud.refresh_access_token(acc))
                self.assertEqual(acc["access_token"], "new_at")
            with mock.patch.object(cloud, "_post_form", return_value={}):
                self.assertFalse(cloud.refresh_access_token(acc))
            with mock.patch.object(cloud, "_post_form", side_effect=OSError("net")):
                self.assertFalse(cloud.refresh_access_token(acc))

    def test_refresh_account_quota_paths(self):
        future = (datetime.now(timezone.utc) + timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
        # 1. Paid account: retrieveUserQuotaSummary 200
        acc_paid = {"email": "p@example.com", "access_token": "at", "refresh_token": "rt", "expiry": future}
        summary = {
            "groups": [
                {
                    "displayName": "Gemini Models",
                    "buckets": [
                        {"bucketId": "gemini-5h", "window": "5h", "remainingFraction": 0.9, "resetTime": "2026-12-11T20:00:00Z"},
                        {"bucketId": "gemini-weekly", "window": "weekly", "remainingFraction": 0.25, "resetTime": "2026-12-13T00:00:00Z"},
                    ],
                },
                {
                    "displayName": "Claude and GPT models",
                    "buckets": [
                        {"bucketId": "3p-5h", "window": "5h", "remainingFraction": 1.0},
                        {"bucketId": "3p-weekly", "window": "weekly", "remainingFraction": 0.8},
                    ],
                },
            ]
        }
        with mock.patch.object(cloud, "_post_quota", return_value=(True, 200, summary)):
            ok, err = cloud.refresh_account_quota(acc_paid)
            self.assertTrue(ok)
            self.assertEqual(err, "")
            self.assertEqual((acc_paid["q5h_gemini"], acc_paid["q5h_claude"]), (90, 100))
            self.assertEqual((acc_paid["q7d_gemini"], acc_paid["q7d_claude"]), (25, 80))

        # 2. Free account: retrieveUserQuotaSummary 200 (gemini-weekly only)
        acc_free = {"email": "f@example.com", "access_token": "at", "refresh_token": "rt", "expiry": future}
        free_summary = {
            "groups": [
                {
                    "displayName": "Gemini Models",
                    "buckets": [
                        {"bucketId": "gemini-weekly", "window": "weekly", "remainingFraction": 0.70, "resetTime": "2026-12-18T00:00:00Z"},
                    ],
                }
            ]
        }
        with mock.patch.object(cloud, "_post_quota", return_value=(True, 200, free_summary)):
            ok, err = cloud.refresh_account_quota(acc_free)
            self.assertTrue(ok)
            self.assertIsNone(acc_free["q5h_gemini"])
            self.assertIsNone(acc_free["q5h_claude"])
            self.assertEqual(acc_free["q7d_gemini"], 70)
            self.assertIsNone(acc_free["q7d_claude"])

        # 3. Proto3 zero omission: missing remainingFraction with resetTime -> 0%
        acc_zero = {"email": "z@example.com", "access_token": "at", "refresh_token": "rt", "expiry": future}
        zero_summary = {
            "groups": [
                {
                    "displayName": "Gemini Models",
                    "buckets": [
                        {"bucketId": "gemini-weekly", "window": "weekly", "resetTime": "2026-12-18T00:00:00Z"},
                    ],
                }
            ]
        }
        with mock.patch.object(cloud, "_post_quota", return_value=(True, 200, zero_summary)):
            ok, err = cloud.refresh_account_quota(acc_zero)
            self.assertTrue(ok)
            self.assertEqual(acc_zero["q7d_gemini"], 0)

        # 4. Paid account hitting 503 or 403 preserves previous cached quota
        with mock.patch.object(cloud, "_post_quota", return_value=(False, 503, None)):
            ok, err = cloud.refresh_account_quota(acc_paid)
            self.assertFalse(ok)
            self.assertEqual(err, "HTTP 503")
            self.assertEqual(acc_paid["q5h_gemini"], 90)
            self.assertEqual(acc_paid["q7d_gemini"], 25)

        with mock.patch.object(cloud, "_post_quota", return_value=(False, 403, {"validation_url": "https://accounts.google.com/v3/signin/continue?plt=abc"})):
            ok, err = cloud.refresh_account_quota(acc_paid)
            self.assertFalse(ok)
            self.assertEqual(err, "需要驗證 (403)")
            self.assertEqual(acc_paid.get("_validation_url"), "https://accounts.google.com/v3/signin/continue?plt=abc")
            self.assertEqual(acc_paid["q5h_gemini"], 90)

        body_403 = json.dumps({
            "error": {
                "code": 403,
                "details": [{"reason": "VALIDATION_REQUIRED", "metadata": {"validation_url": "https://accounts.google.com/v3/signin/continue?plt=xyz"}}],
            }
        })
        self.assertEqual(cloud.extract_validation_url(body_403), "https://accounts.google.com/v3/signin/continue?plt=xyz")
        self.assertIsNone(cloud.extract_validation_url('{"error":{"details":[{"metadata":{"validation_url":"http://insecure"}}]}}'))

        # 5. 401 -> refresh_access_token -> 200 retry
        acc_retry = {"email": "r@example.com", "access_token": "at", "refresh_token": "rt", "expiry": future}
        with mock.patch.object(cloud, "_post_quota", side_effect=[(False, 401, None), (True, 200, free_summary)]), \
             mock.patch.object(cloud, "refresh_access_token", return_value=True) as m_ref:
            ok, err = cloud.refresh_account_quota(acc_retry)
            self.assertTrue(ok)
            self.assertEqual(err, "")
            self.assertEqual(acc_retry["q7d_gemini"], 70)
            m_ref.assert_called_once()

        # 6. Network failure
        with mock.patch.object(cloud, "_post_quota", return_value=(False, 0, None)):
            ok, err = cloud.refresh_account_quota(acc_free)
            self.assertFalse(ok)
            self.assertEqual(err, "連線失敗")

    def test_hub_user_agent_parsing_and_fallback(self):
        self.assertEqual(
            cloud._parse_latest_hub_version('[{"version":"2.40.0","execution_id":"123"}]'),
            "2.40.0",
        )
        self.assertIsNone(cloud._parse_latest_hub_version("not json"))
        with mock.patch.object(cloud, "_HUB_UA_CACHE", None), \
             mock.patch.object(cloud.urllib.request, "urlopen", side_effect=OSError("offline")):
            ua = cloud.get_hub_user_agent()
            self.assertIn(f"antigravity/hub/{cloud._DEFAULT_HUB_VERSION}", ua)

    def test_apply_app_id(self):
        import ctypes

        gui.apply_app_id()
        p = ctypes.c_wchar_p()
        hr = ctypes.windll.shell32.GetCurrentProcessExplicitAppUserModelID(ctypes.byref(p))
        self.assertEqual(hr, 0)
        self.assertEqual(p.value, "Artin0123.windows-setup.agy-switch")


if __name__ == "__main__":
    unittest.main()
