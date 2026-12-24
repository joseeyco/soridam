# -*- coding: utf-8 -*-
"""연설체·논설체 수집기 v6 — 연설체 일 10편 · 사용자 지정 6단계 우선순위

연설문(연설체) 추출 기준 (2026-12-08 지정, 하루 10편):
  0순위 배포 자료     data/extra_sources.json (기출 지문+오디오) — 기존 1순위 유지
  1순위 당일 등록분   대통령자료실(president.go.kr/speeches)에서 당일(WRITE_DT 기준 KST) 올라온 연설문
  2순위 제외 이력     대통령자료실 최근 등록분 중 아직 수집되지 않은(과거에 제외됐던) 연설문
  3순위 당일 기사     당일(24시간 이내) 기사에 연설 전문이 실린 경우 — 연설 전문만 발췌
  4순위 역대 대통령   대통령기록관(pa.go.kr 연설기록)에서 김영삼·김대중·노무현·문재인을
                      날짜 로테이션으로 고르게 추출
  5순위 나머지 대통령 대통령기록관의 나머지 대통령 연설문 — 당일 주제 중복을 피해 최대한 다양하게
논설체: 하루 10편. 출처(src)도 데이터에 기록한다.
"""
import os, re, json, sys, time, glob as g
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.chdir(os.path.dirname(os.path.abspath(__file__)))
import collect_editorials as ce
from email.utils import parsedate_to_datetime
from datetime import timedelta
import urllib.parse, urllib.request, html as H, hashlib, ssl, random

OUT={'speech':'data/speech','column':'data/column'}
PICKS={'speech':10, 'column':10}  # 연설체·논설체 모두 하루 10편 고정 (10편 단위)

CRITERIA=('연설문 일 10편 · 우선순위: 대통령자료실 당일 등록분 → 대통령자료실 최근 미수집분 → '
          '당일 기사 연설 전문만 발췌 → 대통령기록관 김영삼·김대중·노무현·문재인 로테이션 → '
          '나머지 대통령(주제 다양화) · 인터넷 기사 700~1,090자(공백 제외), '
          '자료실·기록관 전문은 300자 이상 전문 수용 · 과거 수집분 중복 금지 · '
          '과거 연설문은 (a) 오늘과 월·일이 같은 연설문 우선 (b) 최근 연도·날짜 내림차순 (c) 당일 대통령 중복 최소')

def bing_pool(queries, tfilter, max_age_h=24*7):
    seen,out=set(),[]
    for q in queries:
        url=f"https://www.bing.com/news/search?q={urllib.parse.quote(q)}&format=RSS&setLang=ko"
        try: d=ce.fetch(url).decode('utf-8','replace')
        except Exception as e: print(f'  bing err: {e}', file=sys.stderr); continue
        d=re.sub(r"<!\[CDATA\[(.*?)\]\]>", r"\1", d, flags=re.S)
        for it in re.findall(r"<item>(.*?)</item>", d, re.S):
            t=re.search(r"<title>(.*?)</title>", it, re.S); l=re.search(r"<link>(.*?)</link>", it, re.S); pp=re.search(r"<pubDate>(.*?)</pubDate>", it, re.S)
            if not (t and l): continue
            title=H.unescape(t.group(1)).strip()
            link=H.unescape(l.group(1)).strip()
            m=re.search(r"[?&]url=([^&]+)", link); real=urllib.parse.unquote(m.group(1)) if m else link
            if not tfilter(title, real): continue
            if real in seen: continue
            pub=None
            if pp:
                try:
                    pub=parsedate_to_datetime(pp.group(1).strip())
                    if pub.tzinfo is None: pub=pub.replace(tzinfo=ce.timezone.utc)
                    pub=pub.astimezone(ce.KST)
                except Exception: pub=None
            if pub and ce.TODAY-pub>timedelta(hours=max_age_h): continue
            seen.add(real); out.append({'title':title,'url':real,'pub':pub.isoformat() if pub else None})
        if len(out)>=12: break
        time.sleep(0.5)
    return out

