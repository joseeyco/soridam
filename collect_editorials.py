# -*- coding: utf-8 -*-
"""소담 사설 자동수집기 v6 — 무료 Bing News RSS 기반 (GitHub Actions 매일 04:00 KST 실행용)

v9 분량대 조정 : 하한을 700자 → 600자로 확대하고, 600~699자 사설을 10편 중 약 4편(40%) 우선 확보
                (짧은 지문 피로도 완화 · 1,100자 상한과 발췌 규칙은 기존 그대로 유지)

v6 변경점 (v5 대비) — 데이터 검증에서 확인된 5개 결함 대응
 v8 정치 사설 후순위 : 제목 기반 정치 주제 판정 → 정치 사설은 비정치 후보로 10편을
                       채우지 못했을 때만 최후 보충으로 사용 (사용자 지정 우선순위)
 ① 편수 보증     : 미달 시 '미사용 신문사'로만 보충. 10편 미만이면 exit code 1 + JSON "incomplete": true
                   (기존에는 조용히 8~9편을 커밋해 4일치가 모자랐음)
 ② 꼬리 오염 제거 : 추천기사·관련기사 제목이 본문 뒤에 붙는 문제 → 도메인별 컨테이너 스킵(SKIP_ATTR_EXTRA)
                   + trim_tail() 이중 방어. 앞머리 요약 조각도 trim_head() 로 제거
 ③ 분량 하한 고정 : 보충(relaxed) 단계에서도 700자 하한 유지 (기존 300/150자까지 완화 → 434자 사설 유입)
 ④ 신문사 1편 룰  : relaxed_fill 이 이미 뽑힌 신문사를 건너뛰지 않던 버그 수정 (중복 9일 발생 원인)
 ⑤ 발행일 검증    : pub 이 미래이거나 48시간 초과면 후보 제외(pub_ok). JSON 에 collected_at/count 기록
유지: [신문사] 제목 헤더 · 길이 오름차순 1~10번

v5 변경점 (v4 대비)
 1) 700 ~ 1,099자(공백 제외)  : 1,100자 이상이면 버리지 않고 '문장 단위 자동발췌'로 맞춤
 2) 과거 수집분 제외          : data/*.json 의 URL · 제목 · 본문 앞부분으로 중복 판정
 3) 같은 날 동일 주제 회피    : 제목/본문 키워드 유사도로 판정 (휴리스틱)
 4) 동일 신문사 1편           : 신문사당 최대 1편
 5) 본문 정제                 : 광고/인쇄/공유/스크랩/기자 바이라인/사진 캡션 등 제거
                               (중첩 <div> 때문에 본문이 잘리던 정규식 방식을 HTML 파서로 교체)
 6) 최신 기사만               : Bing pubDate 기준 48시간 이내
 7) 신문사 순서 편향 제거     : 날짜 시드로 신문사 순서를 섞어서 선택
 8) 괄호 제거 범위 축소       : 영문·한자가 들어있는 괄호만 제거 ((1.5%) 같은 숫자 괄호는 유지)
 9) SSL 인증서 검증 켬, 네트워크 재시도 추가
10) 기사 아닌 조각 제거   : 내비게이션·머리기사 목록·요약문구·브랜드 한글 표기
                               ('구글에서 서울신문 먼저 보기', '#대출규제 풍선 효과',
                                '엠에이이아이엘 비유에스…', '2026년 11월 28일 (토)' 등)
유지: [신문사] 제목 헤더 · 길이 오름차순 1~10번
"""
import os, re, json, sys, ssl, time, random, html as H, unicodedata
import urllib.request, urllib.parse
from collections import Counter
from glob import glob
from html.parser import HTMLParser
from email.utils import parsedate_to_datetime
from datetime import datetime, timedelta, timezone

KST = timezone(timedelta(hours=9))
TODAY = datetime.now(KST)
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0 Safari/537.36")
CTX = ssl.create_default_context()

MIN_CHARS = 600          # 공백 제외 최소 (v9: 700 → 600 확대)
SHORT_MAX = 700          # 600~699자 = '짧은 사설' 밴드
SHORT_TARGET = 4         # 10편 중 약 4편(40%)을 짧은 사설로 우선 확보
MAX_EXCL = 1100          # 1,100 '미만'만 허용
EXCERPT_CAP = 1090       # 발췌 시 목표 상한
TARGET_CHARS = 900       # 후보 정렬 기준점
PICK = 10
MAX_AGE_H = 48           # 이 시간보다 오래된 기사는 제외
PER_OUTLET_TRY = 4       # 신문사당 확인할 후보 수
DATA_DIR = "data"

OUTLETS = {  # 이름: bing 쿼리/허용 도메인
    "조선일보": "chosun.com",
    "중앙일보": "joongang.co.kr",
    "동아일보": "donga.com",
    "한겨레": "hani.co.kr",
    "경향신문": "khan.co.kr",
    "문화일보": "munhwa.com",
    "서울신문": "seoul.co.kr",
    "국민일보": "kmib.co.kr",
    "세계일보": "segye.com",
    "매일경제": "mk.co.kr",
    "한국경제": "hankyung.com",
    "프레시안": "pressian.com",
    "헤럴드경제": "heraldcorp.com",
    "뉴시스": "newsis.com",
    "아시아경제": "asiae.co.kr",
    "이데일리": "edaily.co.kr",
    # v6: 신문사 풀 확대 (10편 확보 실패로 8~9편만 커밋되던 문제 완화)
    "한국일보": "hankookilbo.com",
    "파이낸셜뉴스": "fnnews.com",
    "머니투데이": "mt.co.kr",
    "서울경제": "sedaily.com",
    "조선비즈": "biz.chosun.com",
    "오마이뉴스": "ohmynews.com",
    "데일리안": "dailian.co.kr",
    "시사저널": "sisajournal.com",
    "국제신문": "kookje.co.kr",
    "매일신문": "imaeil.com",
    "부산일보": "busan.com",
    "노컷뉴스": "nocutnews.co.kr",
    # v9: 신문사 풀 추가 다양화 (2026-12-07 실험으로 Bing RSS 후보·본문 추출 확인 완료)
    "농민신문": "nongmin.com",
    "강원일보": "kwnews.co.kr",
    "대전일보": "daejonilbo.com",
}


def nospace(s):
    return len(re.sub(r"\s", "", s or ""))


def fetch(url, timeout=20, tries=3):
    last = None
    for i in range(tries):
        try:
            req = urllib.request.Request(
                url, headers={"User-Agent": UA, "Accept-Language": "ko-KR,ko;q=0.9"})
            with urllib.request.urlopen(req, timeout=timeout, context=CTX) as r:
                return r.read()
        except Exception as e:
            last = e
            time.sleep(1.5 * (i + 1))
    raise last


# ─────────────────────────────────────────────────────────────
# 괄호 안 영문·한자 첨자 제거 (한글이 있거나 숫자뿐인 괄호는 유지)
# ─────────────────────────────────────────────────────────────
HAN = re.compile(r"[가-힣]")
LATIN_HANJA = re.compile(r"[A-Za-z\u3400-\u4dbf\u4e00-\u9fff]")
PAREN_GROUP = re.compile(r"[(（]\s*([^()（）]{0,40}?)\s*[)）]")


def _paren_repl(m):
    inner = m.group(1)
    if HAN.search(inner):
        return m.group(0)
    return "" if LATIN_HANJA.search(inner) else m.group(0)


def _drop_unbalanced(s):
    stack, drop = [], set()
    for i, ch in enumerate(s):
        if ch in "(（":
            stack.append(i)
        elif ch in ")）":
            if stack:
                stack.pop()
            else:
                drop.add(i)
    drop.update(stack)
    return "".join(c for i, c in enumerate(s) if i not in drop)


def strip_annotations(text):
    if not text:
        return text
    s = text
    for _ in range(4):
        before = s
        s = PAREN_GROUP.sub(_paren_repl, s)
        if s == before:
            break
    s = _drop_unbalanced(s)
    s = re.sub(r"[ \t]{2,}", " ", s)
    s = re.sub(r"[ \t]+([,.;:!?])", r"\1", s)
    return s.strip()


