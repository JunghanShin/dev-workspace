# 함수 실행 기록(dev/map) — 명령줄 오류 길 판: 시험·판들이 늘 맞는 인자로만 띄워 안 지나던 게이트웨이·매니저·worker-cli 의
# 도움말·모르는 인자·값 없는 인자·틀린 수, WORKSPACE_ROOT 없이 뜬 게이트웨이(실행 파일 위치에서 뿌리 찾기), worker-cli 가
# 워커 id 로 소켓·스트림 자리를 만들고(값 글자 → JSON), 스트림을 보다가 SIGINT 로 멈추는 길.
# 일반 사용자로, 계측 빌드(DWMAP_BUILD, 기본 /out/ibuild) 실행 파일로:
#   docker exec -u tester -e DWMAP_TRACE=/out/trace9p dwmap9p bash /src/dev/map/linux/cli_run.sh
set -u
B=${DWMAP_BUILD:-/out/ibuild}; export DWMAP_TRACE=${DWMAP_TRACE:-/out/trace9}
GW=$B/gateway/gateway; PM=$B/manager/process-manager
CLI=$(ls $B/libworker/worker-cli $B/monitor/lib/libworker/worker-cli 2>/dev/null | head -1)
T=$(mktemp -d /tmp/cli9-XXXXXX); trap 'rm -rf "$T"' EXIT
r() { local n=$1; shift; "$@" >"$T/out" 2>&1; echo "$n rc=$? $(tail -1 "$T/out" | cut -c1-110)"; }
r gw_unknown      $GW --bogus
r gw_ambiguous    $GW --p
r gw_no_value     $GW --port
r gw_bad_int      $GW --port=x
r pm_help         $PM --help
r pm_unknown      $PM --bogus
r cli_help        $CLI --help
r cli_bad_opt     $CLI -x
r cli_no_socket   $CLI status
r cli_id_status   env WORKSPACE_DATA=$T $CLI --worker nope status
r cli_id_call     env WORKSPACE_DATA=$T $CLI --worker nope call some.cmd n=3 s=text b=true
r cli_id_watch    env WORKSPACE_DATA=$T $CLI --worker nope watch
# 실행 파일 위치에서 뿌리(WORKSPACE_ROOT 없음): 잠깐 띄웠다 내림
env -u WORKSPACE_ROOT WORKSPACE_DATA=$T/gwdata WORKSPACE_REST_PORT=18555 WORKSPACE_MANAGER_SOCKET=$T/none.sock $GW >"$T/gw.log" 2>&1 &
g=$!; sleep 2; kill -TERM $g; wait $g; echo "gw_default_root rc=$? $(grep -m1 'listening' "$T/gw.log" | cut -c1-110)"
# 스트림을 보다가 SIGINT: 줄을 주는 가짜 스트림 소켓
python3 - "$T/stream.sock" <<'PY' &
import socket, sys, time
s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM); s.bind(sys.argv[1]); s.listen(1)
c, _ = s.accept()
for i in range(50):
    try:
        c.sendall(b'{"t": "2026-12-23T00:00:00Z", "topic": "x", "v": {"n": %d}}\n' % i)
    except OSError:
        break
    time.sleep(0.1)
PY
p=$!; sleep 0.5
$CLI --stream "$T/stream.sock" watch >"$T/w.out" 2>&1 &
w=$!; sleep 1.5; kill -INT $w; wait $w; echo "cli_watch_sigint rc=$? lines=$(wc -l <"$T/w.out")"
kill $p 2>/dev/null; wait $p 2>/dev/null
# 워커를 직접(시작 셸·매니저 없이): id 없는 설정 → 파일 이름이 id(단독 판) / WORKSPACE_WORKER_ID(워크스페이스 판),
# 떠 있는 동안 SIGHUP → 바로 적용 설정 다시 읽기(Host::reload_file). 판들은 늘 id 를 적은 설정·매니저 경유라 안 지나던 길
printf '{"source": {}, "processor": {}}\n' > "$T/myw.json"
for b in OFF ON; do E=$B/workers__template-$b/example-worker
  for ev in "" "WORKSPACE_WORKER_ID=envid"; do
    env $ev WORKSPACE_DATA="$T/d" "$E" --config "$T/myw.json" > "$T/ew.out" 2>&1 &
    e=$!; sleep 1.5; kill -HUP $e 2>/dev/null; sleep 1; kill -TERM $e 2>/dev/null; wait $e
    echo "worker_direct_${b}${ev:+_env} rc=$? $(grep -m1 -o 'example-worker [a-z]*: modules\|config v[0-9]* applied live[^|]*\|framebus socket [^:]*' "$T/ew.out" | tail -1)"
  done
done
# Python 워커 틀의 안 지나던 길(잘못된 인자·워크스페이스 밖 소켓 자리·fileno·connected·밀린 구독자 끊기)
python3 /src/dev/map/linux/pyworker_probe.py 2>&1 | sed 's/^/pyworker_probe: /'
exit 0  # 위 wait 는 내린 가짜 스트림의 143 — 판 결과는 줄마다 rc
