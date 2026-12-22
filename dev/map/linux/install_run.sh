# 설치·배포·도구 셸 실행 기록(dev/map): 통로 기록기를 붙인 채 컨테이너(root) 안 저장소 사본에서 설치·제품·도구 셸을 실제로 돌린다.
# 장비가 없는 자리(systemctl·nvpmodel·tegrastats)는 가짜 실행 파일로 받는다 — 그 셸의 길을 지나게 하려는 것이지 장비 시험이 아니다.
#   docker run -d --name dwmap-inst -v <리포>:/src:ro -v <scratch>/linux:/out dwmap:inst sleep infinity
#   docker exec dwmap-inst bash /src/dev/map/linux/install_run.sh      → /out/chan-inst, 결과 줄은 /out/install_run.log
set -u
C=/out/chan-inst; L=/out/inst-logs
# DWMAP_FROM=<단계 이름> 이면 앞 판의 기록을 두고 그 단계부터 다시(저장소 사본은 새로)
[[ -z "${DWMAP_FROM:-}" ]] && rm -rf $C $L; rm -rf /root/ws; mkdir -p $C $L; chmod 777 $C
cp -a /src /root/ws && cd /root/ws || exit 2
git config --global --add safe.directory '*'
gcc -shared -fPIC -O1 -o /out/chan_hook.so /src/dev/map/trace/chan_hook.c -ldl
# 가짜 장비 도구
F=/root/fakebin; mkdir -p $F
printf '#!/bin/bash\necho "systemctl $*" >> /root/systemctl.log\nexit 0\n' > $F/systemctl
printf '#!/bin/bash\n# 가짜 nvpmodel: -q 는 지금 모드, -m 은 바꿈\ncase "$1" in -q) echo "NV Power Mode: MAXN_SUPER"; echo 0;; *) exit 0;; esac\n' > $F/nvpmodel
printf '#!/bin/bash\nwhile true; do echo "RAM 1000/8000MB CPU [10%%@1500] EMC_FREQ 5%%@2133 GR3D_FREQ 0%% cpu@40C"; sleep 1; done\n' > $F/tegrastats
printf 'POWER_MODEL ID=0 NAME=MAXN_SUPER\nPOWER_MODEL ID=1 NAME=25W\n' > /etc/nvpmodel.conf
chmod +x $F/*
export PATH=$F:$PATH DWMAP_CHAN=$C LD_PRELOAD=/out/chan_hook.so PYTHONPATH=/src/dev/map/trace/chanpy PYTHONDONTWRITEBYTECODE=1 \
       BASH_ENV=/src/dev/map/trace/chansh/bash_env.sh DEBIAN_FRONTEND=noninteractive
FROM=${DWMAP_FROM:-}
step() { n=$1; shift; if [[ -n "$FROM" ]]; then [[ $n == "$FROM" ]] && FROM= || return 0; fi; timeout 1800 "$@" >$L/$n.log 2>&1; echo "$n rc=$? $(tail -1 $L/$n.log | cut -c1-120)"; }

# 1) 보드 설치(프로필 기본, 워커 시스템 설치까지) → 미디어 서버·중계 부품 확인·설치·지우기
step install_workspace bash install/install_workspace.sh </dev/null
step mediamtx_check bash install/install_mediamtx.sh --check
step mediamtx_install bash install/install_mediamtx.sh
step mediamtx_uninstall bash install/install_mediamtx.sh --uninstall
step media_relay_check bash install/install_media_relay.sh --check
step media_relay_install bash install/install_media_relay.sh
step worker_install env WORKSPACE_ROOT=/root/ws WORKSPACE_DATA=/root/ws_data bash workers/_template/workspace/install.sh
# 2) 장비 도구(가짜 nvpmodel·tegrastats)
step power_list bash install/bin/workspace-power-mode --list
step power_check bash install/bin/workspace-power-mode --check MAXN_SUPER
step power_set bash install/bin/workspace-power-mode 25W
(timeout 4 bash install/bin/workspace-tegrastats-collect /tmp/teg.line 500 >$L/tegrastats.log 2>&1; echo "tegrastats rc=$? $(cat /tmp/teg.line 2>/dev/null | cut -c1-60)")
step network_apply bash install/bin/workspace-network-apply install/config/network.conf
# 3) 제품: 묶음 → install.sh → 서비스 → 되돌리기(저장소의 e2e), 그 뒤 install.sh 나머지 명령
step e2e_product bash dev/e2e-product.sh
P=/opt/dwmap-prod; B=$(ls -d /tmp/e2e-*/dist/e2e-*.tar.gz 2>/dev/null | head -1)
if [[ -n "$B" ]]; then
  mkdir -p /tmp/bx && tar xzf "$B" -C /tmp/bx; D=$(ls -d /tmp/bx/*/ | head -1)
  step verify_bundle bash "$D/verify-bundle.sh" "$D" /nonexistent.pub
  step prod_install bash "$D/install.sh" --prefix $P --no-start --owner tester
  step prod_status bash "$D/install.sh" --status --prefix $P
  step prod_backup bash "$D/install.sh" --backup /tmp/bk.tar.gz --prefix $P
  step prod_restore bash "$D/install.sh" --restore /tmp/bk.tar.gz --prefix $P
  step prod_rollback bash "$D/install.sh" --rollback --prefix $P
  step prod_uninstall bash "$D/install.sh" --uninstall --purge --prefix $P
fi
mkdir -p install/profiles/dwmap && cp install/profiles/e2e/product.json install/profiles/dwmap/ 2>/dev/null \
  || printf '{"name": "dwmap", "ui": true, "login": true, "power_mode": "keep"}\n' > install/profiles/dwmap/product.json
step build_product_check bash dev/build-product.sh dwmap --check
# 4) 워커 만들기·단독 설치·여러 워커 함께 띄우기
step new_worker bash dev/new-worker.sh thermal
step new_worker_video bash dev/new-worker.sh --video cam2
step new_worker_check bash dev/new-worker-check.sh
step standalone_check bash dev/standalone-check.sh /tmp/sa-check
step install_standalone bash workers/_template/lib/libworker/tools/standalone/install-standalone.sh workers/_template --dest /tmp/sa2 --jobs 4
EX=$(ls /tmp/sa2/_template/bin/*-worker 2>/dev/null | head -1)
if [[ -n "$EX" ]]; then
  (timeout 6 bash workers/_template/lib/libworker/tools/run-workers.sh "$EX" /tmp/sa2/_template/config.json >$L/run_workers.log 2>&1; echo "run_workers rc=$?")
fi
step repro_check bash dev/repro-check.sh
# 5) 워크스페이스 시작(앞에서)·시스템 점검·정지
(bash workspace-start.sh --foreground >$L/ws_start.log 2>&1 &) ; sleep 25
step system_check bash dev/system-check.sh http://127.0.0.1:8080
step ws_stop bash workspace-stop.sh
sleep 5
# 6) 보드·jetson 이 없을 때의 길(설정 없음 거절)
step deploy_worker bash dev/deploy-worker.sh --no-build replay
step release_worker bash dev/release-worker.sh replay
step check_quick bash dev/check.sh --quick
ls $C | wc -l
