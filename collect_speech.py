# -*- coding: utf-8 -*-
"""연설체 수집기 v3 — 대통령실 연설문 자료실(president.go.kr/speeches)
변경: 2026-11 사이트 개편으로 /speeches 목록이 JS 렌더로 바뀌어 서버 HTML에 링크가 없고
      sitemap.xml 도 빈 응답(1바이트) → 후보 URL 0개로 매일 실패하던 문제 수정.
      Bing News RSS(정적 XML)에서 president.go.kr/speeches 링크를 먼저 모으고,
      실패 시 기존 목록/사이트맵 경로를 보조로 사용한다.
기준: 최신 대통령 연설 전문 · 700~1,090자(공백 제외) · 일 5편 · 과거 수집분 중복 금지"""
import os, re, json, sys, time, urllib.parse, html as H
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.chdir(os.path.dirname(os.path.abspath(__file__)))
import collect_editorials as ce

BASE = "https://www.president.go.kr/speeches"
OUTDIR = "data/speech"
PICK = 5
SPEECH_URL = re.compile(r"https?://www\.president\.go\.kr/speeches/[A-Za-z0-9]+")


def bing_speech_urls():
    """Bing News RSS 로 연설문 상세 URL 수집 (JS 렌더와 무관하게 동작)"""
    seen = []
    queries = ["연설문 site:president.go.kr", "축사 site:president.go.kr",
               "대통령 연설 site:president.go.kr", "담화문 site:president.go.kr"]
    for q in queries:
        u = "https://www.bing.com/news/search?q=" + urllib.parse.quote(q) + "&format=RSS&setLang=ko"
        try:
            d = ce.fetch(u, 25, tries=2).decode("utf-8", "replace")
        except Exception as e:
            print("  bing err:", e, file=sys.stderr)
            continue
        d = re.sub(r"<!\[CDATA\[(.*?)\]\]>", r"\1", d, flags=re.S)
        for it in re.findall(r"<item>(.*?)</item>", d, re.S):
            l = re.search(r"<link>(.*?)</link>", it, re.S)
            if not l:
                continue
            link = H.unescape(l.group(1)).strip()
            m = re.search(r"[?&]url=([^&]+)", link)
            url = urllib.parse.unquote(m.group(1)) if m else link
            if SPEECH_URL.match(url) and url not in seen:
                seen.append(url)
        if len(seen) >= 20:
            break
        time.sleep(0.4)
    return seen


def legacy_urls():
    """보조 경로: 목록 HTML · 사이트맵 (사이트가 다시 서버렌더로 돌아오면 여기서 잡힌다)"""
    seen = []
    for u, pat in ((BASE, r'href="(/speeches/[A-Za-z0-9]+)"'),
                   ("https://www.president.go.kr/sitemap.xml",
                    r"<loc>\s*(https://www\.president\.go\.kr/speeches/[A-Za-z0-9]+)\s*</loc>")):
        try:
            d = ce.fetch(u, 25, tries=2).decode("utf-8", "replace")
        except Exception as e:
            print("  legacy err:", e, file=sys.stderr)
            continue
        for m in re.finditer(pat, d):
            url = m.group(1)
            if url.startswith("/"):
                url = "https://www.president.go.kr" + url
            if url not in seen:
                seen.append(url)
    return seen


def candidate_urls():
    urls = bing_speech_urls()
    if len(urls) < PICK:
        for u in legacy_urls():
            if u not in urls:
                urls.append(u)
    return urls


