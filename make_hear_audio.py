# -*- coding: utf-8 -*-
"""듣고치기 아나운서 음성 생성 (ElevenLabs 무료 키 · 월 10,000 크레딧)
— 대상은 연설체(data/speech)뿐. 사설·논설체는 브라우저 무료 음성을 쓰므로 크레딧을 쓰지 않는다.
— GitHub Actions에서 매일 수집 직후 실행된다.
— 무료 크레딧을 월간 고갈 없이 고르게 쓰기 위해 '오늘 배정분' 계산:
    배정 = 남은 크레딧 ÷ 이번 달 남은 일수
— 지문마다 자연 속도 원본을 1회만 만들고 ffmpeg atempo(피치 보존)로
  0.70 / 0.85 / 1.00 / 1.15 / 1.30배 파일을 파생한다 (--mode api는 배속별 개별 생성).
— 크레딧이 부족하면 그날은 생성을 건너뛰고, 사이트는 audio 필드가 없는
  기존 웹음성 낭독으로 자동 폴백하므로 아무것도 깨지지 않는다.
필요한 것: GitHub 저장소 Settings → Secrets → Actions 에 ELEVENLABS_KEY 등록
"""
import os, sys, json, glob, time, argparse, subprocess, urllib.request, urllib.error

KEY = os.environ.get("ELEVENLABS_KEY", "").strip()
if not KEY:
    print("ELEVENLABS_KEY 없음 — 새 생성 없이 기존 원본 파생(stretch)만 시도")

VOICE_NAME = "Adeline"          # 아나운서 육성(여성) — 확정된 목소리
MODELS = ["eleven_multilingual_v2", "eleven_flash_v2_5"]   # 앞이 크레딧 부족이면 뒤(절반 가격)로 재시도
BASE = "audio/hear"             # 듣고치기 자수/분별 음성 출력 + manifest.json
TIERS = ["0.70", "0.85", "1.00", "1.15", "1.30"]   # 사이트 tierOf()가 toFixed(2) 문자열로 조회 — 반드시 문자열 키
API = "https://api.elevenlabs.io/v1"
SPEED_MIN, SPEED_MAX = 0.70, 1.20   # ElevenLabs voice_settings.speed 허용 범위


def http(url, method="GET", data=None, headers=None, ctype="application/json"):
    h = {"xi-api-key": KEY}
    if ctype: h["Content-Type"] = ctype
    if headers: h.update(headers)
    req = urllib.request.Request(url, data=data, headers=h, method=method)
    with urllib.request.urlopen(req, timeout=120) as r:
        return r.read()


def month_days_left():
    """오늘 포함 이번 달 남은 일수 (월초 리셋 가정의 배분용)"""
    import datetime
    t = datetime.date.today()
    last = datetime.date(t.year, t.month, [31,29 if t.year%4==0 and (t.year%100!=0 or t.year%400==0) else 28,
        31,30,31,30,31,31,30,31,30][t.month-1])
    return (last - t).days + 1


def quota_left():
    try:
        d = json.loads(http(f"{API}/user/subscription"))
        left = d.get("character_limit", 0) - d.get("character_count", 0)
        print(f"  크레딧 잔여 {left}자 (사용 {d.get('character_count',0)}/{d.get('character_limit',0)})")
        return left
    except Exception as e:
        print("  크레딧 조회 실패:", e); return None


def voice_id():
    try:
        vs = json.loads(http(f"{API}/voices")) .get("voices", [])
        for v in vs:
            if v.get("name") == VOICE_NAME: return v["voice_id"]
        print(f"  '{VOICE_NAME}' 보이스를 못 찾았습니다 — 첫 보이스로 대체")
        return vs[0]["voice_id"] if vs else None
    except Exception as e:
        print("  보이스 조회 실패:", e); return None


def clean(text):
    t = str(text).replace("\\엔", "\n")
    return "\n".join(x.strip() for x in t.splitlines() if x.strip())


def generate(vid, text, speed=None):
    """텍스트 → mp3. speed가 있으면 voice_settings.speed로 배속 지정(0.70~1.20)."""
    settings = {"stability": 0.65, "similarity_boost": 0.85, "style": 0.15,
                "use_speaker_boost": True}
    if speed is not None:
        settings["speed"] = round(min(SPEED_MAX, max(SPEED_MIN, float(speed))), 2)
    for model in MODELS:
        body = json.dumps({"text": text, "model_id": model,
                           "voice_settings": settings}).encode("utf-8")
        try:
            return http(f"{API}/text-to-speech/{vid}?output_format=mp3_44100_128",
                        method="POST", data=body)
        except urllib.error.HTTPError as e:
            if e.code in (401, 402):   # 쿼터 초과 · 미결제 → 더 싼 모델로 재시도
                print(f"  {model} 실패(HTTP {e.code}) — 다음 모델 시도")
                continue
            print(f"  {model}(HTTP {e.code}) — 응답 본문:", e.read()[:200]); continue
        except Exception as e:
            print(f"  {model} 오류:", e); continue
    return None