# ─────────────────────────────────────────────────────────────
# 제목 정리 + [신문사] 헤더
# ─────────────────────────────────────────────────────────────
TITLE_PREFIX = re.compile(r"^\s*[\[\(（【]\s*(?:사설|기고|논설|오피니언|칼럼|시론|특집|분석)\s*[\]\)）】]\s*")
TITLE_OUTLET = re.compile(r"^\s*\[[^\]]{1,10}\]\s*")
TITLE_TAIL = re.compile(r"\s+[-–—|]\s+([^-–—|]{1,20})$")      # Bing 제목 뒤 " - 조선일보"


def _strip_tail(t):
    m = TITLE_TAIL.search(t)
    if m:
        tail = m.group(1)
        if any(n in tail for n in OUTLETS) or re.search(r"\.(com|kr|net)$", tail.strip()):
            return t[:m.start()]
    return t


def clean_title(t):
    s = H.unescape(t or "").strip()
    s = _strip_tail(s)
    for _ in range(3):
        before = s
        s = TITLE_PREFIX.sub("", s)
        s = TITLE_OUTLET.sub("", s)
        if s == before:
            break
    s = strip_annotations(s)
    s = normalize_text(s)
    s = re.sub(r"^[\s\-–—:·|]+", "", s)
    return re.sub(r"\s+", " ", s).strip()


try:
    import hanja as _hanja
except ImportError:
    _hanja = None

def hanja_to_ko(t):
    """한자(이체자 포함) → 한글 (예: 兆→조, 勞→노, 李→이, 展開→전개). 라이브러리 미설치 시 한자만 제거."""
    t = str(t)
    if _hanja:
        t = unicodedata.normalize("NFKC", t)
    if not _hanja:
        return re.sub(r"[\u3400-\u9FFF\uF900-\uFAFF]", " ", t)
    try:
        return _hanja.translate(str(t), "substitution")
    except Exception:
        return re.sub(r"[\u3400-\u9FFF\uF900-\uFAFF]", " ", t)

LATIN2KO = {"a":"에이","b":"비","c":"씨","d":"디","e":"이","f":"에프","g":"지","h":"에이치","i":"아이","j":"제이","k":"케이","l":"엘","m":"엠","n":"엔","o":"오","p":"피","q":"큐","r":"알","s":"에스","t":"티","u":"유","v":"브이","w":"더블유","x":"엑스","y":"와이","z":"제이"}
LATIN_RE = re.compile(r"[A-Za-z]")
SYMBOL_RE = re.compile(r"[\u2018\u2019\u201c\u201d\u3008\u3009\u300c\u300d\u300e\u300f\u00ab\u00bb\u2039\u203a<>\"'`\u00b7\u2025\u2026\u2013\u2014\u2010\u2011\u2212\uff0b\u2260\u2264\u2265\u2192\u2190\u2191\u2193\u00a9\u00ae\u2113\u203b\u25c6\u25cf\u25aa\u25a1\u25cb\u25b3\u2211\u00b1\u00d7]")

# 신문 조판용 장식 기호(▷ ◀ ◆ ■ ★ ※ ☞ 등) — 낭독·속기에 의미가 없으므로 수집 단계에서 제거
LAYOUT_MARKS = re.compile(
    "[\u25b7\u25b6\u25c0\u25c1\u25b8\u25be\u25b9\u25bf\u25ba\u25c4\u25c8\u25c7"
    "\u25a0\u25a3\u25a8\u25ad\u25b2\u25bc\u2605\u2606\u203b\u261e\u261c\u261d\u261a"
    "\u2192\u2190\u2191\u2193\u2194\u2195\u21d2\u21d0\u21d4\u2713\u2714\u2717\u2718"
    "\u2022\u2027\u00b7\u2025\u2026]"
)


def normalize_text(t):
    """한자→한글 · 조판기호 제거 · 영문→한글 음차 (예: 兆단위→조단위, k→케이, %→퍼센트)"""
    t = str(t)
    t = hanja_to_ko(t)
    t = LAYOUT_MARKS.sub(" ", t)      # ▷지역 → 지역 (불릿·삼각형·별표 등 제거)
    t = SYMBOL_RE.sub(" ", t)
    # % 기호는 본문에 그대로 노출한다 (채점 시 '퍼센트' 입력도 정답 처리)
    t = LATIN_RE.sub(lambda m: LATIN2KO[m.group(0).lower()], t)
    t = re.sub(r"\s{2,}", " ", t)
    return t

# ─────────────────────────────────────────────────────────────
# 문장·띄어쓰기 재검토(교정) — 띄어쓰기 오류 검증 + 맥락에 맞지 않는 조각 정리
# ─────────────────────────────────────────────────────────────
JOSA_ATTACH = ("은", "는", "이", "가", "을", "를", "의", "에", "에서", "에게", "께서", "도", "만",
               "와", "과", "로", "으로", "처럼", "보다", "까지", "부터", "밖에", "마저", "조차",
               "이며", "이고", "이란", "라는", "라고", "이다", "입니다", "였다", "한다", "했다",
               "된다", "됐다", "하는", "한", "할", "해서", "하면", "해도", "하지", "인", "적인")
PARTICLE_HEAD = re.compile(r"^(은|는|이|가|을|를|의|에|에서|와|과|로|으로|도|만|며|고|나|면|라고|라는)\s")
UNIT_ATTACH = re.compile(r"(\d)\s+(명|개|곳|건|원|년|월|일|시|분|초|위|배|퍼센트|조|억|만|천|시간|개국|포인트|쪽|차|회|번|살|세|층|호|개사)")
SPACE_BEFORE_PUNCT = re.compile(r"\s+([,.!?%)\]】」』”’])")
SPACE_AFTER_OPEN = re.compile(r"([(\[【「『“‘])\s+")
DUP_PUNCT = re.compile(r"([,.!?])\1+")
BAD_TAIL = re.compile(r"(무단\s*전재|재배포\s*금지|ⓒ|Copyright|저작권자)", re.I)

# ─────────────────────────────────────────────────────────────
# v10: 사이트 보일러플레이트(푸터·법적 고지·댓글 UI) 원천 차단
#   실측 사례(농민신문 2025-12-23 수집분): 본문 끝에
#     "한국기자협회 회원사한국신문윤리위원회 서약사인터넷신문위원회 자율심의 준수서약사청소년보호정책(책임자: 김진철)
#      삭제하시면 복구될 수 없습니다. 건전한 인터넷 문화 형성에 협조해 주셔서 감사합니다.
#      신고 사유를 선택해 주세요. 악의적인 신고 남발 시 댓글 사용이 제한될 수 있습니다."
#   → 신문사 공통 푸터 + 댓글 신고 모달 문구가 본문 컨테이너 안에 섞여 들어온 것.
#   문장부호 없이 이어붙어 있어 문장 분리로는 걸러지지 않으므로 '표지(marker) 이후 전부 절단'으로 처리한다.
#   도메인과 무관하게 동작하도록 텍스트 기준으로 판정한다(속성 클래스명은 사이트마다 달라 신뢰 불가).
# ─────────────────────────────────────────────────────────────
# ① 꼬리 절단 표지 — 이 문자열이 보이면 그 지점부터 끝은 본문이 아니다
BOILER_CUT = re.compile(
    r"(?:"
    r"한국기자협회\s*회원사"
    r"|한국신문윤리위원회\s*서약사?"
    r"|인터넷신문위원회\s*자율심의"
    r"|청소년보호정책"
    r"|삭제하시면\s*복구될\s*수\s*없습니다"
    r"|건전한\s*인터넷\s*문화"
    r"|신고\s*사유를\s*선택"
    r"|악의적인\s*신고"
    r"|댓글\s*사용이\s*제한"
    r"|로그인\s*후\s*댓글"
    r"|이\s*기사를\s*추천"
    r"|기사제보|독자투고|구독신청|유료\s*구독"
    r"|무단\s*전재[·\s]*재배포\s*금지"
    r")"
)

