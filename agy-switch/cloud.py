"""Google Loopback OAuth 登入、Token 刷新與 CloudCode 雙池額度查詢。"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import base64
import hashlib
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import threading
import urllib.error
import urllib.parse
import urllib.request
import webbrowser

import creds

OAUTH_CLIENT_ID = "1071006060591-tmhssin2h21lcre235vtolojh4g403ep.apps.googleusercontent.com"
# 不在原始碼硬編碼 client_secret（避免觸發 GitHub Secret Scanning）：
# 執行期直接從本機已安裝的 agy.exe 讀取，並以不可逆的 SHA-256 指紋定位正確那一組。
_OAUTH_SECRET_SHA256 = "1d2f041093fd95aa8995a038c711d50a7960da09a505381c09a745d6ad0ecc60"
_SECRET_RE = re.compile(rb"GOCSPX-[A-Za-z0-9_-]{28}")
_CACHED_CLIENT_SECRET: str | None = None
OAUTH_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
OAUTH_TOKEN_URL = "https://oauth2.googleapis.com/token"
OAUTH_SCOPE = " ".join([
    "openid",
    "https://www.googleapis.com/auth/cloud-platform",
    "https://www.googleapis.com/auth/userinfo.email",
    "https://www.googleapis.com/auth/userinfo.profile",
    "https://www.googleapis.com/auth/cclog",
    "https://www.googleapis.com/auth/experimentsandconfigs",
    "https://www.googleapis.com/auth/aicode",
])

HUB_USER_AGENT = "antigravity/hub/2.33.0 (aidev_client; os_type=windows; arch=amd64; cl=1021296516)"
QUOTA_SUMMARY_ENDPOINTS = (
    "https://daily-cloudcode-pa.googleapis.com/v1internal:retrieveUserQuotaSummary",
    "https://daily-cloudcode-pa.sandbox.googleapis.com/v1internal:retrieveUserQuotaSummary",
)
FETCH_MODELS_ENDPOINTS = (
    "https://daily-cloudcode-pa.googleapis.com/v1internal:fetchAvailableModels",
    "https://daily-cloudcode-pa.sandbox.googleapis.com/v1internal:fetchAvailableModels",
)


def _pad2(n: int) -> str:
    """用數字等寬空白 U+2007 (Figure Space) 補齊兩位，在微軟正黑體中與數字像素寬完全一致。"""
    return f"\u2007{n}" if n < 10 else str(n)


def format_countdown(reset_iso: str | None, now: datetime | None = None) -> str:
    """將重置時間轉成最接近的單一單位（d / h / m，固定兩位寬度前補等寬空白）。
    先加 60 秒再無條件捨去：既容忍未扣減時的些微網路誤差，又自然讓 1 分鐘內保底顯示 1m。"""
    dt = creds.parse_utc(reset_iso or "")
    if dt is None:
        return ""
    ref = now or datetime.now(timezone.utc)
    rem = (dt - ref).total_seconds()
    if rem <= 0:
        return ""
    adj = int(rem + 60)
    if adj >= 86400:
        return f"{_pad2(adj // 86400)}d"
    if adj >= 3600:
        return f"{_pad2(adj // 3600)}h"
    return f"{_pad2(adj // 60)}m"


def _format_quota_side(
    pct: int | None,
    reset_iso: str | None,
    default_cd: str = "",
    now: datetime | None = None,
) -> str:
    if pct is None:
        return "-"
    cd = format_countdown(reset_iso, now) or default_cd
    return f"{pct}% ({cd})" if cd else f"{pct}%"


def format_quota_cell(
    gemini: int | None,
    claude: int | None,
    gemini_reset: str | None = None,
    claude_reset: str | None = None,
    default_cd: str = "",
    now: datetime | None = None,
) -> str:
    if gemini is None and claude is None:
        return ""
    g = _format_quota_side(gemini, gemini_reset, default_cd, now)
    c = _format_quota_side(claude, claude_reset, default_cd, now)
    return f"{g} / {c}"


def _callback_html(icon: str, icon_color: str, title: str, body: str, auto_close: bool = False) -> bytes:
    """深色卡片回呼頁（配色對齊 codex-proxy/oauth.py）。"""
    script = "<script>setTimeout(function(){window.close();},1500);</script>" if auto_close else ""
    return (
        "<!doctype html><html><head><meta charset='utf-8'><title>agy-switch</title></head>"
        "<body style=\"margin:0;min-height:100vh;display:flex;align-items:center;"
        "justify-content:center;background:#0f172a;color:#e2e8f0;"
        "font-family:'Microsoft YaHei',sans-serif;text-align:center\">"
        "<div style=\"background:#1e293b;border:1px solid #334155;border-radius:12px;"
        "padding:32px 44px;box-shadow:0 12px 32px rgba(0,0,0,.35)\">"
        f"<div style=\"font-size:28px;color:{icon_color};margin-bottom:8px\">{icon}</div>"
        f"<h2 style=\"margin:0 0 10px;font-size:22px;font-weight:600\">{title}</h2>"
        f"<p style=\"margin:0;color:#94a3b8;font-size:15px\">{body}</p>"
        f"</div>{script}</body></html>"
    ).encode("utf-8")


def _find_agy_exe() -> Path | None:
    which = shutil.which("agy")
    if which:
        p = Path(which)
        if p.is_file():
            return p
    local = os.environ.get("LOCALAPPDATA") or ""
    if local:
        p = Path(local) / "agy" / "bin" / "agy.exe"
        if p.is_file():
            return p
    return None


def resolve_client_secret() -> str:
    """從環境變數 AGY_OAUTH_CLIENT_SECRET 或本機已安裝的 agy.exe 動態取得 OAuth client_secret。"""
    global _CACHED_CLIENT_SECRET
    if _CACHED_CLIENT_SECRET:
        return _CACHED_CLIENT_SECRET

    env_val = (os.environ.get("AGY_OAUTH_CLIENT_SECRET") or "").strip()
    if env_val:
        _CACHED_CLIENT_SECRET = env_val
        return env_val

    agy_exe = _find_agy_exe()
    if agy_exe is None:
        raise RuntimeError("找不到本機 agy.exe，無法取得 OAuth 設定（或設定環境變數 AGY_OAUTH_CLIENT_SECRET）")

    raw = agy_exe.read_bytes()
    first_cand = ""
    for m in _SECRET_RE.finditer(raw):
        cand = m.group(0).decode("ascii")
        if not first_cand:
            first_cand = cand
        if hashlib.sha256(cand.encode("ascii")).hexdigest() == _OAUTH_SECRET_SHA256:
            _CACHED_CLIENT_SECRET = cand
            return cand

    if first_cand:
        _CACHED_CLIENT_SECRET = first_cand
        return first_cand
    raise RuntimeError("無法從本機 agy.exe 讀取 OAuth 設定")


def _post_form(url: str, params: dict) -> dict:
    body = urllib.parse.urlencode(params).encode("utf-8")
    req = urllib.request.Request(
        url, data=body, headers={"Content-Type": "application/x-www-form-urlencoded"}, method="POST"
    )
    with urllib.request.urlopen(req, timeout=15) as resp:
        return json.loads(resp.read().decode("utf-8"))


def make_pkce() -> tuple[str, str]:
    """產生 PKCE (RFC 7636) code_verifier 與 S256 code_challenge。"""
    verifier = base64.urlsafe_b64encode(secrets.token_bytes(32)).decode("ascii").rstrip("=")
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).decode("ascii").rstrip("=")
    return verifier, challenge


def oauth_login_with_browser(cancel_event: threading.Event) -> dict | None:
    expected_state = secrets.token_urlsafe(24)
    code_verifier, code_challenge = make_pkce()
    result: dict = {"code": None, "error": None}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            return

        def do_GET(self):
            parsed = urllib.parse.urlparse(self.path)
            if parsed.path != "/oauth-callback":
                self.send_response(404)
                self.end_headers()
                return
            qs = urllib.parse.parse_qs(parsed.query)
            err = (qs.get("error") or [""])[0]
            got_state = (qs.get("state") or [""])[0]
            code = (qs.get("code") or [""])[0]
            if err or not code or got_state != expected_state:
                result["error"] = err or "State 驗證失敗"
                data = _callback_html("&#10005;", "#f87171", "授權失敗", "請關閉此分頁並返回 agy-switch 重試。")
                self.send_response(400)
            else:
                result["code"] = code
                data = _callback_html("&#10003;", "#38bdf8", "登入完成", "可以關閉此分頁，回到 agy-switch 視窗。", auto_close=True)
                self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    server = HTTPServer(("127.0.0.1", 0), Handler)
    server.timeout = 0.25
    redirect_uri = f"http://127.0.0.1:{server.server_address[1]}/oauth-callback"
    auth_url = f"{OAUTH_AUTH_URL}?" + urllib.parse.urlencode({
        "client_id": OAUTH_CLIENT_ID,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": OAUTH_SCOPE,
        "code_challenge": code_challenge,
        "code_challenge_method": "S256",
        "access_type": "offline",
        "prompt": "consent",
        "include_granted_scopes": "true",
        "state": expected_state,
    })

    try:
        webbrowser.open(auth_url)
        deadline = datetime.now(timezone.utc) + timedelta(minutes=3)
        while datetime.now(timezone.utc) < deadline:
            if cancel_event.is_set():
                return None
            server.handle_request()
            if result["code"] or result["error"]:
                break
        if result["error"]:
            raise RuntimeError(result["error"])
        if not result["code"]:
            raise TimeoutError("登入逾時（3 分鐘）")

        tok = _post_form(OAUTH_TOKEN_URL, {
            "code": result["code"],
            "client_id": OAUTH_CLIENT_ID,
            "client_secret": resolve_client_secret(),
            "redirect_uri": redirect_uri,
            "code_verifier": code_verifier,
            "grant_type": "authorization_code",
        })
        refresh_token = tok.get("refresh_token") or ""
        if not refresh_token:
            raise RuntimeError("Google 未回傳 refresh_token，請重新同意授權")
        access_token = tok.get("access_token") or ""
        id_token = tok.get("id_token") or ""
        expires_in = int(tok.get("expires_in") or 3599)
        email = creds.extract_email_from_jwt(id_token)
        if not email:
            req = urllib.request.Request(
                "https://www.googleapis.com/oauth2/v2/userinfo",
                headers={"Authorization": f"Bearer {access_token}"},
            )
            with urllib.request.urlopen(req, timeout=10) as resp:
                email = json.loads(resp.read().decode("utf-8")).get("email") or ""
        if not email:
            raise RuntimeError("無法取得帳號信箱，請重試登入")

        return {
            "email": email,
            "auth_method": "consumer",
            "id_token": id_token,
            "access_token": access_token,
            "refresh_token": refresh_token,
            "token_type": tok.get("token_type") or "Bearer",
            "expires_in": expires_in,
            "expiry": creds.utc_iso(expires_in),
            "credential_user_scope": "",
            "q5h_gemini": None,
            "q5h_claude": None,
            "q7d_gemini": None,
            "q7d_claude": None,
        }
    finally:
        server.server_close()


def refresh_access_token(acc: dict) -> bool:
    rt = acc.get("refresh_token") or ""
    if not rt:
        return False
    try:
        tok = _post_form(OAUTH_TOKEN_URL, {
            "client_id": OAUTH_CLIENT_ID,
            "client_secret": resolve_client_secret(),
            "refresh_token": rt,
            "grant_type": "refresh_token",
        })
        new_access = tok.get("access_token") or ""
        if not new_access:
            return False
        acc["access_token"] = new_access
        if tok.get("refresh_token"):
            acc["refresh_token"] = tok["refresh_token"]
        if tok.get("id_token"):
            acc["id_token"] = tok["id_token"]
        expires_in = int(tok.get("expires_in") or 3599)
        acc["expires_in"] = expires_in
        acc["expiry"] = creds.utc_iso(expires_in)
        return True
    except Exception:
        return False


def _post_quota(endpoints: tuple[str, ...], access_token: str) -> tuple[bool, int, dict | None]:
    last_code = 0
    for url in endpoints:
        req = urllib.request.Request(
            url,
            data=b"{}",
            headers={
                "Authorization": f"Bearer {access_token}",
                "Content-Type": "application/json",
                "User-Agent": HUB_USER_AGENT,
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=12) as resp:
                return True, resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            last_code = e.code
            if last_code in (401, 403):
                return False, last_code, None
        except Exception:
            continue
    return False, last_code, None


def _pick_gemini_7d(models: dict, prefixes: tuple[str, ...], require_reset: bool) -> tuple[int | None, str]:
    q7g: int | None = None
    r7g = ""
    for mid, m in models.items():
        low = mid.lower()
        if "gemini" not in low:
            continue
        if prefixes and not low.startswith(prefixes):
            continue
        qi = m.get("quotaInfo") if isinstance(m, dict) else None
        if not isinstance(qi, dict):
            continue
        if require_reset and not qi.get("resetTime"):
            continue
        frac = qi.get("remainingFraction")
        if not isinstance(frac, (int, float)):
            continue
        pct = max(0, min(100, round(float(frac) * 100)))
        if q7g is None or pct < q7g:
            q7g, r7g = pct, str(qi.get("resetTime") or "")
    return q7g, r7g


def refresh_account_quota(acc: dict) -> tuple[bool, str]:
    exp_dt = creds.parse_utc(acc.get("expiry") or "")
    pre_refreshed = False
    if not acc.get("access_token") or exp_dt is None or exp_dt <= datetime.now(timezone.utc) + timedelta(minutes=2):
        pre_refreshed = refresh_access_token(acc)
        if not pre_refreshed and not acc.get("access_token"):
            return False, "Token 刷新失敗"

    ok, code, data = _post_quota(QUOTA_SUMMARY_ENDPOINTS, acc.get("access_token") or "")
    if not ok and code == 401 and not pre_refreshed and refresh_access_token(acc):
        ok, code, data = _post_quota(QUOTA_SUMMARY_ENDPOINTS, acc.get("access_token") or "")

    if ok and isinstance(data, dict) and isinstance(data.get("groups"), list):
        q5g = q5c = q7g = q7c = None
        r5g = r5c = r7g = r7c = ""
        for g in data["groups"]:
            if not isinstance(g, dict):
                continue
            gname = str(g.get("displayName") or "").lower()
            for b in g.get("buckets") or []:
                if not isinstance(b, dict):
                    continue
                bid = str(b.get("bucketId") or "").lower()
                win = str(b.get("window") or "").lower()
                bname = str(b.get("displayName") or "").lower()
                frac = b.get("remainingFraction")
                pct = max(0, min(100, round(float(frac) * 100))) if isinstance(frac, (int, float)) else 0
                reset_time = str(b.get("resetTime") or "")

                is_claude = any(k in gname for k in ("claude", "gpt")) or bid.startswith("3p") or "claude" in bid
                is_gemini = (not is_claude) and ("gemini" in gname or bid.startswith("gemini"))
                if not (is_claude or is_gemini):
                    continue

                is_5h = win == "5h" or "5h" in bid or "five hour" in bname
                is_7d = win in ("weekly", "7d") or "weekly" in bid or "7d" in bid or "weekly" in bname
                if is_gemini and is_5h:
                    q5g, r5g = pct, reset_time
                elif is_gemini and is_7d:
                    q7g, r7g = pct, reset_time
                elif is_claude and is_5h:
                    q5c, r5c = pct, reset_time
                elif is_claude and is_7d:
                    q7c, r7c = pct, reset_time

        acc["q5h_gemini"], acc["q5h_claude"] = q5g, q5c
        acc["q7d_gemini"], acc["q7d_claude"] = q7g, q7c
        acc["q5h_gemini_reset"], acc["q5h_claude_reset"] = r5g, r5c
        acc["q7d_gemini_reset"], acc["q7d_claude_reset"] = r7g, r7c
        return True, ""

    # 僅在 403（免費帳號無 retrieveUserQuotaSummary 權限）時改走 fetchAvailableModels 保底；
    # 付費帳號若遇 5xx / 網路異常則直接回報失敗，保留畫面上一次的 5h/7d 快照不被覆蓋。
    if code == 403:
        fb_ok, fb_code, fb_data = _post_quota(FETCH_MODELS_ENDPOINTS, acc.get("access_token") or "")
        if not fb_ok and fb_code == 401 and not pre_refreshed and refresh_access_token(acc):
            fb_ok, fb_code, fb_data = _post_quota(FETCH_MODELS_ENDPOINTS, acc.get("access_token") or "")
        if fb_ok:
            if isinstance(fb_data, dict) and isinstance(fb_data.get("models"), dict):
                models = fb_data["models"]
                grouped_prefixes = tuple(k.lower() for k in (fb_data.get("groupedModels") or {}).keys() if "gemini" in k.lower())
                q7g, r7g = _pick_gemini_7d(models, grouped_prefixes, require_reset=False)
                if q7g is None:
                    q7g, r7g = _pick_gemini_7d(models, (), require_reset=True)
                if q7g is not None:
                    acc["q5h_gemini"], acc["q5h_claude"] = None, None
                    acc["q7d_gemini"], acc["q7d_claude"] = q7g, None
                    acc["q5h_gemini_reset"], acc["q5h_claude_reset"] = "", ""
                    acc["q7d_gemini_reset"], acc["q7d_claude_reset"] = r7g, ""
                    return True, ""
            return False, "查無額度資料"
        code = fb_code

    return False, (f"HTTP {code}" if code else "連線失敗")
