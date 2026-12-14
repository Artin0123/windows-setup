#!/usr/bin/env python3
from __future__ import annotations

import json
import re
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

# 確保 Windows 終端機輸出中文或符號時不會因預設編碼報錯
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

BASE_DIR = Path(__file__).resolve().parent
CONFIG_PATH = BASE_DIR / "config.json"
WEB_DIR = BASE_DIR / "web"
CONFIG_LOCK = threading.Lock()
MAX_JSON_BODY_BYTES = 1_048_576
CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".svg": "image/svg+xml; charset=utf-8",
}

MAX_PROMPT_CHARS = 4096
MAX_RECENT_COMMITS = 3
MAX_RECENT_CHARS = 300
MAX_STAT_CHARS = 600
MAX_OUTPUT_TOKENS = 1024
DIFF_EXCLUDES = [
    ":(exclude)*.lock",
    ":(exclude)*-lock.*",
    ":(exclude)*.min.*",
    ":(exclude)package-lock.json",
    ":(exclude)yarn.lock",
    ":(exclude)pnpm-lock.yaml",
    ":(exclude)uv.lock",
    ":(exclude)Cargo.lock",
    ":(exclude)poetry.lock",
]

DEFAULT_PROMPT = """Write a Git commit message for the changes below.

- Subject line: <= 50 chars. Match the language and prefix style of [Recent Commits] if present; otherwise use Conventional Commits (feat:, fix:, refactor:, docs:, chore:).
- Focus on what changed and why, not file-by-file lists.
- Body: when changes span multiple modules or distinct tasks (see [Changed Files]), add a blank line followed by 3-5 concise bullet points; omit the body only for small single-purpose changes.
- Output only the commit message (no markdown fences or explanations). Never copy [Recent Commits].

[Branch]
{branch}

[Recent Commits]
{recent}

[Changed Files]
{stat}

[Diff]
{diff}"""

DEFAULT_CONFIG = {
    "endpoint": "",
    "api_key": "",
    "model": "",
    "prompt_template": DEFAULT_PROMPT,
}


# ---------------------------------------------------------------------------
# 設定檔讀寫
# ---------------------------------------------------------------------------
def load_config() -> dict:
    config = DEFAULT_CONFIG.copy()
    if CONFIG_PATH.exists():
        try:
            with CONFIG_PATH.open("r", encoding="utf-8") as f:
                saved = json.load(f)
            if isinstance(saved, dict):
                config.update(saved)
        except (OSError, json.JSONDecodeError) as e:
            print(f"[WARN] Failed to load config, using defaults: {e}", file=sys.stderr)
    return config


def save_config(data: dict) -> dict:
    with CONFIG_LOCK:
        config = load_config()
        for key in ("endpoint", "api_key", "model", "prompt_template"):
            if key in data and isinstance(data[key], str):
                config[key] = data[key]
        with CONFIG_PATH.open("w", encoding="utf-8") as f:
            json.dump(config, f, ensure_ascii=False, indent=2)
        return config


# ---------------------------------------------------------------------------
# 終端機等待動畫
# ---------------------------------------------------------------------------
class Spinner:
    def __init__(self, message: str = "Generating commit message..."):
        self.message = message
        self._enabled = sys.stdout.isatty()
        self._stop_event = threading.Event()
        self._thread = threading.Thread(target=self._spin, daemon=True)

    def _spin(self):
        frames = ["|", "/", "-", "\\"]
        idx = 0
        while not self._stop_event.is_set():
            sys.stdout.write(f"\r{frames[idx % len(frames)]} {self.message}")
            sys.stdout.flush()
            idx += 1
            time.sleep(0.1)
        sys.stdout.write("\r" + " " * (len(self.message) + 4) + "\r")
        sys.stdout.flush()

    def __enter__(self):
        if self._enabled:
            self._thread.start()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        if self._enabled:
            self._stop_event.set()
            self._thread.join()


# ---------------------------------------------------------------------------
# Git 操作工具
# ---------------------------------------------------------------------------
def run_git(
    args: list[str], input_text: str | None = None
) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", *args],
        input=input_text,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )


