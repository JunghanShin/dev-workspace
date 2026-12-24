#!/bin/bash
# 워크스페이스 시작 (design.md 11.2).
#
#   ./workspace-start.sh               systemd 서비스(workspace.service)로 시작. root가 아니면 sudo로 다시 실행
#                                      이미 실행 중이면(서비스·--foreground 모두) 먼저 멈추고 다시 시작한다
#   ./workspace-start.sh --foreground  서비스 없이 이 터미널에서 실행(디버깅). Ctrl+C로 종료
#   workspace-start.sh --service       systemd 진입점(workspace.service의 ExecStart). 직접 쓰지 않는다
#
# 하는 일 (--service / --foreground):
#   1. 데이터 폴더(<워크스페이스>_data) 확인. 없거나 지워진 폴더·파일은 기본값으로 다시 만든다
#   2. 보드 상태 수집(root tegrastats), 네트워크 적용(network.conf), 워커 준비(workers/*/workspace/prepare.sh, 예전 워커는 workers/*/prepare.sh).
#      실패해도 경고만 하고 계속
#   3. Manager → 게이트웨이(+nginx)를 워크스페이스 소유자 계정으로 실행하고 감시. 기록은 매니저 record-manager가 함
#      (process-manager가 기본 탑재로 띄움, managers/record)
#   4. 종료 요청(SIGTERM, workspace-stop.sh) 시 게이트웨이 → Manager(워커 → 매니저 → record-manager 순서로 정리) 순서로 종료
#
# 게이트웨이·nginx·tegrastats 수집기가 죽으면 늘어나는 간격(2→30 s)으로 다시 띄운다. Manager가 죽으면 전체를 내리고
# 끝난다(서비스가 다시 시작: 개발 Restart=on-failure, 제품 Restart=always).
set -uo pipefail

ROOT="$(cd "$(dirname "$(readlink -f "$0")")" && pwd)"
DATA="${WORKSPACE_DATA:-${ROOT}_data}"
DEFAULTS="$ROOT/install/config"
PY=/usr/bin/python3
# 제품 설치(dev/build-product.sh의 install.sh)는 서비스 이름·실행 계정을 서비스 환경으로 넘긴다
UNIT="${WORKSPACE_UNIT:-workspace.service}"

log() { echo "workspace-start: $*"; }

# 이미 실행 중인 워크스페이스는 항상 먼저 멈춘다(두 벌이 뜨거나, 예전 프로그램이 그대로 남지 않게).
# 서비스로 떠 있는 것과 서비스 없이(--foreground) 떠 있는 것 모두. 정리 순서는 workspace-stop.sh와 같다
stop_previous() {
  local keep_service="${1:-}" pid i
  if [[ -z "$keep_service" ]] && systemctl is-active --quiet "$UNIT" 2>/dev/null; then
    log "already running ($UNIT): stopping first"
    systemctl stop "$UNIT"
  fi
  pid="$(cat "$DATA/run/workspace-start.pid" 2>/dev/null)"
  # pid 파일이 남아 있어도 그 번호가 다른 프로그램에 재사용됐을 수 있으므로 실제 시작 셸인지 확인한다
  if [[ -n "$pid" && "$pid" != "$$" ]] && kill -0 "$pid" 2>/dev/null &&
     tr '\0' ' ' < "/proc/$pid/cmdline" 2>/dev/null | grep -q "workspace-start.sh"; then
    log "already running (pid $pid): stopping first"
    kill -TERM "$pid"
    for (( i = 0; i < 400; i++ )); do
      kill -0 "$pid" 2>/dev/null || break
      sleep 0.1
    done
    if kill -0 "$pid" 2>/dev/null; then
      log "previous instance (pid $pid) did not stop in 40s"
      exit 1
    fi
  fi
}

