# -*- coding: utf-8 -*-
"""Google Chirp 3 HD 아나운서 낭독 생성기 (속기 연습용)

■ 왜 이 방식인가
  브라우저 내장 speechSynthesis 는 0.5배속에서 자음이 뭉개지고 억양이 죽는다.
  Chirp 3 HD 로 '레벨 중간값 속도' 원본을 미리 만들어 두고, 사이트에서는
  <audio>.playbackRate (피치 보존 시간신장) 로 선택한 자수/분에 맞춰 미세 조정한다.

■ 기준 속도 = '기본 청취 속도'로 원본을 미리 합성한다 (늘어짐 방지)
  기본 청취 속도 150자/분 → TTS speakingRate 0.50 (= 150/300) 으로 '느리게 말한 원본'을 만든다.
  사이트 재생 배속 = 선택 자수/분 ÷ manifest.base 이므로
    150자/분 → 150/150 = 1.00배  ← 시간신장 없음(늘어짐·기계음 없음)
    110자/분 → 0.73배, 200자/분 → 1.33배 (피치 보존 미세 조정)
  ※ 예전처럼 300자/분(1.00) 원본을 만들어 150자/분으로 0.50배 재생하면
    시간신장이 2배가 되어 음이 늘어지고 자음이 뭉개진다 — 그래서 바꿨다.
  기준값은 --base-cpm 으로 조정할 수 있다(기본 150).

■ 비용
  Chirp 3 HD 무료 한도: 월 100만 자 (2026-12 가격표 기준)
  하루 약 2만 자 × 30일 = 약 60만 자 → 무료 한도 안에서 동작

■ 저장
  audio/tts/{key}.opus  (Opus 모노, 기본 16kbps)
  audio/tts/manifest.json  {"키": {"src": "경로", "base": 기준자수/분}}
  --keep-days(기본 90일) 지난 파일은 자동 삭제 → 3개월 보관

■ 실행 예
  GOOGLE_TTS_API_KEY=... python make_chirp_audio.py      # API 키 방식
  GOOGLE_APPLICATION_CREDENTIALS=/path/sa.json python ... # 서비스 계정 JSON
  python make_chirp_audio.py                              # ADC/WIF (GitHub Actions 권장)
  python make_chirp_audio.py --dry-run          # 네트워크 없이 대상만 확인
  python make_chirp_audio.py --list-voices      # ko-KR 보이스 목록 확인
"""
import os, sys, json, glob, base64, argparse, subprocess, tempfile
import datetime, urllib.request, urllib.error

BASE = "audio/tts"
MANIFEST = f"{BASE}/manifest.json"
API = "https://texttospeech.googleapis.com/v1"
SCOPE = "https://www.googleapis.com/auth/cloud-platform"

# 아나운서(뉴스 낭독) 톤 후보 — 앞에서부터 우선. 실제 존재하는 보이스만 API 목록에서 채택한다.
# 여성 아나운서 톤 후보 — 앞에서부터 우선. (Chirp 3 보이스 성별표: Kore/Achernar/Aoede/
#  Leda/Zephyr/Pulcherrima 등이 Female) 실제 존재하는 보이스만 API 목록에서 채택한다.
VOICE_CANDIDATES = [v.strip() for v in os.environ.get(
    "TTS_VOICE_CANDIDATES",
    "ko-KR-Chirp3-HD-Kore,ko-KR-Chirp3-HD-Achernar,ko-KR-Chirp3-HD-Aoede,"
    "ko-KR-Chirp3-HD-Leda,ko-KR-Chirp3-HD-Zephyr",
).split(",") if v.strip()]
VOICE_ENV = os.environ.get("TTS_VOICE", "").strip()
BITRATE = os.environ.get("AUDIO_BITRATE", "16k")
MAX_BYTES = 4500            # SynthesizeSpeech 입력 한도 5,000바이트 → 여유 있게
SAMPLE_RATE = 24000
RATE_FLOOR, RATE_CEIL = 0.5, 2.0   # Chirp 3 HD 허용 범위 안에서만 요청

