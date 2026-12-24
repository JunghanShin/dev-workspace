#!/bin/bash
# 커밋 전 검사를 한 번에(PC WSL·Linux). 워크스페이스 폴더 어디서 실행해도 된다.
#
#   dev/check.sh            Python 시험 전부 + 템플릿과 모든 워커 PC 빌드·시험(WORKER_WORKSPACE=ON, OFF)
#   dev/check.sh --quick    Python 시험만(빌드 생략)
#   dev/check.sh --no-tsan  ThreadSanitizer 빌드만 뺌(CI의 PR 검사, .github/workflows/check.yml)
#
# Python: manager/test_schema.py(스키마·프리셋), dev/test_workers.py(워커 폴더 구성·사본 라이브러리·패널 id·Python 도우미·정의 파일 형식), dev/test_io_output.py(빌드 뒤 출력 대조), dev/test_broken_replies.py(깨진 답 흉내),
# Python 도구: workers/_template/python/test_comm.py(Python ↔ C++ 워커 통신, 틀 빌드 뒤)
# 빌드: process-manager·게이트웨이·시스템 모니터(monitor), workers/_template + workers/*/ 마다 cmake → ctest, 결과는 /tmp/workspace-check/<저장소 폴더>/<워커>-<ON|OFF>
# 단독 설치: dev/standalone-check.sh(틀을 install-standalone.sh로 설치 → systemd 알림·worker-cli)
# ThreadSanitizer(제공 도구, design.md 6.6.9 ③): libworker·libframebus 단위·스트레스 시험, 템플릿과 모든 워커의 시험을 TSan 빌드로.
#   워커가 빼려면 그 시험에 CTest 라벨 no_tsan(set_tests_properties(<시험> PROPERTIES LABELS no_tsan))
# 새 워커: 틀로 보통·영상 워커를 만들어 검사·빌드·시험(dev/new-worker-check.sh — 틀이 기준을 지키는 워커를 만드는가)
# 재현 빌드: 플랫폼 C++ 를 두 폴더에서 따로 빌드해 바이트 대조(dev/repro-check.sh, 기준 Q1)
# Jetson(크로스 빌드 + QEMU) 시험은 확정할 때 워커마다 jetson-build --test (design.md 11.3)
set -uo pipefail
ROOT="$(cd "$(dirname "$(readlink -f "$0")")/.." && pwd)"
QUICK=0 TSAN=1
for a in "$@"; do
  case "$a" in
    --quick) QUICK=1 ;;
    --no-tsan) TSAN=0 ;;
    *) echo "usage: dev/check.sh [--quick] [--no-tsan]" >&2; exit 2 ;;
  esac
done
OUT="/tmp/workspace-check/$(basename "$ROOT")"  # 저장소마다 따로(같은 PC의 다른 워크스페이스와 CMake 캐시가 섞이지 않게)
export WORKSPACE_CHECK_OUT="$OUT"  # 출력 대조(dev/test_io_output.py)가 연동 ON 빌드를 찾는 곳
mkdir -p "$OUT"
fail=()

step() { printf '\n== %s\n' "$*"; }
run_py() {  # run_py <이름> <폴더> <unittest 인자>
  local name=$1 dir=$2 out rc; shift 2
  out="$(cd "$dir" && WORKER_BIN="$OUT/_template-ON/example-worker" PYTHONDONTWRITEBYTECODE=1 python3 -m unittest "$@" 2>&1)"; rc=$?
  printf '%s\n' "$out" >"$OUT/$name.log"  # 전체 출력(실패 trace 포함, CI는 artifact로 올림)
  echo "$name: $(echo "$out" | grep -E "^Ran " | head -1) $( ((rc)) && echo FAILED || echo OK)"
  ((rc)) && { echo "$out" | grep -E "FAIL:|ERROR:|Error" | head -10; fail+=("$name"); }
  return 0
}

step "Python 시험"
run_py test_schema "$ROOT/manager" test_schema
run_py test_workers "$ROOT" dev/test_workers.py