# ---- 서비스 시작(인자 없음) -----------------------------------------------------
if (( $# == 0 )); then
  [[ "$(id -u)" -eq 0 ]] || exec sudo bash "$0"
  if [[ ! -f "/etc/systemd/system/$UNIT" ]]; then
    log "$UNIT is not installed. Run: sudo bash $ROOT/install/install_workspace.sh"
    log "or run without the service: sudo bash $0 --foreground"
    exit 1
  fi
  stop_previous
  systemctl start "$UNIT"
  systemctl --no-pager status "$UNIT" --lines=15 || true  # 보여 주기만(멈춰 있어도 3을 돌려줌)
  exit 0
fi

case "$1" in
  --service | --foreground) ;;
  *) echo "usage: $0 [--foreground]" >&2; exit 2 ;;
esac
if [[ "$(id -u)" -ne 0 ]]; then
  [[ "$1" == --foreground ]] && exec sudo bash "$0" --foreground
  log "must run as root"; exit 1
fi
# --service는 systemd가 이 서비스를 띄우는 중이므로 서비스는 건드리지 않고, 서비스 없이 떠 있는 것만 멈춘다
MODE="$1"
if [[ "$1" == --service ]]; then stop_previous keep_service; else stop_previous; fi

# 프로그램은 워크스페이스 소유자 계정으로 실행한다(root로 돌리지 않음)
OWNER="${WORKSPACE_OWNER:-$(stat -c %U "$ROOT")}"
OWNER_UID="$(id -u "$OWNER")"
OWNER_GID="$(id -g "$OWNER")"
if [[ "$OWNER_UID" -eq 0 ]]; then
  log "warning: workspace is owned by root; programs will run as root"
fi
# 제품 묶음은 Manager·게이트웨이·시스템 모니터·매니저가 C++ 실행 파일이라 python3가 필요 없다(app/: 예전 컴파일 묶음)
[[ -d "$ROOT/app" || -x "$PY" ]] || { log "python3 not found: $PY"; exit 1; }

# ---- 1. 데이터 폴더 -----------------------------------------------------------------
seed() {  # seed <파일> <기본값 파일 또는 내용>  : 없을 때만 만든다
  local dst="$DATA/config/$1"
  [[ -e "$dst" ]] && return 0
  if [[ -f "$DEFAULTS/$1" ]]; then
    cp "$DEFAULTS/$1" "$dst"
  else
    printf '%s\n' "$2" > "$dst"
  fi
  log "created $dst (default)"
}

mkdir -p "$DATA/config/worker-types.d" "$DATA/state" "$DATA/records" "$DATA/run" "$DATA/sdk"
# 더 이상 쓰지 않는 데이터 파일 정리(운용 모드 0.25에서 없앰, 예전 workers.json 옮긴 흔적): 지금 구성과 맞춘다
for f in config/mode config/workers.json.moved state/workers.json.bak; do
  if [[ -e "$DATA/$f" ]]; then rm -f "$DATA/$f"; log "removed obsolete $DATA/$f"; fi
