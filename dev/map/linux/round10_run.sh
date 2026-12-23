# 함수 실행 기록(dev/map) — 10차 판: 9차까지 부르는 곳은 있는데 어느 판·시험도 안 지난 함수를 실제로 지나게 한다.
#   데이터 폴더 없이 뜬 게이트웨이의 쓰기 요청(NoRecorder), 실수 하한 밑 설정 값(스키마 오류 글의 fmt_g),
#   peer reset 명령(SeqTracker::reset), helper 명령 설정(source split), 녹화 폴더 못 만듦(replay err),
#   스트림 워커가 목록에서 빠짐(status Health::forget_stream), 실행 이름에 '/' 없는 워커(process-manager env_get).
# 계측 빌드(DWMAP_BUILD, 기본 /out/ibuild)·함수 기록(DWMAP_TRACE)으로, 일반 사용자(tester)가 root 의 ui_run.sh 뒤에:
#   docker exec -u tester -e DWMAP_MODE=func -e DWMAP_TRACE=/out/trace10 <컨테이너> bash /src/dev/map/linux/round10_run.sh [keep]
set -u
[[ "${DWMAP_MODE:-}" == func ]] && source /src/dev/map/linux/func_env.sh
KEEP=${1:-}
D=/home/tester/wsdata-r10; LOG=/out/round10.log
rm -rf "$D"; : > "$LOG"
[[ -d /out/ws/workers/example ]] || { echo "먼저 root 로 ui_run.sh" | tee -a "$LOG"; exit 2; }
cd /out/ws || exit 2
say() { echo "$*" | tee -a "$LOG"; }

# 실행 이름에 '/' 가 없는 워커(폴더 이름 pathw 로 자동 등록): 예제 워커 실행 파일을 PATH 에 두고 exec 에 이름만
P=/tmp/pathw10; mkdir -p $P; ln -sf ${DWMAP_BUILD:-/out/build}/workers__template-ON/example-worker $P/example-worker
python3 - <<'PY'
import json, shutil
src, dst = "/out/ws/workers/_template", "/out/ws/workers/pathw"
shutil.rmtree(dst, ignore_errors=True)
shutil.copytree(src, dst, ignore=shutil.ignore_patterns("build", "panel", "test"), symlinks=True)
p = dst + "/workspace/worker-types.json"; d = json.load(open(p))
t = dict(d["example_worker"])
t["exec"] = ["example-worker"]; t.pop("exec_candidates", None)
json.dump({"pathw_worker": t}, open(p, "w"), ensure_ascii=False, indent=1)
PY
export PATH=$P:$PATH WORKSPACE_MANAGER_BIN=${DWMAP_BUILD:-/out/build}/manager/process-manager \
       WORKSPACE_GATEWAY_BIN=${DWMAP_BUILD:-/out/build}/gateway/gateway WORKSPACE_DATA=$D
http() {  # http <방법> <경로> [본문] → 상태와 본문 앞부분
  python3 - "$@" <<'PY'
import sys, urllib.request, urllib.error
m, u = sys.argv[1], "http://127.0.0.1:8080" + sys.argv[2]
b = sys.argv[3].encode() if len(sys.argv) > 3 else None
try:
    with urllib.request.urlopen(urllib.request.Request(u, data=b, method=m, headers={"Content-Type": "application/json"}), timeout=15) as r:
        print(r.status, r.read()[:300].decode("utf-8", "replace"))
except urllib.error.HTTPError as e:
    print(e.code, e.read()[:300].decode("utf-8", "replace"))
except Exception as e:
    print("ERR", e)
PY
}
bash dev/workspace-dev.sh >> /out/round10.ws.log 2>&1 &
for _ in $(seq 1 60); do [[ "$(http GET /health)" == 200* ]] && break; sleep 1; done
sleep 8
say "workers: $(http GET /workers | cut -c1-200)"