# 지문 레벨 → 기준 자수/분 (사이트 JS 의 HEAR_BASECPM_BY_LV 와 반드시 동일하게 유지)
BASE_BY_LV = {1: 150, 2: 245, 3: 345}
EDITORIAL_BASE = 300
# 연설체 낭독은 '기본 청취 속도'로 원본을 만든다 → 150자/분에서 배속 1.00 (늘어짐 없음)
SPEECH_BASE_CPM = 150

# ═══════════════════ Azure Speech (연설·논설 전용) ═══════════════════
# 사설은 Google Chirp 3 HD(월 100만 자 무료) 그대로, 연설·논설은 Azure Neural(월 50만 자 무료).
# 서로 다른 두 무료 한도를 합쳐 쓰는 것이 목적이다.
AZ_KEY = os.environ.get("AZURE_SPEECH_KEY", "").strip()
AZ_REGION = os.environ.get("AZURE_SPEECH_REGION", "koreacentral").strip()
AZ_VOICE_ENV = os.environ.get("AZURE_VOICE", "").strip()
AZ_RATE_PCT = os.environ.get("AZURE_RATE_PCT", "-50").strip()
AZ_FMT = "riff-24khz-16bit-mono-pcm"
AZ_VOICE_CANDIDATES = [v.strip() for v in os.environ.get(
    "AZURE_VOICE_CANDIDATES",
    "ko-KR-SunHiNeural,ko-KR-JiMinNeural,ko-KR-SeoHyeonNeural,"
    "ko-KR-YuJinNeural,ko-KR-SoonBokNeural",
).split(",") if v.strip()]
PROVIDER_BY_GROUP = {"editorial": "google", "column": "azure", "speech": "azure"}
AZ_API = "https://{r}.tts.speech.microsoft.com/cognitiveservices/v1"



# ────────────────────────── Google 인증·호출 ──────────────────────────
# 인증 3가지 — 우선순위: API 키 > 서비스 계정 JSON > ADC(WIF 포함)
API_KEY = os.environ.get("GOOGLE_TTS_API_KEY", "").strip()
_KEY_MODE = bool(API_KEY)


def access_token():
    """OAuth 액세스 토큰을 만든다 (API 키 모드에서는 쓰지 않음)."""
    sa = os.environ.get("GOOGLE_APPLICATION_CREDENTIALS", "")
    import google.auth, google.auth.transport.requests as tr
    try:
        if sa and os.path.exists(sa):
            # 서비스 계정 키(type=service_account)와
            # Workload Identity Federation(type=external_account)을 모두 처리
            creds, _ = google.auth.load_credentials_from_file(sa, scopes=[SCOPE])
        else:
            creds, _ = google.auth.default(scopes=[SCOPE])
    except Exception as e:
        raise SystemExit(f"인증 정보를 찾지 못했습니다 — GOOGLE_TTS_API_KEY 또는 GOOGLE_APPLICATION_CREDENTIALS 를 설정하세요 ({e})")
    creds.refresh(tr.Request())
    return creds.token


def api(url, token, payload=None):
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"}
    if _KEY_MODE:
        url = f"{url}{'&' if '?' in url else '?'}key={API_KEY}"
    else:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, data=data, method="POST" if data else "GET", headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        detail = e.read()[:400].decode("utf-8", "ignore")
        raise urllib.error.HTTPError(e.url, e.code, f"{e.reason} | {detail}", e.headers, None)


def list_voices(token):
    d = api(f"{API}/voices?languageCode=ko-KR", token)
    return d.get("voices", [])


def resolve_voice(token):
    """실제 존재하는 ko-KR 보이스 중 '후보 우선순위'대로 고른다.
    후보가 하나도 없으면 ko-KR 목록의 첫 보이스로 대체한다 (HTTP 400 예방)."""
    want = VOICE_ENV
    try:
        vs = list_voices(token)
    except Exception as e:
        print(f"  보이스 목록 조회 실패({e}) — 지정값 그대로 사용: {want or VOICE_CANDIDATES[0]}")
        return want or VOICE_CANDIDATES[0]
    names = [v.get("name", "") for v in vs if v.get("name")]
    if not names:
        print("  ko-KR 보이스가 없습니다 — 지정값 그대로 사용")
        return want or VOICE_CANDIDATES[0]
    print(f"  사용 가능한 ko-KR 보이스 {len(names)}개")
    if want:
        if want in names:
            print(f"  선택(환경변수 고정): {want}")
            return want
        print(f"  ⚠ '{want}' 는 목록에 없음 → 후보 순위로 대체합니다")
    for c in VOICE_CANDIDATES:
        if c in names:
            print(f"  선택(아나운서 톤 후보): {c}")
            return c
    print(f"  후보 없음 → '{names[0]}' 로 대체합니다")
    return names[0]