def ensure_git_repo() -> bool:
    res = run_git(["rev-parse", "--is-inside-work-tree"])
    if res.returncode != 0 or res.stdout.strip() != "true":
        print("Error: Current directory is not a Git repository.", file=sys.stderr)
        return False
    return True


def truncate_text(text: str, max_chars: int) -> str:
    if len(text) <= max_chars:
        return text
    suffix = "\n... (truncated)"
    if max_chars <= len(suffix):
        return text[:max_chars]
    return text[: max_chars - len(suffix)].rstrip() + suffix


def compress_file_diff(raw_diff: str, filepath: str) -> str:
    lines: list[str] = [f"=== {filepath} ==="]
    for line in raw_diff.splitlines():
        if line.startswith(("diff --git ", "index ", "--- ", "+++ ")):
            continue
        lines.append(line)
    return "\n".join(lines)


def parse_per_file_diffs(full_diff: str) -> list[tuple[str, str]]:
    if not full_diff.strip():
        return []
    blocks = re.split(r"(?m)^(?=diff --git )", full_diff)
    result: list[tuple[str, str]] = []
    for block in blocks:
        block = block.strip()
        if not block:
            continue
        first_line = block.splitlines()[0]
        m = re.match(
            r'^diff --git (?:"a/(.+?)"|a/(.+?)) (?:"b/(.+?)"|b/(.+))$', first_line
        )
        filepath = (m.group(3) or m.group(4)) if m else "unknown"
        result.append((filepath, compress_file_diff(block, filepath)))
    return result


def allocate_diff_budget(file_diffs: list[tuple[str, str]], budget: int) -> str:
    if not file_diffs:
        return "(all changes are in excluded or binary files; refer to Changed Files)"
    if budget <= 0:
        return "(see Changed Files)"

    sep = "\n\n"
    usable_budget = max(0, budget - len(sep) * max(0, len(file_diffs) - 1))
    allocated: dict[int, str] = {}
    omitted = 0

    order = sorted(range(len(file_diffs)), key=lambda i: len(file_diffs[i][1]))
    remaining_budget = usable_budget
    remaining_count = len(order)

    for idx in order:
        filepath, content = file_diffs[idx]
        fair_share = remaining_budget // remaining_count if remaining_count > 0 else 0
        if len(content) <= fair_share:
            allocated[idx] = content
            remaining_budget -= len(content)
        elif fair_share >= 32:
            snippet = truncate_text(content, fair_share)
            allocated[idx] = snippet
            remaining_budget = max(0, remaining_budget - len(snippet))
        else:
            omitted += 1
        remaining_count -= 1

    parts = [allocated[i] for i in range(len(file_diffs)) if i in allocated]
    if omitted > 0:
        parts.append(f"... and {omitted} more file(s) (see Changed Files)")
    return truncate_text(sep.join(parts), budget)


def collect_staged_context(prompt_template: str) -> str | None:
    """Match VS Code behavior: commit staged changes if any, otherwise stage all."""
    staged_check = run_git(["diff", "--cached", "--quiet"])

    if staged_check.returncode == 0:
        status = run_git(["status", "--porcelain"])
        if not status.stdout.strip():
            print("Nothing to commit.")
            return None

        add_res = run_git(["add", "-A"])
        if add_res.returncode != 0:
            print(
                f"Error: git add -A failed: {add_res.stderr.strip()}", file=sys.stderr
            )
            return None

    branch_res = run_git(["branch", "--show-current"])
    branch_text = branch_res.stdout.strip() or "(detached)"

    recent_res = run_git(["log", f"-n{MAX_RECENT_COMMITS}", "--pretty=%s"])
    recent_lines = [
        line.strip() for line in recent_res.stdout.splitlines() if line.strip()
    ]
    recent_text = (
        truncate_text("\n".join(f"- {m}" for m in recent_lines), MAX_RECENT_CHARS)
        if recent_lines
        else "(none)"
    )

    stat_res = run_git(["diff", "--cached", "--stat"])
    stat_raw = stat_res.stdout.strip() or "(none)"
    stat_text = truncate_text(stat_raw, MAX_STAT_CHARS)

    base_prompt = render_prompt(
        prompt_template,
        branch=branch_text,
        recent=recent_text,
        stat=stat_text,
        diff="",
    )
    diff_budget = max(0, MAX_PROMPT_CHARS - len(base_prompt))

    diff_res = run_git(
        [
            "-c",
            "core.quotepath=false",
            "diff",
            "--cached",
            "-U1",
            "--",
            ":/",
            *DIFF_EXCLUDES,
        ]
    )
    file_diffs = parse_per_file_diffs(diff_res.stdout)

    diff_text = allocate_diff_budget(file_diffs, diff_budget)
    final_prompt = render_prompt(
        prompt_template,
        branch=branch_text,
        recent=recent_text,
        stat=stat_text,
        diff=diff_text,
    )
    return final_prompt[:MAX_PROMPT_CHARS]


