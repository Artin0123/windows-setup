"""Windows 憑證管理員 (gemini:antigravity)、~/.gemini 檔案同步與本地帳號快照庫。"""

from __future__ import annotations

import base64
import ctypes
from ctypes import wintypes
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import threading

HOME_DIR = Path.home()
_HERE = Path(__file__).resolve().parent
APP_DIR = _HERE.parent if _HERE.is_file() else _HERE
VAULT_PATH = APP_DIR / "accounts.json"
VAULT_LOCK = threading.Lock()

CRED_TARGET = "gemini:antigravity"
CRED_USER = "antigravity"
CRED_TYPE_GENERIC = 1
CRED_PERSIST_LOCAL_MACHINE = 2

# 對齊 Gemini CLI ~/.gemini/oauth_creds.json 的 4 個標準 scope（與 cloud.py 的 7 個 Antigravity OAuth scope 用途不同）
_OAUTH_SCOPE_STR = (
    "https://www.googleapis.com/auth/userinfo.email openid "
    "https://www.googleapis.com/auth/cloud-platform "
    "https://www.googleapis.com/auth/userinfo.profile"
)

_TOKEN_FIELDS = (
    "access_token",
    "refresh_token",
    "id_token",
    "expiry",
    "expires_in",
    "auth_method",
    "token_type",
    "credential_user_scope",
)


# ── 時間與 JWT 小工具 ────────────────────────────────────────────────────────

def utc_iso(offset_seconds: int = 0) -> str:
    return (datetime.now(timezone.utc) + timedelta(seconds=offset_seconds)).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def parse_utc(iso_str: str) -> datetime | None:
    if not iso_str:
        return None
    try:
        dt = datetime.fromisoformat(iso_str.replace("Z", "+00:00"))
        return (dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt).astimezone(timezone.utc)
    except Exception:
        return None