# ② 낱개 잡음 문장 — 절단으로 못 잡는 위치에 흩어져 있을 때 문장 단위로 버린다
BOILER_SENT = re.compile(
    r"(한국기자협회|한국신문윤리위원회|인터넷신문위원회|청소년보호정책|청소년\s*유해물\s*차단|"
    r"삭제하시면\s*복구|건전한\s*인터넷\s*문화|신고\s*사유|악의적인\s*신고|댓글\s*사용이\s*제한|"
    r"저작권자|무단\s*전재|재배포\s*금지|Copyright|ⓒ)"
)


def strip_boilerplate(text):
    """본문 끝에 붙은 사이트 푸터·법적 고지·댓글 UI 문구를 잘라낸다.
    표지가 본문 '뒤쪽 절반'에서 처음 나오면 그 지점부터 끝을 버린다.
    (앞쪽에 우연히 나오는 정상 어휘까지 잘라 본문을 날리지 않도록 위치를 제한한다)"""
    if not text:
        return text
    best = None
    for m in BOILER_CUT.finditer(text):
        if best is None or m.start() < best:
            best = m.start()
    if best is None:
        return text
    # 표지가 전체 길이의 50% 이후(=꼬리 영역)일 때만 절단 — 아니면 문장 단위 필터에 맡긴다
    if best < nospace(text) * 0.5:
        return text
    kept = text[:best].rstrip(" \t\n-·,;:|")
    return kept if nospace(kept) >= 300 else text



def polish_spacing(t):
    """띄어쓰기 교정: 여는 괄호·따옴표 뒤 공백, 문장부호 앞 공백, 숫자+단위, 조사·어미 붙여쓰기."""
    t = SPACE_AFTER_OPEN.sub(r"\1", t)
    t = SPACE_BEFORE_PUNCT.sub(r"\1", t)
    t = UNIT_ATTACH.sub(r"\1\2", t)
    t = DUP_PUNCT.sub(r"\1", t)
    for j in JOSA_ATTACH:                     # '정부 가' → '정부가' 처럼 조사는 앞말에 붙인다
        t = re.sub(rf"([가-힣])\s+({j})(?=[\s,.!?\"'”’)\]]|$)", r"\1\2", t)
    t = re.sub(r"\s{2,}", " ", t)
    return t.strip()


def polish_text(t):
    """수집 원문 재검토: 잘린 조각 병합 → 중복·잡음 문장 제거 → 문장부호 정리 → 띄어쓰기 교정."""
    if not t:
        return t
    t = t.replace("\\엔", " ").replace("\u200b", " ")
    sents = []
    for para in t.split("\n"):
        para = para.strip()
        if not para:
            continue
        for x in SENT_SPLIT.split(para):
            x = x.strip()
            if x:
                sents.append(x)
    merged = []
    for x in sents:
        if BAD_TAIL.search(x) or BOILER_SENT.search(x):
            continue
        # 앞 문장이 끝나지 않았는데 조사·연결어미로 시작하면 잘린 조각 → 앞 문장에 붙인다
        if merged and (PARTICLE_HEAD.match(x) or re.match(r"^[a-z(]", x)) and not re.search(r"[.!?…]$", merged[-1]):
            merged[-1] = merged[-1].rstrip() + " " + x
        else:
            merged.append(x)
    out = []
    for x in merged:
        x = re.sub(r"\s{2,}", " ", x).strip()
        if len(re.sub(r"\s", "", x)) < 8 and not re.search(r"[.!?…]$", x):
            continue                          # 캡션·바이라인 잔여 조각 제거
        if x in out:
            continue                          # 같은 문장이 반복되면 한 번만 남긴다
        out.append(x)
    fixed = []
    for x in out:
        if not re.search(r"[.!?…\"'”’)\]]$", x):
            x += "."
        fixed.append(x)
    body = polish_spacing(" ".join(fixed))
    return re.sub(r"\s{2,}", " ", body).strip()


# ─────────────────────────────────────────────────────────────
# v6: 본문 앞뒤 오염(앞머리 요약 조각 · 추천기사 꼬리) 제거
# ─────────────────────────────────────────────────────────────
TERM = re.compile(r"[.!?…\"'”’)\]」』】]$")


def _sent_list(text):
    out = []
    for ln in str(text).split("\n"):
        ln = ln.strip()
        if not ln:
            continue
        for s in SENT_SPLIT.split(ln):
            s = s.strip()
            if s:
                out.append(s)
    return out


def trim_head(text):
    """앞머리: 문장부호 없이 끊긴 짧은 줄(소제목·요약 잔여)이 본문 첫 줄에 붙은 경우 제거.
       반드시 polish_text 이전(원문 상태)에 적용한다."""
    lines = [l for l in str(text).split("\n") if l.strip()]
    while len(lines) > 1:
        head = lines[0].strip()
        if nospace(head) <= 45 and not re.search(r"[.!?…,·\"'”’)\]」』]", head):
            lines.pop(0)
        else:
            break
    return "\n".join(lines)


def trim_tail(text):
    """뒷머리: 추천·관련기사 제목이 이어붙은 경우 잘라낸다.

    ① 마지막 문장이 종결부호 없이 끊긴 짧은 조각(추천기사 잔여물) → 제거
    ② 앞 8문장 평균이 45자 이상일 때, 평균의 55% 이하(최소 38자) 문장이 2개 이상 연속 → 그 구간 제거
    """
    sents = _sent_list(text)
    dropped = False
    if len(sents) > 3 and not TERM.search(sents[-1]) and nospace(sents[-1]) <= 80:
        sents, dropped = sents[:-1], True
    n = len(sents)
    cut = 0
    if n >= 6:
        hn = min(8, n)
        body_avg = sum(nospace(s) for s in sents[:hn]) / float(hn)
        if body_avg >= 45:
            thr = max(38.0, body_avg * 0.55)
            run = 0
            for s in reversed(sents):
                if nospace(s) <= thr:
                    run += 1
                else:
                    break
            if run >= 2:
                tail_run = sents[n - run:]
                if sum(nospace(s) for s in tail_run) / float(run) < body_avg * 0.6:
                    keep = sents[: n - run]
                    if len(keep) >= 3 and nospace(" ".join(keep)) >= MIN_CHARS:
                        cut = run
    if not cut and not dropped:
        return text
    keep = sents[: n - cut]
    if len(keep) < 3:
        return text
    if not TERM.search(keep[-1]):
        keep[-1] += "."
    return " ".join(keep)


ADDR_TEL_NOISE = re.compile(
    r"(티이엘\s*[:：(]|티이엠\s*[:：(]|\(우\s*\d{5}\)|(?:경북)?본사\s*[:：]|서울지사\s*[:：]|"
    r"안녕하신가요|야고부)")

def strip_media_promo(text):
    """영상 콘텐츠 라벨([야고부-…] 등)부터 그 뒤의 홍보 헤드라인·주소·전화 블록까지 제거.
    예: '[야고부-조두진] 징비록은 성공한 책일까. … 본사: 대구광역시 … 티이엘: …'"""
    m = re.search(r"\[(?:야고부|영상|동영상)\s*[^\]]*\]", text)
    if m:
        tail = text[m.start():]
        if re.search(r"티이엘|\(우\s*\d{5}\)|안녕하신가요", tail):
            return text[:m.start()].rstrip(" \t-")
    return text

def polish_pipeline(raw):
    """원문 → 정제 본문: 주석·기호·한자 정리 → 앞머리 조각 제거 → 잡음 제거 → 꼬리 제거 → 띄어쓰기 교정."""
    txt = normalize_text(strip_annotations(raw))
    txt = strip_media_promo(txt)
    txt = trim_head(txt)
    txt = polish_text(txt)
    txt = strip_boilerplate(txt)      # v10: 사이트 푸터·댓글 UI 문구 절단
    txt = trim_tail(txt)
    return polish_text(strip_boilerplate(txt))


def with_outlet(outlet, title):
    return f"[{outlet}] {clean_title(title)}"


EDITORIAL_TAG = re.compile(r"[\[【(][^\]】)]{0,10}사설|^\s*사설\b")


def is_editorial(title):
    return bool(EDITORIAL_TAG.search(title))


def pub_ok(pub, ref=None):
    """v6 발행일 검증: 파싱 실패·미래 발행·48시간 초과는 False."""
    if not pub:
        return False
    try:
        dt = datetime.fromisoformat(str(pub))
    except Exception:
        return False
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=KST)
    ref = ref or TODAY
    if dt > ref + timedelta(hours=2):
        return False
    return ref - dt <= timedelta(hours=MAX_AGE_H)


