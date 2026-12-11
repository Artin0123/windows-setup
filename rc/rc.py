#!/usr/bin/env python3
import json
import re
import subprocess
import sys
import threading
import time
import urllib.error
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

MAX_PROMPT_CHARS = 4096
MAX_RECENT_COMMITS = 5
MAX_RECENT_CHARS = 300
MAX_STAT_CHARS = 600
MAX_OUTPUT_TOKENS = 160
DIFF_EXCLUDES = [
    ":(exclude)*lock*",
    ":(exclude)*.lock",
    ":(exclude)*.min.*",
    ":(exclude)package-lock.json",
    ":(exclude)yarn.lock",
    ":(exclude)pnpm-lock.yaml",
    ":(exclude)uv.lock",
]

DEFAULT_PROMPT = """Write a concise Git commit message for the changes below.
Rules:
1. Use Conventional Commits format on line 1 (e.g. feat:, fix:, refactor:, docs:, chore:), max 50 chars.
2. Match length to change size: for small or single-purpose changes (like renaming a variable or minor tweaks), output ONLY line 1 with no body. For large multi-part changes, add a blank line and at most 3 short bullet points.
3. Match the language and style of recent commits if provided, but never copy them.
4. Output ONLY the plain commit message. No markdown code fences, no preamble, no explanation.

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
        self._thread.start()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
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


def allocate_diff_budget(file_diffs: list[tuple[str, str]], budget: int) -> str:
    if not file_diffs:
        return "(all changes are in excluded or binary files; refer to Changed Files)"

    sep = "\n\n"
    usable_budget = max(0, budget - len(sep) * max(0, len(file_diffs) - 1))
    allocated: dict[int, str] = {}

    order = sorted(range(len(file_diffs)), key=lambda i: len(file_diffs[i][1]))
    remaining_budget = usable_budget
    remaining_count = len(order)

    for idx in order:
        filepath, content = file_diffs[idx]
        fair_share = remaining_budget // remaining_count if remaining_count > 0 else 0
        if len(content) <= fair_share:
            allocated[idx] = content
            remaining_budget -= len(content)
        else:
            snippet = truncate_text(content, fair_share) if fair_share >= 32 else f"=== {filepath} === (truncated)"
            allocated[idx] = snippet
            remaining_budget = max(0, remaining_budget - len(snippet))
        remaining_count -= 1

    return sep.join(allocated[i] for i in range(len(file_diffs)))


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
            print(f"Error: git add -A failed: {add_res.stderr.strip()}", file=sys.stderr)
            return None

    branch_res = run_git(["branch", "--show-current"])
    branch_text = branch_res.stdout.strip() or "(detached)"

    recent_res = run_git(["log", f"-n{MAX_RECENT_COMMITS}", "--pretty=%s"])
    recent_lines = [line.strip() for line in recent_res.stdout.splitlines() if line.strip()]
    recent_text = truncate_text("\n".join(f"- {m}" for m in recent_lines), MAX_RECENT_CHARS) if recent_lines else "(none)"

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
    diff_budget = max(200, MAX_PROMPT_CHARS - len(base_prompt))

    names_res = run_git(["-c", "core.quotepath=false", "diff", "--cached", "--name-only", "--", ".", *DIFF_EXCLUDES])
    changed_files = [f.strip() for f in names_res.stdout.splitlines() if f.strip()]

    file_diffs: list[tuple[str, str]] = []
    for filepath in changed_files:
        d_res = run_git(["diff", "--cached", "-U1", "--", filepath])
        raw_d = d_res.stdout.strip()
        if raw_d:
            file_diffs.append((filepath, compress_file_diff(raw_d, filepath)))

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
    return f"{base}/chat/completions"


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
    if cleaned.startswith("```") and cleaned.endswith("```"):
        cleaned = re.sub(r"^```[a-zA-Z0-9_-]*\s*\n?", "", cleaned)
        cleaned = re.sub(r"\n?```\s*$", "", cleaned)
        cleaned = cleaned.strip()
    return cleaned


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

    url = build_api_url(endpoint)
    payload = {
        "model": model.strip(),
        "messages": [
            {"role": "user", "content": prompt},
        ],
        "max_tokens": MAX_OUTPUT_TOKENS,
    }
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")

    headers = {
        "Content-Type": "application/json",
        "User-Agent": "rc-auto-commit/1.0",
    }
    if api_key.strip():
        headers["Authorization"] = f"Bearer {api_key.strip()}"

    req = urllib.request.Request(url, data=data, headers=headers, method="POST")

    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as e:
        err_body = e.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"HTTP {e.code} error: {err_body[:400]}") from e
    except urllib.error.URLError as e:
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

    url = build_api_url(endpoint)
    payload = {
        "model": model.strip(),
        "messages": [{"role": "user", "content": "only reply 1."}],
        "max_tokens": 8,
        "stream": False,
    }
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")

    headers = {
        "Content-Type": "application/json",
        "User-Agent": "rc-auto-commit/1.0",
    }
    if api_key.strip():
        headers["Authorization"] = f"Bearer {api_key.strip()}"

    req = urllib.request.Request(url, data=data, headers=headers, method="POST")
    start = time.perf_counter()

    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            ms = int((time.perf_counter() - start) * 1000)
            if 200 <= resp.status < 300:
                return True, f"連線成功（{ms}ms）"
            raw_err = resp.read().decode("utf-8", errors="replace").strip()
            return False, raw_err or str(resp.status)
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
        if (
            not file_path.is_relative_to(WEB_DIR.resolve())
            or not file_path.is_file()
        ):
            self.send_error(404, "File Not Found")
            return

        if filename.endswith(".html"):
            content_type = "text/html; charset=utf-8"
        elif filename.endswith(".css"):
            content_type = "text/css; charset=utf-8"
        elif filename.endswith(".js"):
            content_type = "application/javascript; charset=utf-8"
        else:
            content_type = "application/octet-stream"

        data = file_path.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _read_json_body(self) -> dict:
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length).decode("utf-8", errors="replace")
        return json.loads(raw) if raw.strip() else {}

    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path in ("/", "/index.html"):
            self._send_static("index.html")
        elif path in ("/style.css", "/app.js"):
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
        path = self.path.split("?", 1)[0]
        try:
            body = self._read_json_body()
        except json.JSONDecodeError:
            self._send_json(400, {"ok": False, "message": "請求格式不是有效的 JSON"})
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
def main() -> int:
    args = sys.argv[1:]
    if not args:
        return cmd_commit()

    sub = args[0].lower()
    if sub == "u":
        return cmd_undo()
    if sub == "web":
        return cmd_web()

    print("Usage:")
    print("  rc       Generate commit message and commit changes")
    print("  rc u     Undo last commit (keep changes staged)")
    print("  rc web   Open local web settings page")
    return 1


if __name__ == "__main__":
    sys.exit(main())