done
seed network.conf "ENABLED=no"
seed workspace.env ""
seed manager.json "{}"
seed worker-types.json "{}"
# 로컬 미디어 서버 설정(workspace-mediamtx.service가 읽음). 원격 중계 주소가 현장 값
seed mediamtx.yml ""
# 페이로드 type 조각은 매번 다시 만든다(지금 워크스페이스에 있는 페이로드만)
rm -f "$DATA"/config/worker-types.d/*.json
: > "$DATA/run/payload.env"

# KEY=VALUE 파일 읽기(실행하지 않는다). read_kv <파일> <허용 키...>
read_kv() {
  local file="$1"; shift
  local line key value allowed
  [[ -f "$file" ]] || return 0
  while IFS= read -r line || [[ -n "$line" ]]; do
    line="${line%%#*}"
    [[ "$line" =~ ^[[:space:]]*([A-Z_][A-Z0-9_]*)=(.*)$ ]] || continue
    key="${BASH_REMATCH[1]}"
    value="${BASH_REMATCH[2]}"
    value="${value%"${value##*[![:space:]]}"}"
    value="${value#\"}"; value="${value%\"}"
    allowed=0
    for k in "$@"; do [[ "$k" == "$key" || "$k" == "*" ]] && allowed=1; done
    if (( allowed )); then
      export "$key=$value"
    else
      log "ignored $key in $file (paths are set by workspace-start.sh)"
    fi
  done < "$file"
}

# 실행 설정. 경로 관련 키는 받지 않는다(이 스크립트가 데이터 폴더 기준으로 정한다)
read_kv "$DATA/config/workspace.env" WORKSPACE_REST_BIND WORKSPACE_REST_PORT WORKSPACE_REST_COMMAND_TIMEOUT WORKSPACE_UI_MEDIA_URL WORKSPACE_UI_TITLE WORKSPACE_LOG_LEVEL \
  WORKSPACE_REST_TOKEN WORKSPACE_UI WORKSPACE_GATEWAY_CACHE WORKSPACE_ACCESS_MODE WORKSPACE_ALLOWED_HOSTS \
  WORKSPACE_HTTPS WORKSPACE_HTTPS_PORT WORKSPACE_HTTPS_CERT WORKSPACE_HTTPS_KEY WORKSPACE_HTTP_REDIRECT

# 로그인(docs/modes.md): 워크스페이스(개발)는 늘 없음. 제품은 빌드할 때 고른 값(묶음의 PRODUCT_LOGIN, 빌드 기본 on — 파일이 없는 옛 묶음만 off).
# workspace.env의 WORKSPACE_AUTH는 읽지 않는다
WORKSPACE_AUTH=off
if [[ "${WORKSPACE_PRODUCT:-0}" == 1 && -f "$ROOT/PRODUCT_LOGIN" ]]; then
  [[ "$(tr -d '[:space:]' < "$ROOT/PRODUCT_LOGIN")" == on ]] && WORKSPACE_AUTH=on
fi
export WORKSPACE_AUTH
grep -qE '^[[:space:]]*WORKSPACE_AUTH=on' "$DATA/config/workspace.env" 2>/dev/null \
  && log "ignored WORKSPACE_AUTH in workspace.env (login: workspace none, product chosen at build)"

# ---- 2. 보드 상태 수집, 네트워크, 워커 준비 (root) -----------------------------------
# tegrastats는 root로 돌려야 EMC·NVENC·VIC·DLA 항목이 나온다. 최신 한 줄을 sysmon이 읽는다.
# 워커가 뜨기 전에 첫 줄이 생기도록 먼저 띄운다. 없거나 죽으면 sysmon이 직접 실행(일부 항목 없음)
COLLECT=""
rm -f "$DATA/run/tegrastats.line"
start_collect() {
  bash "$ROOT/install/bin/workspace-tegrastats-collect" "$DATA/run/tegrastats.line" 1000 &
  COLLECT=$!
  log "tegrastats collector started as root (pid $COLLECT)"
}
if command -v tegrastats >/dev/null; then
  start_collect
fi

if ! bash "$ROOT/install/bin/workspace-network-apply" "$DATA/config/network.conf"; then
  log "warning: network apply failed; continuing with current network"
fi
# 모든 워커 폴더의 type을 등록한다(워커 = 워커 폴더, 설정은 그 폴더의 config.json·presets/).
# 그래야 나중에 REST로 새 워커를 등록할 때 type을 찾는다
# 워커의 워크스페이스 연동 파일은 workers/<워커>/workspace/(예전 워커는 폴더 맨 위). _로 시작하는 폴더(틀)는 뺀다
for wdir in "$ROOT"/workers/*/; do
  name="$(basename "$wdir")"
  [[ "$name" == _* ]] && continue
  prep="${wdir}workspace/prepare.sh"
  [[ -f "$prep" ]] || prep="${wdir}prepare.sh"
  [[ -f "$prep" ]] || continue
  if ! WORKSPACE_ROOT="$ROOT" WORKSPACE_DATA="$DATA" bash "$prep"; then
    log "warning: worker $name prepare failed; its workers may not start"
  fi
