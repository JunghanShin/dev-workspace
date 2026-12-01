#!/bin/bash
# 재현 빌드 대조(아키텍처 기준 Q1): 플랫폼 C++ 를 서로 다른 두 폴더에 복사해 따로 빌드하고 실행 파일이 바이트까지 같은지 본다.
# 소스 경로는 -ffile-prefix-map 으로 지운다(확정 빌드도 같은 플래그를 쓰면 같은 소스 → 같은 실행 파일).
#   dev/repro-check.sh            (dev/check.sh 가 부른다)
set -uo pipefail
ROOT="$(cd "$(dirname "$(readlink -f "$0")")/.." && pwd)"
WORK="$(mktemp -d /tmp/repro-XXXXXX)"
trap 'rm -rf "$WORK"' EXIT
TARGETS=(gateway:gateway manager:process-manager monitor:sysmon)
for m in "$ROOT"/managers/*/CMakeLists.txt; do d="$(basename "$(dirname "$m")")"; TARGETS+=("managers/$d:$d-manager"); done
for i in 1 2; do
  mkdir -p "$WORK/src$i"
  tar -C "$ROOT" --exclude=./build --exclude=./.git -cf - . | tar -C "$WORK/src$i" -xf -
done
bad=0
for t in "${TARGETS[@]}"; do
  dir="${t%%:*}" exe="${t##*:}"
  for i in 1 2; do
    s="$WORK/src$i"; b="$WORK/b$i/${dir//\//_}"; mkdir -p "$WORK/b$i"
    if ! cmake -S "$s/$dir" -B "$b" -DCMAKE_BUILD_TYPE=Release -DBUILD_TESTING=OFF \
           -DCMAKE_CXX_FLAGS="-ffile-prefix-map=$s=." -DCMAKE_C_FLAGS="-ffile-prefix-map=$s=." >"$b.log" 2>&1 \
       || ! cmake --build "$b" -j"$(nproc)" >>"$b.log" 2>&1; then
      echo "$dir: build failed ($b.log)"; bad=1; continue 2
    fi
  done
  if cmp -s "$WORK/b1/${dir//\//_}/$exe" "$WORK/b2/${dir//\//_}/$exe"; then
    echo "$dir: same"
  else
    echo "$dir: DIFFERENT"; bad=1
  fi
done
exit $bad