def ts_to_iso(ts: int | float) -> str:
    if not ts or ts <= 0:
        return ""
    secs = ts / 1000.0 if ts > 10_000_000_000 else float(ts)
    return datetime.fromtimestamp(secs, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def extract_email_from_jwt(id_token: str) -> str:
    if not id_token or "." not in id_token:
        return ""
    try:
        part = id_token.split(".")[1]
        part += "=" * (-len(part) % 4)
        return str(json.loads(base64.urlsafe_b64decode(part).decode("utf-8")).get("email") or "")
    except Exception:
        return ""


# ── 多格式帳號解析與本地快照庫 ───────────────────────────────────────────────

def parse_accounts_json(raw: str) -> list[dict]:
    """統一解析 agy-switch vault、Keyring JSON、antigravity-oauth-token、oauth_creds.json、Antigravity-Manager 匯出檔。"""
    try:
        data = json.loads(raw)
    except Exception:
        return []

    if isinstance(data, list):
        items = data
    elif isinstance(data, dict) and isinstance(data.get("accounts"), list):
        items = data["accounts"]
    elif isinstance(data, dict):
        items = [data]
    else:
        return []

    out: list[dict] = []
    seen: set[str] = set()
    for item in items:
        if not isinstance(item, dict):
            continue
        tok = item.get("token") if isinstance(item.get("token"), dict) else None
        src = tok or item
        refresh = str(src.get("refresh_token") or "")
        if not refresh:
            continue

        id_token = str(item.get("id_token") or (tok.get("id_token") if tok else "") or "")
        email = str(item.get("email") or item.get("id_token_email") or extract_email_from_jwt(id_token) or "")
        if not email:
            continue
        email_key = email.lower()
        if email_key in seen:
            continue
        seen.add(email_key)

        expiry = str(src.get("expiry") or "")
        if not expiry:
            ts = src.get("expiry_timestamp") or src.get("expiry_date") or 0
            if isinstance(ts, (int, float)) and ts > 0:
                expiry = ts_to_iso(ts)

        try:
            expires_in = int(src.get("expires_in") or 3599)
        except (TypeError, ValueError):
            expires_in = 3599

        out.append({
            "email": email,
            "auth_method": str(item.get("auth_method") or "consumer"),
            "id_token": id_token,
            "access_token": str(src.get("access_token") or ""),
            "refresh_token": refresh,
            "token_type": str(src.get("token_type") or "Bearer"),
            "expires_in": expires_in,
            "expiry": expiry,
            "credential_user_scope": str(item.get("credential_user_scope") or ""),
            "q5h_gemini": item.get("q5h_gemini"),
            "q5h_claude": item.get("q5h_claude"),
            "q7d_gemini": item.get("q7d_gemini"),
            "q7d_claude": item.get("q7d_claude"),
            "q5h_gemini_reset": str(item.get("q5h_gemini_reset") or ""),
            "q5h_claude_reset": str(item.get("q5h_claude_reset") or ""),
            "q7d_gemini_reset": str(item.get("q7d_gemini_reset") or ""),
            "q7d_claude_reset": str(item.get("q7d_claude_reset") or ""),
        })
    return out


def find_account(accounts: list[dict], email: str) -> dict | None:
    low = email.lower()
    for acc in accounts:
        if acc["email"].lower() == low:
            return acc
    return None


def upsert_account(accounts: list[dict], incoming: dict, prepend: bool = False) -> dict:
    existing = find_account(accounts, incoming["email"])
    if existing:
        for k in _TOKEN_FIELDS:
            if incoming.get(k):
                existing[k] = incoming[k]
        return existing
    if prepend:
        accounts.insert(0, incoming)
    else:
        accounts.append(incoming)
    return incoming


def load_vault() -> list[dict]:
    with VAULT_LOCK:
        if not VAULT_PATH.is_file():
            return []
        return parse_accounts_json(VAULT_PATH.read_text(encoding="utf-8"))


def save_vault(accounts: list[dict]) -> None:
    """原子性寫入 accounts.json（純 JSON 陣列，與匯出格式一致；先寫 .tmp 再 os.replace）。"""
    with VAULT_LOCK:
        VAULT_PATH.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(list(accounts), indent=2, ensure_ascii=False)
        tmp = VAULT_PATH.with_suffix(".json.tmp")
        tmp.write_text(payload, encoding="utf-8")
        os.replace(tmp, VAULT_PATH)


# ── Windows Credential Manager（advapi32）與 ~/.gemini 檔案同步 ──────────────

class _CREDENTIALW(ctypes.Structure):
    _fields_ = [
        ("Flags", wintypes.DWORD),
        ("Type", wintypes.DWORD),
        ("TargetName", wintypes.LPWSTR),
        ("Comment", wintypes.LPWSTR),
        ("LastWritten", wintypes.FILETIME),
        ("CredentialBlobSize", wintypes.DWORD),
        ("CredentialBlob", ctypes.POINTER(ctypes.c_ubyte)),
        ("Persist", wintypes.DWORD),
        ("AttributeCount", wintypes.DWORD),
        ("Attributes", ctypes.c_void_p),
        ("TargetAlias", wintypes.LPWSTR),
        ("UserName", wintypes.LPWSTR),
    ]


_advapi32 = ctypes.windll.advapi32
_advapi32.CredReadW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(ctypes.POINTER(_CREDENTIALW))]
_advapi32.CredReadW.restype = wintypes.BOOL
_advapi32.CredWriteW.argtypes = [ctypes.POINTER(_CREDENTIALW), wintypes.DWORD]
_advapi32.CredWriteW.restype = wintypes.BOOL
_advapi32.CredFree.argtypes = [ctypes.c_void_p]


def _user_scope_path() -> Path:
    appdata = os.environ.get("APPDATA") or str(HOME_DIR / "AppData" / "Roaming")
    return Path(appdata) / "antigravity" / "credential-user-scope"


def read_user_scope() -> str:
    p = _user_scope_path()
    try:
        return p.read_text(encoding="utf-8").strip() if p.is_file() else ""
    except Exception:
        return ""


def read_current_keyring() -> dict | None:
    pcred = ctypes.POINTER(_CREDENTIALW)()
    if not _advapi32.CredReadW(CRED_TARGET, CRED_TYPE_GENERIC, 0, ctypes.byref(pcred)):
        return None
    try:
        cred = pcred.contents
        if not cred.CredentialBlobSize or not cred.CredentialBlob:
            return None
        raw = bytes(ctypes.cast(cred.CredentialBlob, ctypes.POINTER(ctypes.c_ubyte * cred.CredentialBlobSize)).contents)
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            return None
        parsed = parse_accounts_json(text)
        return parsed[0] if parsed else None
    finally:
        _advapi32.CredFree(pcred)