def is_column(t, url=""): return bool(re.search(r"\[(기고|칼럼|논설|시론)\]|[【(](기고|칼럼|논설)", t)) or bool(re.search(r"(기고|칼럼|논설)\s*[·:]", t))
def is_speech(t, url=""): return bool(re.search(r"(연설|축사|석학|기자회견)[^가-힣]{0,6}전문|전문[^가-힣]{0,6}(연설|축사)", t))
# 논설 2차(완화) 필터 — 괄호 없는 제목(기고·칼럼·논설·시론·오피니언) 또는 신문사 오피니언 섹션 URL 이면 논설로 본다.
# 신문사 사이트에서 직접 가져오는 논설은 제목 형식이 매체마다 달라( "[칼럼]" 이 없는 곳도 있음) 빠지기 쉬워서 2차 경로를 둔다.
COLUMN_URL_RE = re.compile(r"(/opinion|/column|/칼럼|/논설|/시론|/오피니언|/news/opinion|opinion\.)", re.I)
def is_column_relaxed(t, url=""):
    if is_column(t, url): return True
    if re.search(r"(기고|칼럼|논설|시론|오피니언)", t): return True
    return bool(COLUMN_URL_RE.search(url or ""))

# v5 축사 전문 발췌 — "무역의날 축사 전문" 유입 사고(2026-12-07) 대응
# 제목에 '축사 전문'이 붙은 글은 기자 보도(해라체·보도 동사) + 전문 부록(합쇼체) 구조일 수 있다.
# 보도 부분이 확인될 때만 실제 축사·연설 본문만 발췌하고, 정상 연설체는 원문 그대로 유지한다.
_HAP = re.compile(r"(습니다|합니다|입니다|합시다|십시오|바랍니다|전합니다)[.!?]*[\"”’'」)]*$")
_REPORT = re.compile(r"(밝혔다|말했다|강조했다|전했다|덧붙였다|설명했다|언급했다|밝히면서|수상했다|받았다|기념식에서는|축하한다)")
_MARKER = re.compile(r"^(아래는|이하(는)?).{0,30}(전문|축사|연설|발언)")
_SENT = re.compile(r"(?<=[.!?])\s+|(?<=[.!?][\"”’'」)])\s+")

def _hap_ratio(t):
    sents=[s.strip() for s in _SENT.split(t) if s.strip()]
    return (sum(1 for s in sents if _HAP.search(s))/len(sents)) if sents else 0.0

def speech_fulltext(body):
    """보도 기사에 덧붙은 축사·연설 전문이면 본문만 발췌. 그 외엔 (원문, 발췌여부) 반환."""
    paras=[p.strip() for p in str(body).split("\n") if p.strip()]
    if len(paras)<2: return str(body), False
    r=[_hap_ratio(p) for p in paras]
    for i in range(1,len(paras)):
        if r[i]>=0.5 and _hap_ratio("\n".join(paras[i:]))>=0.7:
            head="\n".join(paras[:i])
            if len(_REPORT.findall(head))>=2:      # 머리가 기자 보도일 때만 발췌
                tail=paras[i:]
                if _MARKER.match(tail[0]) and len(tail)>1:
                    tail=tail[1:]                  # '아래는 축사 전문' 안내줄 제거
                return "\n".join(tail), True
            return str(body), False
    return str(body), False

def body_hash(b):
    return hashlib.sha1(' '.join(str(b).split()).encode()).hexdigest()[:16]

def prev_seen(outdir):
    prev=set()
    for f in g.glob(outdir+'/*.json'):
        try:
            j=json.load(open(f,encoding='utf-8'))
            for pp in j.get('picked',[]):
                prev.add(('t',ce.title_key(pp.get('title',''))))
                prev.add(('u',ce.norm_url(pp.get('url','') or '')))
                prev.add(('h',pp.get('bhash') or ''))
        except Exception: pass
    return prev


# ── 배포 자료 0순위 수집 (기출 지문 + 오디오) ─────────────────
SRC_FILE = 'data/extra_sources.json'   # [{"kind":"speech|column","title":"...","body":"지문 원문","audio":"https://.../a.mp3","url":"","pub":""}]
def load_extra_sources():
    return []   # 필기 기출(배포자료) 폐지 — 연설체·논설체는 수집 자료만 사용
    if not os.path.exists(SRC_FILE): return []
    try:
        items=json.load(open(SRC_FILE,encoding='utf-8'))
        return items if isinstance(items,list) else []
    except Exception as e:
        print(f'  extra_sources 파싱 실패: {e}', file=sys.stderr); return []

