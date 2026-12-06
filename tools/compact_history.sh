#!/usr/bin/env bash
# 저장소 히스토리 압축 — 1년에 1회 권장
# audio/tts 누적분 때문에 .git 이 커지므로, 과거 커밋을 1개로 합쳐 용량을 되돌린다.
# ⚠️ 실행 전 반드시 백업: git clone --mirror https://github.com/<user>/<repo>.git backup.git
set -euo pipefail
cd "$(dirname "$0")/.."

echo "[1/4] 현재 .git 크기"; du -sh .git

BRANCH=$(git rev-parse --abbrev-ref HEAD)
echo "[2/4] 히스토리 압축 (branch: $BRANCH)"

# 과거 커밋을 지우고 현재 트리만 담은 새 커밋을 만든다
git checkout --orphan __squash_tmp
git add -A
git commit -q -m "히스토리 압축 $(date -u -d '+9 hours' +%Y-%m-%d) [skip ci]"
git branch -M __squash_tmp "$BRANCH"
git branch -D main 2>/dev/null || true

echo "[3/4] 불필요 객체 정리"
git reflog expire --expire=now --all
git gc --prune=now --aggressive

echo "[4/4] 완료"; du -sh .git
echo
echo "이제 강제 푸시하세요:"
echo "  git push origin $BRANCH --force"
echo
echo "※ Pages 는 다음 push 때 자동 재배포됩니다."
