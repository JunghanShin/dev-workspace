#!/bin/bash
# 단독 설치 검사(libworker PROTOCOL.md): 틀 워커를 install-standalone.sh로 폴더 하나에 설치하고
# 앞에서 띄워 systemd 알림(READY=1·WATCHDOG=1, NOTIFY_SOCKET)·worker-cli 명령·스트림을 확인한다. dev/check.sh가 부른다.
# 기준 A8(이식 가능) 가운데 '워크스페이스(Manager) 없이 폴더 하나로 혼자 뜬다'까지: 설치·기동 알림·명령·스트림·SIGTERM 종료.
# 기능 시험(연동을 끈 빌드의 ctest)은 dev/check.sh 의 WORKER_WORKSPACE=OFF 가 본다
#
#   dev/standalone-check.sh [작업 폴더]     (기본 /tmp/workspace-check/<저장소>/standalone)
set -uo pipefail
ROOT="$(cd "$(dirname "$(readlink -f "$0")")/.." && pwd)"
D="${1:-/tmp/workspace-check/$(basename "$ROOT")/standalone}"
rm -rf "${D:?}"; mkdir -p "$D/run"
bad() { echo "standalone: $*"; exit 1; }

bash "$ROOT/workers/_template/lib/libworker/tools/standalone/install-standalone.sh" "$ROOT/workers/_template" \
  --dest "$D" --id ex1 >"$D/install.log" 2>&1 || { tail -5 "$D/install.log"; bad "install failed"; }
I="$D/_template"
for f in bin/example-worker bin/worker-cli config.json io/PROTOCOL.md io/common.json io/self.json _template.service run.sh; do
  [[ -e "$I/$f" ]] || bad "missing $f"
done
grep -q "^Type=notify" "$I/_template.service" || bad "service is not Type=notify"

export XDG_RUNTIME_DIR="$D/run"
python3 - "$D/run/notify" >"$D/notify.txt" <<'PY' &
import socket, sys, time
s = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM); s.bind(sys.argv[1]); s.settimeout(0.5)
got, end = [], time.time() + 4
while time.time() < end:
    try: got.append(s.recv(256).decode())
    except socket.timeout: pass
print(" ".join(got))
PY
rx=$!
for _ in $(seq 20); do [[ -S "$D/run/notify" ]] && break; sleep 0.1; done
NOTIFY_SOCKET="$D/run/notify" "$I/run.sh" >"$D/worker.log" 2>&1 &
w=$!
trap 'kill $w $rx 2>/dev/null' EXIT
for _ in $(seq 30); do [[ -S "$D/run/ex1.sock" ]] && break; sleep 0.1; done
"$I/bin/worker-cli" --worker ex1 status >"$D/status.json" 2>&1 || bad "worker-cli status failed: $(cat "$D/status.json")"
grep -q '"id": "ex1"' "$D/status.json" || bad "status has no id ex1"
"$I/bin/worker-cli" --worker ex1 call source.set_rate hz=20 >/dev/null 2>&1 || bad "worker-cli call failed"
"$I/bin/worker-cli" --worker ex1 call nope >/dev/null 2>&1 && bad "unknown command did not fail"
timeout 2 "$I/bin/worker-cli" --worker ex1 watch source >"$D/watch.txt" 2>/dev/null
grep -q '^source {' "$D/watch.txt" || bad "no stream line for topic source"
wait $rx
n="$(cat "$D/notify.txt")"
[[ " $n " == *" READY=1 "* ]] || bad "no READY=1 on NOTIFY_SOCKET (got: $n)"
[[ "$(grep -o 'WATCHDOG=1' <<<"$n" | wc -l)" -ge 2 ]] || bad "fewer than 2 WATCHDOG=1 (got: $n)"
[[ "$n" != *"id="* ]] || bad "extra fields sent to systemd (got: $n)"
# 기준 C6 가운데 'SIGTERM 에 깨끗이 끝난다(종료 코드 0)'까지 — 걸린 시간 상한은 여기서 안 잰다
kill -TERM $w; wait $w; rc=$?
(( rc == 0 )) || bad "worker exit $rc on SIGTERM"
echo "standalone: OK (install, notify, worker-cli status/call/watch, SIGTERM)"