# ---------------------------------------------------------------------------
# API 呼叫
# ---------------------------------------------------------------------------
def build_api_url(endpoint: str) -> str:
    base = endpoint.strip().rstrip("/")
    parsed = urllib.parse.urlparse(base)
    if parsed.scheme.lower() not in ("http", "https") or not parsed.hostname:
        raise ValueError("API 端點必須為有效的 http:// 或 https:// 網址")
    if parsed.username or parsed.password:
        raise ValueError("API 端點不允許包含內嵌帳號密碼")
    if base.endswith("/chat/completions"):
        return base
    return f"{base}/chat/completions"


class _SafeHttpRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        parsed = urllib.parse.urlparse(newurl)
        if parsed.scheme.lower() not in ("http", "https") or not parsed.hostname:
            raise urllib.error.URLError("拒絕重新導向至非 HTTP/HTTPS 網址")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_HTTP_OPENER = urllib.request.build_opener(_SafeHttpRedirectHandler())


def render_prompt(
    template: str,
    branch: str = "",
    recent: str = "",
    stat: str = "",
    diff: str = "",
) -> str:
    replacements = {
        "branch": branch,
        "recent": recent,
        "stat": stat,
        "diff": diff,
    }
    return re.sub(
        r"\{(branch|recent|stat|diff)\}",
        lambda m: replacements[m.group(1)],
        template,
    )


def clean_commit_message(text: str) -> str:
    cleaned = text.strip()
    m = re.search(r"```[a-zA-Z0-9_-]*\s*\n([\s\S]+?)\n?```", cleaned)
    if m:
        return m.group(1).strip()
    return cleaned


def _post_chat_completions(
    endpoint: str,
    api_key: str,
    payload: dict,
    timeout: int,
) -> tuple[int, str]:
    url = build_api_url(endpoint)
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    headers = {
        "Content-Type": "application/json",
        "User-Agent": "rc-auto-commit/1.0",
    }
    if api_key.strip():
        headers["Authorization"] = f"Bearer {api_key.strip()}"

    req = urllib.request.Request(url, data=data, headers=headers, method="POST")
    with _HTTP_OPENER.open(req, timeout=timeout) as resp:
        return resp.status, resp.read().decode("utf-8", errors="replace")


def call_chat_completions(
    endpoint: str,
    api_key: str,
    model: str,
    prompt: str,
    timeout: int = 60,
) -> str:
    if not endpoint.strip():
        raise ValueError("API endpoint is not configured. Run `rc web` to set it up.")
    if not model.strip():
        raise ValueError("Model name is not configured. Run `rc web` to set it up.")

    payload = {
        "model": model.strip(),
        "messages": [{"role": "user", "content": prompt}],
        "max_tokens": MAX_OUTPUT_TOKENS,
    }

    try:
        _, raw = _post_chat_completions(endpoint, api_key, payload, timeout)
    except ValueError as e:
        return False, str(e)
    except urllib.error.HTTPError as e:
        err_body = e.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"HTTP {e.code} error: {err_body[:400]}") from e
    except TimeoutError as e:
        raise RuntimeError(f"Request timed out ({timeout}s)") from e
    except urllib.error.URLError as e:
        if isinstance(e.reason, TimeoutError):
            raise RuntimeError(f"Request timed out ({timeout}s)") from e
        raise RuntimeError(f"Connection failed: {e.reason}") from e

    try:
        parsed = json.loads(raw)
        content = parsed["choices"][0]["message"]["content"]
    except (json.JSONDecodeError, KeyError, IndexError, TypeError) as e:
        raise RuntimeError(f"Failed to parse API response: {raw[:300]}") from e

    if not isinstance(content, str) or not content.strip():
        raise RuntimeError("Model returned an empty message.")

    return clean_commit_message(content)


