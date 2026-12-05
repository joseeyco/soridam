# -*- coding: utf-8 -*-
"""연설체·논설체 수집기 v3 — 각 매일 5편
1순위: 배포 자료(data/extra_sources.json — 기출 지문+오디오) · 2순위: 인터넷 수집
출처(src)는 데이터에 기록하지 않고, 중복은 제목·URL·본문해시 3중 검사
기준: 속기 기출 스타일 · 최신 논설문 · 700~1,090자(공백 제외) · 일 5편 · 과거 수집분 중복 금지
논설체: 각 신문사의 [기고]/[칼럼]/[논설] (Bing News RSS) — 유형별 혼입 방지를 위해 연설체는 수집하지 않음"""
import os, re, json, sys, time, glob as g
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.chdir(os.path.dirname(os.path.abspath(__file__)))
import collect_editorials as ce
from email.utils import parsedate_to_datetime
from datetime import timedelta
import urllib.parse, html as H, hashlib

OUT={'speech':'data/speech','column':'data/column'}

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
            if not tfilter(title): continue
            link=H.unescape(l.group(1)).strip()
            m=re.search(r"[?&]url=([^&]+)", link); real=urllib.parse.unquote(m.group(1)) if m else link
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

def is_column(t): return bool(re.search(r"\[(기고|칼럼|논설|시론)\]|[【(](기고|칼럼|논설)", t)) or bool(re.search(r"(기고|칼럼|논설)\s*[·:]", t))
def is_speech(t): return bool(re.search(r"(연설|축사|석학|기자회견)[^가-힣]{0,6}전문|전문[^가-힣]{0,6}(연설|축사)", t))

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


# ── 배포 자료 1순위 수집 (기출 지문 + 오디오) ─────────────────
SRC_FILE = 'data/extra_sources.json'   # [{"kind":"speech|column","title":"...","body":"지문 원문","audio":"https://.../a.mp3","url":"","pub":""}]
def load_extra_sources():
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
        data=json.load(open(path,encoding='utf-8')) if os.path.exists(path) else {'date':today,'type':kind,'criteria':'배포 자료 1순위 · 인터넷 수집 2순위 · 일 5편 · 중복 금지','picked':[]}
        n=len(data['picked'])+1
        nch=ce.nospace(body)
        entry={'no':n,'date':today,'title':ce.clean_title(title),'chars':nch,'orig_chars':nch,
               'excerpted':False,'relaxed':False,'lv':1 if nch<=850 else (2 if nch<=1000 else 3),
               'pub':item.get('pub') or None,'bhash':body_hash(body),'body':body,'type':kind}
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

PICK = 5  # 하루 수집 편수

def pick_many(kind, queries, tfilter, count=PICK, min_chars=700):
    outdir=OUT[kind]; os.makedirs(outdir, exist_ok=True)
    prev=prev_seen(outdir)
    picked=[]
    for name,dom in ce.OUTLETS.items():
        if len(picked)>=count: break
        for c in bing_pool([q.format(d=dom) for q in queries], tfilter):
            if len(picked)>=count: break
            if ('u',ce.norm_url(c['url'])) in prev or ('t',ce.title_key(c['title'])) in prev: continue
            txt=ce.extract_text(c['url'], dom)
            if not txt: continue
            txt=ce.strip_annotations(txt)
            orig=ce.nospace(txt)
            if orig<min_chars: continue
            fitted,exc=(ce.fit_length(txt) if orig>=1090 else (txt,False))
            if not fitted: continue
            n=ce.nospace(fitted)
            entry={'no':len(picked)+1,'date':ce.TODAY.strftime('%Y-%m-%d'),'title':ce.clean_title(c['title']),
                   'chars':n,'orig_chars':orig,'excerpted':exc,'relaxed':False,'bhash':body_hash(fitted),
                   'lv':1 if n<=850 else (2 if n<=1000 else 3),'pub':c['pub'],'url':c['url'],'body':fitted,'type':kind}
            picked.append(entry)
            prev.add(('u',ce.norm_url(c['url']))); prev.add(('t',ce.title_key(c['title']))); prev.add(('h',body_hash(fitted)))
            print(f"{kind} OK ({len(picked)}/{count}): [{name}] {entry['title'][:44]} ({n}자)", flush=True)
            break  # 신문사당 1편 — 다양한 매체의 논설문이 고루 수집되도록
        time.sleep(0.6)
    if not picked:
        print(f"{kind} FAIL: 기준에 맞는 후보 없음", file=sys.stderr, flush=True)
        return 0
    today=ce.TODAY.strftime('%Y-%m-%d')
    out={'date':today,'type':kind,
         'criteria':'속기 기출 스타일 · 최신 논설문 · 700~1,090자(공백 제외) · 일 5편 · 과거 수집분 중복 금지',
         'picked':picked}
    json.dump(out, open(f"{outdir}/{today}.json",'w',encoding='utf-8'), ensure_ascii=False, indent=1)
    print(f"{kind} 저장: {outdir}/{today}.json ({len(picked)}편)", flush=True)
    return len(picked)

# 1순위 — 배포 자료(기출 지문·오디오)
n_priority = collect_priority()

def count_today(kind):
    p=f"{OUT[kind]}/{ce.TODAY.strftime('%Y-%m-%d')}.json"
    if not os.path.exists(p): return 0
    try: return len(json.load(open(p,encoding='utf-8')).get('picked',[]))
    except Exception: return 0

def remaining(kind):
    return max(0, PICK - count_today(kind))

# 2순위 — 인터넷 수집으로 부족분만 채움 (연설체·논설체 각 5편 유지)
need_c, need_s = remaining('column'), remaining('speech')
n_c = pick_many('column', ['"[기고]" site:{d}','"[칼럼]" site:{d}','"[논설]" site:{d}'], is_column, count=need_c) if need_c else count_today('column')
n_s = pick_many('speech', ['"연설" site:{d} 전문','"축사" site:{d} 전문','전문 site:{d} 연설','석학강연 site:{d}'], is_speech, count=need_s) if need_s else count_today('speech')
print(f"총 수집: 연설체 {n_s}편 · 논설체 {n_c}편 (배포자료 {n_priority}편 포함)", flush=True)
sys.exit(0 if (n_c>0 or n_s>0 or n_priority>0) else 1)