done
chown -R "$OWNER_UID:$OWNER_GID" "$DATA"

# 워커 준비가 넘길 경로(PYTHONPATH, LD_LIBRARY_PATH). 같은 키는 ':'로 이어 붙인다
EXTRA_PYTHONPATH=""
EXTRA_LD=""
while IFS='=' read -r key value; do
  case "$key" in
    PYTHONPATH) EXTRA_PYTHONPATH="${EXTRA_PYTHONPATH:+$EXTRA_PYTHONPATH:}$value" ;;
    LD_LIBRARY_PATH) EXTRA_LD="${EXTRA_LD:+$EXTRA_LD:}$value" ;;
  esac
done < "$DATA/run/payload.env"

# ---- 3. 실행·감시 ---------------------------------------------------------------------
export WORKSPACE_DATA="$DATA" WORKSPACE_ROOT="$ROOT" PYTHONDONTWRITEBYTECODE=1
# 실행 중인 판(기준 O11): 제품 묶음이면 VERSION(설치한 판), 워크스페이스면 비움. 게이트웨이 /health 가 내보인다
WORKSPACE_RELEASE="$(cat "$ROOT/VERSION" 2>/dev/null || true)"  # 워크스페이스(개발)에는 VERSION 이 없다
export WORKSPACE_RELEASE
unset WORKSPACE_MANAGER_SETTINGS WORKSPACE_MANAGER_SOCKET

OWNER_HOME="$(getent passwd "$OWNER" | cut -d: -f6)"
alive() { [[ -n "${1:-}" ]] && kill -0 "$1" 2>/dev/null; }

stop_pid() {  # stop_pid <pid> <이름> <timeout s>
  local pid="$1" name="$2" timeout="$3" i
  alive "$pid" || return 0
  log "stopping $name (pid $pid)"
  kill -TERM "$pid" 2>/dev/null
  for (( i = 0; i < timeout * 10; i++ )); do
    alive "$pid" || { wait "$pid" 2>/dev/null; return 0; }
    sleep 0.1
  done
  log "$name did not stop in ${timeout}s, SIGKILL"
  kill -KILL "$pid" 2>/dev/null
  wait "$pid" 2>/dev/null
}

MGR="${MGR:-}" REST="${REST:-}" NGINX="${NGINX:-}"
shutdown() {
  stop_pid "$NGINX" nginx 5
  stop_pid "$REST" rest 5
  stop_pid "$MGR" manager 30      # Manager가 워커 → 매니저 → record-manager 순서로 정리(순서마다 stop_timeout)
  stop_pid "$COLLECT" tegrastats-collector 3
}

STOPPING=0
trap 'STOPPING=1' TERM INT
echo $$ > "$DATA/run/workspace-start.pid"

log "workspace=$ROOT data=$DATA user=$OWNER"

rm -f "$DATA/run/manager.sock"
# process-manager(design.md 6.3, docs/process-manager.md): C++ 확정 실행 파일 manager/bin/process-manager
# (개발 빌드는 WORKSPACE_MANAGER_BIN). 0.58부터 Python 판은 없다
MGR_BIN="${WORKSPACE_MANAGER_BIN:-$ROOT/manager/bin/process-manager}"
if [[ ! -x "$MGR_BIN" ]]; then
  log "manager: $MGR_BIN not found (release it: dev/release-worker.sh manager)"
  shutdown
  exit 1
