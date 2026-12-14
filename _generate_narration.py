"""슬라이드 내레이션 생성. ElevenLabs eleven_v3, Hyunsu 음성.

내레이션은 슬라이드 제목과 한 줄 키워드까지만 담는다. 본문은 스크린 리더가 읽으므로
같은 내용을 다시 읽으면 중복이 된다.

약어·영문 표기·숫자는 TTS가 철자를 그대로 읽어 버리므로 한글 발음으로 적는다
(txt는 "티엑스티", AI는 "에이아이", 제45차는 "제 사십오차").

문안이 짧으면 음량이 떨어진다. 세 글자로 뽑았다가 0.56초에 최대 -9.7 dB로 나온 적이
있다. 제목이 짧은 장은 키워드 한 줄을 붙여 2초 이상으로 만든다.

    python _generate_narration.py            # 없는 것만 생성
    python _generate_narration.py --force    # 전부 다시 생성

생성 후 기준선(.narration-manifest.json)을 자동으로 갱신한다. 이 파일이 있어야
검증 스크립트가 "문안을 고쳐 놓고 다시 뽑지 않은 트랙"을 잡아낸다. 파일 시각으로는
판별되지 않는다. 스크립트를 한 줄만 고쳐도 모든 트랙이 오래된 것으로 보이기 때문이다.
"""
import hashlib
import json
import os
import sys
from pathlib import Path

VOICE_ID = "onwK4e9ZLuTAKqWW03F9"  # Daniel: 영국 남성, 방송 진행 톤(영어 강연)
MODEL_ID = "eleven_v3"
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


def main():
    force = "--force" in sys.argv

    api_key = os.environ.get("ELEVENLABS_API_KEY")
    if not api_key:
        sys.exit("ELEVENLABS_API_KEY env var not set")

    # SDK 없이 REST로 부른다(이 Mac에는 elevenlabs 패키지가 없다).
    import urllib.request
    OUT_DIR.mkdir(exist_ok=True)

    made = 0
    for num, text in sorted(NARRATIONS.items()):
        mp3_path = OUT_DIR / f"slide-{num:02d}.mp3"
        if mp3_path.exists() and not force:
            print(f"[{num:02d}] skip (exists)")
            continue

        print(f"[{num:02d}] {text}")
        body = json.dumps({
            "text": text, "model_id": MODEL_ID,
            "voice_settings": {"stability": 0.5, "similarity_boost": 0.75, "style": 0.0,
                               "use_speaker_boost": True, "speed": 1.0},
        }).encode("utf-8")
        req = urllib.request.Request(
            f"https://api.elevenlabs.io/v1/text-to-speech/{VOICE_ID}?output_format=mp3_44100_128",
            data=body, headers={"xi-api-key": api_key, "Content-Type": "application/json"})
        with urllib.request.urlopen(req) as r:
            mp3_path.write_bytes(r.read())
        made += 1

    n = write_manifest()
    print(f"\nDone. {made} generated, {len(NARRATIONS) - made} skipped. 기준선 {n}개 기록.")
    print("길이와 음량은 check_audio.py로 확인한다.")


if __name__ == "__main__":
    main()
