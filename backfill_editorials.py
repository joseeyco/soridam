# -*- coding: utf-8 -*-
"""backfill_editorials.py — 소담 사설 데이터 감사(audit) · 보수(repair) · 보충(fill) · 재번호(renumber)

collect_editorials_v6.py 의 정제 파이프라인을 그대로 재사용한다.

  감사        python3 backfill_editorials.py --audit
  감사(보고서) python3 backfill_editorials.py --audit --report qa/audit_before.md
  보수(모의)   python3 backfill_editorials.py --repair
  보수(적용)   python3 backfill_editorials.py --repair --apply
  보충        python3 backfill_editorials.py --fill --date 2026-12-01 [--apply]
  재번호      python3 backfill_editorials.py --renumber --apply
  자가검증     python3 backfill_editorials.py --selftest

감사 코드
  E01 편수 부족            E02 신문사 중복         E03 저장 자수 불일치
  E04 허용 분량 이탈        E05 제목 머리글 불일치   E06 URL 도메인 불일치
  E07 본문 꼬리 오염        E08 본문 앞머리 오염     E09 잔여 잡음
  E10 마지막 문장 미종결    E11 발행일 이상         E12 과거 중복(URL·제목)
  W01 괄호·따옴표 불균형    W02 문장 반복          W03 date 필드 불일치
  W04 길이 오름차순 깨짐(재번호 필요)

보수 원칙: 본문·chars·orig_chars·excerpted·lv 만 건드린다.
           제목·신문사·URL·발행일·선정 목록은 절대 바꾸지 않는다.
"""
import argparse, json, os, re, shutil, sys
from collections import Counter, defaultdict
from datetime import datetime, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import collect_editorials_v6 as ce

MIN_CHARS, MAX_EXCL, PICK = ce.MIN_CHARS, ce.MAX_EXCL, ce.PICK

JUNK = ("무단전재", "무단 전재", "재배포금지", "재배포 금지", "저작권자", "ⓒ", "Copyright",
        "▶", "☞", "&nbsp;", "&amp;", "글자크기", "로그인", "스크랩하기")
BLOCKING = ("E07", "E08", "E09", "E10")


# ───────────────────────────────────────────── 본문 검사
def body_problems(body):
    out = []
    b = (body or "").strip()
    if not b:
        return [("E07", "본문 없음")]
    m = list(re.finditer(r"[.!?\"'”’\)\]]", b))
    tail = b[m[-1].end():].strip() if m else b
    if ce.nospace(tail) > 12:
        out.append(("E07", f"문장 종결 뒤 잔여 {ce.nospace(tail)}자: {tail[:45]}"))
    sents = ce._sent_list(b)
    run = 0
    for s in reversed(sents):
        if ce.TERM.search(s):
            break
        run += 1
    if run >= 2:
        out.append(("E07", f"미종결 문장 {run}개 연속(추천기사 꼬리 의심): {sents[-1][:40]}"))
    if len(sents) >= 6:
        ha = sum(ce.nospace(s) for s in sents[:3]) / 3.0
        ta = sum(ce.nospace(s) for s in sents[-2:]) / 2.0
        if ta < ha * 0.55 and ta < 45:
            out.append(("E07", f"꼬리 문장 급감(앞 {ha:.0f}자 → 뒤 {ta:.0f}자)"))
    if sents and len(sents) > 2 and ce.nospace(sents[0]) <= 25 and not ce.TERM.search(sents[0]):
        out.append(("E08", f"앞머리 미종결 조각: {sents[0][:40]}"))
    for w in JUNK:
        if w in b:
            out.append(("E09", f"잔여 잡음 {w!r}"))
    if sents and not ce.TERM.search(sents[-1]):
        out.append(("E10", f"마지막 문장 미종결: ...{sents[-1][-25:]}"))
    for a, z, nm in (("(", ")", "괄호"), ("“", "”", "겹따옴표"), ("‘", "’", "홑따옴표")):
        if b.count(a) != b.count(z):
            out.append(("W01", f"{nm} 불균형 {b.count(a)}/{b.count(z)}"))
    rep = [s for s, c in Counter(sents).items() if c > 1 and ce.nospace(s) > 15]
    if rep:
        out.append(("W02", f"문장 반복: {rep[0][:35]}"))
    return out