fi
# 격리·상한(아키텍처 기준 C7·C8): 서비스(systemd Delegate=yes)로 돌면 맡겨진 cgroup 을 나눈다.
#   <칸>/shell      시작 셸·게이트웨이·nginx·수집기(root)
#   <칸>/m          워크스페이스 계정 몫 → m/manager(Manager), m/workers(워커 전체: 보드 RAM 85 %) → m/workers/<워커>(Manager 가 만듦)
# Manager·워커의 공통 조상(m)이 계정 것이라 계정 권한으로 워커를 제 칸에 넣는다. cgroup v2 가 없거나 서비스가 아니면 상한 없이
# (WORKSPACE_CGROUP_BASE: 시험에서 칸을 정해 줄 때)
CG_M=""
setup_cgroups() {
  local base="${WORKSPACE_CGROUP_BASE:-}"
  if [[ -z "$base" ]]; then
    [[ "$MODE" == --service && -f /sys/fs/cgroup/cgroup.controllers ]] || { log "cgroup: not a service or no cgroup v2; workers run without memory/cpu/pids limits"; return; }
    base="/sys/fs/cgroup$(awk -F: '$1 == "0" {print $3}' /proc/self/cgroup)"
  fi
  [[ -d "$base" && -w "$base" ]] || { log "cgroup: $base not writable (Delegate=yes?); workers run without limits"; return; }
  mkdir -p "$base/shell" "$base/m/manager" "$base/m/workers" || { log "cgroup: cannot create groups under $base"; return; }
  local p
  for p in $(cat "$base/cgroup.procs" 2>/dev/null); do echo "$p" > "$base/shell/cgroup.procs" 2>/dev/null; done  # 부모 칸에는 프로세스를 두지 않는다
  for d in "$base" "$base/m" "$base/m/workers"; do
    for c in memory cpu pids; do echo "+$c" 2>/dev/null > "$d/cgroup.subtree_control" || log "cgroup: controller $c not available in $d"; done
  done
  local total_kb  # 곱하기는 셸에서(64비트) — awk(mawk)는 2^31 이상을 8.2e+09 꼴로 찍어 아래 계산이 깨진다
  total_kb="$(awk '/^MemTotal:/ {print $2}' /proc/meminfo)"
  [[ "$total_kb" =~ ^[0-9]+$ && -f "$base/m/workers/memory.max" ]] && echo $(( total_kb * 1024 * 85 / 100 )) > "$base/m/workers/memory.max"  # 워커 전체가 보드를 다 쓰지 못하게
  chown -R "$OWNER_UID:$OWNER_GID" "$base/m"
  CG_M="$base/m"
  log "cgroup: workers under $CG_M/workers (memory.max $(cat "$CG_M/workers/memory.max" 2>/dev/null || echo ?))"
}
setup_cgroups

log "manager: $MGR_BIN"
(
  [[ -n "$CG_M" ]] && echo "$BASHPID" > "$CG_M/manager/cgroup.procs"  # exec 전에 Manager 칸으로
  exec env ${EXTRA_LD:+LD_LIBRARY_PATH="$EXTRA_LD"} HOME="$OWNER_HOME" USER="$OWNER" LOGNAME="$OWNER" \
    ${CG_M:+WORKSPACE_CGROUP="$CG_M/workers"} \
    setpriv --reuid="$OWNER_UID" --regid="$OWNER_GID" --init-groups \
    "$MGR_BIN" --data "$DATA"
) &
MGR=$!
for (( i = 0; i < 100; i++ )); do
  [[ -S "$DATA/run/manager.sock" ]] && break
  alive "$MGR" || break
  sleep 0.1
done
if [[ ! -S "$DATA/run/manager.sock" ]]; then
  log "manager did not start"
  shutdown
  exit 1
fi
log "manager started (pid $MGR)"