# ─────────────────────────────────────────────────────────────
# Bing News RSS → 최신 사설 후보
# ─────────────────────────────────────────────────────────────
# v7 주제 다양화 — 날짜별로 3개 주제를 순환해 다양한 분야의 사설이 고르게 들어오게 한다
TOPICS = ["경제","환경","문화","사회","교육","과학기술","국제","복지","노동","주택",
          "보건","안보","기후","농업","금융","노후","출산","교통","지방소멸","AI"]

# v8 정치 사설 후순위 — 제목 기반 정치 주제 판정 (정치 사설은 최후 보충으로 이연)
POLITICAL_RE = re.compile(
    r"정치|국회|국무총리|총리|대통령|여야|여당|야당|원내|총선|지방선거|재보선|선거|"
    r"탄핵|국감|국정조사|청와대|내각|장관|당대표|최고위원|민주당|국민의힘|비대위|공천")


def is_political(title):
    return bool(POLITICAL_RE.search(title or ""))

def bing_items(domain):
    seen, out = set(), []
    day_n = TODAY.timetuple().tm_yday
    topics = [TOPICS[(day_n*3+i) % len(TOPICS)] for i in range(3)]   # 날짜별 3주제 순환
    qs = [f'사설 {t} site:{domain}' for t in topics]                  # 주제 쿼리 우선
    qs += [f'"[사설]" site:{domain}', f'사설 site:{domain}', f'"[기고]" OR "논설" site:{domain}']
    for q in qs:
        url = f"https://www.bing.com/news/search?q={urllib.parse.quote(q)}&format=RSS&setLang=ko"
        try:
            d = fetch(url).decode("utf-8", "replace")
        except Exception as e:
            print(f"  [bing err {domain}: {e}]", file=sys.stderr)
            continue
        d = re.sub(r"<!\[CDATA\[(.*?)\]\]>", r"\1", d, flags=re.S)
        for it in re.findall(r"<item>(.*?)</item>", d, re.S):
            t = re.search(r"<title>(.*?)</title>", it, re.S)
            l = re.search(r"<link>(.*?)</link>", it, re.S)
            p = re.search(r"<pubDate>(.*?)</pubDate>", it, re.S)
            if not (t and l):
                continue
            title = H.unescape(t.group(1)).strip()
            if not is_editorial(title):
                continue
            link = H.unescape(l.group(1)).strip()
            m = re.search(r"[?&]url=([^&]+)", link)
            real = urllib.parse.unquote(m.group(1)) if m else link
            pub = None
            if p:
                try:
                    pub = parsedate_to_datetime(p.group(1).strip())
                    if pub.tzinfo is None:
                        pub = pub.replace(tzinfo=timezone.utc)
                    pub = pub.astimezone(KST)
                except Exception:
                    pub = None
            if pub and TODAY - pub > timedelta(hours=MAX_AGE_H):
                continue
            if real in seen:
                continue
            seen.add(real)
            out.append({"title": title, "url": real, "pub": pub.isoformat() if pub else None})
        if len(out) >= PER_OUTLET_TRY * 2:
            break
        time.sleep(0.6)
    return out


# ─────────────────────────────────────────────────────────────
# 본문 추출 (HTML 파서) + 광고/인쇄 등 UI 문구 제거
# ─────────────────────────────────────────────────────────────
# ─────────────────────────────────────────────────────────────
# v6.1 원천 차단 — 추천기사 유입 '프로토콜' 자체를 제거
#
#  확인된 유입 경로 (국민일보 사례)
#    div.article_view                 ← GENERIC_MARKER 가 여기를 본문으로 잡음
#      ├ div#article.article_content  ← 실제 사설 본문
#      └ section.article_rank         ← 추천/많이본 기사 (여기가 오염원)
#          div.tab_content
#            div#pol.rank_box
#              div.card > div.card_body > div.tit > a[href=/article/…]
#
#  → 클래스 이름 키워드만으로는 도메인마다 이름이 달라 뚫린다.
#    그래서 두 가지 '구조 규칙'으로 페이지 단계에서 잘라낸다.
#      규칙 A(컨테이너): 이름에 rank/popular/most/related/… 가 붙은 블록은 통째로 제거
#      규칙 B(링크 밀도): 자식 블록이 '다른 기사로 가는 링크 3개 이상 + 짧은 텍스트'면
#                        그 블록은 목록형 추천 모듈이므로 제거 (도메인 무관)
# ─────────────────────────────────────────────────────────────
NOISE_CONTAINER = re.compile(
    r"(?:^|[-_\s])(?:rank|rank_box|ranking|rank_list|article_rank|tab_content|most_view|mostview|"
    r"most_read|best|bestnews|popular|hot|hotnews|related|relate|recommend|issue|keyword|"
    r"card_list|news_list|list_news|headline|article_list|sub_article|reporter_list|digital_plus|sub_view\d*|article_view_bottom|"
    r"newsletter|subscribe)(?:$|[-_\s\d])", re.I)
TAG_OPEN = re.compile(r"<(/?)([a-zA-Z][a-zA-Z0-9:-]*)((?:[^>\"']|\"[^\"]*\"|'[^']*')*)>")
A_HREF = re.compile(r"<a\b[^>]*?href=[\"']([^\"']+)[\"']", re.I)
SPAN_TAGS = ("div", "section", "aside", "ul", "ol", "li", "dl", "table", "article", "nav")


def _tag_spans(html):
    """태그 스택으로 (start, end, tag, attrs) 구간 목록을 만든다. 중첩 태그 정확 처리."""
    spans, stack = [], []
    for m in TAG_OPEN.finditer(html):
        closing, tag, attrs = m.group(1) == "/", m.group(2).lower(), m.group(3)
        if tag in VOID_TAGS or attrs.rstrip().endswith("/"):
            continue
        if not closing:
            stack.append((tag, m.start(), attrs))
            continue
        for i in range(len(stack) - 1, -1, -1):
            if stack[i][0] == tag:
                _, st, at = stack.pop(i)
                del stack[i + 1:]
                spans.append((st, m.end(), tag, at))
                break
    return spans


def _apply_removals(html, spans):
    """겹치는 제거 구간은 바깥 것만 남기고 잘라낸다."""
    if not spans:
        return html
    spans = sorted(spans)
    merged, last_end = [], -1
    for s, e in spans:
        if s >= last_end:
            merged.append((s, e))
            last_end = e
    out, prev = [], 0
    for s, e in merged:
        out.append(html[prev:s])
        prev = e
    out.append(html[prev:])
    return "".join(out)


def prune_noise_blocks(html, page_url=""):
    """추천기사·많이본기사 유입을 페이지 단계에서 원천 제거한다."""
    if not html:
        return html
    spans = _tag_spans(html)
    page_path = urllib.parse.urlsplit(page_url).path.rstrip("/") if page_url else ""
    kill = []
    for st, en, tag, attrs in spans:
        if tag not in SPAN_TAGS:
            continue
        if NOISE_CONTAINER.search(attrs):                      # 규칙 A
            kill.append((st, en))
            continue
        chunk = html[st:en]
        if len(chunk) > 60000:
            continue
        hrefs = A_HREF.findall(chunk)
        if len(hrefs) < 3:                                     # 규칙 B
            continue
        others = 0
        for h in hrefs:
            try:
                hp = urllib.parse.urlsplit(urllib.parse.urljoin(page_url or "http://x/", H.unescape(h))).path.rstrip("/")
            except Exception:
                continue
            if page_path and hp == page_path:
                continue
            if re.search(r"/(?:article|arti|news|view|read)", hp):
                others += 1
        if others < 3:
            continue
        txt = re.sub(r"<[^>]+>", " ", chunk)
        if nospace(txt) <= 200:
            kill.append((st, en))
    return _apply_removals(html, kill)


