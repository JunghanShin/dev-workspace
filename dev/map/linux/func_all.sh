# 함수 실행 기록(dev/map) — 시험 밖 판을 모두 계측판으로 한 번에(맥에서). 판마다 쓰는 컨테이너가 다르다:
#   설치 판(install_run.sh, root, 장비 가짜)은 권한 없는 컨테이너 A, 나머지(cgroup·hwmon 이 필요한 root_run 과 포트 8080
#   을 쓰는 화면·영상·사건 판)는 privileged 컨테이너 B 에서 차례로. 기록은 A:/out/trace9i, B:/out/trace9p.
#   bash dev/map/linux/func_all.sh <A> <B> [install|rest|all]
# 끝나면 컨테이너마다 심볼화하고(실행 파일이 그 안에 있다) 합쳐 대조한다:
#   docker exec <A> python3 /src/dev/map/trace_cmp.py symbolize /out/trace9i   (B 는 /out/trace9p)
#   python3 dev/map/trace_cmp.py merge <합친 폴더> <시험 기록(trace_all.sh)> <scratch>/linux/trace9i <scratch>/linux/trace9p
#   python3 dev/map/ws_map.py trace <합친 폴더> -v
set -u
A=$1; B=$2; what=${3:-all}
fx() { docker exec -e DWMAP_MODE=func -e DWMAP_BUILD=/out/ibuild "$@"; }
# 시험이 PYTHONPATH 를 덮어 띄우는 Python 자식(임시 폴더에 복사한 워커 틀 등)도 기록되게, 컨테이너 site 에 .pth 하나(기록
# 폴더 DWMAP_TRACE 가 있을 때만 trace/py/sitecustomize.py 를 실행 — 두 번 걸리지 않게 그 파일이 막는다)
PTH='import os; f = "/src/dev/map/trace/py/sitecustomize.py"; os.environ.get("DWMAP_TRACE") and os.path.exists(f) and exec(compile(open(f).read(), f, "exec"), {"__file__": f, "__name__": "dwmap_rec"})'
for c in "$A" "$B"; do docker exec -i "$c" bash -c 'cat > /usr/lib/python3/dist-packages/zz_dwmap_rec.pth' <<< "$PTH"; done
if [[ $what == install || $what == all ]]; then
  # 컨테이너 1번이 sleep infinity 라 앞 판이 남긴 좀비를 아무도 안 거둔다 → 시작 셸이 '이미 떠 있음'으로 읽고 안 뜬다
  # (9차에 한 번 그래서 워크스페이스·e2e 프로세스 기록이 통째로 빠졌다). 설치 판마다 컨테이너를 다시 띄워 비운다
  docker restart -t 5 "$A" > /dev/null
  docker exec "$A" rm -rf /out/trace9i
  fx -e DWMAP_TRACE=/out/trace9i "$A" bash -c 'bash /src/dev/map/linux/install_run.sh > /out/func-install_run.log 2>&1'
  echo "install_run rc=$?"
fi
if [[ $what == rest || $what == all ]]; then
  docker exec "$B" rm -rf /out/trace9p
  # 판의 출력은 /out/func-<판>.log(판 스스로 남기는 기록과 따로)
  t() { local u=$1; shift; fx -u "$u" -e DWMAP_TRACE=/out/trace9p "$B" bash -c 'bash "$@" > /out/func-$(basename "$1" .sh)${2:+-$2}.log 2>&1' _ "$@"
        echo "$* rc=$?"; }
  t root /src/dev/map/linux/root_run.sh
  docker exec -e DWMAP_BUILD=/out/ibuild "$B" bash /src/dev/map/linux/ui_run.sh > /dev/null 2>&1; echo "ui_run rc=$?"
  t tester /src/dev/map/linux/round8_run.sh
  t tester /src/dev/map/linux/video_run.sh video9
  t tester /src/dev/map/linux/scenario_ws.sh scen9-dev
  t tester /src/dev/map/linux/scenario_ws.sh scen9-op operation
  t tester /src/dev/map/linux/extra_run.sh
  t tester /src/dev/map/linux/cli_run.sh
  # root 가 있어야 도는 시작 셸 재시작 시험(trace_all.sh 는 일반 사용자라 건너뛴다)
  docker exec -e DWMAP_TRACE=/out/trace9p -e PYTHONPATH=/src/dev/map/trace/py -e DWMAP_COPIES=1 -e PYTHONDONTWRITEBYTECODE=1 \
    -w /src "$B" python3 dev/test_workers.py StartShellRestarts > /dev/null 2>&1; echo "StartShellRestarts rc=$?"
  # 매니저 API 시험: Python 워커 틀(Heartbeat·StopFlag·load_config)을 임시 워크스페이스에 복사해 진짜 워커로 띄운다
  docker exec -u tester -e DWMAP_TRACE=/out/trace9p -e DWMAP_COPIES=1 -e PYTHONDONTWRITEBYTECODE=1 \
    -e MANAGER_BIN=/out/ibuild/manager/process-manager -w /src "$B" bash -c 'python3 manager/test_manager_api.py > /out/func-manager_api.log 2>&1'
  echo "test_manager_api rc=$?"
fi