# 게이트웨이(화면·REST): 늘 띄운다(워커 개발 작업대, design.md 6.1·6.4, docs/gateway.md). C++ 실행 파일 gateway/bin/gateway
# (개발 빌드는 WORKSPACE_GATEWAY_BIN). 0.54부터 Python REST는 없다
GW_BIN="${WORKSPACE_GATEWAY_BIN:-$ROOT/gateway/bin/gateway}"
# 앞단 웹서버 nginx(docs/gateway.md 2장): nginx가 깔려 있으면 nginx가 포트를 갖고(화면 파일 직접, 요청 제한)
# 게이트웨이는 Unix 소켓만 연다. 끄려면 WORKSPACE_NGINX=off. 설정은 gateway/nginx/nginx.conf.in으로 데이터 폴더에 만든다
# (시스템 nginx 설정·서비스는 쓰지 않음). 설정 점검(nginx -t)에 실패하면 게이트웨이가 TCP로 직접 받는다
NGINX_BIN="$(command -v nginx 2>/dev/null || true)"
NG_DIR="$DATA/run/nginx"
GW_SOCK="$DATA/run/gateway.sock"
use_nginx=0
REST=""
start_rest() {
  if (( use_nginx )); then
    rm -f "$GW_SOCK"
    env HOME="$OWNER_HOME" USER="$OWNER" LOGNAME="$OWNER" WORKSPACE_GATEWAY_SOCKET="$GW_SOCK" WORKSPACE_GATEWAY_TCP=0 \
      setpriv --reuid="$OWNER_UID" --regid="$OWNER_GID" --init-groups "$GW_BIN" &
  else
    env HOME="$OWNER_HOME" USER="$OWNER" LOGNAME="$OWNER" \
      setpriv --reuid="$OWNER_UID" --regid="$OWNER_GID" --init-groups "$GW_BIN" &
  fi
  REST=$!
  log "gateway started (pid $REST)"
}
start_nginx() {
  local i
  for (( i = 0; i < 50; i++ )); do [[ -S "$GW_SOCK" ]] && break; alive "$REST" || break; sleep 0.1; done
  setpriv --reuid="$OWNER_UID" --regid="$OWNER_GID" --init-groups \
    "$NGINX_BIN" -p "$NG_DIR" -c "$NG_DIR/nginx.conf" -g 'daemon off;' &
  NGINX=$!
  log "nginx started (pid $NGINX; settings tab changes to HTTPS/login re-render and reload it: gateway/nginx/apply.sh)"
}
if [[ ! -x "$GW_BIN" ]]; then
  log "gateway: $GW_BIN not found; no REST/UI (manager keeps running). Release it: dev/release-worker.sh gateway"
else
  if [[ -n "$NGINX_BIN" && "${WORKSPACE_NGINX:-on}" != off ]]; then
    # 설정 만들기·점검은 gateway/nginx/apply.sh(docs/live-settings.md): 설정 탭 바로 적용과 같은 스크립트·같은 계정.
    # workspace.env의 HTTPS(docs/https.md: 사용자 인증서 또는 보드 자체 서명 <데이터>/config/tls/)·로그인(/media/ 막기,
    # docs/media-auth.md)을 읽어 render.sh로 만들고 nginx -t. 실패하면 개발에서는 TCP 직결, 제품은 보안 머리·HTTPS 없이 열지 않고 종료
    mkdir -p "$NG_DIR"
    chown -R "$OWNER_UID:$OWNER_GID" "$NG_DIR"
    if env HOME="$OWNER_HOME" NGINX_BIN="$NGINX_BIN" setpriv --reuid="$OWNER_UID" --regid="$OWNER_GID" --init-groups \
         bash "$ROOT/gateway/nginx/apply.sh" "$DATA" "$ROOT" "$GW_SOCK" 2>&1 | sed 's/^/workspace-start: /'; [[ ${PIPESTATUS[0]} -eq 0 ]]; then
      use_nginx=1
    elif [[ "${WORKSPACE_PRODUCT:-0}" == 1 ]]; then
      log "error: nginx config test failed in product mode; refusing plain TCP fallback"
      shutdown
      exit 1
    else
      log "nginx: config test failed, gateway listens on TCP itself"
    fi
  elif [[ "${WORKSPACE_PRODUCT:-0}" == 1 && "${WORKSPACE_NGINX:-on}" != off ]]; then
    log "error: nginx is required in product mode (install nginx or set WORKSPACE_NGINX=off explicitly)"
    shutdown
    exit 1
  fi
  if (( use_nginx )); then
    log "gateway: behind nginx ($GW_BIN, $GW_SOCK)"
  else
    log "gateway: $GW_BIN (TCP ${WORKSPACE_REST_BIND:-0.0.0.0}:${WORKSPACE_REST_PORT:-8080})"
  fi
  start_rest
