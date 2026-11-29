# -*- coding: utf-8 -*-
"""보도문 수집기 v1 — 청와대 서면 브리핑 / 보도자료 (정책브리핑 korea.kr 대통령실 목록)
목록·본문 모두 서버렌더(정적 HTML)라 JS 없이 동작한다.
기준: 최근 7일 · 700~1,090자(공백 제외) · 하루 최대 5편 · 과거 수집분 중복 금지
출력: data/briefing/YYYY-MM-DD.json  (게시판 헤더 [보도문])"""
import os, re, json, sys, time, glob as g
from datetime import timedelta
import html as H
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.chdir(os.path.dirname(os.path.abspath(__file__)))
import collect_editorials as ce

LIST = "https://www.korea.kr/news/presidentList.do"
DETAIL = "https://www.korea.kr/news/presidentView.do?newsId="
OUTDIR = "data/briefing"
PICK_PER_DAY = 5
DAYS_BACK = 7

DATE_RE = re.compile(r"<span>\s*(20\d{2})\.(\d{2})\.(\d{2})\s*</span>")
ITEM_RE = re.compile(r'href="(/(?:news|briefing)/presidentView\.do\?newsId=(\d+)[^"]*)"(.*?)</a>', re.S)


def list_items():
    """목록 HTML 을 newsId 단위 창(window)으로 잘라 제목·날짜·링크를 뽑는다 (중첩 태그 대응)"""
    d = ce.fetch(LIST, 30, tries=3).decode("utf-8", "replace")
    out, seen = [], set()
    for m in re.finditer(r"/presidentView\.do\?newsId=(\d+)", d):
        nid = m.group(1)
        if nid in seen:
            continue
        win = d[m.start(): m.start() + 2500]
        dm = DATE_RE.search(win)
        st = re.search(r"<strong[^>]*>(.*?)</strong>", win, re.S)
        if not (dm and st):
            continue
        title = H.unescape(re.sub(r"<[^>]+>", "", st.group(1))).strip()
        if len(title) < 8:
            continue
        seen.add(nid)
        out.append({"id": nid, "date": f"{dm.group(1)}-{dm.group(2)}-{dm.group(3)}",
                    "title": title, "url": f"https://www.korea.kr/news/presidentView.do?newsId={nid}"})
    return out


TAIL_SIG = re.compile(r"(?m)^(20\d{2}년\s*\d{1,2}월\s*\d{1,2}일)?\s*(청와대|대통령실)\s*\S{0,12}\s*\S{0,6}\s*$")
HEAD_NOISE = re.compile(
    r"^(이재명 대통령[이가은]?|대통령은|정부는|청와대는)?\s*(?:.{0,20}(?:서면 브리핑|브리핑|모두발언))?$")
DROP = re.compile(
    r"(저작권|무단\s*전재|재배포|ⓒ|©|이\s*페이지의\s*저작물|본\s*저작물|"
    r"정책브리핑|뉴스\s*레터|구독|카카오톡|페이스북|트위터|인쇄|글자\s*크기|"
    r"이미지\s*(확대|설명)|사진\s*=|자료\s*사진|연합뉴스|뉴시스)", re.I)


def detail_body(url):
    d = ce.fetch(url, 30, tries=3).decode("utf-8", "replace")
    d = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", d, flags=re.S | re.I)
    # 본문 영역 우선 추출, 없으면 전체
    m = re.search(r'<div[^>]*class="[^"]*(?:view_con|article|news_cnt|view_cont)[^"]*"[^>]*>(.*)', d, re.S)
    seg = m.group(1) if m else d
    txt = H.unescape(re.sub(r"<br\s*/?>|</(p|div|li|h[1-6])>", "\n", seg))
    txt = re.sub(r"<[^>]+>", " ", txt)
    lines = []
    for ln in txt.split("\n"):
        ln = re.sub(r"[ \t\u00a0]+", " ", ln).strip()
        if len(re.findall(r"[가-힣]", ln)) < 8:
            continue
        if DROP.search(ln) or TAIL_SIG.match(ln):
            continue
        if re.search(r"\s\|\s", ln) or len(ln) > 400:
            continue
        lines.append(ln)
    body = "\n".join(lines)
    return body


def already_have():
    seen = set()
    for f in g.glob(OUTDIR + "/*.json"):
        try:
            j = json.load(open(f, encoding="utf-8"))
            for p in j.get("picked", []):
                seen.add(p.get("url", ""))
                seen.add(ce.title_key(p.get("title", "")))
        except Exception:
            pass
    return seen


def main():
    os.makedirs(OUTDIR, exist_ok=True)
    items = list_items()
    print(f"목록 {len(items)}건", flush=True)
    keep_from = (ce.TODAY - timedelta(days=DAYS_BACK)).strftime("%Y-%m-%d")
    today = ce.TODAY.strftime("%Y-%m-%d")
    have = already_have()
    by_date = {}
    for it in items:
        if it["date"] < keep_from or it["date"] > today:
            continue
        if it["url"] in have or ce.title_key(it["title"]) in have:
            continue
        by_date.setdefault(it["date"], []).append(it)

    saved = 0
    for date in sorted(by_date):
        path = f"{OUTDIR}/{date}.json"
        prev = []
        if os.path.exists(path):
            prev = json.load(open(path, encoding="utf-8")).get("picked", [])
        picked = list(prev)
        for it in by_date[date]:
            if len(picked) >= PICK_PER_DAY:
                break
            try:
                body = detail_body(it["url"])
            except Exception as e:
                print(" detail err", it["url"], e, file=sys.stderr)
                continue
            clean = ce.strip_news_noise(body, fragments=False)
            if ce.nospace(clean) < 700:
                print(f" 짧음({ce.nospace(clean)}자): {it['title'][:34]}")
                continue
            fitted, exc = ce.fit_length(clean)
            if not fitted:
                continue
            n = ce.nospace(fitted)
            picked.append({
                "no": len(picked) + 1, "date": date, "hdr": "보도문",
                "title": ce.clean_title(it["title"]), "src": "청와대",
                "chars": n, "orig_chars": ce.nospace(clean), "excerpted": bool(exc),
                "relaxed": False, "lv": 1 if n <= 850 else (2 if n <= 1000 else 3),
                "pub": date, "url": it["url"], "body": fitted, "type": "briefing",
            })
            print(f" briefing OK {date} ({len(picked)}): [{n}자] {it['title'][:34]}", flush=True)
            time.sleep(0.3)
        if picked:
            json.dump({"date": date, "type": "briefing",
                       "criteria": "청와대 서면 브리핑·보도자료 · 700~1,090자(공백 제외) · 하루 최대 5편",
                       "picked": picked},
                      open(path, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
            saved += len(picked)
    print(f"briefing 저장 {saved}편", flush=True)
    return 0 if saved or by_date else 1


sys.exit(main())
