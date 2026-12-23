#!/usr/bin/env bash
# 함수 실행 기록(dev/map) 11차 Python 판 — dev/build_product.py 의 안 지난 갈래를 지나게 한다.
# 리포는 그대로(읽기만): /src 를 임시 폴더로 git clone 하고, 그 사본에 시험 프로필(install/profiles/p11)·확정 실행 파일
# 자리(BUILD + /bin/true 사본)를 넣어 사본 안에서 커밋한 뒤 사본의 build_product.py 를 돌린다(사본 기록 DWMAP_COPIES=1).
# 이 컨테이너는 aarch64 라 --local 없이도 '이 보드에서 컴파일'(Runner local)이다. 컴파일할 Python 앱(APPS)은 비어 있어
# 컴파일 스크립트는 심볼 제거(strip)만 한다 — Nuitka 자리에는 가짜 실행 파일을 둔다(받기 단계 건너뜀).
#   docker exec -u tester -e DWMAP_MODE=func -e DWMAP_TRACE=/out/trace11p <컨테이너> bash /src/dev/map/linux/round11_py.sh /out/round11_py.log
set -u
LOG=${1:-/out/round11_py.log}
: > "$LOG"
say() { echo "$*" | tee -a "$LOG"; }
[[ ${DWMAP_MODE:-} == func ]] && source /src/dev/map/linux/func_env.sh
umask 077
T=$(mktemp -d /tmp/r11py-XXXXXX)
export HOME=$T/home WORKSPACE_RELEASE_KEY=$T/home/key.pem
mkdir -p "$HOME"
R=$T/ws
git clone -q /src "$R" || { say "clone failed"; exit 1; }
cd "$R"
git config user.name dwmap; git config user.email dwmap@invalid
# 확정 실행 파일 자리: 플랫폼(manager·gateway·monitor·managers/*) — 소스 확정 커밋은 아래 커밋 뒤 HEAD 로 쓴다
bins() {
  echo "manager/bin process-manager"; echo "gateway/bin gateway"; echo "monitor/bin sysmon"
  for m in managers/*/CMakeLists.txt; do n=$(basename "$(dirname "$m")"); echo "managers/$n/bin $n-manager"; done
}
mkdir -p install/profiles/p11
echo '{"name": "p11", "workers": {}, "ui": false, "login": false, "power_mode": "keep"}' > install/profiles/p11/product.json
# 워커가 든 제품(저장소의 replay 확정본, 소스가 확정 뒤 바뀌었으므로 --allow-dirty) — 컴파일 단계가 워커 실행 파일도 심볼 제거
mkdir -p install/profiles/p11w
echo '{"name": "p11w", "workers": {"replay": {}}, "ui": false, "login": true}' > install/profiles/p11w/product.json
echo '{"name": "p11bad", "workers": {}, "ports": {"rest": 70000}}' > install/profiles/p11bad/product.json 2>/dev/null || {
  mkdir -p install/profiles/p11bad; echo '{"name": "p11bad", "workers": {}, "ports": {"rest": 70000}}' > install/profiles/p11bad/product.json; }
mkdir -p install/profiles/p11nobin
echo '{"name": "p11nobin", "workers": {}}' > install/profiles/p11nobin/product.json
mkdir -p install/profiles/p11broken; echo '{not json' > install/profiles/p11broken/product.json
# 선택 부품을 쓰는 워커(replay 가 media 를 든다고) → 묶기 단계가 부품 파일을 git ls-files 로 모음
python3 - <<'PY'
import json
p = "workers/replay/workspace/worker-types.json"
d = json.load(open(p))
for v in d.values():
    if isinstance(v, dict):
        v["needs"] = sorted(set(v.get("needs", [])) | {"media"})
json.dump(d, open(p, "w"), indent=2)
PY
# io 사본이 원본과 다름(같은 큰 판, 원본이 더 새것 → 알림만): 시험 test_copies_match_original 의 비교 줄
python3 - <<'PY'
import json
p = "workers/_template/io/uses/example.json"
d = json.load(open(p))
d["version"] = "1.2"
d["_dwmap"] = "older copy"
json.dump(d, open(p, "w"), indent=2)
PY
git add -A install/profiles workers && git commit -qm "dwmap: test profiles" || say "commit 1 failed"
SRC=$(git rev-parse HEAD)
while read -r d n; do
  mkdir -p "$d"; cp /bin/true "$d/$n"; printf 'source_commit: %s\n' "$SRC" > "$d/BUILD"
done < <(bins)
git add -A -f manager/bin gateway/bin monitor/bin managers/*/bin && git commit -qm "dwmap: release placeholders" || say "commit 2 failed"
# 가짜 Nuitka(받기 단계 건너뜀)
mkdir -p "$HOME/.cache/workspace-product/nuitka-deps/bin"
printf '#!/bin/sh\nexit 0\n' > "$HOME/.cache/workspace-product/nuitka-deps/bin/nuitka"; chmod +x "$HOME/.cache/workspace-product/nuitka-deps/bin/nuitka"
OUT=$T/dist; mkdir -p "$OUT"
bp() { python3 dev/build_product.py "$@" --out "$OUT" > "$T/bp.out" 2>&1; echo $?; }
say "profiles: $(python3 dev/build_product.py --profiles | cut -c1-160)"
say "no profile: rc=$(bp nosuch11) $(grep -o '##ERROR.*' $T/bp.out | cut -c1-120)"
say "bad ports: rc=$(bp p11bad) $(grep -o '##ERROR.*' $T/bp.out | cut -c1-120)"
say "bad epoch: rc=$(SOURCE_DATE_EPOCH=bad bp p11) $(grep -o '##ERROR.*' $T/bp.out | cut -c1-120)"
# 워커 없는 제품: 컴파일 단계가 묶음의 workers/ 를 읽다 넘어짐(결함 후보 28)
say "local build, no workers: rc=$(SOURCE_DATE_EPOCH=1766448000 bp p11) $(grep -o 'build-product: .*' $T/bp.out | cut -c1-140)"
say "local build: rc=$(SOURCE_DATE_EPOCH=1766448000 bp p11w --allow-dirty) $(grep -o '##RESULT.*' $T/bp.out | cut -c1-140) $(grep -c '##PROGRESS' $T/bp.out) progress"
grep -v '^+ \|##' $T/bp.out | tail -3 | sed 's/^/  /' | tee -a "$LOG"
# 점검 실패(replay 소스가 확정 뒤 바뀜, --allow-dirty 없음) → 빌드가 점검 글을 모아 오류로
say "checks fail in build: rc=$(bp p11w) $(grep -o '##ERROR.*' $T/bp.out | cut -c1-120)"
# io 사본 비교 시험(사본에서)
say "copies test: $(python3 dev/test_workers.py IoDefinitions.test_copies_match_original 2>&1 | tail -1)"
# 취약점 검사: 망 없이 가짜 OSV 답으로 장부 대조까지
say "vuln fake: $(python3 /src/dev/map/linux/vuln_fake.py "$R" 2>&1 | tail -2 | tr '\n' ' ')"
# 확정 실행 파일 하나가 빠짐(BUILD 는 있음) → 묶기 단계의 오류
mv manager/bin/process-manager $T/pm.keep
say "missing binary: rc=$(bp p11 --allow-dirty) $(grep -o '##ERROR.*' $T/bp.out | cut -c1-120)"
mv $T/pm.keep manager/bin/process-manager
# 컴파일할 보드를 ssh 로(없는 이름) → 컴파일 준비에서 ssh 실패
say "ssh board: rc=$(WORKSPACE_BOARD=nosuchhost.invalid bp p11w --allow-dirty) $(grep -o '##ERROR.*' $T/bp.out | cut -c1-120)"
cd /; rm -rf "$T"
# Python 워커 틀 탐침(밖 기본 소켓·명령 서버 내림·끊긴 구독자·데이터 버스 반납·끊김)
python3 /src/dev/map/linux/pyworker_probe11.py 2>&1 | sed 's/^/probe11: /' | tee -a "$LOG"
# history 시험을 사본 기록 켠 채로(9차 판은 사본 기록 없이 돌아 시험 임시 루트의 workspace_history 가 빠졌다)
( cd /src/rest && REST_BIN=${DWMAP_BUILD:-/out/ibuild}/gateway/gateway python3 -m unittest test_rest_accept.Reads.test_history 2>&1 | tail -1 | sed 's/^/history test: /' | tee -a "$LOG" )
say done