fi
(( use_nginx )) && start_nginx

# 다시 띄우기(아키텍처 기준 C1·C4): 게이트웨이·nginx·tegrastats 수집기가 죽으면 늘어나는 간격(2 → 4 → … → 30 s)으로 다시.
# 한 번 뜬 뒤 60 s 넘게 살았으면 간격을 처음부터. Manager 가 죽으면 전체를 내린다(워커 상태를 아는 곳이 없어진다 —
# 서비스가 다시 시작한다: 개발 Restart=on-failure, 제품 Restart=always)
declare -A RESTART_DELAY=() RESTART_DUE=() STARTED_AT=()
STARTED_AT[rest]=$SECONDS; STARTED_AT[nginx]=$SECONDS; STARTED_AT[collect]=$SECONDS
restart_later() {  # restart_later <이름> <무엇을 잃는지>
  local name="$1" d="${RESTART_DELAY[$1]:-0}"
  (( SECONDS - ${STARTED_AT[$1]:-0} >= 60 )) && d=0
  d=$(( d == 0 ? 2 : (d * 2 > 30 ? 30 : d * 2) ))
  RESTART_DELAY[$name]=$d
  RESTART_DUE[$name]=$(( SECONDS + d ))
  log "$name exited ($2); starting again in ${d}s"
}
TIMER=""
code=0
while (( ! STOPPING )); do
  # 다시 띄울 것이 있으면 그 시각에 깨어날 타이머(wait -n 이 자식 하나가 끝날 때 돌아온다)
  if (( ${#RESTART_DUE[@]} )) && ! alive "$TIMER"; then
    next=""
    for n in "${!RESTART_DUE[@]}"; do [[ -z "$next" || ${RESTART_DUE[$n]} -lt $next ]] && next=${RESTART_DUE[$n]}; done
    sleep $(( next > SECONDS ? next - SECONDS : 0 )) &
    TIMER=$!
  fi
  wait -n 2>/dev/null
  (( STOPPING )) && break
  if ! alive "$MGR"; then
    log "manager exited; stopping all (the service starts again)"
    code=1
    break
  fi
  if [[ -n "$REST" ]] && ! alive "$REST"; then
    REST=""
    restart_later rest "no REST/UI meanwhile; manager keeps running"
  fi
  if [[ -n "$NGINX" ]] && ! alive "$NGINX"; then
    NGINX=""
    restart_later nginx "gateway keeps running on its socket only meanwhile"
  fi
  if [[ -n "$COLLECT" ]] && ! alive "$COLLECT"; then
    COLLECT=""
    restart_later collect "sysmon falls back to its own tegrastats meanwhile"
  fi
  for n in "${!RESTART_DUE[@]}"; do
    (( SECONDS >= RESTART_DUE[$n] )) || continue
    unset "RESTART_DUE[$n]"
    STARTED_AT[$n]=$SECONDS
    case "$n" in
      rest) start_rest ;;
      nginx) start_nginx ;;
      collect) start_collect ;;
    esac
  done
done
alive "$TIMER" && kill "$TIMER" 2>/dev/null

shutdown
rm -f "$DATA/run/workspace-start.pid"
log "stopped"
exit "$code"