def decode_page(url):
    raw = fetch(url, 25)
    for enc in ("utf-8", "euc-kr", "cp949"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", "replace")


def jsonld_body(d):
    for m in re.finditer(r'"articleBody"\s*:\s*"((?:[^"\\]|\\.)*)"', d):
        try:
            txt = json.loads('"' + m.group(1) + '"')
            if nospace(txt) > 300:
                return txt
        except Exception:
            continue
    return None


GENERIC_MARKER = re.compile(
    r"article[-_]?(?:body|txt|text|view|content)|art_body|news[-_]?body|news_body_area|"
    r"news-view|plain_txt|txt_article|ab_paragraph|story[-_]?body", re.I)
MARKERS = {  # 신문사별 본문 컨테이너(id/class) 패턴 — 없으면 GENERIC_MARKER
    "chosun.com": re.compile(r"article-body|article_body", re.I),
    "hani.co.kr": re.compile(r"article-text|article_text", re.I),
    "joongang.co.kr": re.compile(r"article_body", re.I),  # v6.3: 실본문 컨테이너(범용 마커가 넓은 래퍼를 잡는 사고 예방)
    "khan.co.kr": re.compile(r"content_text", re.I),  # v6.3: 본문 컨테이너(5개 분절 — 첫 컨테이너 미달 시 P폴백으로 전문 복원)
    "donga.com": re.compile(r"article_txt", re.I),
    "munhwa.com": re.compile(r"news_body_area|articlebody", re.I),
    "mk.co.kr": re.compile(r"news_cnt_detail_wrap|art_body|plain_txt|txt_article", re.I),  # v6.2: 마크업 개편 반영(itemprop 본문 컨테이너)
    "hankyung.com": re.compile(r"news-view|article-body", re.I),
    "segye.com": re.compile(r"article_body|articlebody", re.I),
    "imaeil.com": re.compile(r"articlebody", re.I),  # v6.3: #articlebody(실본문)만 — 바깥 article_view 래퍼에는 특집·하단 위젯이 함께 포함됨
}

SKIP_TAGS = {"script", "style", "noscript", "figure", "figcaption", "aside", "nav", "button",
             "iframe", "ins", "form", "header", "footer", "select", "svg"}
VOID_TAGS = {"br", "img", "hr", "input", "meta", "link", "source", "area", "base", "col",
             "embed", "param", "track", "wbr"}
BLOCK_TAGS = {"p", "div", "li", "tr", "section", "article", "blockquote",
              "h1", "h2", "h3", "h4", "h5", "h6"}
BAD_ATTR = re.compile(
    r"(?:^|[-_\s])(?:ad|ads|adv|advert|advertisement|banner|share|sns|print|font|fontsize|related|"
    r"reporter|byline|copyright|btn|button|comment|reply|recommend|subscribe|toolbar|social|"
    r"promo|popular|ranking|taboola|dable|newsletter)(?:$|[-_\s\d])", re.I)


SKIP_ATTR_EXTRA = {   # v6: 추천·관련기사 카드가 본문 컨테이너 안에 섞여 들어오는 도메인
    "kmib.co.kr": re.compile(r"(?:^|[-_\s])(?:card|card_body|card_img|tit|num)(?:$|[-_\s])", re.I),
    "asiae.co.kr": re.compile(r"(?:^|[-_\s])(?:card|tit|num|relate|recomm)(?:$|[-_\s])", re.I),
}


class BodyGrabber(HTMLParser):
    """marker 에 맞는 첫 요소의 하위 텍스트만 모은다 (중첩 태그 깊이 추적, 광고·버튼류는 건너뜀)."""

    def __init__(self, marker, extra=None):
        super().__init__(convert_charrefs=True)
        self.marker = marker
        self.extra = extra
        self.capturing = False
        self.done = False
        self.depth = 0
        self.skip = 0
        self.buf = []

    @staticmethod
    def _attr_text(attrs):
        d = dict(attrs)
        return f'{d.get("id") or ""} {d.get("class") or ""} {d.get("itemprop") or ""}'

    def handle_starttag(self, tag, attrs):
        if self.done:
            return
        a = self._attr_text(attrs)
        if not self.capturing:
            if tag not in VOID_TAGS and self.marker.search(a):
                self.capturing, self.depth, self.skip = True, 1, 0
            return
        if tag in VOID_TAGS:
            if tag == "br" and not self.skip:
                self.buf.append("\n")
            return
        self.depth += 1
        if self.skip:
            self.skip += 1
            return
        if tag in SKIP_TAGS or BAD_ATTR.search(a) or (self.extra and self.extra.search(a)):
            self.skip = 1
            return
        if tag in BLOCK_TAGS:
            self.buf.append("\n")

    def handle_endtag(self, tag):
        if not self.capturing or tag in VOID_TAGS:
            return
        if self.skip:
            self.skip -= 1
        elif tag in BLOCK_TAGS:
            self.buf.append("\n")
        self.depth -= 1
        if self.depth <= 0:
            self.capturing, self.done = False, True

    def handle_data(self, data):
        if self.capturing and not self.skip:
            self.buf.append(data)


NOISE = re.compile(
    r"(www\.|https?://|ⓒ|©|Copyright|무단\s*전재|재배포|저작권|이메일|@[\w.-]+\.|"
    r"주소\s*:|전화\s*:|팩스\s*:|등록번호|등록일자|발행인|편집인|사업자|통신판매|대표자명|\$\{|"
    r"구독\s*후\s*열람|회원이\s*되어|회원에게만|"
    r"입력\s*\d{4}|수정\s*\d{4}|\d{4}[.\-/]\d{1,2}[.\-/]\d{1,2}\s+\d{1,2}:\d{2}|구독하기|제보하기)", re.I)
UI_WORDS = re.compile(
    r"광고|인쇄|프린트|스크랩|글자\s*크기|글씨\s*크기|가\s*가|공유하기|공유|페이스북|트위터|엑스|카카오톡|"
    r"카카오스토리|네이버|링크\s*복사|URL\s*복사|주소\s*복사|저장하기|기사\s*저장|댓글|구독|관련\s*기사|"
    r"추천\s*기사|많이\s*본|뉴스레터|좋아요|본문\s*듣기|음성\s*듣기|번역|기사\s*목록|목록|닫기|더보기|"
    r"이전\s*기사|다음\s*기사|바로가기|메일|복사|보내기", re.I)
BYLINE = re.compile(r"((논설|선임|수석|전문|편집|객원)?위원|기자|특파원|주필|칼럼니스트|교수|대표)\s*$")
CAPTION = re.compile(r"^\s*[\[(]?\s*(사진|그래픽|일러스트|이미지|자료|영상)\s*[=:/)\]]")


# ─────────────────────────────────────────────────────────────
# 기사가 아닌 문구 제거 (v3)
#   ① 브랜드·홍보 문구   '구글에서 서울신문 먼저 보기', '에서 ○○ 팔로우',
#                        '엠에이이아이엘 비유에스…', '나만의 에이아이 비서', '텔레그램'
#   ② 섹션 라벨          '함께 보면 좋은 기사', '기사는 어떠셨나요?', '세줄 요약', '많이 본 기사'
#   ③ 머리기사 목록      '1 매경플러스 …', '[단독] 허은아 … 사표⋯', '국민연금 3개월간 202조 증발.'
#   ④ 날짜 머리글        '2026년 11월 28일 (토)'
#   판정 원칙: 서술형 문장(…다/요/까/죠)이 3문장 이상 이어지는 구간만 본문으로 인정.
#   → 머리기사·추천기사·캡션처럼 서술형으로 끝나지 않는 조각은 통째로 사라진다.
# ─────────────────────────────────────────────────────────────
LETTER_NAME = re.compile(
    r"^(?:에이|이|엘|비|씨|디|에프|지|에이치|아이|제이|케이|엠|엔|오|피|큐|알|에스|티|유|브이|더블유|"
    r"엑스|와이|제트|\s)+[.。]?$")
BRAND_NOISE = re.compile(
    r"(무단\s*전재|재배포\s*금지|저작권자|먼저\s*보기|에서\s*\S{0,12}\s*팔로우|"
    r"많이\s*본|인기\s*기사|추천\s*기사|관련\s*기사|주요\s*뉴스|헤드라인\s*뉴스|"
    r"함께\s*보(?:면|실)|볼만한\s*기사|기사는\s*어떠셨|기사를\s*추천|"
    r"매경플러스|엘아이브이이|엠블록레터|콘텐츠\s*에이치유비|매의\s*부리처럼|"
    r"쉽지만\s*얕지\s*않게|나만의\s*에이아이|월가에서\s*월급|실리콘밸리\s*현장|"
    r"이미지\s*(확대|크게)|원본\s*보기|세줄\s*요약|핵심\s*요약|카드뉴스|포토뉴스|"
    r"글자\s*크기|본문\s*듣기|기사\s*저장|스크랩하기|티오피\s*\d+|"
    r"^\s*(페이스북|트위터|엑스|카카오|유튜브|인스타\w*)\s*$)", re.I)
PROMO_SHORT = re.compile(r"(텔레그램|유튜브|뉴스레터|구독하기|구독\s*신청|팔로우|앱\s*설치|바로가기)")
HASHTAG = re.compile(r"(^|\s)#[^\s#]{2,}")
DATELINE = re.compile(r"^\d{4}년\s*\d{1,2}월\s*\d{1,2}일")
NUMBERED = re.compile(r"^[1-9]\d?[.)]\s")
BANNER = re.compile(r"^\s*[\[【(（]\s*(단독|속보|종합|포토|영상|그래픽|사설|기고|칼럼|인터뷰|특징주|표)\s*[\]】)）]")
ELLIPSIS = re.compile(r"(⋯|…|\.{3,}|·{3,})")
SENT_END = re.compile(r"(다|요|까|죠|네|냐|자|니|오|라|세|군|음|임)[.!?\"'”’)\]」』]*$")
PROSE_SEG = re.compile(r"[.!?\"'”’)\]」』]*$")


def is_news_noise(seg, fragments=True):
    """기사 본문이 아닌 조각인지 판정 (fragments=False 는 브랜드·홍보 문구만)"""
    t = seg.strip()
    if not t:
        return True
    if BRAND_NOISE.search(t) or HASHTAG.search(t) or DATELINE.match(t) or LETTER_NAME.match(t) or ADDR_TEL_NOISE.search(t):
        return True
    if re.fullmatch(r"[\s\d\W]*", t):
        return True
    n = nospace(t)
    if n <= 20 and PROMO_SHORT.search(t):
        return True
    if not fragments:
        return False
    if BANNER.match(t) or ELLIPSIS.search(t):
        return True                                  # '[단독] … 사표⋯' 머리기사
    if NUMBERED.match(t) and n <= 110:
        return True                                  # '1 매경플러스 …'
    if not SENT_END.search(t) and n <= 45:
        return True                                  # 머리기사 조각·메뉴 라벨
    if not SENT_END.search(t) and t.count(".") >= 1 and n <= 90:
        return True                                  # '…증발. 리밸런싱 유예 후폭풍.'
    return False


def _is_prose(seg):
    t = seg.strip()
    if is_news_noise(t):
        return False
    return nospace(t) >= 12 and bool(SENT_END.search(t))


def strip_news_noise(text, fragments=True):
    """본문이 아닌 줄·문장 제거. 140자 넘는 한 줄은 문장 단위로 쪼개 판정한다."""
    if not text:
        return text
    items = []
    for li, ln in enumerate(str(text).split("\n")):
        ln = ln.strip()
        if not ln:
            continue
        if len(ln) <= 140:
            items.append((li, ln))
        else:
            for part in re.split(r"(?<=[.!?])\s+", ln):
                part = part.strip()
                if part:
                    items.append((li, part))
    if not items:
        return ""

    keep = [not is_news_noise(seg, fragments) for _, seg in items]
    if fragments:
        # 서술형 문장이 3개 이상 이어진 구간만 본문으로 인정 (머리기사·추천기사 블록 배제)
        prose = [_is_prose(seg) for _, seg in items]
        chain, GAP = [], 3
        def flush(idx):
            if idx and sum(1 for i in idx if prose[i]) >= 3:
                for i in idx: keep[i] = prose[i]
            idx.clear()
        gap = 0
        for i, p in enumerate(prose):
            if p:
                chain.append(i); gap = 0
            elif chain:
                gap += 1
                if gap > GAP: flush(chain)
        flush(chain)

    out, seen = [], set()
    for idx, (li, seg) in enumerate(items):
        if not keep[idx]:
            continue
        key = re.sub(r"\s+", "", seg)[:60]
        if key in seen:
            continue
        seen.add(key)
        if out and out[-1][0] == li:
            out[-1][1] += " " + seg
        else:
            out.append([li, seg])
    return "\n".join(s for _, s in out).strip()


def clean_text(raw, html_mode=False):
    text = raw
    if html_mode:
        text = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", text, flags=re.S)
        text = re.sub(r"<br\s*/?>", "\n", text)
        text = re.sub(r"</(p|div)>", "\n", text)
        text = H.unescape(re.sub(r"<[^>]+>", "", text))
    lines = []
    for ln in (re.sub(r"[ \t\u00a0\u3000]+", " ", l).strip() for l in text.split("\n")):
        if not ln or len(ln) <= 1:
            continue
        if NOISE.search(ln):
            continue
        if ln.startswith(("▲", "▶", "※", "◆", "■", "→", "-", "☞", "▷", "◇")):
            continue
        if CAPTION.search(ln):
            continue
        if len(ln) <= 40:
            rest = UI_WORDS.sub("", ln)
            if len(re.sub(r"[\W\d_]", "", rest)) <= 2:          # 'UI 단어'만으로 된 줄
                continue
            if len(ln) <= 25 and BYLINE.search(ln) and not re.search(r"[.!?다]$", ln):
                continue                                        # '홍길동 논설위원' 류
        if re.fullmatch(r"[\s\d\W]*", ln):
            continue
        lines.append(ln)
    return strip_news_noise("\n".join(lines).strip())


# ─────────────────────────────────────────────────────────────
# v6.4 띄어쓰기 검사·교정 — 조사 분리·문장부호 분리만 보수적으로 결합
#   (고유명사 '이 대통령', 나이 '만 14살' 오탐 방지: 이/가/은/는 은
#    '다'로 끝나는 용언 뒤에만 결합)
# ─────────────────────────────────────────────────────────────
STRONG_JOSA = ("에서는","에서도","에게서","으로는","으로","로서","로써","이라는","라는",
               "이라","라고","에는","에도","에게","에서","만큼","처럼","보다","마다",
               "조차","밖에","까지","부터","대로","을","를","에","의","과","와","도")
JOSA_RE = re.compile(r"([가-힣A-Za-z0-9]+) (" + "|".join(STRONG_JOSA) + r")(?=[ ,.!?…]|$)")
DA_JOSA_RE = re.compile(r"([가-힣]{2,}다) (은|는|이|가|도|만)(?=[ ,.!?…]|$)")
PUNCT_RE = re.compile(r"([가-힣]) ([,.!?])")

def fix_spacing(text):
    """띄어쓰기 오류 교정. (교정 텍스트, 교정 횟수) 반환 — 글자수(공백제외) 불변."""
    if not text:
        return text, 0
    n0 = nospace(text)
    cnt = [0]
    def _rep(m):
        cnt[0] += 1
        return m.group(1) + m.group(2)
    out = JOSA_RE.sub(_rep, text)
    out = DA_JOSA_RE.sub(_rep, out)
    out = PUNCT_RE.sub(_rep, out)
    assert nospace(out) == n0, "띄어쓰기 교정이 글자수를 바꿨습니다"
    return out, cnt[0]


def extract_text(url, base_domain):
    try:
        if not re.search(rf"https?://(www\.)?([a-z0-9-]+\.)*{re.escape(base_domain)}(/|$)", url):
            return None
        _pu = urllib.parse.urlsplit(url)  # v6.3: 경로·쿼리 모두에 숫자가 없으면 목록 페이지 — 수집 차단
        if not re.search(r"\d", _pu.path + "?" + _pu.query):
            return None
            return None
        d = decode_page(url)
        d = prune_noise_blocks(d, url)          # v6.1 추천기사 모듈 원천 제거
        jb = jsonld_body(d)
        if jb:
            txt = clean_text(jb, html_mode=bool(re.search(r"</?(p|br|div|span)\b", jb)))
            if nospace(txt) > 300:
                return txt
        extra = SKIP_ATTR_EXTRA.get(base_domain)
        for mk in (MARKERS.get(base_domain), GENERIC_MARKER):
            if not mk:
                continue
            g = BodyGrabber(mk, extra)
            try:
                g.feed(d)
                g.close()
            except Exception:
                pass
            txt = clean_text("".join(g.buf))
            if nospace(txt) > 300:
                return txt
        paras = [p for p in re.findall(r"<p[^>]*>(.*?)</p>", d, re.S)
                 if len(re.sub(r"<[^>]+>|\s", "", p)) > 12]
        if paras:
            txt = clean_text("\n".join(paras), html_mode=True)
            if nospace(txt) > 300:
                return txt
        return None
    except Exception:
        return None


# ─────────────────────────────────────────────────────────────
# 길이 맞춤: 600 ≤ 공백제외 글자수 < 1,100 (초과분은 문장 단위로 자동발췌)
# ─────────────────────────────────────────────────────────────
SENT_SPLIT = re.compile(r"(?<=[.!?])\s+|(?<=[.!?][\"”’'」)])\s+")


def fit_length(text):
    """returns (본문, 발췌여부). 600자 미만이면 (None, False)."""
    total = nospace(text)
    if total < MIN_CHARS:
        return None, False
    if total < MAX_EXCL:
        return text, False
    out, used, stopped = [], 0, False
    for para in text.split("\n"):
        cur = []
        for s in SENT_SPLIT.split(para):
            n = nospace(s)
            if used + n > EXCERPT_CAP:
                stopped = True
                break
            cur.append(s)
            used += n
        if cur:
            out.append(" ".join(cur))
        if stopped:
            break
    res = "\n".join(out).strip()
    return (res, True) if MIN_CHARS <= nospace(res) < MAX_EXCL else (None, False)


def is_short(c):
    """600~699자 밴드(짧은 사설) 여부 — 10편 중 약 4편(40%) 우선 확보 대상."""
    return MIN_CHARS <= c["chars"] < SHORT_MAX


# ─────────────────────────────────────────────────────────────
# 중복(과거) / 주제 중복(당일) 판정
# ─────────────────────────────────────────────────────────────
TRACK_PARAMS = ("fbclid", "gclid", "ref", "from", "cmpid")


def norm_url(u):
    p = urllib.parse.urlsplit(u)
    host = p.netloc.lower()
    host = host[4:] if host.startswith("www.") else host
    q = sorted((k, v) for k, v in urllib.parse.parse_qsl(p.query)
               if not k.lower().startswith("utm_") and k.lower() not in TRACK_PARAMS)
    return host + p.path.rstrip("/") + ("?" + urllib.parse.urlencode(q) if q else "")


def title_key(t):
    return re.sub(r"[^0-9a-z가-힣]", "", clean_title(t).lower())


def body_key(text):
    return re.sub(r"[^0-9a-z가-힣]", "", (text or "").lower())[:60]


def _pick_items(j):
    """과거 JSON의 여러 형식을 모두 지원: v4/v5 dict(picked), 구버전 list(한글 키), 'text' 키 변형."""
    if isinstance(j, dict):
        items = j.get("picked") or j.get("articles") or []
    elif isinstance(j, list):
        items = j
    else:
        items = []
    for p in items:
        if not isinstance(p, dict):
            continue
        yield (p.get("url") or p.get("원문 URL") or "",
               p.get("title") or p.get("제목") or "",
               p.get("body") or p.get("text") or p.get("본문") or "")


def _scan_broken(raw):
    """JSON이 깨진 파일은 정규식으로 URL/제목/본문만 건져낸다."""
    for m in re.finditer(r'"(?:url|원문 URL)"\s*:\s*"([^"]+)"', raw):
        yield m.group(1), "", ""
    for m in re.finditer(r'"(?:title|제목)"\s*:\s*"((?:[^"\\]|\\.)*)"', raw):
        yield "", m.group(1), ""
    for m in re.finditer(r'"(?:body|text|본문)"\s*:\s*"((?:[^"\\]|\\.)*)"', raw):
        try:
            yield "", "", json.loads('"' + m.group(1) + '"')
        except Exception:
            continue


def load_history():
    urls, titles, bodies = set(), set(), set()
    today_file = f"{TODAY.strftime('%Y-%m-%d')}.json"
    for f in glob(os.path.join(DATA_DIR, "*.json")):
        if os.path.basename(f) == today_file:      # 같은 날 재실행 시 덮어쓰기 허용
            continue
        try:
            with open(f, encoding="utf-8") as fh:
                raw = fh.read()
        except Exception:
            continue
        try:
            entries = list(_pick_items(json.loads(raw)))
        except Exception as e:
            print(f"  [history warn {os.path.basename(f)}: JSON 형식 오류 → 부분 복구] {e}", file=sys.stderr)
            entries = list(_scan_broken(raw))
        for url, title, body in entries:
            if url:
                urls.add(norm_url(url))
            if title:
                titles.add(title_key(title))
            if body:
                bodies.add(body_key(body))
    return {"urls": urls, "titles": titles, "bodies": bodies}


JOSA = re.compile(r"(으로써|으로서|에서는|에게는|이라는|이라고|으로|에서|에게|까지|부터|처럼|보다|마저|조차|"
                  r"라는|라고|이다|은|는|이|가|을|를|의|에|도|로|과|와|만|들)$")
STOP = set("그리고 하지만 그러나 이번 최근 지난 대한 위해 통해 따라 이후 이런 이는 있는 있다 한다 했다 하는 "
           "것이 것은 우리 정부 국민 사회 한국 대통령 때문 경우 가운데 대해 관련 지금 현재 올해 내년 "
           "필요 문제 상황 사실 결과 위한 같은 모든 다른 여러 어떤 이미 아직 오히려 특히 또한".split())


def tokens(text):
    out = []
    for w in re.findall(r"[가-힣]{2,}", text or ""):
        w2 = JOSA.sub("", w) if len(w) > 2 else w
        if len(w2) >= 2 and w2 not in STOP:
            out.append(w2)
    return out


def topic_profile(title, body):
    return set(tokens(title)), {w for w, _ in Counter(tokens(body)).most_common(25)}


def same_topic(a, b):
    """제목 핵심어 3개 이상 공유 / 제목 Jaccard ≥ .34 / 본문 상위 키워드 Jaccard ≥ .13 이면 같은 주제.

    v9: 본문 키워드 기준 0.30 → 0.13 하향.
    실측(12-05~12-07 30쌍): 같은 주제인 쌍은 0.111~0.220 구간에 분포하는데
    '암호체계(한겨레) ↔ 양자내성암호(머니투데이)' 쌍이 jk 0.190이라 0.30에서는 통과해
    같은 날 두 펄이 들어갔음. 0.13이면 이 쌍을 잡고, 다른 주제 최상위 쌍(0.087 이하)은 놓친다.
    """
    ta, ka = a
    tb, kb = b
    jt = len(ta & tb) / max(1, len(ta | tb))
    jk = len(ka & kb) / max(1, len(ka | kb))
    return len(ta & tb) >= 3 or jt >= 0.34 or jk >= 0.13


# ─────────────────────────────────────────────────────────────
def collect_outlet(name, domain, hist, min_chars=MIN_CHARS, allow_excerpt=True):
    cands = []
    for c in bing_items(domain):
        if len(cands) >= PER_OUTLET_TRY:
            break
        if norm_url(c["url"]) in hist["urls"] or title_key(c["title"]) in hist["titles"]:
            continue
        if not pub_ok(c.get("pub")):
            continue
        txt = extract_text(c["url"], domain)
        txt, _sp_n = fix_spacing(txt) if txt else (txt, 0)   # v6.4 띄어쓰기 검사·교정
        if not txt:
            continue
        txt = polish_pipeline(txt)
        orig = nospace(txt)
        if orig < min_chars:
            continue
        if orig >= MAX_EXCL:
            if not allow_excerpt:
                continue
            fitted, excerpted = fit_length(txt)
        else:
            fitted, excerpted = txt, False
        if not fitted or body_key(fitted) in hist["bodies"]:
            continue
        # v10 하드 게이트: 정제·발췌를 모두 거친 뒤에도 보일러플레이트 표지가 남아 있으면
        # 오염된 본문을 사이트에 올리지 않고 이 후보를 버린다(원천 차단 최후 방어선).
        if BOILER_SENT.search(fitted):
            print(f"   ! 보일러플레이트 잔존 — 후보 제외 [{name}] {clean_title(c['title'])[:34]}")
            continue
        ctitle = clean_title(c["title"])
        cands.append({
            "outlet": name, "url": c["url"], "pub": c["pub"],
            "title_full": with_outlet(name, c["title"]),
            "text": fitted, "chars": nospace(fitted), "orig_chars": orig,
            "excerpted": excerpted, "profile": topic_profile(ctitle, fitted),
            "political": is_political(ctitle),          # v8: 정치 사설 표시 → 최후 보충으로 이연
        })
        time.sleep(0.5)
    cands.sort(key=lambda x: (x["excerpted"], abs(x["chars"] - TARGET_CHARS)))   # 발췌 없는 것 우선
    return cands


def main():
    print(f"=== 소담 사설 수집 v6 {TODAY.strftime('%Y-%m-%d %H:%M')} KST ===")
    hist = load_history()
    print(f"과거 수집분: URL {len(hist['urls'])}건 / 제목 {len(hist['titles'])}건")

    # ── 같은 날 재실행(보충) 지원 — 오늘 이미 모은 사설은 유지하고 '부족분'만 더 모은다 ──
    out_path = os.path.join(DATA_DIR, f"{TODAY.strftime('%Y-%m-%d')}.json")
    existing = []
    if os.path.exists(out_path):
        try:
            existing = list(json.load(open(out_path, encoding="utf-8")).get("picked") or [])
        except Exception:
            existing = []
        for p in existing:                    # 오늘 이미 뽑힌 사설과 겹치지 않도록 이력에 추가
            if p.get("url"): hist["urls"].add(norm_url(p["url"]))
            if p.get("title"): hist["titles"].add(title_key(p["title"]))
            if p.get("body"): hist["bodies"].add(body_key(p["body"]))
    if len(existing) >= PICK:
        print(f"오늘 사설 {len(existing)}편 이미 확보 — 보충 불필요")
        return
    need = PICK - len(existing)
    if existing:
        print(f"오늘 사설 {len(existing)}편 확보 → 부족분 {need}편 보충")
    existing_profiles = []
    for p in existing:
        try: existing_profiles.append(topic_profile(clean_title(p.get("title") or ""), p.get("body") or ""))
        except Exception: pass

    chosen = []

    def dup_topic(c):
        return any(same_topic(c["profile"], pr) for pr in existing_profiles + [x["profile"] for x in chosen])

    order = list(OUTLETS.items())
    random.Random(TODAY.strftime("%Y%m%d")).shuffle(order)      # 신문사 순서 편향 제거

    short_need = min(SHORT_TARGET, need)    # v9: 600~699자 쿼터 — 이번에 채울 편수만큼
    deferred, topic_skipped = [], 0
    for name, domain in order:
        if len(chosen) >= need:
            break
        fallback = None
        for c in collect_outlet(name, domain, hist):
            if dup_topic(c):
                topic_skipped += 1
                continue
            if c.get("political"):              # v8: 정치 사설은 일단 이연 — 비정치 후보가 모자랄 때만 사용
                deferred.append(c)
                continue
            if short_need > 0 and is_short(c):  # v9: 짧은 사설 쿼터가 남아 있으면 우선 채움
                chosen.append(c)
                short_need -= 1
                fallback = None
                break
            if fallback is None:
                fallback = c
        if fallback is not None and len(chosen) < need:
            chosen.append(fallback)
        time.sleep(1.0)

    # v8 정치 사설 보충 — 비정치 후보로 부족분을 채우지 못했을 때만 (가장 후순위)
    pol_used = 0
    for c in deferred:
        if len(chosen) >= need:
            break
        if any(x["outlet"] == c["outlet"] for x in chosen):
            continue
        if dup_topic(c):
            continue
        chosen.append(c)
        pol_used += 1

    # 미달 시 완화 조건으로 보충 (동일주제 금지 · 과거 중복 금지 · 1,100자 미만 유지)
    def relaxed_fill(ignore_topic=False):
        """v6: 신문사 1편 룰 유지(이미 뽑힌 신문사는 건너뜀) · 분량 하한 600자 유지 ·"""
        nonlocal short_need
        added = 0
        for name, domain in order:
            if len(chosen) >= need:
                break
            if any(x["outlet"] == name for x in chosen):      # ★ 중복 신문사 차단 (v5 버그)
                continue
            for c in collect_outlet(name, domain, hist, min_chars=MIN_CHARS, allow_excerpt=False):
                if not ignore_topic and dup_topic(c):
                    continue
                c["relaxed"] = True
                chosen.append(c)
                if short_need > 0 and is_short(c):
                    short_need -= 1
                added += 1
                break
            time.sleep(1.0)
        return added

    if len(chosen) < need:
        relaxed_fill()                        # 1차: 미사용 신문사로 보충
    if len(chosen) < need:
        relaxed_fill(ignore_topic=True)       # 2차: 동일 주제 허용 (신문사·분량 기준 유지)

    chosen.sort(key=lambda x: x["chars"])                       # 길이 오름차순
    os.makedirs(DATA_DIR, exist_ok=True)
    picked = []
    for p in chosen:
        n = p["chars"]
        picked.append({
            "no": 0,
            "date": TODAY.strftime("%Y-%m-%d"),
            "title": p["title_full"],
            "src": p["outlet"],
            "chars": n,
            "orig_chars": p["orig_chars"],
            "excerpted": p["excerpted"],
            "relaxed": bool(p.get("relaxed")),
            "lv": 1 if n <= 850 else (2 if n <= 1000 else 3),
            "pub": p["pub"],
            "url": p["url"],
            "body": p["text"],
        })
    # 오늘 기존 편 + 이번 보충 편을 합쳐 길이 오름차순 1~10번으로 정리
    all_picked = list(existing) + picked
    all_picked.sort(key=lambda x: x.get("chars") or 0)
    for i, p in enumerate(all_picked, 1):
        p["no"] = i
    out = {
        "date": TODAY.strftime("%Y-%m-%d"),
        "criteria": "600~1,099자(공백 제외) · 600~699자를 10편 중 약 4편(40%) 우선 확보 · 초과분은 문장 단위 자동발췌 · "
                    "과거 수집분/동일 주제/동일 신문사 제외 · "
                    "정치 주제 사설은 가장 후순위(비정치 후보로 미달 시에만 보충) · "
                    "미달분은 완화 조건(동일주제X·과거중복X·1,100자 미만)으로 보충 · 길이 오름차순 1~10번",
        "collected_at": TODAY.isoformat(timespec="seconds"),
        "count": len(all_picked),
        "incomplete": len(all_picked) < PICK,
        "picked": all_picked,
        "summary": [{"no": p["no"], "outlet": p["src"], "title": p["title"], "chars": p["chars"],
                     "excerpted": p["excerpted"], "url": p["url"]} for p in all_picked],
    }
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)

    for p in all_picked:
        tag = f' (발췌, 원문 {p["orig_chars"]}자)' if p.get("excerpted") else ""
        if p.get("relaxed"):
            tag += " (완화)"
        print(f'{p["no"]:>2}. [{p["src"]}] {p["chars"]}자{tag} | {p["title"][:60]}')
    print(f"\n최종 {len(all_picked)}편(기존 {len(existing)} + 보충 {len(picked)}) / 주제 중복으로 건너뜀 {topic_skipped}건 / 정치 사설 이연 후 사용 {pol_used}건")
    if len(all_picked) < PICK:
        print(f"⚠ 조건을 만족하는 사설이 {PICK}편에 못 미칩니다 ({len(all_picked)}편). 로그의 bing err를 확인하세요.",
              file=sys.stderr)
        sys.exit(1)          # 미달을 조용히 커밋하지 않는다 (GitHub Actions 실패로 표시)

if __name__ == "__main__":
    main()