def dl_file(url, path):
    try:
        req=urllib.request.Request(url, headers={'User-Agent':'Mozilla/5.0'})
        with urllib.request.urlopen(req, timeout=120) as r, open(path,'wb') as f:
            f.write(r.read())
        return True
    except Exception as e:
        print(f'  오디오 다운로드 실패: {e}', file=sys.stderr); return False

def collect_priority():
    """배포된 자료(기출·오디오)를 최우선 수집 — 추가된 편수 반환. 출처(src)는 기록하지 않는다."""
    added=0
    today=ce.TODAY.strftime('%Y-%m-%d')
    for item in load_extra_sources():
        kind=item.get('kind') if item.get('kind') in ('speech','column') else 'speech'
        body=str(item.get('body') or item.get('text') or '').strip()
        if not body: continue
        title=item.get('title') or '속기 기출 지문'
        prev=prev_seen(OUT[kind])
        if ('t',ce.title_key(title)) in prev or ('u',ce.norm_url(item.get('url','') or '')) in prev or ('h',body_hash(body)) in prev:
            continue   # 중복 — 수집하지 않음
        outdir=OUT[kind]; os.makedirs(outdir, exist_ok=True)
        path=f"{outdir}/{today}.json"
        data=json.load(open(path,encoding='utf-8')) if os.path.exists(path) else {'date':today,'type':kind,'criteria':CRITERIA,'picked':[]}
        n=len(data['picked'])+1
        nch=ce.nospace(body)
        entry={'no':n,'date':today,'title':ce.clean_title(title),'chars':nch,'orig_chars':nch,
               'excerpted':False,'relaxed':False,'lv':1 if nch<=850 else (2 if nch<=1000 else 3),
               'pub':item.get('pub') or today,'src':item.get('src') or '배포자료',
               'president':item.get('president') or None,'bhash':body_hash(body),'body':body,'type':kind}
        audio=item.get('audio')
        if audio:
            adir=f"audio/{'speech' if kind=='speech' else 'column'}"
            os.makedirs(adir, exist_ok=True)
            ext='.mp3' if '.mp3' in str(audio).lower() else '.wav'
            ap=f"{adir}/{today}_{n:02d}{ext}"
            if dl_file(audio, ap): entry['audio']=ap
        data['picked'].append(entry)
        json.dump(data, open(path,'w',encoding='utf-8'), ensure_ascii=False, indent=1)
        added+=1
        print(f"배포자료 OK: {kind} '{title[:40]}' ({nch}자){' + 오디오' if entry.get('audio') else ''}", flush=True)
    return added


# ── 1·2순위 — 대통령 자료실 (president.go.kr/speeches) ─────────
# 1순위: 당일(WRITE_DT KST) 등록분 → 2순위: 최근 등록분 중 아직 미수집(과거 제외) 내역.
# 과거 수집분과 중복되지 않는 목록 최신순 항목이 곧 '제외 이력' 후보다.
PRES_FORM={'pageNo':'1','pagePerCnt':'10','MENU_CD':'puvIc0NF','CONTENTS_CD':'vqNUjDNc',
           'pSiteNo':'2','pBoardSeq':'12','SHORT_URL':'speeches'}

def _president_body(d):
    """자료실 상세 페이지에서 연설 전문(div.txtArea) 추출 — <p> 단위 낭독체 줄바꿈 보존, 이미지 블록 제외."""
    out=[]
    for m in re.finditer(r'<div class="txtArea"[^>]*>(.*?)</div>', d, re.S):
        seg=m.group(1)
        if "<img" in seg: continue                     # 기념사진 등 이미지 블록 제외
        for p in re.findall(r"<p[^>]*>(.*?)</p>", seg, re.S):
            t=re.sub(r"<[^>]+>","",p).replace("&nbsp;"," ").strip()
            if t and not t.startswith("<"): out.append(t)
    return "\n".join(out)

def _open_today(outdir, kind):
    today=ce.TODAY.strftime('%Y-%m-%d')
    path=f"{outdir}/{today}.json"
    if os.path.exists(path):
        try: return path, json.load(open(path,encoding='utf-8'))
        except Exception as e:
            print(f'  오늘자 파일 파싱 실패, 새로 시작: {e}', file=sys.stderr)
    return path, {'date':today,'type':kind,'criteria':CRITERIA,'picked':[]}

def _day_profiles(data):
    """오늘 이미 뽑은 지문들의 주제 프로필 — 당일 주제 다양화 판정에 재사용."""
    profs=[]
    for p in data.get('picked',[]):
        try: profs.append(ce.topic_profile(p.get('title',''), p.get('body','')))
        except Exception: pass
    return profs