if (( ! QUICK )); then
  # process-manager(C++, docs/process-manager.md): 빌드 → core 단위 시험 → 같은 수락 시험을 C++ 판으로
  step "process-manager (C++)"
  b="$OUT/manager"
  if cmake -S "$ROOT/manager" -B "$b" -DCMAKE_BUILD_TYPE=Release >"$b.cfg.log" 2>&1      && cmake --build "$b" -j"$(nproc)" >"$b.build.log" 2>&1; then
    if out="$(cd "$b" && ctest --output-on-failure 2>&1)"; then rc=0; else rc=$?; fi
    echo "$out" | grep -E "tests passed|tests failed|FAIL" | head -5
    (( rc == 0 )) || fail+=("manager-cpp unit")
    out="$(cd "$ROOT/manager" && MANAGER_BIN="$b/process-manager" PYTHONDONTWRITEBYTECODE=1 python3 -m unittest test_manager_api test_manager_accept 2>&1)"; rc=$?
    printf '%s\n' "$out" >"$OUT/manager-accept.log"  # 전체 출력(실패 trace 포함, CI는 artifact로 올림)
    echo "manager-cpp accept: $(echo "$out" | grep -E "^Ran " | head -1) $( ((rc)) && echo FAILED || echo OK)"
    ((rc)) && { echo "$out" | grep -E "FAIL:|ERROR:" | head -10; fail+=("manager-cpp accept"); }
  else
    echo "build failed: $b.build.log"
    grep -m5 -E "error" "$b.build.log" "$b.cfg.log" 2>/dev/null
    fail+=("manager-cpp build")
  fi
  # 게이트웨이(C++, docs/gateway.md): 빌드 → core·스레드 단위 시험 → 같은 HTTP 수락 시험을 C++ 판으로
  step "gateway (C++)"
  b="$OUT/gateway"
  if cmake -S "$ROOT/gateway" -B "$b" -DCMAKE_BUILD_TYPE=Release >"$b.cfg.log" 2>&1 \
     && cmake --build "$b" -j"$(nproc)" >"$b.build.log" 2>&1; then
    if out="$(cd "$b" && ctest --output-on-failure 2>&1)"; then rc=0; else rc=$?; fi
    echo "$out" | grep -E "tests passed|tests failed|FAIL" | head -5
    (( rc == 0 )) || fail+=("gateway-cpp unit")
    out="$(cd "$ROOT/rest" && REST_BIN="$b/gateway" PYTHONDONTWRITEBYTECODE=1 python3 -m unittest test_rest_accept 2>&1)"; rc=$?
    printf '%s\n' "$out" >"$OUT/gateway-accept.log"  # 전체 출력(실패 trace 포함, CI는 artifact로 올림)
    echo "gateway-cpp accept: $(echo "$out" | grep -E "^Ran " | head -1) $( ((rc)) && echo FAILED || echo OK)"
    ((rc)) && { echo "$out" | grep -E "FAIL:|ERROR:" | head -10; fail+=("gateway-cpp accept"); }
    # nginx 앞단(docs/gateway.md 2장): nginx가 깔려 있을 때만(없으면 시험이 건너뜀)
    out="$(cd "$ROOT/rest" && REST_BIN="$b/gateway" PYTHONDONTWRITEBYTECODE=1 python3 -m unittest test_nginx_front 2>&1)"; rc=$?
    printf '%s\n' "$out" >"$OUT/gateway-nginx-front.log"  # 전체 출력(실패 trace 포함, CI는 artifact로 올림)
    echo "gateway-cpp nginx front: $(echo "$out" | grep -E "^Ran " | head -1) $( ((rc)) && echo FAILED || echo OK)$(echo "$out" | grep -qE "skipped=[0-9]" && echo " (skipped: no nginx)")"  # unittest 의 건너뜀 수만 본다(render.sh 의 "skipped" 글이 아니라)
    ((rc)) && { echo "$out" | grep -E "FAIL:|ERROR:" | head -10; fail+=("gateway-cpp nginx"); }
  else
    echo "build failed: $b.build.log"
    grep -m5 -E "error" "$b.build.log" "$b.cfg.log" 2>/dev/null
    fail+=("gateway-cpp build")
  fi
  # 시스템 모니터 sysmon(C++, monitor/design.md): 빌드 → 코어 유닛 시험(tegrastats 줄·가짜 /proc·/sys) + 통합 시험(가짜 tegrastats·수집기).
  # 기본 탑재 워커라 워크스페이스 연동(ON) 빌드만(통합 시험이 heartbeat를 받는다)
  step "monitor sysmon (C++)"
  b="$OUT/monitor"
  if cmake -S "$ROOT/monitor" -B "$b" -DCMAKE_BUILD_TYPE=Release >"$b.cfg.log" 2>&1 \
     && cmake --build "$b" -j"$(nproc)" >"$b.build.log" 2>&1; then
    if out="$(cd "$b" && ctest --output-on-failure 2>&1)"; then rc=0; else rc=$?; fi
    echo "$out" | grep -E "tests passed|tests failed|FAIL" | head -5
    (( rc == 0 )) || fail+=("monitor test")
  else
    echo "build failed: $b.build.log"
    grep -m5 -E "error" "$b.build.log" "$b.cfg.log" 2>/dev/null
    fail+=("monitor build")
  fi
  # 매니저(managers/*, docs/managers.md): 빌드 → 코어 유닛 + 통합 시험. record는 예전 workspace-logger와 줄 비교도
  for m in "$ROOT"/managers/*/; do
    m="${m%/}"
    name="$(basename "$m")"
    [[ -f "$m/CMakeLists.txt" ]] || continue
    step "$name-manager (C++)"
    b="$OUT/manager-$name"
    if cmake -S "$m" -B "$b" -DCMAKE_BUILD_TYPE=Release >"$b.cfg.log" 2>&1        && cmake --build "$b" -j"$(nproc)" >"$b.build.log" 2>&1; then
      if out="$(cd "$b" && ctest --output-on-failure 2>&1)"; then rc=0; else rc=$?; fi
      echo "$out" | grep -E "tests passed|tests failed|FAIL" | head -5
      (( rc == 0 )) || fail+=("$name-manager test")
      if [[ -f "$m/test_compare.py" ]]; then
        out="$(cd "$ROOT" && RECORD_BIN="$b/$name-manager" PYTHONDONTWRITEBYTECODE=1 python3 -m unittest "managers/$name/test_compare.py" 2>&1)"; rc=$?
        printf '%s\n' "$out" >"$OUT/$name-manager-compare.log"  # 전체 출력(실패 trace 포함, CI는 artifact로 올림)
        echo "test_compare: $(echo "$out" | grep -E "^Ran " | head -1) $( ((rc)) && echo FAILED || echo OK)"
        ((rc)) && { echo "$out" | grep -E "FAIL:|ERROR:|Error" | head -10; fail+=("$name-manager compare"); }
      fi
    else
      echo "build failed: $b.build.log"
      grep -m5 -E "error" "$b.build.log" "$b.cfg.log" 2>/dev/null
      fail+=("$name-manager build")
    fi
  done
  for w in "$ROOT"/workers/*/; do  # _template 포함
    w="${w%/}"
    name="$(basename "$w")"
    [[ -f "$w/CMakeLists.txt" ]] || continue
    # 기준 A8(이식 가능): 연동 층을 끈 빌드(WORKER_WORKSPACE=OFF)도 켠 빌드와 같은 ctest 를 통과해야 한다 — 틀과 모든 워커
    for mode in ON OFF; do
      step "$name WORKER_WORKSPACE=$mode"
      b="$OUT/$name-$mode"
      if cmake -S "$w" -B "$b" -DWORKER_WORKSPACE=$mode -DCMAKE_BUILD_TYPE=Release >"$b.cfg.log" 2>&1 \
         && cmake --build "$b" -j"$(nproc)" >"$b.build.log" 2>&1; then
        # 한 번만 돌리고 그 결과로 판정(예전에는 보여 주기·판정을 따로 두 번 돌려 불안정한 시험의 실패가 묻혔다)
        if out="$(cd "$b" && ctest --output-on-failure 2>&1)"; then rc=0; else rc=$?; fi
        echo "$out" | grep -E "tests passed|tests failed|FAIL" | head -5
        (( rc == 0 )) || fail+=("$name-$mode test")
      else
        echo "build failed: $b.build.log"
        grep -m5 -E "error" "$b.build.log" "$b.cfg.log" 2>/dev/null
        fail+=("$name-$mode build")
      fi
    done
  done
  # 단독 설치(libworker PROTOCOL.md): 틀을 폴더 하나에 설치해 systemd 알림·worker-cli 확인
  step "단독 설치"
  if out="$(bash "$ROOT/dev/standalone-check.sh" "$OUT/standalone" 2>&1)"; then echo "$out" | tail -1; else echo "$out" | tail -5; fail+=("standalone"); fi
  # Python 워커 통신 도구 ↔ C++ 워커(틀 example-worker): 구독·명령·데이터 버스, 반대 방향(design.md 6.6.7)
  step "Python 통신 도구 ↔ C++"
  run_py test_comm "$ROOT/workers/_template/python" test_comm
  # 출력 대조(design.md 6.6.7.2): io.json check가 있는 워커를 가짜 장치로 띄워 실제 출력(get_status·주제·명령 응답·지표)을 정의와 대조
  step "출력 대조"
  run_py test_io_output "$ROOT" dev/test_io_output.py
  # 깨진 답 흉내(아키텍처 기준 Q7): 매니저마다 깨진 답·사건만 보내는 가짜 process-manager 를 붙여 죽지 않는지
  step "깨진 답 흉내"
  run_py test_broken_replies "$ROOT" dev/test_broken_replies.py
  if (( TSAN )); then
  # 데이터 버스 동시성: ThreadSanitizer 빌드로 단위·스트레스 시험(경고가 하나라도 있으면 실패).
  # 최신 커널의 넓은 주소 무작위화와 TSan이 맞지 않아 setarch -R(그 실행만 무작위화 끔)로 돌린다
  tsan="-fsanitize=thread -g -O1"
  # libworker 단위 시험(스레드·큐·단계·잠금)과 템플릿·모든 워커의 시험(연동 ON). 경고가 하나라도 있으면 실패
  for target in "$ROOT/workers/_template/lib/libworker" "$ROOT/manager" "$ROOT/gateway" "$ROOT/monitor" "$ROOT"/managers/*/ "$ROOT"/workers/*/; do
    target="${target%/}"
    [[ -f "$target/CMakeLists.txt" ]] || continue
    name="$(basename "$target")"
    [[ "$name" == libworker ]] && name="libworker"
    step "$name ThreadSanitizer"
    b="$OUT/$name-tsan"
    if cmake -S "$target" -B "$b" -DCMAKE_BUILD_TYPE=Debug -DCMAKE_CXX_FLAGS="$tsan" -DCMAKE_C_FLAGS="$tsan"          -DCMAKE_EXE_LINKER_FLAGS="$tsan" -DCMAKE_SHARED_LINKER_FLAGS="$tsan" >"$b.cfg.log" 2>&1        && cmake --build "$b" -j"$(nproc)" >"$b.build.log" 2>&1; then
      if (cd "$b" && TSAN_OPTIONS="halt_on_error=1 second_deadlock_stack=1" setarch "$(uname -m)" -R             ctest -LE no_tsan --output-on-failure --timeout 300 >"$b.test.log" 2>&1); then
        echo "$name: OK ($(grep -E "tests passed" "$b.test.log" | tail -1))"
      else
        echo "$name: FAILED ($b.test.log)"
        grep -m8 -E "WARNING: ThreadSanitizer|FAIL|Failed" "$b.test.log"
        fail+=("$name-tsan")
      fi
    else
      echo "build failed: $b.build.log"
      grep -m5 -E "error" "$b.build.log" "$b.cfg.log" 2>/dev/null
      fail+=("$name-tsan build")
    fi
  done
  step "libframebus ThreadSanitizer"
  b="$OUT/libframebus-tsan"
  if cmake -S "$ROOT/workers/_template/lib/libframebus" -B "$b" -DCMAKE_BUILD_TYPE=Debug \
       -DCMAKE_CXX_FLAGS="$tsan" -DCMAKE_EXE_LINKER_FLAGS="$tsan" >"$b.cfg.log" 2>&1 \
     && cmake --build "$b" -j"$(nproc)" >"$b.build.log" 2>&1; then
    for t in test_framebus "test_framebus_stress 2"; do
      if (cd "$b" && TSAN_OPTIONS="halt_on_error=1" setarch "$(uname -m)" -R ./$t >"$b.${t%% *}.log" 2>&1); then
        echo "${t%% *}: OK ($(tail -1 "$b.${t%% *}.log"))"
      else
        echo "${t%% *}: FAILED ($b.${t%% *}.log)"
        grep -m5 -E "WARNING: ThreadSanitizer|FAIL" "$b.${t%% *}.log"
        fail+=("libframebus-tsan ${t%% *}")
      fi
    done
  else
    echo "build failed: $b.build.log"
    fail+=("libframebus-tsan build")
  fi
  fi  # TSAN
  step "new worker from the template (dev/new-worker-check.sh)"
  if out="$(bash "$ROOT/dev/new-worker-check.sh" 2>&1)"; then echo "$out" | tail -3
  else echo "$out"; fail+=("new-worker"); fi
  step "reproducible build (dev/repro-check.sh)"
  if out="$(bash "$ROOT/dev/repro-check.sh" 2>&1)"; then echo "$out" | tail -1; echo "repro: OK"
  else echo "$out"; fail+=("repro"); fi
fi

echo
if (( ${#fail[@]} )); then
  echo "FAILED: ${fail[*]}"
  exit 1
fi
echo "all checks passed"
