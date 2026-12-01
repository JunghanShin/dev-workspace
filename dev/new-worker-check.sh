#!/bin/bash
# 틀로 만든 새 워커도 기준을 지키는가(dev/check.sh 가 부름): 저장소를 임시 폴더에 복사 → dev/new-worker.sh 로 보통 워커·영상 워커를
# 하나씩 만들고 → 워크스페이스 검사(dev/test_workers.py) + 두 워커 빌드·ctest. 틀을 고치면 새 워커가 깨지는지 여기서 본다
set -uo pipefail
ROOT="$(cd "$(dirname "$(readlink -f "$0")")/.." && pwd)"
TMP="$(mktemp -d /tmp/new-worker-check-XXXXXX)"
trap 'rm -rf "$TMP"' EXIT
# 목록은 tar 하나가 받는다(xargs 로 나누면 tar 가 여러 묶음을 이어 쓰고 받는 쪽은 첫 묶음만 푼다 — 파일이 많으면 빠짐)
(cd "$ROOT" && git ls-files -co --exclude-standard -z | tar cf - --null -T - 2>/dev/null) | (cd "$TMP" && tar xf -)
cd "$TMP" || exit 1
git init -q && git add -A >/dev/null 2>&1  # 검사가 git ls-files 로 파일을 찾는다
ok=1
bash dev/new-worker.sh probe-plain >/dev/null || { echo "new-worker: plain failed"; ok=0; }
bash dev/new-worker.sh --video probe-video >/dev/null || { echo "new-worker: video failed"; ok=0; }
git add -A >/dev/null 2>&1
if out="$(python3 dev/test_workers.py 2>&1)"; then echo "new workers: test_workers OK"
else echo "$out" | grep -E "^FAIL|^ERROR|AssertionError" | head -15; ok=0; fi
for w in probe-plain probe-video; do
  if cmake -S "workers/$w" -B "$TMP/b-$w" -DCMAKE_BUILD_TYPE=Debug >"$TMP/$w.cmake.log" 2>&1 \
     && cmake --build "$TMP/b-$w" -j"$(nproc)" >"$TMP/$w.build.log" 2>&1; then
    if r="$(cd "$TMP/b-$w" && ctest --output-on-failure 2>&1)"; then echo "new worker $w: $(echo "$r" | grep 'tests passed')"
    else echo "$r" | tail -20; ok=0; fi
  else
    grep -m10 -iE "error" "$TMP/$w.cmake.log" "$TMP/$w.build.log"; ok=0
  fi
done
(( ok )) && echo "new-worker check: OK" || { echo "new-worker check: FAILED"; exit 1; }
