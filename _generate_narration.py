"""슬라이드 내레이션 생성. Gemini 3.8 Flash TTS (Interactions API REST), Zephyr 음성.

환경 변수 GEMINI_API_KEY가 필요하다.
표준 라이브러리로 Gemini Interactions API를 직접 호출해 오디오를 받은 뒤,
ffmpeg로 MP3(192k) 변환과 정점 음량(-1.0 dB) 보정을 함께 수행한다.

내레이션은 슬라이드 제목과 한 줄 키워드까지만 담는다. 본문은 스크린 리더가 읽으므로
같은 내용을 다시 읽으면 중복이 된다.

    python _generate_narration.py            # 없는 것만 생성
    python _generate_narration.py --force    # 전부 다시 생성

생성 후 기준선(.narration-manifest.json)을 자동으로 갱신한다.
"""
import base64
import hashlib
import json
import os
import re
import subprocess
import sys
import urllib.request
import wave
from pathlib import Path

MODEL = "gemini-3.8-flash-tts"
VOICE = "Zephyr"
STYLE = "Clear, calm, natural tech conference slide cue"
INTERACTIONS_URL = "https://generativelanguage.googleapis.com/v1beta/interactions"
PEAK_DB = -1.0
OUT_DIR = Path(__file__).parent / "narration"
MANIFEST = OUT_DIR / ".narration-manifest.json"

# 청중 대부분이 비장애 개발자라 발표자 큐로만 쓴다. 구조가 바뀌는 자리만 둔다.
# index.html의 NARRATED 배열, .deck-check.json의 narration과 같은 번호를 유지한다.
NARRATIONS = {
    1: "Designing for VoiceOver First. Seoul iOS Meetup.",
    2: "Part one. My accessibility story.",
    7: "The charter. One rule, two problems, one principle.",
    13: "Q and A break. Questions on anything so far.",
    14: "Part two. Gildongmu.",
    19: "What makes it screen-reader-first.",
    26: "Closing. Two things to take home tonight.",
    27: "Thank you, and your questions.",
}


def digest(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def write_manifest():
    """지금 있는 mp3가 지금 문안으로 만들어졌다고 기록한다."""
    data = {str(n): digest(t) for n, t in NARRATIONS.items()
            if (OUT_DIR / f"slide-{n:02d}.mp3").exists()}
    MANIFEST.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return len(data)


def synthesize(text, api_key):
    body = {
        "model": MODEL,
        "input": [
            {
                "type": "user_input",
                "content": [
                    {
                        "type": "text",
                        "text": text,
                        "annotations": [
                            {"type": "speech_metadata", "style": STYLE}
                        ],
                    }
                ],
            }
        ],
        "response_format": {"type": "audio"},
        "generation_config": {"speech_config": [{"voice": VOICE}]},
    }
    req = urllib.request.Request(
        INTERACTIONS_URL,
        data=json.dumps(body).encode("utf-8"),
        headers={"x-goog-api-key": api_key, "Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=120) as r:
        result = json.load(r)

    for step in reversed(result.get("steps", [])):
        for block in reversed(step.get("content", [])):
            if block.get("type") == "audio" and block.get("data"):
                return base64.b64decode(block["data"])
    sys.exit("응답에 오디오 블록이 없다")


def save_wav(audio_bytes, wav_path):
    if audio_bytes[:4] == b"RIFF":
        wav_path.write_bytes(audio_bytes)
        return
    with wave.open(str(wav_path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(24000)
        wf.writeframes(audio_bytes)


def wav_to_normalized_mp3(wav_path, mp3_path):
    """WAV를 정점 PEAK_DB로 맞춘 MP3(192k)로 저장한다."""
    log = subprocess.run(
        ["ffmpeg", "-i", str(wav_path), "-af", "volumedetect", "-f", "null", "-"],
        capture_output=True, text=True, encoding="utf-8", errors="replace", check=True,
    ).stderr
    gain = PEAK_DB - float(re.search(r"max_volume:\s*([-\d.]+)", log).group(1))
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-i", str(wav_path),
         "-af", f"volume={gain:.1f}dB", "-b:a", "192k", str(mp3_path)],
        check=True,
    )


def main():
    force = "--force" in sys.argv

    api_key = os.environ.get("GEMINI_API_KEY")
    if not api_key:
        sys.exit("GEMINI_API_KEY env var not set")

    OUT_DIR.mkdir(exist_ok=True)

    made = 0
    for num, text in sorted(NARRATIONS.items()):
        mp3_path = OUT_DIR / f"slide-{num:02d}.mp3"
        if mp3_path.exists() and not force:
            print(f"[{num:02d}] skip (exists)")
            continue

        print(f"[{num:02d}] {text}")
        audio_bytes = synthesize(text, api_key)
        tmp_wav = mp3_path.with_suffix(".tmp.wav")
        try:
            save_wav(audio_bytes, tmp_wav)
            wav_to_normalized_mp3(tmp_wav, mp3_path)
        finally:
            if tmp_wav.exists():
                tmp_wav.unlink()
        made += 1

    n = write_manifest()
    print(f"\nDone. {made} generated, {len(NARRATIONS) - made} skipped. 기준선 {n}개 기록.")
    print("길이와 음량은 check_audio.py로 확인한다.")


if __name__ == "__main__":
    main()
