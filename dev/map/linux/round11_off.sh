# 함수 실행 기록(dev/map) — 11차 판(워크스페이스 밖 빌드): 같은 이름의 두 갈래(libworker standalone.cpp / workspace.cpp) 중
# 9·10차 판이 standalone 쪽을 한 번도 안 지난 자리를, WORKER_WORKSPACE=OFF 로 빌드해 지나게 한다.
#   bash round11_off.sh build   — 계측판으로 빌드(/out/ibuild/*-OFF11). DWMAP_MODE=func 환경(func_env.sh)을 따른다
#   bash round11_off.sh run     — 시험·단독 실행(기록은 DWMAP_TRACE)
#     libworker 단위 시험(OFF) · replay 시험 + 원천 id 로 녹화(기본 소켓) · 영상 탭 켜기 · record 찾기(분할 장부 폴더)
#     · peer 가 명령 입구(WORKSPACE_PEERS_FILE)로 감싸 보냄
set -u
[[ "${DWMAP_MODE:-}" == func ]] && source /src/dev/map/linux/func_env.sh
what=${1:-build}
O=/out/ibuild; W=/out/off11; LOG=/out/round11_off.log  # 사본은 저장소와 같은 꼬리 경로(workers/…, managers/…)로 — 기록 대조가 꼬리로 맞춘다
say() { echo "$*" | tee -a "$LOG"; }
if [[ $what == build ]]; then
  : > "$LOG"; rm -rf $W; mkdir -p $W
  # 워크스페이스 밖에서 쓰는 사본: workspace/ 폴더를 뗀다(각 CMakeLists 의 안내대로)
  mkdir -p $W/workers $W/managers
  cp -r /src/workers/replay $W/workers/replay; rm -rf $W/workers/replay/workspace $W/workers/replay/build
  cp -r /src/managers/record $W/managers/record; rm -rf $W/managers/record/workspace $W/managers/record/build
  cp -rL /out/ws/workers/vidw $W/workers/vidw 2>/dev/null; rm -rf $W/workers/vidw/workspace $W/workers/vidw/build
  for t in "libworker /src/workers/_template/lib/libworker" "replay $W/workers/replay" "record $W/managers/record" "vidw $W/workers/vidw"; do
    set -- $t; b=$O/$1-OFF11
    if cmake -S $2 -B $b -DWORKER_WORKSPACE=OFF -DCMAKE_BUILD_TYPE=Debug > $b.cfg.log 2>&1 && cmake --build $b -j8 > $b.build.log 2>&1
    then say "$1 OFF build OK"; else say "$1 OFF build FAIL"; fi
  done
  exit 0
fi
T=$(mktemp -d); export XDG_RUNTIME_DIR=$T
unset WORKSPACE_DATA WORKSPACE_MANAGER_SOCKET WORKSPACE_NOTIFY_SOCKET
( cd $O/libworker-OFF11 && ctest --timeout 120 > $T/ctest.log 2>&1; say "libworker OFF ctest rc=$? $(grep -o '[0-9]*% tests passed.*' $T/ctest.log)" )
( cd $O/replay-OFF11 && ctest --timeout 120 > $T/ctest2.log 2>&1; say "replay OFF ctest rc=$? $(grep -o '[0-9]*% tests passed.*' $T/ctest2.log)" )
# libworker OFF 의 시험(test_libworker)은 OFF 를 모른다: 명령 입구 감싸기 시험(command_client_via_entry)이 OFF 에선 입구로
# 안 가서 실패하고, 그 시험의 가짜 입구 스레드가 accept 에서 끝없이 기다려 시험 전체가 끝나지 않는다(결함 27).
# 판이 바깥에서 그 가짜 입구에 한 번 붙어 풀어 주고 나머지 시험을 끝까지 돌린다(저장소 코드는 그대로)
( cd $O/libworker-OFF11 && mkdir -p $T/lw && XDG_RUNTIME_DIR=$T/lw timeout 300 ./test_libworker > $T/lw.log 2>&1 & echo $! > $T/lw.pid
  for _ in $(seq 1 280); do
    for g in /tmp/lw-entry-*/run/cmd/gate.sock; do
      # 한 줄 보내고 답을 끝까지 읽는다(먼저 끊으면 가짜 입구의 답 쓰기가 SIGPIPE 로 시험 전체를 죽인다 — exit 141 로 확인)
      [[ -S $g ]] && python3 -c 'import socket,sys
c = socket.socket(socket.AF_UNIX); c.settimeout(5); c.connect(sys.argv[1]); c.sendall(b"{\"cmd\": \"get_status\"}\n")
try:
    while c.recv(65536): pass
except OSError: pass
c.close()' "$g" 2>/dev/null && echo "unblocked $g" >> $T/lw.unblock
    done
    kill -0 $(cat $T/lw.pid) 2>/dev/null || break; sleep 1
  done; wait
  say "libworker OFF test (unblocked $(wc -l < $T/lw.unblock 2>/dev/null || echo 0)): $(grep -c '^FAIL' $T/lw.log) FAIL lines, last: $(tail -1 $T/lw.log | cut -c1-100)" )
