#!/usr/bin/env python3
"""Local launcher for the live Luma A11Y UX review demo in Slide 5 and Slide 12.

Usage:
    python3 demo_runner.py                  # serves on http://127.0.0.1:8765 and opens browser
    python3 demo_runner.py --fresh          # ignore cached result and start clean
    python3 demo_runner.py --no-browser     # do not open the browser automatically

Uses only the Python standard library (works on macOS and Windows).
Serves the slide deck and exposes:
    GET  /api/review/status
    POST /api/review/start
    POST /api/review/reset

When GEMINI_API_KEY is set, synthesizes the spoken briefing paragraph with
Gemini TTS (gemini-3.8-flash-tts) to review-briefing.wav so Slide 12 can
play it aloud via a Listen button.
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import re
import shutil
import subprocess
import threading
import time
import urllib.error
import urllib.request
import wave
import webbrowser
from http import HTTPStatus
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

DECK_DIR = Path(__file__).resolve().parent
RESULT_CACHE = DECK_DIR / "review-result.json"
AUDIO_CACHE = DECK_DIR / "review-briefing.wav"
DEFAULT_URL = "https://luma.com/pdddatxb"
DEFAULT_TTS_MODEL = "gemini-3.8-flash-tts"
DEFAULT_TTS_VOICE = "Puck"
GEMINI_INTERACTIONS_URL = "https://generativelanguage.googleapis.com/v1beta/interactions"

PROMPT_TEMPLATE = """Run a live accessibility and UX review on this public webpage: {url}

If the a11y-ux-review skill (or ux-polish / ACCESSIBILITY.md principles) is available in this environment, use it to inspect the page from a screen reader (VoiceOver) and keyboard user's perspective.
Focus on real, concrete issues found on the live page — no filler.