def items():
    """대상: 연설체(data/speech)만. 사설(data/*.json)·논설체(data/column)는
    브라우저 무료 음성으로 듣기 때문에 여기서 절대 수집하지 않는다 — 크레딧 보호."""
    out = []
    for path in sorted(glob.glob("data/speech/*.json")):
        if path.endswith("extra_sources.json"):
            continue
        try:
            d = json.load(open(path, encoding="utf-8"))
        except Exception:
            continue
        picked = d.get("picked") if isinstance(d, dict) else d
        if not picked:
            continue
        for p in picked:
            body = str(p.get("body") or "").replace("\\엔", "\n").strip()
            if len(body) < 200:
                continue
            out.append({"date": p.get("date") or d.get("date"), "no": p.get("no"),
                        "body": body, "audio": p.get("audio") or ""})
    return out


def stretch_all(master, key):
    """자연 속도 원본 → 배속별 mp3 파생 (ffmpeg atempo · 피치 보존 · 크레딧 0)"""
    for t in TIERS:
        out = f"{BASE}/{key}_{t}.mp3"
        try:
            subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", master,
                            "-filter:a", f"atempo={float(t)}",
                            "-c:a", "libmp3lame", "-q:a", "4", out],
                           check=True)
        except Exception as e:
            print(f"    atempo {t} 파생 실패: {e}")
    return all(os.path.exists(f"{BASE}/{key}_{t}.mp3") for t in TIERS)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=3, help="이번 실행에서 새로 생성할 지문 수(크레딧 보호)")
    ap.add_argument("--mode", choices=["stretch", "api"], default="stretch",
                    help="stretch: 원본 1회 생성 후 atempo 파생(크레딧 1배, 권장) · "
                         "api: 배속별 개별 생성(품질 최상·크레딧 N배, 1.30배만 atempo 대체)")
    a = ap.parse_args()

    os.makedirs(BASE, exist_ok=True)
    man_path = f"{BASE}/manifest.json"
    man = {}
    if os.path.exists(man_path):
        try:
            man = json.load(open(man_path, encoding="utf-8"))
        except Exception:
            man = {}

    vid = None
    made = 0
    for it in items():
        key = f"{it['date']}_{str(it['no']).zfill(2)}"
        if all(os.path.exists(f"{BASE}/{key}_{t}.mp3") for t in TIERS):
            man[key] = {t: f"{BASE}/{key}_{t}.mp3" for t in TIERS}
            continue
        master = it["audio"] if it["audio"] and os.path.exists(it["audio"]) else ""
        if not master:
            if not KEY:
                continue
            if made >= a.limit:
                continue
            if vid is None:
                vid = voice_id()
                if not vid: return
            left = quota_left()
            if left is not None and left <= 0:
                print("이번 달 크레딧 소진 — 새 생성 중단")
                break
            allowance = None if left is None else max(0, left // max(1, month_days_left()))
            if allowance is not None and len(it["body"].replace("\n", "").replace(" ", "")) > allowance:
                print(f"  {key}: 본문이 오늘 배정분({allowance}자)을 넘어 건너뜀 — 크레딧 아낌")
                continue
            print(f"  새 낭독 원본 생성: {key} ({len(it['body'])}자)")
            mp3 = generate(vid, it["body"])
            if not mp3 or len(mp3) < 2000:
                print("    생성 실패 — 다음 실행에서 재시도")
                continue
            master = f"{BASE}/{key}_src.mp3"
            open(master, "wb").write(mp3)
            made += 1
            print(f"    저장: {master} ({len(mp3)//1024}KB)")
            time.sleep(1)
        if not master or not os.path.exists(master):
            continue

        if a.mode == "api" and KEY:
            if vid is None:
                vid = voice_id()
                if not vid: return
            ok = True
            for t in TIERS:
                out = f"{BASE}/{key}_{t}.mp3"
                if os.path.exists(out):
                    continue
                if float(t) <= SPEED_MAX:          # API speed 범위 안이면 개별 생성
                    mp3 = generate(vid, it["body"], speed=float(t))
                    if mp3 and len(mp3) > 2000:
                        open(out, "wb").write(mp3); time.sleep(1)
                        continue
                ok = False
                break
            if not ok:                              # 범위 밖(1.30)·실패 → 원본 atempo로 대체
                ok = stretch_all(master, key)
        else:
            ok = stretch_all(master, key)

        if ok:
            man[key] = {t: f"{BASE}/{key}_{t}.mp3" for t in TIERS}
            print(f"  완료: {key} — {len(TIERS)}개 배속")
        else:
            print(f"  미완료: {key} — 다음 실행에서 재시도")

    json.dump(man, open(man_path, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(f"manifest 갱신: {man_path} ({len(man)}항목, 새 원본 {made}편)")
    print("대상은 연설체뿐 — 사설·논설체에는 크레딧이 나가지 않습니다")


if __name__ == "__main__":
    main()