def collect_president(count):
    """대통령 자료실에서 연설·축사 전문 count 편 수집. 당일 등록분을 먼저 담는다. 추가 편수 반환."""
    outdir=OUT['speech']; os.makedirs(outdir, exist_ok=True)
    prev=prev_seen(outdir)
    path, data=_open_today(outdir, 'speech')
    today=ce.TODAY.strftime('%Y-%m-%d')
    params=urllib.parse.urlencode(PRES_FORM)
    try:
        d=ce.fetch(f"https://www.president.go.kr/ajaxf/frBoard/bbsViewGalleryList.do?{params}").decode("utf-8","replace")
        rows=json.loads(d).get("data",{}).get("list",[])
    except Exception as e:
        print(f"  대통령 자료실 조회 실패: {e}", file=sys.stderr); return 0
    # 1순위(당일 등록) 먼저 — 안정 정렬로 각 그룹 내 기존(최신순) 순서 유지
    rows.sort(key=lambda r: 0 if str(r.get("WRITE_DT") or "").startswith(today) else 1)
    added=0
    for row in rows:
        if added>=count: break
        cd=str(row.get("BBS_CD") or "").strip()
        subj=re.sub(r"\s+"," ",(row.get("SUBJECT") or "").strip())
        if not cd or not subj: continue
        url=f"https://www.president.go.kr/speeches/{cd}"     # 상세 페이지 경로 (목록의 CONTENTS는 ~460자 미리보기)
        if ('u',ce.norm_url(url)) in prev or ('t',ce.title_key(subj)) in prev: continue
        try:
            page_raw=ce.fetch(url).decode("utf-8","replace")
            txt=_president_body(page_raw)                 # 상세 페이지의 연설 전문
        except Exception as e:
            print(f"  자료실 상세 조회 실패({cd}): {e}", file=sys.stderr); txt=""
        if not txt:                                       # 상세 실패 시 목록 미리보기라도 사용
            txt=re.sub(r"<[^>]+>"," ",str(row.get("CONTENTS") or "")).strip()
            if not txt: continue
        txt,cut=speech_fulltext(txt)
        n=ce.nospace(txt)
        if n<300: continue          # 조각 방지 하한 — 짧은 축사 전문도 300자 이상일 때만
        entry={'no':len(data['picked'])+1,'date':today,'title':ce.clean_title(subj),'chars':n,'orig_chars':n,
               'excerpted':False,'relaxed':False,'bhash':body_hash(txt),
               'lv':1 if n<=850 else (2 if n<=1000 else 3),'pub':(str(row.get('WRITE_DT') or '')[:10] or today),
               'src':'대통령실','president':'이재명','url':url,'body':txt,'type':'speech'}
        data['picked'].append(entry)
        prev.add(('u',ce.norm_url(url))); prev.add(('t',ce.title_key(subj))); prev.add(('h',body_hash(txt)))
        json.dump(data, open(path,'w',encoding='utf-8'), ensure_ascii=False, indent=1)
        added+=1
        print(f"대통령자료실 OK ({added}/{count}): {entry['title'][:44]} ({n}자)", flush=True)
        time.sleep(0.5)
    return added


# ── 4·5순위 — 대통령기록관(pa.go.kr) 연설기록 (역대 대통령 전문 9,683건) ──
# 목록 API(mList.do)의 응답에 연설 전문(artcont)이 포함되므로 상세 페이지 방문 없이 수집된다.
PA_LIST='https://www.pa.go.kr/portal/research/speech/mList.do'
PA_VIEW='https://www.pa.go.kr/research/contents/speech/index.jsp?spMode=view&catid=c_pa02062&artid='
PA_MAIN=['김영삼','김대중','노무현','문재인']                                    # 4순위 — 고르게 추출
PA_OTHER=['박정희','전두환','노태우','이승만','최규하','이명박']        # 5순위 — 주제 다양화(박근혜 제외)
PA_EXCLUDE={'박근혜','윤석열'}                                        # 수집 금지 대통령

