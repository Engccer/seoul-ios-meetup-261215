"""슬라이드 내레이션 생성. Azure AI Speech REST API, ko-KR-HyunsuMultilingualNeural 음성(영어 발화).

환경 변수 AZURE_SPEECH_KEY와 AZURE_SPEECH_REGION(koreacentral)이 필요하다.
Azure 원본은 정점이 -5 ~ -7 dB라 스크린 리더 음성에 묻힌다. 받은 뒤 ffmpeg로 정점을
-1 dB에 맞춘다(ffmpeg가 PATH에 있어야 한다).

내레이션은 슬라이드 제목과 한 줄 키워드까지만 담는다. 본문은 스크린 리더가 읽으므로
같은 내용을 다시 읽으면 중복이 된다.

영어 강연이라 문안은 영어 그대로 적는다. 다국어 음성이므로 SSML의
<lang xml:lang='en-US'>로 영어 발음을 지정한다.

문안이 너무 짧으면 전환 신호로 알아듣기 어렵다. 제목이 짧은 장은 키워드 한 줄을 붙여
2초 이상으로 만든다.

    python _generate_narration.py            # 없는 것만 생성
    python _generate_narration.py --force    # 전부 다시 생성

생성 후 기준선(.narration-manifest.json)을 자동으로 갱신한다. 이 파일이 있어야
검증 스크립트가 "문안을 고쳐 놓고 다시 뽑지 않은 트랙"을 잡아낸다. 파일 시각으로는
판별되지 않는다. 스크립트를 한 줄만 고쳐도 모든 트랙이 오래된 것으로 보이기 때문이다.
"""
import hashlib
import json
import os
import re
import subprocess
import sys
import urllib.request
from pathlib import Path
from xml.sax.saxutils import escape

VOICE = "ko-KR-HyunsuMultilingualNeural"  # 다국어 음성. SSML <lang>으로 영어 발화
LANG = "en-US"
OUTPUT_FORMAT = "audio-48khz-192kbitrate-mono-mp3"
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


def synthesize(text, key, region):
    ssml = (
        "<speak version='1.0' xmlns='http://www.w3.org/2001/10/synthesis' xml:lang='ko-KR'>"
        f"<voice name='{VOICE}'><lang xml:lang='{LANG}'>{escape(text)}</lang></voice></speak>"
    )
    req = urllib.request.Request(
        f"https://{region}.tts.speech.microsoft.com/cognitiveservices/v1",
        data=ssml.encode("utf-8"),
        headers={"Ocp-Apim-Subscription-Key": key, "Content-Type": "application/ssml+xml",
                 "X-Microsoft-OutputFormat": OUTPUT_FORMAT, "User-Agent": "generate-narration"})
    with urllib.request.urlopen(req, timeout=60) as r:
        audio = r.read()
    if not audio:
        sys.exit("빈 오디오가 돌아왔다")
    return audio


def normalize_peak(path):
    """정점 음량을 PEAK_DB로 맞춘다. 파형 전체에 같은 값을 더하므로 말투는 그대로다."""
    log = subprocess.run(["ffmpeg", "-i", str(path), "-af", "volumedetect", "-f", "null", "-"],
                         capture_output=True, text=True, encoding="utf-8", errors="replace",
                         check=True).stderr
    gain = PEAK_DB - float(re.search(r"max_volume:\s*([-\d.]+)", log).group(1))
    tmp = path.with_suffix(".tmp.mp3")
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(path), "-af", f"volume={gain:.1f}dB",
                    "-b:a", "192k", str(tmp)], check=True)
    tmp.replace(path)


def main():
    force = "--force" in sys.argv

    key = os.environ.get("AZURE_SPEECH_KEY")
    region = os.environ.get("AZURE_SPEECH_REGION")
    if not key or not region:
        sys.exit("AZURE_SPEECH_KEY / AZURE_SPEECH_REGION env var not set")

    OUT_DIR.mkdir(exist_ok=True)

    made = 0
    for num, text in sorted(NARRATIONS.items()):
        mp3_path = OUT_DIR / f"slide-{num:02d}.mp3"
        if mp3_path.exists() and not force:
            print(f"[{num:02d}] skip (exists)")
            continue

        print(f"[{num:02d}] {text}")
        mp3_path.write_bytes(synthesize(text, key, region))
        normalize_peak(mp3_path)
        made += 1

    n = write_manifest()
    print(f"\nDone. {made} generated, {len(NARRATIONS) - made} skipped. 기준선 {n}개 기록.")
    print("길이와 음량은 check_audio.py로 확인한다.")


if __name__ == "__main__":
    main()