def test_chat_completions(
    endpoint: str,
    api_key: str,
    model: str,
    timeout: int = 19,
) -> tuple[bool, str]:
    if not endpoint.strip():
        return False, "尚未設定 API 端點（Endpoint）"
    if not model.strip():
        return False, "尚未設定 Model 名稱"

    payload = {
        "model": model.strip(),
        "messages": [{"role": "user", "content": "only reply 1."}],
        "max_tokens": 8,
        "stream": False,
    }
    start = time.perf_counter()

    try:
        status, raw = _post_chat_completions(endpoint, api_key, payload, timeout)
        ms = int((time.perf_counter() - start) * 1000)
        if 200 <= status < 300:
            return True, f"連線成功（{ms}ms）"
        return False, raw.strip() or str(status)
    except ValueError as e:
        return False, str(e)
    except urllib.error.HTTPError as e:
        raw_err = e.read().decode("utf-8", errors="replace").strip()
        return False, raw_err or str(e.code)
    except TimeoutError:
        return False, f"請求逾時（{timeout}s）"
    except urllib.error.URLError as e:
        if isinstance(e.reason, TimeoutError):
            return False, f"請求逾時（{timeout}s）"
        return False, "上游連線失敗"


# ---------------------------------------------------------------------------
# 指令：自動提交 (rc)
# ---------------------------------------------------------------------------
def cmd_commit() -> int:
    if not ensure_git_repo():
        return 1

    config = load_config()
    if not config.get("endpoint", "").strip() or not config.get("model", "").strip():
        print(
            "Not configured yet. Run `rc web` to set endpoint, API key, and model.",
            file=sys.stderr,
        )
        return 1

    prompt = collect_staged_context(config["prompt_template"])
    if prompt is None:
        return 0

    try:
        with Spinner("Generating commit message..."):
            commit_msg = call_chat_completions(
                endpoint=config["endpoint"],
                api_key=config["api_key"],
                model=config["model"],
                prompt=prompt,
            )
    except Exception as e:
        print(f"Failed to generate commit message: {e}", file=sys.stderr)
        return 1

    commit_res = run_git(["commit", "-F", "-"], input_text=commit_msg)
    if commit_res.returncode != 0:
        print(f"Git commit failed:\n{commit_res.stderr.strip()}", file=sys.stderr)
        return 1

    print("Committed:\n")
    print(commit_msg)
    return 0


# ---------------------------------------------------------------------------
# 指令：復原上次提交 (rc u)
# ---------------------------------------------------------------------------
def cmd_undo() -> int:
    if not ensure_git_repo():
        return 1

    count_res = run_git(["rev-list", "--count", "HEAD"])
    if count_res.returncode != 0:
        print("No commits to undo.", file=sys.stderr)
        return 1

    commit_count = int(count_res.stdout.strip())
    last_msg = run_git(["log", "-1", "--pretty=%s"]).stdout.strip()

    if commit_count <= 1:
        res = run_git(["update-ref", "-d", "HEAD"])
    else:
        res = run_git(["reset", "--soft", "HEAD~1"])

    if res.returncode != 0:
        print(f"Failed to undo commit: {res.stderr.strip()}", file=sys.stderr)
        return 1

    print(f"Undid last commit (changes kept staged): {last_msg}")
    return 0


