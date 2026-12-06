# -*- coding: utf-8 -*-
"""Google Chirp 3 HD 사전 낭독 생성기 (속기 연습용)

■ 왜 이 방식인가
  브라우저 내장 speechSynthesis 는 0.5배속에서 자음이 뭉개지고 억양이 죽는다.
  Chirp 3 HD 로 '자연 속도 원본'을 미리 만들어 두고, 사이트에서는
  <audio>.playbackRate (피치 보존 시간신장) 로 배속을 조절한다.

■ 비용
  Chirp 3 HD 무료 한도: 월 100만 자 (2026-12 가격표 기준)
  하루 약 2만 자 × 30일 = 약 60만 자 → 무료 한도 안에서 동작

■ 저장
  audio/tts/{key}.opus  (Opus 모노, 기본 16kbps)
  audio/tts/manifest.json  {"키": "경로"}
  --keep-days(기본 90일) 지난 파일은 자동 삭제 → 3개월 보관

■ 실행 예
  GOOGLE_APPLICATION_CREDENTIALS=/path/sa.json python make_chirp_audio.py
  python make_chirp_audio.py --dry-run          # 네트워크 없이 대상만 확인
  python make_chirp_audio.py --list-voices      # ko-KR 보이스 목록 확인
"""
import os, sys, json, glob, base64, argparse, subprocess, tempfile
import datetime, urllib.request, urllib.error

BASE = "audio/tts"
MANIFEST = f"{BASE}/manifest.json"
API = "https://texttospeech.googleapis.com/v1"
SCOPE = "https://www.googleapis.com/auth/cloud-platform"

VOICE = os.environ.get("TTS_VOICE", "ko-KR-Chirp3-HD-Aoede")
BITRATE = os.environ.get("AUDIO_BITRATE", "16k")
SPEAKING_RATE = float(os.environ.get("TTS_RATE", "1.0"))
MAX_BYTES = 4500            # SynthesizeSpeech 입력 한도 5,000바이트 → 여유 있게
SAMPLE_RATE = 24000


# ────────────────────────── Google 인증·호출 ──────────────────────────
def access_token():
    sa = os.environ.get("GOOGLE_APPLICATION_CREDENTIALS", "")
    if not sa or not os.path.exists(sa):
        raise SystemExit("GOOGLE_APPLICATION_CREDENTIALS 가 없습니다 — 서비스 계정 JSON 경로를 지정하세요")
    from google.oauth2 import service_account
    import google.auth.transport.requests as tr
    creds = service_account.Credentials.from_service_account_file(sa, scopes=[SCOPE])
    creds.refresh(tr.Request())
    return creds.token


def api(url, token, payload=None):
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(url, data=data, method="POST" if data else "GET",
                                 headers={"Authorization": f"Bearer {token}",
                                          "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=120) as r:
        return json.loads(r.read())


def list_voices(token):
    d = api(f"{API}/voices?languageCode=ko-KR", token)
    return [v for v in d.get("voices", []) if "Chirp3" in v.get("name", "")]


def synth_wav(token, voice, text):
    """텍스트 1청크 → WAV(LINEAR16) 바이트"""
    body = {
        "input": {"text": text},
        "voice": {"languageCode": "ko-KR", "name": voice},
        "audioConfig": {"audioEncoding": "LINEAR16",
                        "sampleRateHertz": SAMPLE_RATE,
                        "speakingRate": SPEAKING_RATE},
    }
    d = api(f"{API}/text:synthesize", token, body)
    return base64.b64decode(d["audioContent"])


# ────────────────────────── 텍스트 청킹 ──────────────────────────
def split_text(text, limit=MAX_BYTES):
    """문장 경계에서 4,500바이트 이하로 자른다 (한글 1자=3바이트)"""
    sents, cur = [], ""
    for ch in text:
        cur += ch
        if ch in ".!?…":
            sents.append(cur); cur = ""
    if cur.strip():
        sents.append(cur)

    chunks, buf = [], ""
    for s in sents:
        while len(s.encode("utf-8")) > limit:           # 한 문장이 한도를 넘으면 강제 분할
            cut = limit // 3
            if buf:
                chunks.append(buf); buf = ""
            chunks.append(s[:cut]); s = s[cut:]
        if len((buf + s).encode("utf-8")) > limit:
            chunks.append(buf); buf = s
        else:
            buf += s
    if buf.strip():
        chunks.append(buf)
    return [c for c in (x.strip() for x in chunks) if c]


# ────────────────────────── 오디오 인코딩 ──────────────────────────
def encode_opus(wav_bytes_list, out_path, bitrate):
    """WAV 청크들 → Opus 모노 1개 (ffmpeg concat)"""
    tmp = tempfile.mkdtemp()
    try:
        parts = []
        for i, wav in enumerate(wav_bytes_list):
            p = os.path.join(tmp, f"{i:03d}.wav")
            open(p, "wb").write(wav)
            parts.append(p)
        listfile = os.path.join(tmp, "list.txt")
        with open(listfile, "w", encoding="utf-8") as f:
            for p in parts:
                f.write("file '%s'\n" % p.replace("'", "'\\''"))
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error",
                        "-f", "concat", "-safe", "0", "-i", listfile,
                        "-ac", "1", "-ar", "48000",
                        "-c:a", "libopus", "-b:a", bitrate,
                        "-application", "audio", out_path], check=True)
        return os.path.exists(out_path) and os.path.getsize(out_path) > 1000
    except Exception as e:
        print(f"    인코딩 실패: {e}")
        return False
    finally:
        import shutil; shutil.rmtree(tmp, ignore_errors=True)