def _pa_fetch(url, data=None, timeout=30):
    """pa.go.kr 전용 fetch — 기존 ce.fetch 실패 시 SSL 검증 완화로 재시도(구형 인증서 대비)."""
    try:
        return ce.fetch(url, timeout)
    except Exception:
        pass
    ctx=ssl.create_default_context(); ctx.check_hostname=False; ctx.verify_mode=ssl.CERT_NONE
    last=None
    for i in range(3):
        try:
            req=urllib.request.Request(url, data=data, headers={"User-Agent":ce.UA, "Accept-Language":"ko-KR,ko;q=0.9"})
            with urllib.request.urlopen(req, timeout=timeout, context=ctx) as r:
                return r.read()
        except Exception as e:
            last=e; time.sleep(1.5*(i+1))
    raise last

def _pa_sort(recs, md):
    """사용자 지정 순위 — (a) 오늘과 월·일이 같은 연설문 먼저 (b) 최근 연도·날짜 내림차순.
    md=(월, 일)"""
    def key(r):
        m=re.match(r'(\d{4})(\d{2})(\d{2})', str(r.get('speechDate') or ''))
        y,mo,d=(int(m.group(1)),int(m.group(2)),int(m.group(3))) if m else (0,0,0)
        return (0 if (mo,d)==md else 1, -y, -mo, -d)
    return sorted(recs, key=key)

def _pa_pool(name, max_pages=12):
    """대통령 1명의 연설기록 수집.
    ★ 서버가 POST 바디와 pageNo 를 무시하므로 반드시 GET 쿼리스트링 + pageIndex 로 요청한다.
      (POST 로 보내면 필터가 무시되어 항상 이승만 1948년 자료만 돌아온다 — 2026-12-11 수정)
    목록은 오래된 순(p1=취임 초)이므로 최근 연설문을 얻으려면 마지막 페이지부터 거꾸로 훑는다."""
    def q(pg):
        return urllib.parse.urlencode({'spMode':'list','catid':'c_pa02062','pageIndex':str(pg),'damPst':name})
    first=json.loads(_pa_fetch(f"{PA_LIST}?{q(1)}").decode('utf-8','replace'))
    total=int((first.get('paginationInfo') or {}).get('totalPageCount') or 1) or 1
    rows=list(first.get('resultList',[]) or [])
    seen={r.get('artid') for r in rows}
    pg=total; got=1
    while got<max_pages and pg>1:
        try:
            jx=json.loads(_pa_fetch(f"{PA_LIST}?{q(pg)}").decode('utf-8','replace'))
        except Exception as e:
            print(f'  기록관 {pg}페이지 조회 실패({name}): {e}', file=sys.stderr); break
        for r in (jx.get('resultList') or []):
            if r.get('artid') in seen: continue
            seen.add(r.get('artid')); rows.append(r)
        got+=1; pg-=1
        time.sleep(0.25)
    return rows

def _pa_body(ac):
    """기록관 전문 정제: 태그 제거 → 한자 괄호·기호 정리 → 한자/영문 표기 통일(사설 수집기와 동일 기준)."""
    t=str(ac or '')
    t=re.sub(r'<br\s*/?>', '\n', t, flags=re.I)
    t=re.sub(r'<[^>]+>',' ',t)
    t=H.unescape(t)
    t=ce.strip_annotations(t)
    t=ce.normalize_text(t)
    lines=[re.sub(r'[ \t]{2,}',' ',l).strip() for l in t.split('\n')]
    return '\n'.join(l for l in lines if l).strip()

