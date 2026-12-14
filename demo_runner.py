#!/usr/bin/env python3
"""Local launcher for the live Luma A11Y UX review demo in Slide 5 and Slide 12.

Usage:
    python3 demo_runner.py                  # serves on http://127.0.0.1:8765
    python3 demo_runner.py --port 8765 --url https://luma.com/pdddatxb

Uses only the Python standard library (works on macOS and Windows).
Serves the slide deck and exposes:
    GET  /api/review/status
    POST /api/review/start
    POST /api/review/reset
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import threading
import time
import webbrowser
from http import HTTPStatus
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

DECK_DIR = Path(__file__).resolve().parent
RESULT_CACHE = DECK_DIR / "review-result.json"
DEFAULT_URL = "https://luma.com/pdddatxb"

PROMPT_TEMPLATE = """Run a live accessibility and UX review on this public webpage: {url}

If the a11y-ux-review skill (or ux-polish / ACCESSIBILITY.md principles) is available in this environment, use it to inspect the page from a screen reader (VoiceOver) and keyboard user's perspective.
Focus on real, concrete issues found on the live page — no filler.

At the very end of your response, include a single JSON code block with this exact schema so the presentation slide can render it directly:
```json
{{
  "summary": "One concise sentence summarizing the overall finding in English.",
  "findings": [
    {{
      "title": "Short issue title (3-6 words)",
      "issue": "One clear sentence explaining what fails for a screen reader or keyboard user.",
      "fix": "One concrete sentence explaining how to fix it."
    }}
  ]
}}
```
Keep it to 3 to 4 high-impact findings in clear, spoken-friendly English suitable for an iOS developer audience.
"""

state_lock = threading.Lock()
review_state: dict = {
    "state": "idle",
    "url": DEFAULT_URL,
    "started_at": None,
    "finished_at": None,
    "summary": "",
    "findings": [],
    "raw": "",
    "error": "",
}


def load_cached_result(target_url: str) -> None:
    if not RESULT_CACHE.exists():
        return
    try:
        data = json.loads(RESULT_CACHE.read_text(encoding="utf-8"))
        if data.get("state") == "done" and data.get("url") == target_url:
            review_state.update(data)
    except Exception:
        pass


def save_cached_result() -> None:
    try:
        RESULT_CACHE.write_text(
            json.dumps(review_state, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    except Exception:
        pass


def extract_json_payload(text: str) -> tuple[str, list[dict]]:
    """Extract summary and findings from the last JSON code block or raw JSON."""
    blocks = re.findall(r"```(?:json)?\s*(\{[\s\S]*?\})\s*```", text)
    candidates = list(reversed(blocks))
    # Fallback: try outermost {...}
    m = re.search(r"(\{[\s\S]*\"findings\"[\s\S]*\})", text)
    if m:
        candidates.append(m.group(1))

    for raw_json in candidates:
        try:
            obj = json.loads(raw_json)
            if isinstance(obj, dict) and isinstance(obj.get("findings"), list):
                summary = str(obj.get("summary", "")).strip()
                findings = []
                for item in obj["findings"][:5]:
                    if not isinstance(item, dict):
                        continue
                    title = str(item.get("title", "")).strip()
                    issue = str(item.get("issue", "")).strip()
                    fix = str(item.get("fix", "")).strip()
                    if title or issue:
                        findings.append({"title": title, "issue": issue, "fix": fix})
                if findings:
                    return summary, findings
        except Exception:
            continue
    return "", []


def run_review_worker(target_url: str, model: str | None) -> None:
    claude_bin = shutil.which("claude")
    if not claude_bin:
        with state_lock:
            review_state["state"] = "error"
            review_state["finished_at"] = time.time()
            review_state["error"] = "claude CLI not found on PATH."
        return

    prompt = PROMPT_TEMPLATE.format(url=target_url)
    cmd = [claude_bin, "-p", "--permission-mode", "bypassPermissions"]
    if model:
        cmd.extend(["--model", model])

    env = os.environ.copy()
    # Prevent background demo run from triggering TTS summary mid-talk.
    env["TTS_SUMMARY"] = "off"

    try:
        proc = subprocess.run(
            cmd,
            input=prompt,
            text=True,
            encoding="utf-8",
            errors="replace",
            capture_output=True,
            cwd=str(DECK_DIR),
            env=env,
            timeout=600,
        )
        stdout = (proc.stdout or "").strip()
        stderr = (proc.stderr or "").strip()
        if proc.returncode != 0 and not stdout:
            with state_lock:
                review_state["state"] = "error"
                review_state["finished_at"] = time.time()
                review_state["error"] = stderr or f"claude exited with code {proc.returncode}"
            return

        summary, findings = extract_json_payload(stdout)
        with state_lock:
            review_state["state"] = "done"
            review_state["finished_at"] = time.time()
            review_state["summary"] = summary
            review_state["findings"] = findings
            review_state["raw"] = stdout
            review_state["error"] = ""
            save_cached_result()
    except subprocess.TimeoutExpired:
        with state_lock:
            review_state["state"] = "error"
            review_state["finished_at"] = time.time()
            review_state["error"] = "Review timed out after 10 minutes."
    except Exception as exc:
        with state_lock:
            review_state["state"] = "error"
            review_state["finished_at"] = time.time()
            review_state["error"] = str(exc)


def snapshot_state() -> dict:
    with state_lock:
        snap = dict(review_state)
    started = snap.get("started_at")
    finished = snap.get("finished_at")
    if started:
        end = finished if finished else time.time()
        snap["elapsed_sec"] = max(0, int(end - started))
    else:
        snap["elapsed_sec"] = 0
    return snap


def make_handler(target_url: str, model: str | None):
    class DeckDemoHandler(SimpleHTTPRequestHandler):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, directory=str(DECK_DIR), **kwargs)

        def log_message(self, format: str, *args) -> None:
            # Keep terminal output quiet except API calls
            if args and isinstance(args[0], str) and "/api/" in args[0]:
                super().log_message(format, *args)

        def _send_json(self, payload: dict, status: int = HTTPStatus.OK) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:
            if self.path.split("?", 1)[0] == "/api/review/status":
                self._send_json(snapshot_state())
                return
            super().do_GET()

        def do_POST(self) -> None:
            route = self.path.split("?", 1)[0]
            if route == "/api/review/start":
                with state_lock:
                    if review_state["state"] != "running":
                        review_state.update({
                            "state": "running",
                            "url": target_url,
                            "started_at": time.time(),
                            "finished_at": None,
                            "summary": "",
                            "findings": [],
                            "raw": "",
                            "error": "",
                        })
                        t = threading.Thread(
                            target=run_review_worker,
                            args=(target_url, model),
                            daemon=True,
                        )
                        t.start()
                self._send_json(snapshot_state())
                return

            if route == "/api/review/reset":
                with state_lock:
                    if review_state["state"] != "running":
                        review_state.update({
                            "state": "idle",
                            "url": target_url,
                            "started_at": None,
                            "finished_at": None,
                            "summary": "",
                            "findings": [],
                            "raw": "",
                            "error": "",
                        })
                        if RESULT_CACHE.exists():
                            RESULT_CACHE.unlink()
                self._send_json(snapshot_state())
                return

            self._send_json({"error": "Not found"}, status=HTTPStatus.NOT_FOUND)

    return DeckDemoHandler


def main() -> None:
    parser = argparse.ArgumentParser(description="Serve slide deck with live Luma review launcher.")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--url", default=DEFAULT_URL, help="Target URL to review")
    parser.add_argument("--model", default=None, help="Optional Claude model override")
    parser.add_argument("--fresh", action="store_true", help="Ignore cached review-result.json on start")
    parser.add_argument("--no-browser", action="store_true", help="Do not open the browser automatically")
    args = parser.parse_args()

    review_state["url"] = args.url
    if not args.fresh:
        load_cached_result(args.url)

    server = ThreadingHTTPServer((args.host, args.port), make_handler(args.url, args.model))
    deck_url = f"http://{args.host}:{args.port}/"
    print(f"Deck + Live Review Launcher ready: {deck_url}")
    print(f"Target URL: {args.url}")
    print("Press Ctrl+C to stop.")
    if not args.no_browser:
        threading.Timer(0.4, webbrowser.open, args=(deck_url,)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")


if __name__ == "__main__":
    main()
