# -*- coding: utf-8 -*-
"""연설체 아나운서 낭독 오디오 자동 생성 (ElevenLabs 무료 키 · 월 10,000 크레딧)
— GitHub Actions에서 매일 새벽 수집 직후 실행된다.
— 무료 크레딧을 월간 고갈 없이 고르게 쓰기 위해 '오늘 배정분' 계산:
    배정 = 남은 크레딧 ÷ 이번 달 남은 일수   → 자연히 주 2~3편만 생성된다.
— 크레딧이 부족하면 그날은 생성을 건너뛰고, 사이트는 audio 필드가 없는
  기존 웹음성 낭독으로 자동 폴백하므로 아무것도 깨지지 않는다.
필요한 것: GitHub 저장소 Settings → Secrets → Actions 에 ELEVENLABS_KEY 등록
"""
import os, sys, json, glob, time, urllib.request, urllib.error

KEY = os.environ.get("ELEVENLABS_KEY", "").strip()
if not KEY:
    print("ELEVENLABS_KEY 없음 — 오디오 생성 건너뜀"); sys.exit(0)

VOICE_NAME = "Adeline"          # 아나운서 육성(여성) — 확정된 목소리
MODELS = ["eleven_multilingual_v2", "eleven_flash_v2_5"]   # 앞이 크레딧 부족이면 뒤(절반 가격)로 재시도
OUTDIR = "audio/speech"
SPEECH_GLOB = "data/speech/*.json"
API = "https://api.elevenlabs.io/v1"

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

def generate(vid, text):
    for model in MODELS:
        body = json.dumps({
            "text": text, "model_id": model,
            "voice_settings": {"stability": 0.65, "similarity_boost": 0.85, "style": 0.15,
                               "use_speaker_boost": True}
        }).encode("utf-8")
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

def main():
    os.makedirs(OUTDIR, exist_ok=True)
    left = quota_left()
    if left is not None and left <= 0:
        print("이번 달 크레딧 소진 — 건너뜀"); return
    vid = voice_id()
    if not vid: return
    allowance = None if left is None else max(0, left // max(1, month_days_left()))
    print(f"  오늘 배정분: {allowance if allowance is not None else '제한 없음'}자")

    files = sorted(glob.glob(SPEECH_GLOB), reverse=True)[:3]   # 최근 3일까지만 보정
    todo = []
    for f in files:
        try: j = json.load(open(f, encoding="utf-8"))
        except Exception: continue
        for idx, p in enumerate(j.get("picked", [])):
            if p.get("audio"): continue
            txt = clean(p.get("body", ""))
            if not txt: continue
            todo.append((f, idx, txt))
            break                                  # 하루 1편만
    if not todo:
        print("생성할 오디오가 없습니다 — 모두 있음"); return

    made = 0
    for f, idx, txt in todo:
        if allowance is not None and len(txt.replace("\n","").replace(" ","")) > allowance:
            print(f"  {f}: 본문이 오늘 배정분({allowance}자)을 넘어 건너뜀 — 크레딧 아낌"); continue
        print(f"  생성 중: {f} ({len(txt)}자)")
        mp3 = generate(vid, txt)
        if not mp3 or len(mp3) < 2000:
            print("    생성 실패"); continue
        date = os.path.splitext(os.path.basename(f))[0]
        out = f"{OUTDIR}/{date}_01.mp3"
        open(out, "wb").write(mp3)
        j = json.load(open(f, encoding="utf-8"))
        j["picked"][idx]["audio"] = out
        json.dump(j, open(f, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        made += 1
        print(f"    저장: {out} ({len(mp3)//1024}KB)")
        time.sleep(1)
    print(f"오디오 생성 완료 {made}편")

if __name__ == "__main__":
    main()