def synth_wav(token, voice, text, rate=1.0):
    """텍스트 1청크 → WAV(LINEAR16) 바이트"""
    rate = max(RATE_FLOOR, min(RATE_CEIL, float(rate or 1.0)))
    body = {
        "input": {"text": text},
        "voice": {"languageCode": "ko-KR", "name": voice},
        "audioConfig": {"audioEncoding": "LINEAR16",
                        "sampleRateHertz": SAMPLE_RATE,
                        "speakingRate": rate},
    }
    d = api(f"{API}/text:synthesize", token, body)
    return base64.b64decode(d["audioContent"])


# ────────────────────────── Azure Speech 합성 ──────────────────────────
def _xml_escape(t):
    return (str(t).replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace('"', "&quot;"))


def azure_synth_wav(text, voice, rate_pct=AZ_RATE_PCT):
    """텍스트 1청크 → WAV(PCM) 바이트. SSML prosody rate 로 속도를 조절한다."""
    if not AZ_KEY:
        raise RuntimeError("AZURE_SPEECH_KEY 가 없습니다")
    ssml = (f"<speak version='1.0' xml:lang='ko-KR'>"
            f"<voice xml:lang='ko-KR' name='{_xml_escape(voice)}'>"
            f"<prosody rate='{_xml_escape(rate_pct)}%'>{_xml_escape(text)}</prosody>"
            f"</voice></speak>")
    req = urllib.request.Request(
        AZ_API.format(r=AZ_REGION), data=ssml.encode("utf-8"), method="POST",
        headers={"Ocp-Apim-Subscription-Key": AZ_KEY,
                 "Content-Type": "application/ssml+xml",
                 "X-Microsoft-OutputFormat": AZ_FMT,
                 "User-Agent": "soridam-tts"})
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            return r.read()
    except urllib.error.HTTPError as e:
        detail = e.read()[:300].decode("utf-8", "ignore")
        raise urllib.error.HTTPError(e.url, e.code, f"{e.reason} | {detail}", e.headers, None)


def cpm_of(path, chars):
    """생성된 오디오의 실제 자수/분을 ffprobe 로 측정 — manifest.base 를 가정이 아닌 실측값으로."""
    try:
        r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                            "-of", "default=nw=1:nk=1", path],
                           capture_output=True, text=True)
        dur = float((r.stdout or "0").strip() or 0)
        if dur > 0.5:
            return max(1, int(round(chars / (dur / 60.0))))
    except Exception:
        pass
    return None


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
        r = subprocess.run(["ffmpeg", "-y", "-loglevel", "error",
                            "-f", "concat", "-safe", "0", "-i", listfile,
                            "-ac", "1", "-ar", "48000",
                            "-c:a", "libopus", "-b:a", bitrate,
                            "-application", "audio", out_path],
                           capture_output=True, text=True)
        if r.returncode != 0:
            print(f"    ffmpeg 실패(exit {r.returncode}): {(r.stderr or '')[-300:]}")
            return False
        if not (os.path.exists(out_path) and os.path.getsize(out_path) > 1000):
            print(f"    인코딩 결과 비정상: 파일 {os.path.exists(out_path)}, "
                  f"크기 {os.path.getsize(out_path) if os.path.exists(out_path) else 0}B")
            return False
        return True
    except FileNotFoundError:
        print("    ::error::ffmpeg 실행 파일을 찾을 수 없습니다 — 러너에 ffmpeg 이(가) 없습니다")
        return False
    except Exception as e:
        print(f"    인코딩 실패: {e}")
        return False
    finally:
        import shutil; shutil.rmtree(tmp, ignore_errors=True)


# ────────────────────────── 수집 대상 ──────────────────────────
def norm(text):
    return str(text or "").replace("\\엔", "\n").strip()