def clean_enough(txt):
    hard = [x for x in body_problems(txt) if x[0] in BLOCKING]
    return (not hard), body_problems(txt)


# ───────────────────────────────────────────── 감사
def audit(data_dir, dates=None):
    files = sorted(f for f in __import__("glob").glob(os.path.join(data_dir, "*.json"))
                   if not os.path.basename(f).startswith("."))
    if dates:
        files = [f for f in files if os.path.basename(f)[:-5] in dates]
    issues, by_day, urls, titles = [], {}, Counter(), Counter()
    for f in files:
        day = os.path.basename(f)[:-5]
        try:
            d = json.load(open(f, encoding="utf-8"))
        except Exception as e:
            issues.append(("E00", day, None, f"JSON 파싱 실패: {e}"))
            continue
        picked = d.get("picked") or []
        by_day[day] = picked
        if d.get("date") != day:
            issues.append(("W03", day, None, f"date 필드 {d.get('date')} ≠ 파일명"))
        if len(picked) != PICK:
            issues.append(("E01", day, None, f"편수 {len(picked)}/{PICK}"))
        for s, c in Counter(p.get("src") for p in picked).items():
            if c > 1:
                issues.append(("E02", day, None, f"신문사 중복 {s} ×{c}"))
        for p in picked:
            no, b = p.get("no"), p.get("body") or ""
            n = ce.nospace(b)
            if n != p.get("chars"):
                issues.append(("E03", day, no, f"chars {p.get('chars')} ≠ 실측 {n}"))
            if not (MIN_CHARS <= n < MAX_EXCL):
                issues.append(("E04", day, no, f"분량 이탈 {n}자"))
            if not str(p.get("title", "")).startswith(f"[{p.get('src')}] "):
                issues.append(("E05", day, no, f"제목 머리글 불일치: {str(p.get('title'))[:28]}"))
            dom = ce.OUTLETS.get(p.get("src"))
            host = re.sub(r"^www\.", "", re.sub(r"^https?://", "", p.get("url") or "").split("/")[0])
            if dom and not (host == dom or host.endswith("." + dom)):
                issues.append(("E06", day, no, f"URL 도메인 {host} ≠ {dom}"))
            for code, msg in body_problems(b):
                issues.append((code, day, no, msg))
            pub = p.get("pub") or ""
            if not pub:
                issues.append(("E11", day, no, "발행일 없음"))
            elif pub[:10] > day:
                issues.append(("E11", day, no, f"발행일 {pub[:10]} > 수집일 {day}"))
            if p.get("url"):
                urls[ce.norm_url(p["url"])] += 1
            if p.get("title"):
                titles[ce.title_key(p["title"])] += 1
        ch = [p.get("chars") or 0 for p in picked]
        if ch != sorted(ch):
            issues.append(("W04", day, None, "길이 오름차순 아님"))
    for u, c in urls.items():
        if c > 1:
            issues.append(("E12", "전체", None, f"URL 중복 {c}회 {u[-40:]}"))
    for t, c in titles.items():
        if c > 1:
            issues.append(("E12", "전체", None, f"제목 중복 {c}회 {t[:35]}"))
    return issues, by_day


def report_md(issues, by_day, path):
    cnt = Counter(i[0] for i in issues)
    lines = ["# 사설 데이터 감사 보고서", "",
             f"- 생성: {datetime.now(ce.KST).strftime('%Y-%m-%d %H:%M:%S')} KST",
             f"- 대상: {len(by_day)}일 / {sum(len(v) for v in by_day.values())}편",
             f"- 총 지적: **{len(issues)}건** (E={sum(v for k, v in cnt.items() if k.startswith('E'))}, "
             f"W={sum(v for k, v in cnt.items() if k.startswith('W'))})", "",
             "| 코드 | 건수 |", "|---|---|"]
    for k, v in sorted(cnt.items()):
        lines.append(f"| {k} | {v} |")
    lines += ["", "## 상세", "", "| 코드 | 날짜 | 번호 | 내용 |", "|---|---|---|---|"]
    for code, day, no, msg in sorted(issues, key=lambda x: (x[1], x[2] or 0, x[0])):
        lines.append(f"| {code} | {day} | {no if no is not None else '-'} | {str(msg)[:110]} |")
    if path:
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        open(path, "w", encoding="utf-8").write("\n".join(lines) + "\n")
        print(f"보고서 저장: {path}")
    return lines