# 1) 실행 이름에 '/' 없는 워커(process-manager exec_paths → env_get PATH)
say "pathw start: $(http POST /workers/pathw/start '{}' | cut -c1-60)"; sleep 5
say "pathw exec: $(http GET /workers/pathw | grep -o '"exec": "[^"]*"')"
http POST /workers/pathw/stop '{}' > /dev/null
# 2) 실수 하한 밑 값(스키마 오류 글 fmt → fmt_g)
say "rate below min: $(http PUT /workers/example/config '{"source": {"rate_hz": 0.01}, "processor": {}}' | cut -c1-160)"
# 3) peer reset 명령(SeqTracker::reset) · helper 명령(source split)
say "example start: $(http POST /workers/example/start '{}' | cut -c1-40)"; sleep 4
say "peer.reset: $(http POST /workers/example/command '{"cmd": "peer.reset", "args": {}}' | cut -c1-80)"
say "helper_cmd: $(http PUT /workers/example/config '{"source": {"helper_cmd": "sleep 30"}, "processor": {}}' | cut -c1-40)"; sleep 6
# 4) 녹화 폴더를 못 만듦(replay mkdir 오류)
http PUT /workers/replay/config '{"replay": {"dir": "/root/dwmap10-rec"}}' > /dev/null
http POST /workers/replay/start '{}' > /dev/null; sleep 5
say "record_start: $(http POST /workers/replay/command '{"cmd": "replay.record_start", "args": {"name": "t1", "source": "example", "seconds": 2}}' | cut -c1-80)"; sleep 4
say "record error: $(python3 - <<'PY'
import json, urllib.request
r = urllib.request.Request("http://127.0.0.1:8080/workers/replay/command", data=b'{"cmd": "get_status", "args": {}}',
                           method="POST", headers={"Content-Type": "application/json"})
d = json.load(urllib.request.urlopen(r, timeout=10))
print(d.get("replay", d).get("recording", {}).get("error", ""))
PY
)"
http POST /workers/replay/stop '{}' > /dev/null; http POST /workers/example/stop '{}' > /dev/null
# 5) 데이터 폴더 없이 뜬 게이트웨이의 쓰기 요청(NoRecorder::record)
env -u WORKSPACE_DATA WORKSPACE_ROOT=/out/ws WORKSPACE_REST_PORT=18556 WORKSPACE_MANAGER_SOCKET=$D/run/manager-rest.sock \
    ${DWMAP_BUILD:-/out/build}/gateway/gateway > /tmp/gw10.log 2>&1 & g=$!; sleep 2
say "no-data gateway write: $(python3 - <<'PY'
import json, urllib.request, urllib.error
r = urllib.request.Request("http://127.0.0.1:18556/workers/example/autostart", data=json.dumps({"autostart": False}).encode(),
                           method="PUT", headers={"Content-Type": "application/json"})
try:
    print(urllib.request.urlopen(r, timeout=10).status)
except urllib.error.HTTPError as e:
    print(e.code)
PY
)"
kill $g; wait $g 2>/dev/null
T=$(mktemp -d)
# 6) 스레드 실패(WorkerThread::name ← failed): 발행 스레드의 poll 을 실패시킨다(trace/fault_poll.c)
gcc -shared -fPIC -O1 -o $T/fp.so /src/dev/map/trace/fault_poll.c -ldl -lpthread
printf '{"id": "faultw", "source": {}, "processor": {}}\n' > $T/f.json
LD_PRELOAD=$T/fp.so DWMAP_FAULT_THREAD=source.pub timeout 20 ${DWMAP_BUILD:-/out/build}/workers__template-OFF/example-worker --config $T/f.json > $T/f.out 2>&1
say "thread failure: rc=$? $(grep -o 'source failed: [^:]*' $T/f.out)"
# 7) 스트림 목록이 줄어듦(status Health::forget_stream): 워크스페이스에서는 '*' 목록이 판 도중 안 줄어 입력 파일을 직접 고친다
X=${DWMAP_BUILD:-/out/build}/managers_status/status-manager
echo '{"many": {"streams": [{"worker": "wa"}, {"worker": "wb"}]}}' > $T/in.json
printf '{"id": "status-probe", "config": {}}\n' > $T/s.json
WORKSPACE_INPUTS_FILE=$T/in.json $X --config $T/s.json > $T/s.out 2>&1 & p=$!; sleep 3
echo '{"many": {"streams": [{"worker": "wa"}]}}' > $T/in.json; sleep 4; kill -TERM $p; wait $p
say "status shrink: rc=$?"
# 8) 탐침 워커(기본 handle·reconfigure·metrics, 출력 단계 지표, Subscriber·CommandClient 두 인자 생성자)
PB=${DWMAP_BUILD:-/out/build}/probe10
cmake -S /src/dev/map/linux/probe_worker -B $PB -DCMAKE_BUILD_TYPE=Debug > $PB.cfg.log 2>&1 && cmake --build $PB -j4 > $PB.build.log 2>&1 || say "probe build failed"
python3 /src/dev/map/linux/notify_sink.py $T/n.sock 9 > $T/n.out & k=$!; sleep 0.5
printf '{"id": "probe10", "config": {"plain": {}, "probe": {}}}\n' > $T/p.json
env -u WORKSPACE_DATA WORKSPACE_NOTIFY_SOCKET=$T/n.sock $PB/probe-worker --config $T/p.json > $T/p.out 2>&1 & p=$!; sleep 3
$PB/libworker/worker-cli --socket /tmp/probe10.sock call plain.nothing > /dev/null
printf '{"id": "probe10", "config_version": 1, "config": {"plain": {"x": 1}, "probe": {}}}\n' > $T/p.json; kill -HUP $p; sleep 2
kill -TERM $p; wait $p; wait $k
say "probe: $(grep -o 'cannot apply without restart' $T/p.out) | $(grep -o 'probe_tx_q_max=[0-9]*' $T/n.out)"
rm -rf $T
if [[ "$KEEP" == keep ]]; then say "kept"; exit 0; fi
pkill -f workspace-dev.sh; sleep 4; pkill -u tester -f "process-manager|gateway|-worker|-manager|sysmon|nginx"; sleep 2
exit 0