def level_of(n):
    """사이트(index.html)와 같은 레벨 기준 — 공백 제외 글자수."""
    return 1 if n < 950 else (2 if n <= 1050 else 3)


def targets(only=("speech",), speech_base=SPEECH_BASE_CPM):
    """(key, date, body, json_path, index, base) 목록
    사설 키: {date}_{no}  · 논설체/연설체 키: {date}_c{no} / {date}_s{no} (충돌 방지)
    base = 그 지문을 합성할 때의 기준 자수/분 (사이트 배속 역산의 분모)
    only = 합성할 그룹. 기본값은 연설체(data/speech) 하나뿐이다."""
    out = []
    groups = [("editorial", "data/*.json", "", EDITORIAL_BASE),
              ("column", "data/column/*.json", "c", None),
              ("speech", "data/speech/*.json", "s", speech_base)]
    for name, pattern, prefix, fixed_base in groups:
        if name not in only:
            continue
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
                n = len("".join(body.split()))          # 공백 제외 글자수
                if n < 200:
                    continue
                date = str(p.get("date") or (j.get("date") if isinstance(j, dict) else "") or "")
                no = p.get("no")
                key = f"{date}_{prefix}{str(no).zfill(2)}" if prefix else f"{date}_{str(no).zfill(2)}"
                base = fixed_base or BASE_BY_LV[level_of(n)]
                out.append({"key": key, "date": date, "body": body, "path": path,
                            "idx": idx, "chars": n, "base": base, "group": name})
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
    ap.add_argument("--list-voices", action="store_true", help="ko-KR 보이스 목록만 출력")
    ap.add_argument("--force", action="store_true", help="이미 있는 파일도 다시 만든다")
    ap.add_argument("--groups", default="speech",
                    help="합성할 그룹: speech(연설체, 기본) · column(논설체) · editorial(사설) · all · 콤마로 조합")
    ap.add_argument("--base-cpm", type=int, default=SPEECH_BASE_CPM,
                    help=f"합성 기준 자수/분 (기본 {SPEECH_BASE_CPM} → 150자/분 청취 시 1.00배)")
    ap.add_argument("--provider", default="auto",
                    help="auto(그룹별 기본: 사설=google, 연설·논설=azure) · google · azure")
    ap.add_argument("--azure-rate-pct", default=AZ_RATE_PCT,
                    help=f"Azure 원음 대비 속도 %% (기본 {AZ_RATE_PCT}, 음수=느리게)")
    a = ap.parse_args()
    only = tuple(g.strip() for g in a.groups.split(",") if g.strip())
    if "all" in only:
        only = ("editorial", "column", "speech")

    os.makedirs(BASE, exist_ok=True)
    man = {}
    if os.path.exists(MANIFEST):
        try:
            man = json.load(open(MANIFEST, encoding="utf-8"))
        except Exception:
            man = {}
    # 구버전(문자열 경로) manifest → 새 형식으로 승격
    for k, v in list(man.items()):
        if isinstance(v, str):
            man[k] = {"src": v, "base": EDITORIAL_BASE}

    token_holder = {"t": ""}

    def tk():
        if _KEY_MODE:
            return ""
        if not token_holder["t"]:
            token_holder["t"] = access_token()
        return token_holder["t"]

    if a.list_voices:
        for v in list_voices(tk()):
            print(v.get("name"), "|", v.get("ssmlGender"))
        return

    items = targets(only, a.base_cpm)
    todo = [it for it in items if a.force or not os.path.exists(f"{BASE}/{it['key']}.opus")]
    nbytes = sum(len(it["body"].encode("utf-8")) for it in todo)
    print(f"대상 {len(items)}편 / 이미 있음 {len(items)-len(todo)}편 / 새로 만들 {len(todo)}편 ({nbytes:,}바이트, 약 {nbytes/3:,.0f}자)")
    print(f"그룹 {','.join(only)} · 보관 {a.keep_days}일 · 비트랩스 {BITRATE} · 연설체 기준 {a.base_cpm}자/분 (speakingRate {a.base_cpm/EDITORIAL_BASE:.2f})")

    if a.dry_run:
        for it in todo[:20]:
            pv = a.provider if a.provider != "auto" else PROVIDER_BY_GROUP.get(it.get("group"), "google")
            print(f"  + {it['key']}  {it['chars']}자  기준 {it['base']}자/분  [{it.get('group')}→{pv}]  {it['body'][:26]}…")
        if len(todo) > 20:
            print(f"  … 외 {len(todo)-20}편")
        est_s = sum(it["chars"] for it in todo) / 5.5
        print(f"예상 재생시간 {est_s/60:.1f}분 · 예상 용량 {est_s*int(BITRATE.rstrip('k'))*1000/8/1024/1024:.1f}MB")
        return

    print(f"인증 방식: {'API 키' if _KEY_MODE else '서비스 계정/ADC'}")
    ff = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-encoders"],
                        capture_output=True, text=True)
    has_opus = "libopus" in (ff.stdout or "")
    print(f"ffmpeg 인코더 확인: {'libopus 있음' if has_opus else 'libopus 없음 — 인코딩이 전부 실패합니다'}")
    if not has_opus:
        print("::error::이 러너의 ffmpeg 에 libopus 인코더가 없습니다 — 워크플로에서 ffmpeg 설치 단계를 확인하세요")
    prov_override = "" if a.provider == "auto" else a.provider

    def prov_of(it):
        return prov_override or PROVIDER_BY_GROUP.get(it.get("group", "editorial"), "google")

    az_voice = AZ_VOICE_ENV or AZ_VOICE_CANDIDATES[0]
    need_google = any(prov_of(it) == "google" for it in todo)
    need_azure = any(prov_of(it) == "azure" for it in todo)
    if need_azure and not AZ_KEY:
        print("::error::AZURE_SPEECH_KEY 가 없습니다 — 연설·논설 낭독을 만들 수 없습니다", flush=True)
        sys.exit(1)
    if need_azure:
        print(f"  Azure 음성: {az_voice} · 리전 {AZ_REGION} · 속도 {a.azure_rate_pct}%")
    voice = resolve_voice(tk()) if need_google else ""

    done = 0
    used = 0
    fail_encode = 0
    for it in todo:
        # 한도 판정은 '성공한 항목'만 누적한다 — 실패가 한도를 태워
        # "한도 도달 + 0편" 으로 끝나는 사태를 막는다.
        if used + it["chars"] > a.max_chars:
            print(f"이번 실행 한도({a.max_chars:,}자) 도달 — 나머지는 다음 실행에서")
            break
        out = f"{BASE}/{it['key']}.opus"
        rate = max(RATE_FLOOR, min(RATE_CEIL, it["base"] / EDITORIAL_BASE))
        prov = prov_of(it)
        try:
            if prov == "azure":
                wavs = [azure_synth_wav(c, az_voice, a.azure_rate_pct) for c in split_text(it["body"])]
            else:
                wavs = [synth_wav(tk(), voice, c, rate) for c in split_text(it["body"])]
            if encode_opus(wavs, out, BITRATE):
                used += it["chars"]
                measured = cpm_of(out, it["chars"])
                base_out = measured or it["base"]
                man[it["key"]] = {"src": out, "base": base_out, "prov": prov}
                done += 1
                print(f"  OK {it['key']}  {it['chars']}자  [{prov}]  실측 {base_out}자/분  {os.path.getsize(out)//1024}KB")
            else:
                fail_encode += 1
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

    total = sum(os.path.getsize(f"{BASE}/{k}.opus") for k in man
                if isinstance(man.get(k), dict) and os.path.exists(man[k]["src"]))
    print(f"완료: 새로 {done}편 · 삭제 {removed}개 · manifest {len(man)}항목 · 전체 {total/1024/1024:.1f}MB")
    if todo and done == 0:
        print("::error::낭독 오디오를 한 편도 만들지 못했습니다 — 위 실패 로그의 HTTP 코드를 확인하세요", flush=True)
        if fail_encode:
            print(f"::error::인코딩(ffmpeg) 실패가 {fail_encode}건 — 합성은 성공했으므로 원인은 ffmpeg 쪽입니다", flush=True)
        sys.exit(1)   # 실패를 절대 조용히 넘기지 않는다 — run을 실패로 표시해 원인이 로그에 남게 한다
    print(f"이번 실행 사용 글자 수 {used:,}자 (월 무료 한도 1,000,000자)")


if __name__ == "__main__":
    main()