# ---------------------------------------------------------------------------
# 指令：網頁設定介面 (rc web)
# ---------------------------------------------------------------------------
class WebConfigHandler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        # 保持終端機乾淨，不印出每筆靜態資源請求
        pass

    def _send_json(self, status: int, payload: dict):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _send_static(self, filename: str):
        file_path = (WEB_DIR / filename).resolve()
        if not file_path.is_relative_to(WEB_DIR.resolve()) or not file_path.is_file():
            self.send_error(404, "File Not Found")
            return

        content_type = CONTENT_TYPES.get(
            file_path.suffix.lower(), "application/octet-stream"
        )

        data = file_path.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _is_local_origin(self) -> bool:
        origin = self.headers.get("Origin")
        if not origin:
            return True
        parsed = urllib.parse.urlparse(origin)
        return (
            parsed.scheme == "http"
            and parsed.hostname in ("127.0.0.1", "localhost")
            and parsed.port == self.server.server_address[1]
        )

    def _read_json_body(self) -> dict:
        raw_len = self.headers.get("Content-Length", "0")
        try:
            length = int(raw_len)
        except ValueError as e:
            raise ValueError("無效的 Content-Length") from e
        if length < 0 or length > MAX_JSON_BODY_BYTES:
            raise ValueError("請求內容大小超出限制")
        raw = self.rfile.read(length).decode("utf-8", errors="replace")
        return json.loads(raw) if raw.strip() else {}

    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path in ("/", "/index.html"):
            self._send_static("index.html")
        elif path in ("/style.css", "/app.js", "/favicon.svg"):
            self._send_static(path.lstrip("/"))
        elif path == "/api/config":
            self._send_json(
                200,
                {
                    "config": load_config(),
                    "default_prompt": DEFAULT_PROMPT,
                    "config_path": str(CONFIG_PATH),
                },
            )
        else:
            self.send_error(404, "Not Found")

    def do_POST(self):
        if not self._is_local_origin():
            self._send_json(403, {"ok": False, "message": "拒絕跨來源請求"})
            return

        path = self.path.split("?", 1)[0]
        try:
            body = self._read_json_body()
        except (ValueError, json.JSONDecodeError) as e:
            self._send_json(
                400, {"ok": False, "message": str(e) or "請求格式不是有效的 JSON"}
            )
            return

        if path == "/api/config":
            saved = save_config(body)
            self._send_json(200, {"ok": True, "message": "設定已儲存", "config": saved})

        elif path == "/api/test":
            endpoint = body.get("endpoint", "")
            api_key = body.get("api_key", "")
            model = body.get("model", "")
            ok, message = test_chat_completions(
                endpoint=endpoint,
                api_key=api_key,
                model=model,
            )
            self._send_json(200, {"ok": ok, "message": message})

        elif path == "/api/shutdown":
            self._send_json(200, {"ok": True, "message": "設定服務已關閉"})
            threading.Thread(target=self.server.shutdown, daemon=True).start()

        else:
            self.send_error(404, "Not Found")


def cmd_web() -> int:
    if not (WEB_DIR / "index.html").is_file():
        print(f"Error: Web files not found in {WEB_DIR}.", file=sys.stderr)
        return 1

    server = ThreadingHTTPServer(("127.0.0.1", 0), WebConfigHandler)
    port = server.server_address[1]
    url = f"http://127.0.0.1:{port}"
    print(f"Settings page: {url}")
    print("Press Ctrl+C to exit.")

    webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


# ---------------------------------------------------------------------------
# 主程式入口
# ---------------------------------------------------------------------------
def print_usage():
    print("Usage:")
    print("  rc       Generate commit message and commit changes")
    print("  rc u     Undo last commit (keep changes staged)")
    print("  rc web   Open local web settings page")
    print("  rc -h    Show this help message")


def main() -> int:
    args = sys.argv[1:]
    if not args:
        return cmd_commit()

    sub = args[0].lower()
    if len(args) == 1:
        if sub == "u":
            return cmd_undo()
        if sub == "web":
            return cmd_web()
        if sub in ("-h", "--help", "help"):
            print_usage()
            return 0

    print(f"Unknown argument: {' '.join(args)}\n", file=sys.stderr)
    print_usage()
    return 1


if __name__ == "__main__":
    sys.exit(main())