def collect_pa(count, presidents, enforce_topic=True):
    """대통령기록관 연설기록 수집. 날짜 로테이션으로 대통령을 골고루, (enforce_topic 시)
    오늘 이미 뽑은 지문과 주제가 겹치는 것은 건너뛴다. (추가 편수, 프로필) 반환."""
    added=0
    if count<=0: return added
    outdir=OUT['speech']; os.makedirs(outdir, exist_ok=True)
    prev=prev_seen(outdir)
    path, data=_open_today(outdir, 'speech')
    today=ce.TODAY.strftime('%Y-%m-%d')
    profiles=_day_profiles(data)

    offset=ce.TODAY.timetuple().tm_yday % len(presidents)   # 날짜 로테이션 — 요일마다 시작 대통령이 달라져 고르게
    order=presidents[offset:]+presidents[:offset]
    pools={}
    for name in order:
        try: pools[name]=_pa_pool(name)
        except Exception as e:
            print(f'  기록관 조회 실패({name}): {e}', file=sys.stderr); pools[name]=[]
        time.sleep(0.5)

    md=(ce.TODAY.month, ce.TODAY.day)                 # 오늘의 월·일 — 같은 날짜 연설문 우선
    for name in list(pools): pools[name]=_pa_sort(pools[name] or [], md)

    def fill(check_topic):
        nonlocal added
        progressed=True
        while added<count and progressed:
            progressed=False
            # 당일 아직 안 나온 대통령을 앞세운다 — 하루치 안에서 대통령이 겹치지 않게
            used={p.get('president') for p in data['picked'] if p.get('president')}
            names=[n for n in order if n not in used]+[n for n in order if n in used]
            for name in names:                      # 라운드 로빈 — 한 바퀴에 대통령별 1편씩
                if added>=count: break
                pool=pools.get(name) or []
                while pool:
                    rec=pool.pop(0)
                    subj=re.sub(r'\s+',' ',str(rec.get('artsubject') or '').strip())
                    ac=rec.get('artcont')
                    if name in PA_EXCLUDE: continue
                    if not subj or not ac: continue
                    if str(rec.get('catnm') or '') in ('연설음성','연설동영상'): continue   # 캡션이라 본문이 아님

                    url=PA_VIEW+str(rec.get('artid') or '').strip()
                    if ('u',ce.norm_url(url)) in prev or ('t',ce.title_key(subj)) in prev: continue
                    txt=_pa_body(ac)
                    n=ce.nospace(txt)
                    if n<300: continue              # 자료실과 동일 하한 — 전문 수용
                    prof=ce.topic_profile(ce.clean_title(subj), txt)
                    if check_topic and any(ce.same_topic(prof,p) for p in profiles): continue
                    sd=str(rec.get('speechDate') or '')
                    m=re.match(r'(\d{8})', sd)
                    pub=f'{m.group(1)[:4]}-{m.group(1)[4:6]}-{m.group(1)[6:8]}' if m else None
                    entry={'no':len(data['picked'])+1,'date':today,'title':ce.clean_title(subj),'chars':n,'orig_chars':n,
                           'excerpted':False,'relaxed':False,'bhash':body_hash(txt),
                           'lv':1 if n<=850 else (2 if n<=1000 else 3),'pub':pub or today,
                           'src':'대통령기록관','president':name,'url':url,'body':txt,'type':'speech'}
                    data['picked'].append(entry)
                    profiles.append(prof)
                    prev.add(('u',ce.norm_url(url))); prev.add(('t',ce.title_key(subj))); prev.add(('h',body_hash(txt)))
                    json.dump(data, open(path,'w',encoding='utf-8'), ensure_ascii=False, indent=1)
                    added+=1; progressed=True
                    print(f"기록관({name}) OK ({added}/{count}): {entry['title'][:40]} ({n}자)", flush=True)
                    break

    fill(enforce_topic)      # 1차 — 주제 다양화 유지
    if added<count and enforce_topic:
        fill(False)          # 2차 — 주제 중복 허용(과거 중복·짧은 전문 제외는 유지)
    return added


def collect_pa_extra(count):
    """10편 보장용 비상 수집 — 허용 대통령의 여러 페이지를 훑어 200자 이상 전문을 채운다."""
    if count<=0: return 0
    outdir=OUT['speech']; os.makedirs(outdir, exist_ok=True)
    prev=prev_seen(outdir); path,data=_open_today(outdir,'speech')
    today=ce.TODAY.strftime('%Y-%m-%d'); added=0
    used={p.get('president') for p in data['picked'] if p.get('president')}
    order=[n for n in PA_MAIN+PA_OTHER if n not in PA_EXCLUDE]
    order=[n for n in order if n not in used]+[n for n in order if n in used]
    for name in order:
        if added>=count: break
        for pg in range(1,6):
            if added>=count: break
            try:
                payload=urllib.parse.urlencode({'spMode':'list','catid':'c_pa02062','pageNo':str(pg),'damPst':name}).encode()
                recs=(json.loads(_pa_fetch(PA_LIST,data=payload).decode('utf-8','replace')).get('resultList') or [])
                recs=_pa_sort(recs,(ce.TODAY.month,ce.TODAY.day))
            except Exception as e:
                print(f'  기록관 비상조회 실패({name} p{pg}): {e}', file=sys.stderr); continue
            for rec in recs:
                if added>=count: break
                subj=re.sub(r'\s+',' ',str(rec.get('artsubject') or '').strip()); ac=rec.get('artcont')
                if not subj or not ac: continue
                url=PA_VIEW+str(rec.get('artid') or '').strip()
                if ('u',ce.norm_url(url)) in prev or ('t',ce.title_key(subj)) in prev: continue
                txt=_pa_body(ac); n=ce.nospace(txt)
                if n<200: continue
                sd=str(rec.get('speechDate') or ''); m=re.match(r'(\d{8})',sd)
                pub=f'{m.group(1)[:4]}-{m.group(1)[4:6]}-{m.group(1)[6:8]}' if m else today
                entry={'no':len(data['picked'])+1,'date':today,'title':ce.clean_title(subj),'chars':n,'orig_chars':n,
                       'excerpted':False,'relaxed':True,'bhash':body_hash(txt),
                       'lv':1 if n<=850 else (2 if n<=1000 else 3),'pub':pub,
                       'src':'대통령기록관','president':name,'url':url,'body':txt,'type':'speech'}
                data['picked'].append(entry)
                prev.add(('u',ce.norm_url(url))); prev.add(('t',ce.title_key(subj))); prev.add(('h',body_hash(txt)))
                json.dump(data, open(path,'w',encoding='utf-8'), ensure_ascii=False, indent=1)
                added+=1
                print(f"기록관 비상({name}) OK ({added}/{count}): {entry['title'][:40]} ({n}자)", flush=True)
    return added