def print_summary(issues, by_day):
    cnt = Counter(i[0] for i in issues)
    err = sum(v for k, v in cnt.items() if k.startswith("E"))
    print(f"대상 {len(by_day)}일 / {sum(len(v) for v in by_day.values())}편 → 지적 {len(issues)}건 "
          f"(ERROR {err} / WARN {len(issues) - err})")
    print("코드별: " + ", ".join(f"{k}={v}" for k, v in sorted(cnt.items())))
    for code, day, no, msg in sorted(issues, key=lambda x: (x[1], x[2] or 0, x[0]))[:40]:
        print(f"  {code} {day} #{no if no is not None else '-':>3} {str(msg)[:90]}")
    if len(issues) > 40:
        print(f"  … 외 {len(issues) - 40}건 (보고서 참조)")
    return err


# ───────────────────────────────────────────── 보수
def repair(data_dir, apply=False, dates=None):
    issues, by_day = audit(data_dir, dates)
    targets = defaultdict(list)
    for code, day, no, msg in issues:
        if day in by_day and no is not None and code.startswith(("E0", "E1", "W0")):
            targets[(day, no)].append((code, msg))
    if not targets:
        print("보수 대상 없음")
        return 0
    backup = os.path.join(data_dir, ".backup_" + datetime.now(ce.KST).strftime("%Y%m%d_%H%M%S"))
    if apply:
        shutil.copytree(data_dir, backup)
        print(f"백업: {backup}")
    fixed = cant = 0
    for day, picked in by_day.items():
        changed = False
        for p in picked:
            key = (day, p.get("no"))
            if key not in targets:
                continue
            url, dom = p.get("url") or "", ce.OUTLETS.get(p.get("src"))
            cand, note = None, ""
            if url and dom:
                raw = ce.extract_text(url, dom)
                if raw:
                    full = ce.polish_pipeline(raw)
                    orig = ce.nospace(full)
                    if orig >= MAX_EXCL:
                        cand, ex = ce.fit_length(full)
                    else:
                        cand, ex = (full, False) if orig >= MIN_CHARS else (None, False)
                    if cand:
                        ok, _ = clean_enough(cand)
                        if ok and MIN_CHARS <= ce.nospace(cand) < MAX_EXCL:
                            note = "원문 재추출"
                        else:
                            cand = None
            if cand is None:                      # 원문 접근 실패 → 저장 본문 자체 정리
                fixed_txt = ce.polish_text(ce.trim_tail(ce.trim_head(p.get("body") or "")))
                ok, _ = clean_enough(fixed_txt)
                if ok and ce.nospace(fixed_txt) >= MIN_CHARS:
                    cand, ex, orig = fixed_txt, bool(p.get("excerpted")), max(p.get("orig_chars") or 0, ce.nospace(fixed_txt))
                    note = "저장 본문 정리"
            if not cand:
                cant += 1
                print(f"  ! {day} #{key[1]} 자동 보수 불가: {targets[key][0][1][:60]}")
                continue
            old = p.get("chars")
            p["body"] = cand
            p["chars"] = ce.nospace(cand)
            p["orig_chars"] = max(orig, p["chars"])
            p["excerpted"] = bool(ex)
            p["lv"] = 1 if p["chars"] <= 850 else (2 if p["chars"] <= 1000 else 3)
            changed = True
            fixed += 1
            print(f"  ✓ {day} #{key[1]} {old}자 → {p['chars']}자 [{note}] {p.get('src')}")
        if changed and apply:
            fp = os.path.join(data_dir, f"{day}.json")
            d = json.load(open(fp, encoding="utf-8"))
            for q in d["picked"]:
                q2 = next((x for x in picked if x.get("no") == q.get("no")), None)
                if q2:
                    q.update({k: q2[k] for k in ("body", "chars", "orig_chars", "excerpted", "lv")})
            d["summary"] = [{"no": q["no"], "outlet": q["src"], "title": q["title"], "chars": q["chars"],
                             "excerpted": q.get("excerpted"), "url": q.get("url")} for q in d["picked"]]
            json.dump(d, open(fp, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(f"보수 {fixed}건 / 불가 {cant}건 {'(적용됨)' if apply else '(모의 실행 — --apply 로 반영)'}")
    return 0 if cant == 0 else 1


# ───────────────────────────────────────────── 재번호
def renumber(data_dir, day, apply=False):
    fp = os.path.join(data_dir, f"{day}.json")
    d = json.load(open(fp, encoding="utf-8"))
    d["picked"].sort(key=lambda p: p.get("chars") or 0)
    for i, p in enumerate(d["picked"], 1):
        p["no"] = i
    d["summary"] = [{"no": p["no"], "outlet": p["src"], "title": p["title"], "chars": p["chars"],
                     "excerpted": p.get("excerpted"), "url": p.get("url")} for p in d["picked"]]
    d["count"], d["incomplete"] = len(d["picked"]), len(d["picked"]) < PICK
    if apply:
        json.dump(d, open(fp, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(f"{day}: 길이순 재번호 {len(d['picked'])}편 {'적용' if apply else '(모의)'}")


# ───────────────────────────────────────────── 보충
def fill(data_dir, day, apply=False, max_outlets=0):
    fp = os.path.join(data_dir, f"{day}.json")
    if not os.path.exists(fp):
        print(f"{day}.json 없음 — 신규 수집은 collect_editorials_v6.py 로 실행하세요")
        return 2
    d = json.load(open(fp, encoding="utf-8"))
    picked = d["picked"]
    need = PICK - len(picked)
    if need <= 0:
        print(f"{day}: 이미 {len(picked)}편 — 보충 불필요")
        return 0
    ref = datetime.fromisoformat(day + "T23:59:59+09:00")
    if ce.TODAY - ref > timedelta(hours=ce.MAX_AGE_H * 2):
        print(f"{day}: 보충 불가 — Bing News RSS 는 최근 48시간 기사만 제공합니다 "
              f"(수집일 기준 {int((ce.TODAY - ref).total_seconds() // 3600)}시간 경과)")
        return 3
    ce.DATA_DIR = data_dir
    hist = ce.load_history()
    used = {p.get("src") for p in picked}
    existing = [ce.topic_profile(ce.clean_title(p.get("title", "")), p.get("body", "")) for p in picked]
    add, tries = [], 0
    for name, domain in ce.OUTLETS.items():
        if len(add) >= need or (max_outlets and tries >= max_outlets):
            break
        if name in used:
            continue
        tries += 1
        for c in ce.collect_outlet(name, domain, hist):
            if any(ce.same_topic(c["profile"], x) for x in existing):
                continue
            ok, _ = clean_enough(c["text"])
            if not ok:
                continue
            c["relaxed"] = True
            add.append(c)
            break
    for c in add:
        n = ce.nospace(c["text"])
        picked.append({"no": 0, "date": day, "title": c["title_full"], "src": c["outlet"], "chars": n,
                       "orig_chars": c["orig_chars"], "excerpted": c["excerpted"], "relaxed": True,
                       "lv": 1 if n <= 850 else (2 if n <= 1000 else 3), "pub": c["pub"],
                       "url": c["url"], "body": c["text"]})
        print(f"  + [{c['outlet']}] {n}자 {c['title_full'][:55]}")
    print(f"{day}: {len(picked)}편 → {len(picked) + 0}편 (신규 {len(add)}편) {'적용' if apply else '(모의)'}")
    if apply and add:
        renumber(data_dir, day, apply=True)
    return 0 if len(add) >= need else 1


# ───────────────────────────────────────────── 자가검증
def selftest():
    ok = True
    prose = " ".join(
        f"{i}번째 문장은 꼬리 판정 기준을 흔들지 않도록 충분히 길게 작성된 서술형 문장으로서 본문의 도입부와 흐름을 담당하며 편집자의 논지를 한 단계 더 밀고 나가는 역할까지 맡는다."
        for i in range(1, 17))

    def check(name, cond):
        nonlocal ok
        print(("  PASS " if cond else "  FAIL ") + name)
        ok = ok and cond

    def _orig(day, no):
        fp = os.path.join(HERE, "data_orig_backup", day + ".json")
        if not os.path.exists(fp):
            return None
        for q in json.load(open(fp, encoding="utf-8"))["picked"]:
            if q.get("no") == no:
                return q.get("body") or ""
        return None

    b19 = _orig("2026-11-22", 19)      # 국민일보 — 추천기사 제목이 꼬리에 붙은 사례
    b46 = _orig("2026-11-26", 46)      # 아시아경제 — 추천기사 4건이 꼬리에 붙은 사례
    check("정상 본문은 그대로", ce.trim_tail(ce.polish_text(prose)) == ce.polish_text(prose))
    check("앞머리 조각 제거", ce.trim_head("세 결집은 법적 근거 대신 못한다\n" + prose).startswith("1번째"))
    if b19:
        t = ce.polish_text(ce.trim_tail(b19))
        check("실데이터 #19 꼬리(명품 스키복) 제거", "명품 스키복" not in t and ce.nospace(t) >= ce.MIN_CHARS)
        check("감사기가 #19 꼬리를 검출", any(c == "E07" for c, _ in body_problems(b19)))
    if b46:
        t2 = ce.polish_text(ce.trim_tail(b46))
        check("실데이터 #46 꼬리(줍줍) 제거", "줍줍" not in t2 and ce.nospace(t2) >= ce.MIN_CHARS)
        check("감사기가 #46 꼬리를 검출", any(c == "E07" for c, _ in body_problems(b46)))
    check("감사기가 정상 본문 통과", body_problems(ce.polish_text(prose)) == [])
    check("pub_ok: 미래 발행 차단", ce.pub_ok("2099-01-01T00:00:00+09:00") is False)
    check("pub_ok: 48시간 초과 차단", ce.pub_ok("2020-01-01T00:00:00+09:00") is False)
    check("정제 파이프라인 존재", callable(ce.polish_pipeline))
    print("자가검증 " + ("통과" if ok else "실패"))
    return 0 if ok else 1


# ───────────────────────────────────────────── main
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", default=os.path.join(HERE, "data"))
    ap.add_argument("--dates", default="", help="쉼표 구분 (예: 2026-11-21,2026-11-22)")
    ap.add_argument("--audit", action="store_true")
    ap.add_argument("--repair", action="store_true")
    ap.add_argument("--fill", action="store_true")
    ap.add_argument("--renumber", action="store_true")
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--date", default="")
    ap.add_argument("--max-outlets", type=int, default=0)
    ap.add_argument("--report", default="")
    a = ap.parse_args()
    dates = [x for x in a.dates.split(",") if x] or None
    if a.selftest:
        return selftest()
    if a.repair:
        rc = repair(a.data_dir, a.apply, dates)
        issues, by_day = audit(a.data_dir, dates)
        print_summary(issues, by_day)
        return rc
    if a.fill:
        day = a.date or ce.TODAY.strftime("%Y-%m-%d")
        return fill(a.data_dir, day, a.apply, a.max_outlets)
    if a.renumber:
        day = a.date or dates[0] if dates else ce.TODAY.strftime("%Y-%m-%d")
        renumber(a.data_dir, day, a.apply)
        issues, by_day = audit(a.data_dir, dates)
        return 0 if print_summary(issues, by_day) == 0 else 1
    issues, by_day = audit(a.data_dir, dates)
    report_md(issues, by_day, a.report)
    return 0 if print_summary(issues, by_day) == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