( cd $O/record-OFF11 && ctest --timeout 120 > $T/ctest3.log 2>&1; say "record OFF ctest rc=$? $(grep -o '[0-9]*% tests passed.*' $T/ctest3.log)" )
cmd() {  # cmd <소켓> <JSON 한 줄>
  python3 - "$1" "$2" <<'PY'
import socket, sys
c = socket.socket(socket.AF_UNIX); c.settimeout(5); c.connect(sys.argv[1]); c.sendall(sys.argv[2].encode() + b"\n")
b = b""
while not b.endswith(b"\n"):
    d = c.recv(65536)
    if not d: break
    b += d
print(b.decode()[:160])
PY
}
wait_sock() { for _ in $(seq 1 50); do [[ -S $1 ]] && return 0; sleep 0.1; done; return 1; }
EX=/out/ibuild/workers__template-OFF/example-worker
# 녹화: 원천 워커 id 만 주면 기본 소켓(standalone default_socket) — 원천은 예제 워커
printf '{"id": "src11", "config": {"source": {}, "processor": {}}}\n' > $T/s.json
$EX --config $T/s.json > $T/s.out 2>&1 & s=$!
printf '{"id": "rpo11", "config": {"replay": {}}}\n' > $T/r.json
$O/replay-OFF11/replay-worker --config $T/r.json > $T/r.out 2>&1 & r=$!
wait_sock $T/rpo11.sock; wait_sock $T/src11.sock
say "replay OFF record: $(cmd $T/rpo11.sock '{"cmd": "replay.record_start", "args": {"name": "o1", "source": "src11", "seconds": 1}}')"
sleep 2; kill $r; wait $r
# 기록 매니저 OFF: 찾기(분할 — 장부 폴더를 데이터 폴더에서 찾음)
printf '{"id": "reo11", "config": {"record": {"dir": "%s/rec"}}}\n' $T > $T/re.json
$O/record-OFF11/record-manager --config $T/re.json > $T/re.out 2>&1 & p=$!
wait_sock $T/reo11.sock; say "record OFF find: $(cmd $T/reo11.sock '{"cmd": "record.find", "args": {}}')"; kill $p; wait $p
# 영상 OFF: 탭을 켬(프레임 소켓 기본 경로)
printf '{"id": "vwo11", "config": {"source": {}, "processor": {}, "peer": {}, "tap": {"enabled": true, "source": "rtsp://127.0.0.1:1/c", "width": 16, "height": 16, "pixel": "GRAY8", "gst_launch": "/nonexistent/gst", "retry_sec": 1}}}\n' > $T/v.json
$O/vidw-OFF11/vidw-worker --config $T/v.json > $T/v.out 2>&1 & v=$!
wait_sock $T/vwo11.sock; sleep 1; say "vidw OFF tap: $(cmd $T/vwo11.sock '{"cmd": "get_status"}' | cut -c1-80)"; kill $v; wait $v
# peer 가 명령 입구로 감쌈: peers 파일의 entry → 입구 워커 명령 소켓(standalone default_command_socket)
echo '{"entry": {"id": "ent11"}, "guard": "off", "peers": {}}' > $T/peers.json  # 검사 끔(판의 셸이 보냄)
printf '{"id": "peo11", "config": {"source": {}, "processor": {}, "peer": {"peer": "src11"}}}\n' > $T/pe.json
WORKSPACE_PEERS_FILE=$T/peers.json $EX --config $T/pe.json > $T/pe.out 2>&1 & q=$!
wait_sock $T/peo11.sock; say "peer via entry: $(cmd $T/peo11.sock '{"cmd": "peer.set_rate", "args": {"hz": 4}}' | cut -c1-100)"
kill $q; wait $q; kill $s; wait $s
rm -rf $T