def get_detail(url):
    d = ce.fetch(url, 30, tries=2).decode("utf-8", "replace")
    t = re.search(r"<title>(.*?)</title>", d, re.S)
    title = H.unescape(t.group(1)).strip() if t else ""
    title = re.sub(r"\s*[-|]\s*(대한민국 청와대|청와대|대한민국 대통령실|대통령실).*$", "", title).strip()
    title = re.sub(r"(\s*\|\s*(연설문|축사|담화문|모두발언|알립니다|뉴스룸|대통령|대한민국 청와대))+\s*$", "", title).strip()
    title = re.sub(r"^\d{1,2}/\d{1,2}(\([월화수목금토일]\))?\s*", "", title).strip()
    txt = re.sub(r"<script.*?</script>|<style.*?</style>", " ", d, flags=re.S | re.I)
    txt = H.unescape(re.sub(r"<[^>]+>", "\n", txt))
    raw = [p.strip() for p in txt.split("\n")
           if len(re.findall(r"[가-힣]", p)) >= 3 and not re.search(r"\s\|\s", p)]
    skip = re.compile(r"^(\d{1,2}/\d{1,2}(\([월화수목금토일]\))?\s.*|대통령\s*이재명|김혜경\s*여사|대통령의\s*말과\s*글|이재명\s*정부\s*비전|"
                      r"\d+대\s*국정과제|연설문|축사|담화문|모두발언|알립니다|뉴스룸|사실은\s*이렇습니다|"
                      r"사진으로\s*만나는|영상으로\s*만나는|순방\s*모아보기|국민과\s*함께|디지털\s*굿즈|"
                      r"내가\s*만드는|대통령과\s*함께한|생활\s*속\s*공감정책|국민제안|정보공개|대통령비서실|"
                      r"국가안보실|사전정보|대통령기록관|예산집행|저작권정책|전체메뉴|글자[·\s]*화면|화면\s*|"
                      r"본문|인쇄|공유|TOP|닫기|이전|다음|목록)\s*$")
    paras = [p for p in raw if not skip.match(p)]
    # 본문 시작점: 실제 문장(25자 이상)이 처음 나오는 곳 — 그 앞의 내비·메뉴 블록을 통째로 버린다
    start = next((k for k, p in enumerate(paras) if ce.nospace(p) >= 25), 0)
    paras = paras[start:]
    # 본문 뒤에 붙는 짧은 메뉴 라벨 제거 (인사말·호칭은 쉼표/서술형으로 끝나 남긴다)
    paras = [p for p in paras
             if ce.nospace(p) >= 25 or re.search(r"(다|요|까|,|\"|”|’)[.!?\"”’)]*$", p)]
    body = "\n".join(paras)
    return title, body


def prev_seen():
    import glob as g
    prev = set()
    for f in g.glob(OUTDIR + "/*.json"):
        try:
            j = json.load(open(f, encoding="utf-8"))
            for pp in j.get("picked", []):
                prev.add(pp.get("url", ""))
                prev.add(ce.title_key(pp.get("title", "")))
        except Exception:
            pass
    return prev


def main():
    os.makedirs(OUTDIR, exist_ok=True)
    prev = prev_seen()
    urls = candidate_urls()
    print(f"후보 URL {len(urls)}개", flush=True)
    today = ce.TODAY.strftime("%Y-%m-%d")
    picked = []
    for url in urls:
        if len(picked) >= PICK:
            break
        if url in prev:
            continue
        try:
            title, body = get_detail(url)
        except Exception as e:
            print("detail err:", e, file=sys.stderr)
            continue
        clean = ce.strip_news_noise(body, fragments=False)
        if ce.nospace(clean) < 700:
            print(f"짧음({ce.nospace(clean)}자): {url}")
            continue
        fitted, exc = ce.fit_length(clean)          # fit_length 는 (본문, 발췌여부) 반환
        if not fitted:
            print(f"발췌 실패: {url}")
            continue
        n = ce.nospace(fitted)
        title = title or fitted.split("\n")[0][:40]
        picked.append({
            "no": len(picked) + 1, "date": today,
            "title": f"[대통령실] {ce.clean_title(title)}",
            "src": "대통령실 연설문 자료실", "chars": n, "orig_chars": ce.nospace(clean),
            "excerpted": bool(exc), "relaxed": False,
            "lv": 1 if n <= 850 else (2 if n <= 1000 else 3),
            "pub": today, "url": url, "body": fitted, "type": "speech",
        })
        prev.add(url)
        prev.add(ce.title_key(title))
        print(f"speech OK ({len(picked)}/{PICK}): [{ce.clean_title(title)[:40]}] ({n}자) {url}", flush=True)
        time.sleep(0.4)
    if not picked:
        print("speech FAIL: 새 후보 없음", file=sys.stderr, flush=True)
        return 1
    out = {"date": today, "type": "speech",
           "criteria": "대통령실 연설문 자료실 · 최신 연설 전문 · 700~1,090자(공백 제외) · 일 5편 · 과거 수집분 중복 금지",
           "picked": picked}
    json.dump(out, open(f"{OUTDIR}/{today}.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(f"speech 저장: {OUTDIR}/{today}.json ({len(picked)}편)", flush=True)
    return 0


sys.exit(main())