# ── 3순위 — 인터넷 기사 속 연설 전문 (기존 로직 + 당일 제한 + 병합 저장) ──
def pick_many(kind, queries, tfilter, count, min_chars=700, max_age_h=24*7):
    outdir=OUT[kind]; os.makedirs(outdir, exist_ok=True)
    prev=prev_seen(outdir)
    path, data=_open_today(outdir, kind)
    picked=data['picked']                       # 당일 앞 단계(자료실·배포자료) 분과 병합
    start=len(picked)
    for name,dom in ce.OUTLETS.items():
        if len(picked)-start>=count: break
        for c in bing_pool([q.format(d=dom) for q in queries], tfilter, max_age_h=max_age_h):
            if len(picked)-start>=count: break
            if any(x in c['title'] for x in PA_EXCLUDE): continue
            if ('u',ce.norm_url(c['url'])) in prev or ('t',ce.title_key(c['title'])) in prev: continue
            txt=ce.extract_text(c['url'], dom)
            if not txt: continue
            txt=ce.strip_annotations(txt)
            cut=False
            if kind=='speech':
                txt,cut=speech_fulltext(txt)     # 보도+전문 부록이면 축사·연설 본문만 발췌
                # 짧은 축사 예외: 전문만 발췌한 것은 300자 이상이면 수용 (일반 후보는 기존 700자 하한 유지)
                if ce.nospace(txt) < (300 if cut else min_chars): continue
            orig=ce.nospace(txt)
            if orig<min_chars: continue
            fitted,exc=(ce.fit_length(txt) if orig>=1090 else (txt,False))
            if not fitted: continue
            n=ce.nospace(fitted)
            entry={'no':len(picked)+1,'date':ce.TODAY.strftime('%Y-%m-%d'),'title':ce.clean_title(c['title']),
                   'chars':n,'orig_chars':orig,'excerpted':exc,'relaxed':False,'bhash':body_hash(fitted),
                   'lv':1 if n<=850 else (2 if n<=1000 else 3),'pub':c['pub'] or ce.TODAY.strftime('%Y-%m-%d'),
                   'src':name,'url':c['url'],'body':fitted,'type':kind}
            picked.append(entry)
            prev.add(('u',ce.norm_url(c['url']))); prev.add(('t',ce.title_key(c['title']))); prev.add(('h',body_hash(fitted)))
            print(f"{kind} OK ({len(picked)-start}/{count}): [{name}] {entry['title'][:44]} ({n}자)", flush=True)
            break  # 신문사당 1편 — 다양한 매체의 논설문이 고루 수집되도록
        time.sleep(0.6)
    if len(picked)-start<=0:
        print(f"{kind} FAIL: 기준에 맞는 후보 없음", file=sys.stderr, flush=True)
        return 0
    data['criteria']=CRITERIA
    json.dump(data, open(path,'w',encoding='utf-8'), ensure_ascii=False, indent=1)
    print(f"{kind} 저장: {path} (오늘 총 {len(picked)}편)", flush=True)
    return len(picked)-start