# ────────────────────────── 수집 대상 ──────────────────────────
def norm(text):
    return str(text or "").replace("\\엔", "\n").strip()


def targets():
    """(key, date, body, json_path, index) 목록
    사설 키: {date}_{no}  · 논설체/연설체 키: {date}_c{no} / {date}_s{no} (충돌 방지)"""
    out = []
    groups = [("data/*.json", "", "ed"), ("data/column/*.json", "c", "col"), ("data/speech/*.json", "s", "sp")]
    for pattern, prefix, _tag in groups:
        for path in sorted(glob.glob(pattern)):
            if path.endswith("extra_sources.json"):
                continue
            try:
                j = json.load(open(path, encoding="utf-8"))
            except Exception:
                continue
            picked = j.get("picked") if isinstance(j, dict) else j
            if not picked:
                continue
            for idx, p in enumerate(picked):
                body = norm(p.get("body"))
                if len(body) < 200:
                    continue
                date = str(p.get("date") or (j.get("date") if isinstance(j, dict) else "") or "")
                no = p.get("no")
                key = f"{date}_{prefix}{str(no).zfill(2)}" if prefix else f"{date}_{str(no).zfill(2)}"
                out.append({"key": key, "date": date, "body": body, "path": path, "idx": idx})
    return out


# ────────────────────────── 보관 정책 ──────────────────────────
def prune(keep_days, manifest):
    cutoff = datetime.date.today() - datetime.timedelta(days=keep_days)
    removed = 0
    for f in glob.glob(f"{BASE}/*.opus"):
        name = os.path.basename(f)
        try:
            d = datetime.date.fromisoformat(name[:10])
        except Exception:
            continue
        if d < cutoff:
            os.remove(f); removed += 1
            manifest.pop(name[:-5], None)
    return removed


# ────────────────────────── main ──────────────────────────
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--keep-days", type=int, default=90, help="보관 일수 (기본 90일 = 3개월)")
    ap.add_argument("--max-chars", type=int, default=40000, help="이번 실행에서 합성할 최대 글자 수(폭주 방지)")
    ap.add_argument("--dry-run", action="store_true", help="네트워크 없이 대상·예상 용량만 출력")
    ap.add_argument("--list-voices", action="store_true", help="ko-KR Chirp3 보이스 목록만 출력")
    a = ap.parse_args()

    os.makedirs(BASE, exist_ok=True)
    man = {}
    if os.path.exists(MANIFEST):
        try:
            man = json.load(open(MANIFEST, encoding="utf-8"))
        except Exception:
            man = {}

    if a.list_voices:
        for v in list_voices(access_token()):
            print(v.get("name"), "|", v.get("ssmlGender"))
        return

    items = targets()
    todo = [it for it in items if not os.path.exists(f"{BASE}/{it['key']}.opus")]
    nbytes = sum(len(it["body"].encode("utf-8")) for it in todo)
    print(f"대상 {len(items)}편 / 이미 있음 {len(items)-len(todo)}편 / 새로 만들 {len(todo)}편 ({nbytes:,}바이트, 약 {nbytes/3:,.0f}자)")
    print(f"보관 {a.keep_days}일 · 비트레이트 {BITRATE} · 보이스 {VOICE} · 속도 {SPEAKING_RATE}")

    if a.dry_run:
        for it in todo[:20]:
            print(f"  + {it['key']}  {len(it['body'])}자  {it['body'][:34]}…")
        if len(todo) > 20:
            print(f"  … 외 {len(todo)-20}편")
        est_s = sum(len(it["body"]) for it in todo) / 5.5
        print(f"예상 재생시간 {est_s/60:.1f}분 · 예상 용량 {est_s*int(BITRATE.rstrip('k'))*1000/8/1024/1024:.1f}MB")
        return

    token = access_token()
    voice = VOICE

    done = 0
    used = 0
    for it in todo:
        if used + len(it["body"]) > a.max_chars:
            print(f"이번 실행 한도({a.max_chars:,}자) 도달 — 나머지는 다음 실행에서")
            break
        out = f"{BASE}/{it['key']}.opus"
        try:
            wavs = [synth_wav(token, voice, c) for c in split_text(it["body"])]
            used += len(it["body"])
            if encode_opus(wavs, out, BITRATE):
                man[it["key"]] = out
                done += 1
                print(f"  OK {it['key']}  {len(it['body'])}자  {os.path.getsize(out)//1024}KB")
            else:
                print(f"  실패 {it['key']} — 인코딩")
        except urllib.error.HTTPError as e:
            detail = e.read()[:300].decode("utf-8", "ignore")
            print(f"  실패 {it['key']} — HTTP {e.code} {detail}")
            if e.code in (403, 429):
                print("  권한/쿼터 문제로 중단합니다")
                break
        except Exception as e:
            print(f"  실패 {it['key']} — {e}")

    removed = prune(a.keep_days, man)
    json.dump(man, open(MANIFEST, "w", encoding="utf-8"), ensure_ascii=False, indent=1)

    total = sum(os.path.getsize(f"{BASE}/{k}.opus") for k in man if os.path.exists(f"{BASE}/{k}.opus"))
    print(f"완료: 새로 {done}편 · 삭제 {removed}개 · manifest {len(man)}항목 · 전체 {total/1024/1024:.1f}MB")
    print(f"이번 실행 사용 글자 수 {used:,}자 (월 무료 한도 1,000,000자)")


if __name__ == "__main__":
    main()