def write_account_credentials(acc: dict) -> None:
    expiry = acc.get("expiry") or utc_iso(int(acc.get("expires_in") or 3599))
    payload = {
        "auth_method": acc.get("auth_method") or "consumer",
        "id_token_email": acc["email"],
        "token": {
            "access_token": acc.get("access_token") or "",
            "token_type": acc.get("token_type") or "Bearer",
            "refresh_token": acc["refresh_token"],
            "expiry": expiry,
            "expires_in": int(acc.get("expires_in") or 3599),
        },
    }
    if acc.get("id_token"):
        payload["id_token"] = acc["id_token"]

    # 1. 直接以 CredWriteW 覆寫 Windows Credential Manager（原始 UTF-8 位元組，不預先刪除避免失敗空窗）
    blob = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    buf = (ctypes.c_ubyte * len(blob)).from_buffer_copy(blob)
    cred = _CREDENTIALW(
        Flags=0,
        Type=CRED_TYPE_GENERIC,
        TargetName=CRED_TARGET,
        Comment=None,
        CredentialBlobSize=len(blob),
        CredentialBlob=buf,
        Persist=CRED_PERSIST_LOCAL_MACHINE,
        AttributeCount=0,
        Attributes=None,
        TargetAlias=None,
        UserName=CRED_USER,
    )
    if not _advapi32.CredWriteW(ctypes.byref(cred), 0):
        raise OSError(f"CredWriteW 失敗（Win32 error {ctypes.GetLastError()}）")

    # 2. 同步 ~/.gemini 檔案層憑證
    gemini_dir = HOME_DIR / ".gemini"
    agy_cli_dir = gemini_dir / "antigravity-cli"
    agy_cli_dir.mkdir(parents=True, exist_ok=True)
    (agy_cli_dir / "antigravity-oauth-token").write_text(
        json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8"
    )

    exp_dt = parse_utc(expiry) or (datetime.now(timezone.utc) + timedelta(hours=1))
    oauth_creds = {
        "access_token": acc.get("access_token") or "",
        "refresh_token": acc["refresh_token"],
        "token_type": "Bearer",
        "expiry_date": int(exp_dt.timestamp() * 1000),
        "scope": _OAUTH_SCOPE_STR,
    }
    if acc.get("id_token"):
        oauth_creds["id_token"] = acc["id_token"]
    (gemini_dir / "oauth_creds.json").write_text(
        json.dumps(oauth_creds, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    (gemini_dir / "google_accounts.json").write_text(
        json.dumps({"active": acc["email"], "old": []}, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )

    # 3. 同步或清理 credential-user-scope
    scope_path = _user_scope_path()
    scope_val = acc.get("credential_user_scope") or ""
    try:
        if scope_val:
            scope_path.parent.mkdir(parents=True, exist_ok=True)
            scope_path.write_text(scope_val, encoding="utf-8")
        elif scope_path.is_file():
            scope_path.unlink()
    except Exception:
        pass


# ── 進程偵測（Win32 Toolhelp32，零子進程閃窗） ───────────────────────────────

class _PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD),
        ("cntUsage", wintypes.DWORD),
        ("th32ProcessID", wintypes.DWORD),
        ("th32DefaultHeapID", ctypes.c_void_p),
        ("th32ModuleID", wintypes.DWORD),
        ("cntThreads", wintypes.DWORD),
        ("th32ParentProcessID", wintypes.DWORD),
        ("pcPriClassBase", ctypes.c_long),
        ("dwFlags", wintypes.DWORD),
        ("szExeFile", wintypes.WCHAR * 260),
    ]


def is_agy_running() -> bool:
    """檢查目前是否有 agy.exe 正在執行（僅用於切號後溫和提醒）。"""
    k32 = ctypes.windll.kernel32
    snap = k32.CreateToolhelp32Snapshot(0x00000002, 0)  # TH32CS_SNAPPROCESS
    if snap in (0, -1, ctypes.c_void_p(-1).value):
        return False
    try:
        entry = _PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(_PROCESSENTRY32W)
        if not k32.Process32FirstW(snap, ctypes.byref(entry)):
            return False
        while True:
            if entry.szExeFile.lower() == "agy.exe":
                return True
            if not k32.Process32NextW(snap, ctypes.byref(entry)):
                return False
    finally:
        k32.CloseHandle(snap)