def count_today(kind):
    p=f"{OUT[kind]}/{ce.TODAY.strftime('%Y-%m-%d')}.json"
    if not os.path.exists(p): return 0
    try: return len(json.load(open(p,encoding='utf-8')).get('picked',[]))
    except Exception: return 0

def remaining(kind):
    return max(0, PICKS[kind] - count_today(kind))


def main():
    # 0순위 — 배포 자료(기출 지문·오디오)
    n_priority = collect_priority()

    # 1·2순위 — 대통령자료실: 당일 등록분 우선, 이후 최근 등록분 중 미수집(제외 이력) 내역
    need_s = remaining('speech')
    n_pres = collect_president(need_s) if need_s else 0
    need_s = remaining('speech')

    # 3순위 — 당일(24시간 이내) 기사에 실린 연설 전문만 발췌
    n_s = 0
    if need_s:
        n_s = pick_many('speech', ['"연설" site:{d} 전문','"축사" site:{d} 전문','전문 site:{d} 연설','석학강연 site:{d}'],
                        is_speech, count=need_s, max_age_h=24)
    need_s = remaining('speech')

    # 4순위 — 과거 대통령 연설문: 김영삼·김대중·노무현·문재인 고르게(날짜 로테이션)
    n_pa4 = collect_pa(need_s, PA_MAIN, enforce_topic=True) if need_s else 0
    need_s = remaining('speech')

    # 5순위 — 나머지 대통령 연설문: 주제를 최대한 다양하게
    n_pa5 = collect_pa(need_s, PA_OTHER, enforce_topic=True) if need_s else 0
    need_s = remaining('speech')

    # 6순위 — 그래도 10편이 안 되면 허용 대통령의 추가 페이지에서 200자 이상 전문을 채운다
    n_extra = collect_pa_extra(need_s) if need_s else 0

    # 논설체 일 5편 — v6 우선순위 개편(f673a5b)에서 pick_many('column', ...) 호출이 유실되어
    # 2026-12-08부터 논설체가 수집되지 않았던 것 복원 (구버전 로직 그대로).
    need_c = remaining('column')
    n_c = count_today('column')
    if need_c:
        # 1차 — 제목에 [기고]·[칼럼]·[논설]·[시론] 이 붙은 신문사 논설
        n_c += pick_many('column', ['"[기고]" site:{d}','"[칼럼]" site:{d}','"[논설]" site:{d}','"[시론]" site:{d}'],
                         is_column, count=need_c)
        need_c = remaining('column')
    if need_c:
        # 2차 — 괄호 없는 제목·신문사 오피니언 섹션 URL 까지 허용, 분량 하한 600자
        n_c += pick_many('column', ['기고 site:{d}','칼럼 site:{d}','논설 site:{d}','시론 site:{d}','오피니언 site:{d}'],
                         is_column_relaxed, count=need_c, min_chars=600)

    print(f"총 수집: 연설문 {n_pres+n_s+n_pa4+n_pa5+n_extra}편(자료실 {n_pres} · 당일기사 {n_s} · 기록관(4인) {n_pa4} · 기록관(기타) {n_pa5} · 비상 {n_extra}) · "
          f"논설체 {n_c}편  {n_priority}편", flush=True)
    if n_c <= 0:
        # 논설체 미수집은 절대 조용히 넘어가지 않게 한다 — run을 실패로 표시해 즉시 드러나게 한다.
        print("::error::논설체 수집 실패 — 오늘자 논설체가 0편입니다. 로그의 'column FAIL' / 'bing err' 항목을 확인하세요.",
              file=sys.stderr, flush=True)
    # 2026-12-24: 연설체는 대통령 자료실·기록관 등록에 의존하므로 매일 10편이 보장되지 않는다.
    #   부족한 날은 run을 실패로 만들지 않고 그 날은 비워 둔다 — 사설·논설만이라도 항상 게시된다.
    #   논설체(신문사 수집)는 매일 반드시 있어야 한다는 가정이므로 0편일 때만 실패 처리를 유지한다.
    if remaining('speech')>0:
        print(f"::warning::연설체 {remaining('speech')}편 부족 — 오늘은 수집된 만큼만 게시하고 나머지는 비워 둡니다.", file=sys.stderr, flush=True)
    sys.exit(0 if n_c > 0 else 1)


if __name__ == '__main__':
    main()