At the very end of your response, include a single JSON code block with this exact schema so the presentation slide can render it directly:
```json
{{
  "summary": "One concise sentence summarizing the overall finding in English.",
  "briefing": "A single natural spoken paragraph (4 to 6 sentences) in clear, conversational English briefing the live audience on what works well, the top accessibility issues found, and how to fix them. No bullet points, no markdown, ready to be read aloud.",
  "findings": [
    {{
      "title": "Short issue title (3-6 words)",
      "issue": "One crisp sentence (under 24 words) explaining what fails for a screen reader or keyboard user.",
      "fix": "One concrete sentence (under 24 words) explaining how to fix it."
    }}
  ]
}}
```
Keep findings to the top 3 high-impact issues (max 3) in clear, spoken-friendly English suitable for an iOS developer audience.
"""

state_lock = threading.Lock()
review_state: dict = {
    "state": "idle",
    "url": DEFAULT_URL,
    "started_at": None,
    "finished_at": None,
    "summary": "",
    "briefing": "",
    "findings": [],
    "has_audio": False,
    "tts_error": "",
    "raw": "",
    "error": "",
}


def get_env_var(name: str) -> str:
    val = os.environ.get(name, "").strip()
    if val or os.name != "nt":
        return val
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as key:
            return str(winreg.QueryValueEx(key, name)[0]).strip()
    except OSError:
        return ""


def save_pcm_or_wav(audio_bytes: bytes, out_path: Path) -> None:
    if audio_bytes[:4] == b"RIFF":
        out_path.write_bytes(audio_bytes)
        return
    with wave.open(str(out_path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(24000)
        wf.writeframes(audio_bytes)


def synthesize_gemini_tts(
    text: str,
    out_path: Path,
    voice: str = DEFAULT_TTS_VOICE,
    model: str = DEFAULT_TTS_MODEL,
) -> tuple[bool, str]:
    api_key = get_env_var("GEMINI_API_KEY")
    if not api_key:
        return False, "GEMINI_API_KEY not set"
    if not text.strip():
        return False, "Empty briefing text"

    body = {
        "model": model,
        "input": [
            {
                "type": "user_input",
                "content": [
                    {
                        "type": "text",
                        "text": text.strip(),
                        "annotations": [
                            {
                                "type": "speech_metadata",
                                "style": "Clear, calm, natural tech conference briefing tone",
                            }
                        ],
                    }
                ],
            }
        ],
        "response_format": {"type": "audio"},
        "generation_config": {"speech_config": [{"voice": voice}]},
    }
    req = urllib.request.Request(
        GEMINI_INTERACTIONS_URL,
        data=json.dumps(body).encode("utf-8"),
        headers={"x-goog-api-key": api_key, "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            result = json.load(resp)
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:240]
        return False, f"Gemini TTS HTTP {exc.code}: {detail}"
    except Exception as exc:
        return False, f"Gemini TTS error: {exc}"

    for step in reversed(result.get("steps", [])):
        for block in reversed(step.get("content", [])):
            if block.get("type") == "audio" and block.get("data"):
                raw_audio = base64.b64decode(block["data"])
                save_pcm_or_wav(raw_audio, out_path)
                return True, ""
    return False, "No audio block in Gemini TTS response"


def fallback_briefing(summary: str, findings: list[dict]) -> str:
    parts = []
    if summary:
        parts.append(summary)
    for item in findings[:3]:
        issue = item.get("issue", "").strip()
        fix = item.get("fix", "").strip()
        if issue:
            parts.append(issue)
        if fix:
            parts.append(fix)
    return " ".join(parts).strip()


def load_cached_result(target_url: str) -> None:
    if not RESULT_CACHE.exists():
        return
    try:
        data = json.loads(RESULT_CACHE.read_text(encoding="utf-8"))
        if data.get("state") == "done" and data.get("url") == target_url:
            review_state.update(data)
            review_state["has_audio"] = AUDIO_CACHE.exists() and AUDIO_CACHE.stat().st_size > 100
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


def extract_json_payload(text: str) -> tuple[str, str, list[dict]]:
    """Extract summary, briefing, and findings from the last JSON code block or raw JSON."""
    blocks = re.findall(r"```(?:json)?\s*(\{[\s\S]*?\})\s*```", text)
    candidates = list(reversed(blocks))
    m = re.search(r"(\{[\s\S]*\"findings\"[\s\S]*\})", text)
    if m:
        candidates.append(m.group(1))

    for raw_json in candidates:
        try:
            obj = json.loads(raw_json)
            if isinstance(obj, dict) and isinstance(obj.get("findings"), list):
                summary = str(obj.get("summary", "")).strip()
                briefing = str(obj.get("briefing", "")).strip()
                findings = []
                for item in obj["findings"][:4]:
                    if not isinstance(item, dict):
                        continue
                    title = str(item.get("title", "")).strip()
                    issue = str(item.get("issue", "")).strip()
                    fix = str(item.get("fix", "")).strip()
                    if title or issue:
                        findings.append({"title": title, "issue": issue, "fix": fix})
                if findings:
                    return summary, briefing, findings
        except Exception:
            continue
    return "", "", []


def run_review_worker(
    target_url: str,
    model: str | None,
    tts_voice: str,
    tts_model: str,
) -> None:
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

        summary, briefing, findings = extract_json_payload(stdout)
        if not briefing:
            briefing = fallback_briefing(summary, findings)

        if AUDIO_CACHE.exists():
            try:
                AUDIO_CACHE.unlink()
            except OSError:
                pass

        has_audio, tts_err = synthesize_gemini_tts(
            briefing, AUDIO_CACHE, voice=tts_voice, model=tts_model
        )

        with state_lock:
            review_state["state"] = "done"
            review_state["finished_at"] = time.time()
            review_state["summary"] = summary
            review_state["briefing"] = briefing
            review_state["findings"] = findings
            review_state["has_audio"] = has_audio
            review_state["tts_error"] = tts_err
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
    snap["has_audio"] = bool(
        snap.get("has_audio") and AUDIO_CACHE.exists() and AUDIO_CACHE.stat().st_size > 100
    )
    return snap


def make_handler(target_url: str, model: str | None, tts_voice: str, tts_model: str):
    class DeckDemoHandler(SimpleHTTPRequestHandler):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, directory=str(DECK_DIR), **kwargs)

        def log_message(self, format: str, *args) -> None:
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
                            "briefing": "",
                            "findings": [],
                            "has_audio": False,
                            "tts_error": "",
                            "raw": "",
                            "error": "",
                        })
                        t = threading.Thread(
                            target=run_review_worker,
                            args=(target_url, model, tts_voice, tts_model),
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
                            "briefing": "",
                            "findings": [],
                            "has_audio": False,
                            "tts_error": "",
                            "raw": "",
                            "error": "",
                        })
                        for path in (RESULT_CACHE, AUDIO_CACHE):
                            if path.exists():
                                path.unlink()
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
    parser.add_argument("--tts-voice", default=DEFAULT_TTS_VOICE, help="Gemini TTS voice (default: Puck)")
    parser.add_argument("--tts-model", default=DEFAULT_TTS_MODEL, help="Gemini TTS model")
    parser.add_argument("--fresh", action="store_true", help="Ignore cached review-result.json on start")
    parser.add_argument("--no-browser", action="store_true", help="Do not open the browser automatically")
    args = parser.parse_args()

    review_state["url"] = args.url
    if not args.fresh:
        load_cached_result(args.url)

    server = ThreadingHTTPServer(
        (args.host, args.port),
        make_handler(args.url, args.model, args.tts_voice, args.tts_model),
    )
    deck_url = f"http://{args.host}:{args.port}/"
    print(f"Deck + Live Review Launcher ready: {deck_url}")
    print(f"Target URL: {args.url}")
    print(f"Gemini TTS briefing: {args.tts_model} ({args.tts_voice})")
    print("Press Ctrl+C to stop.")
    if not args.no_browser:
        threading.Timer(0.4, webbrowser.open, args=(deck_url,)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")


if __name__ == "__main__":
    main()
