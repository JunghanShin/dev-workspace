#!/bin/bash
# 워커 격리·상한 실제 커널 확인(아키텍처 기준 C7·C8): cgroup v2 를 쓸 수 있는 root 환경에서 시작 셸을 돌려
# shell·m/manager·m/workers 로 나뉘고, 워커가 제 칸에서 상한(memory·pids)을 받는지 본다.
# 보통 시험(dev/check.sh)은 돌리지 않는다(러너의 cgroup 을 건드리므로). 돌리는 법(저장소 폴더에서):
#   docker run --rm --user root --privileged --cgroupns=private -v "$PWD":/src:ro ws-check:24.04 \
#     bash -c 'cp -a /src /root/ws && cd /root/ws && bash dev/cgroup-check.sh'
set -uo pipefail
ROOT="$(cd "$(dirname "$(readlink -f "$0")")/.." && pwd)"
[[ "$(id -u)" -eq 0 && -f /sys/fs/cgroup/cgroup.controllers ]] || { echo "cgroup-check: needs root and cgroup v2"; exit 2; }
WORK="$(mktemp -d /tmp/cgcheck-XXXXXX)"
chmod 755 "$WORK"  # 워크스페이스 계정(ws)이 들어갈 수 있게
R="$WORK/root"; D="$WORK/data"; B=/sys/fs/cgroup/wscheck
cmake -S "$ROOT/manager" -B "$WORK/m" -DCMAKE_BUILD_TYPE=Release -DBUILD_TESTING=OFF >"$WORK/build.log" 2>&1 \
  && cmake --build "$WORK/m" -j"$(nproc)" >>"$WORK/build.log" 2>&1 || { echo "cgroup-check: manager build failed ($WORK/build.log)"; exit 1; }
mkdir -p "$R/install" "$R/workers/sl/workspace" "$D/config/worker-types.d"
cp "$ROOT/workspace-start.sh" "$R/"
cp -a "$ROOT/install/bin" "$ROOT/install/config" "$R/install/"
echo '{"active": "default", "autostart": true}' > "$R/workers/sl/workspace/config.json"
cat > "$R/workers/sl/workspace/worker-types.json" <<'JSON'
{"sl_t": {"exec": ["/bin/sh", "-c", "exec sleep 1000"], "start_timeout_sec": 30, "watchdog_sec": 30, "stop_timeout_sec": 2,
          "process": {"memory_mb": 64, "pids": 64}}}
JSON
cat > "$R/workers/sl/workspace/prepare.sh" <<'SH'
#!/bin/bash
cp "$(dirname "$0")/worker-types.json" "$WORKSPACE_DATA/config/worker-types.d/sl.json"
SH
id ws >/dev/null 2>&1 || useradd -m ws
chown -R ws:ws "$R" "$D"
# 컨테이너 최상위 칸에서 컨트롤러를 켠다(systemd 는 Delegate=yes 면 서비스 칸 위에서 켜 준다): 먼저 프로세스를 잎 칸으로
mkdir -p /sys/fs/cgroup/init
for p in $(cat /sys/fs/cgroup/cgroup.procs); do echo "$p" > /sys/fs/cgroup/init/cgroup.procs 2>/dev/null; done
echo "+memory +cpu +pids" > /sys/fs/cgroup/cgroup.subtree_control
mkdir -p "$B"
WORKSPACE_CGROUP_BASE="$B" WORKSPACE_DATA="$D" WORKSPACE_OWNER=ws WORKSPACE_NGINX=off \
  WORKSPACE_MANAGER_BIN="$WORK/m/process-manager" WORKSPACE_GATEWAY_BIN=/bin/false \
  bash "$R/workspace-start.sh" --foreground >"$WORK/start.log" 2>&1 &
for _ in $(seq 1 40); do pgrep -f "sleep 1000" >/dev/null && break; sleep 0.5; done
P="$(pgrep -f "sleep 1000" | head -1)"
got="$(cat "/proc/$P/cgroup" 2>/dev/null)"
echo "worker cgroup: $got  memory.max: $(cat "$B/m/workers/sl/memory.max" 2>/dev/null)  pids.max: $(cat "$B/m/workers/sl/pids.max" 2>/dev/null)"
echo "manager group: $(tr '\n' ' ' < "$B/m/manager/cgroup.procs")  workers memory.max: $(cat "$B/m/workers/memory.max" 2>/dev/null)"
if [[ "$got" == "0::/wscheck/m/workers/sl" && "$(cat "$B/m/workers/sl/memory.max")" == 67108864 \
      && "$(cat "$B/m/workers/sl/pids.max")" == 64 && -n "$(cat "$B/m/manager/cgroup.procs")" \
      && "$(cat "$B/m/workers/memory.max")" =~ ^[0-9]+$ ]]; then  # 워커 전체 상한도 수여야 한다("max" 면 안 걸린 것)  # cgroupfs 파일은 크기가 0 이라 -s 로 못 본다
  echo "cgroup-check: OK"; exit 0
fi
echo "cgroup-check: FAILED (log $WORK/start.log)"; exit 1
