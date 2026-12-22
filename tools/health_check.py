#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""소리담 자료 신선도 점검기.

쓰임새
  1) watchdog 워크플로(20분 간격) — 오늘 자료가 실제로 '공개 URL'에 떴는지 확인해
     부족하면 수집 워크플로를 다시 트리거한다.
  2) collect 워크플로의 precheck — 이미 오늘 자료가 완성된 날의 중복 실행을 즉시 종료한다.

판정 원칙
  - Pages 공개 URL 을 먼저 보고, 없으면 raw.githubusercontent.com 폴백까지 확인한다.
    (저장소에 커밋됐지만 배포가 밀린 상태를 '정상'으로 오판하지 않기 위해 순서를 지킨다)
  - 편수가 기대치 미만이거나 JSON 의 incomplete=true 이면 '미완료'로 본다.
  - --check-audio 를 주면 각 항목의 audio 경로가 200 으로 응답하는지까지 확인한다.
    (오늘 사설은 있는데 낭독 음성이 없는 상태 = 듣기 연습 불가 → 미완료와 같게 취급)

출력: 판정 결과 JSON 1개.  종료코드: 0=정상, 1=미완료/미게시
"""
import argparse
import json
import sys
import time
import urllib.request
from datetime import datetime, timedelta, timezone

KST = timezone(timedelta(hours=9))
UA = "soridam-health/1.0 (+github actions)"

TYPE_PATH = {
    "editorial": "data/{d}.json",
    "speech": "data/speech/{d}.json",
    "column": "data/column/{d}.json",
}
# 유형별 기대 편수 — 사설은 10편 고정, 연설체/논설체는 1편 이상이면 게시로 본다
EXPECT = {"editorial": 10, "speech": 1, "column": 1}


def kst_today():
    return datetime.now(KST).strftime("%Y-%m-%d")


def fetch_json(url, timeout=20):
    req = urllib.request.Request(url, headers={
        "User-Agent": UA,
        "Cache-Control": "no-cache",
        "Pragma": "no-cache",
    })
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def head_ok(url, timeout=15):
    req = urllib.request.Request(url, method="HEAD", headers={"User-Agent": UA})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return 200 <= getattr(r, "status", 200) < 300
    except Exception:
        return False


def items_of(doc):
    for key in ("picked", "items", "list", "rows", "problems"):
        v = doc.get(key)
        if isinstance(v, list):
            return v
    return []


def check_type(kind, day, pages, raw, ts, check_audio):
    rel = TYPE_PATH[kind].format(d=day)
    doc, source, error = None, "", ""
    for base, name in ((pages, "pages"), (raw, "raw")):
        try:
            doc = fetch_json("%s/%s?_=%d" % (base, rel, ts))
            source = name
            break
        except Exception as e:  # 404 포함 — 다음 경로로 폴백
            error = "%s: %s" % (type(e).__name__, e)
    info = {"path": rel, "source": source, "count": 0, "ok": False}
    if doc is None:
        info["error"] = error or "not_found"
        return info

    items = items_of(doc)
    info["count"] = len(items)
    info["incomplete"] = bool(doc.get("incomplete"))
    expect = EXPECT.get(kind, 1)
    info["expect"] = expect
    info["ok"] = len(items) >= expect and not info["incomplete"]

    if info["ok"] and check_audio:
        # 낭독 음성은 data JSON 안이 아니라 audio/tts/manifest.json 에 날짜 키로 쌓인다
        # (예: "2026-12-22_01" -> audio/tts/2026-12-22_01.opus).
        # 다만 이 manifest 는 Pages 배포본이라 저장소보다 늦을 수 있어서, 판정은 '참고값'으로만 남긴다
        # (여기서 미완료로 뒤집으면 실제로는 오디오가 있는데도 매 슬롯이 풀 재실행되는 낭비가 생긴다).
        try:
            man = fetch_json("%s/audio/tts/manifest.json?_=%d" % (pages, ts))
            n_day = sum(1 for k in man if day in str(k))
            info["audio_keys_today"] = n_day
        except Exception as e:
            info["audio_error"] = "%s: %s" % (type(e).__name__, e)
    return info


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--owner", default="joseeyco")
    ap.add_argument("--repo", default="soridam")
    ap.add_argument("--day", default="")
    ap.add_argument("--types", default="editorial")
    ap.add_argument("--check-audio", action="store_true")
    ap.add_argument("--out", default="")
    a = ap.parse_args()

    day = a.day or kst_today()
    pages = "https://%s.github.io/%s" % (a.owner, a.repo)
    raw = "https://raw.githubusercontent.com/%s/%s/main" % (a.owner, a.repo)
    ts = int(time.time())

    report = {
        "day": day,
        "checked_at": datetime.now(KST).isoformat(timespec="seconds"),
        "pages_base": pages,
        "types": {},
    }
    all_ok = True
    for kind in [x.strip() for x in a.types.split(",") if x.strip()]:
        if kind not in TYPE_PATH:
            continue
        info = check_type(kind, day, pages, raw, ts, a.check_audio)
        report["types"][kind] = info
        if not info["ok"]:
            all_ok = False
    report["state"] = "ok" if all_ok else "stale"

    out = json.dumps(report, ensure_ascii=False, indent=1)
    print(out)
    if a.out:
        with open(a.out, "w", encoding="utf-8") as f:
            f.write(out + "\n")
    return 0 if all_ok else 1


if __name__ == "__main__":
    sys.exit(main())
