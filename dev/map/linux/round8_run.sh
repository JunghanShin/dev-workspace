# 통로 실행 기록(dev/map) — 8차 판: 7차까지 안 지난 자리를 실제로 지나게 한다.
#   영상 워커의 바깥 도구를 PATH 의 이름 그대로(ffmpeg·gst-launch-1.0)로 띄우고 stream.stop·start 명령,
#   단계 마감(stages.<모듈>.<역할>.deadline_ms → <단계>_misses 지표), 프리셋 고른 채 저장·적용(presets/<이름>/config·apply),
#   매니저 연동 조회(GET /integration → get_integration), 게이트웨이가 내주는 shell.html·공용 패널 panel.json,
#   기록 찾기 도중 줄어든 파일(record failed), 설정 매니저 판본 어긋남(BUILD sha 를 바꾼 사본 → mismatch, 화면 overview 가 그림).
# 일반 사용자(tester)로, 특권 컨테이너 dwmap-r8 에서(팬 지표는 root 가 먼저 /sys/class/hwmon 에 가짜 팬을 bind 해 둔다 — root_run.sh):
#   docker exec dwmap-r8 bash /src/dev/map/linux/ui_run.sh          (root: 작업 사본 /out/ws·계측 JS /out/jsi)
#   docker exec -u tester dwmap-r8 bash /src/dev/map/linux/round8_run.sh [keep]
#   keep 이면 워크스페이스를 띄운 채 끝낸다(이어서 브라우저로 화면 판 — 화면 JS 기록은 /out/jsi 계측 사본)
# 작업 사본(/out/ws, ui_run.sh 가 만듦)만 바꾼다.
set -u
[[ "${DWMAP_MODE:-}" == func ]] && source /src/dev/map/linux/func_env.sh  # 판 안 빌드도 계측판으로(아래 통로 기록기 뒤에 한 번 더)
KEEP=${1:-}
C=/out/chan-r8; D=/home/tester/wsdata-r8; LOG=/out/round8.log
rm -rf "$C" "$D"; mkdir -p "$C"; : > "$LOG"
[[ -d /out/ws/workers/example ]] || { echo "먼저 root 로 ui_run.sh (작업 사본·계측 JS)" | tee -a "$LOG"; exit 2; }
cd /out/ws || exit 2
say() { echo "$*" | tee -a "$LOG"; }

# 영상 워커 vidw(7차 video_run.sh 와 같은 차림)
bash dev/new-worker.sh --video vidw >> "$LOG" 2>&1 || { say "new-worker failed"; exit 2; }
W=/out/ws/workers/vidw
python3 - "$W" <<'PY'
import json, re, sys
w = sys.argv[1]
p = w + "/CMakeLists.txt"; t = open(p).read()
t = t.replace("add_subdirectory(lib/libframebus)", "add_subdirectory(lib/libframebus)\nadd_subdirectory(lib/libvideo)", 1)
t = re.sub(r"target_link_libraries\((vidw-worker) PRIVATE ([^)]*)\)", r"target_link_libraries(\1 PRIVATE \2 video)", t, count=1)
open(p, "w").write(t)
p = w + "/src/main.cpp"; t = open(p).read()
t = t.replace('#include "peer/module.hpp"', '#include "peer/module.hpp"\n#include "video/module.hpp"\n#include "video/tap.hpp"', 1)
t = t.replace("host.add<peer::Module>();", "host.add<peer::Module>();\n    host.add<video::StreamsModule>();\n    host.add<video::TapModule>();", 1)
open(p, "w").write(t)
p = w + "/io/self.json"; d = json.load(open(p))
d["include"] = ["lib/libvideo/io/stream.json", "lib/libvideo/io/tap.json"]
json.dump(d, open(p, "w"), ensure_ascii=False, indent=1)
PY
cmake -S "$W" -B ${DWMAP_BUILD:-/out/build}/vidw8 -DWORKER_WORKSPACE=ON -DCMAKE_BUILD_TYPE=Debug > ${DWMAP_BUILD:-/out/build}/vidw8.cfg.log 2>&1 &&
  cmake --build ${DWMAP_BUILD:-/out/build}/vidw8 -j4 --target vidw-worker > ${DWMAP_BUILD:-/out/build}/vidw8.build.log 2>&1 || { say "vidw build failed"; exit 3; }
mkdir -p "$W/build/native/install/bin"
ln -sf ${DWMAP_BUILD:-/out/build}/vidw8/vidw-worker "$W/build/vidw-worker"
ln -sf ${DWMAP_BUILD:-/out/build}/vidw8/vidw-worker "$W/build/native/install/bin/vidw-worker"

# 설정 매니저 판본 어긋남: 사본의 게이트웨이 BUILD 기록 sha 한 글자를 바꾼다(실행은 미리 빌드한 게이트웨이라 영향 없음)
python3 - <<'PY'
import re
p = "gateway/bin/BUILD"; t = open(p).read()
m = re.search(r"(?m)^  ([0-9a-f])", t)
open(p, "w").write(t[:m.start(1)] + ("0" if m.group(1) != "0" else "1") + t[m.end(1):])
PY

# 가짜 바깥 도구 — 기본 이름 그대로 PATH 에서 찾게(설정에 경로를 주지 않음)
F=/tmp/vfake8; mkdir -p $F; rm -f $F/fexit $F/gexit
# 가짜 tegrastats: 없으면 Manager 가 시스템 모니터를 사용 안 함으로 등록해 팬 지표(fan_pct·fan_rpm, root 가 bind 한 가짜 hwmon)를 못 읽는다
printf '#!/bin/bash\nwhile true; do echo "RAM 1000/8000MB CPU [10%%@1500] EMC_FREQ 5%%@2133 GR3D_FREQ 0%% cpu@40C"; sleep 1; done\n' > $F/tegrastats; chmod +x $F/tegrastats
cat > $F/ffmpeg <<SH
#!/bin/sh
n=0
while :; do
  [ -e $F/fexit ] && exit 1
  n=\$((n+6)); printf 'frame=%d\nfps=10.0\nprogress=continue\n' \$n >&3; sleep 0.2
done
SH
cat > $F/gst-launch-1.0 <<SH
#!/bin/sh
while :; do
  [ -e $F/gexit ] && exit 1
  head -c 256 /dev/zero; sleep 0.1
done
SH
chmod +x $F/ffmpeg $F/gst-launch-1.0

gcc -shared -fPIC -O1 -o /tmp/chan_hook8t.so /src/dev/map/trace/chan_hook.c -ldl
export PATH=$F:$PATH DWMAP_CHAN=$C LD_PRELOAD=/tmp/chan_hook8t.so PYTHONPATH=/src/dev/map/trace/chanpy \
       BASH_ENV=/src/dev/map/trace/chansh/bash_env.sh \
       WORKSPACE_MANAGER_BIN=${DWMAP_BUILD:-/out/build}/manager/process-manager WORKSPACE_GATEWAY_BIN=${DWMAP_BUILD:-/out/build}/gateway/gateway WORKSPACE_DATA=$D
[[ "${DWMAP_MODE:-}" == func ]] && source /src/dev/map/linux/func_env.sh  # 함수 실행 기록 판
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
bash dev/workspace-dev.sh >> /out/round8.ws.log 2>&1 &
for _ in $(seq 1 60); do [[ "$(http GET /health)" == 200* ]] && break; sleep 1; done
sleep 8

# 1) 영상: 송출·탭(도구 이름은 기본값) → 켜기 → stream.stop / stream.start
V='{"source": {}, "processor": {}, "peer": {}, "stream": {"streams": [{"name": "main", "url": "rtsp://127.0.0.1:8554/vidw", "mode": "encode", "source": "rtsp://127.0.0.1:8554/cam", "retry_sec": 1, "stall_sec": 2}]}, "tap": {"enabled": true, "source": "rtsp://127.0.0.1:8554/cam", "width": 16, "height": 16, "pixel": "GRAY8", "retry_sec": 1, "stall_sec": 2}}'
say "vidw config: $(http PUT /workers/vidw/config "$V")"
say "vidw start: $(http POST /workers/vidw/start '{}')"
sleep 8
say "stream.stop: $(http POST /workers/vidw/command '{"cmd": "stream.stop", "args": {"name": "main"}}')"
sleep 2
say "stream.start: $(http POST /workers/vidw/command '{"cmd": "stream.start", "args": {"name": "main"}}')"
sleep 4
say "vidw status: $(http GET /workers/vidw | cut -c1-200)"

# 2) 단계 마감: 예제 워커 source.gen 에 deadline_ms → 상태 지표 source_gen_misses
EX='{"source": {}, "processor": {}, "stages": {"source.gen": {"deadline_ms": 5}}}'
say "example stages: $(http PUT /workers/example/config "$EX")"
say "example start: $(http POST /workers/example/start '{}')"
sleep 6

# 3) 프리셋을 고른 채 저장·적용(설정 창이 다른 프리셋을 고르면 쓰는 길)
say "preset config: $(http PUT /workers/example/presets/sim/config "$EX")"
say "preset apply: $(http POST /workers/example/presets/sim/apply "$EX")"
say "preset use default: $(http POST /workers/example/presets/default/use '{}')"

# 4) 매니저 연동 조회, 게이트웨이가 내주는 화면 파일
say "integration: $(http GET /integration | cut -c1-160)"
say "shell.html: $(http GET /shell.html | cut -c1-40)"
for p in board workspace; do say "panel $p: $(http GET /panels/$p/panel.json | cut -c1-80)"; done

# 5) 기록 찾기 도중 파일이 줄어듦: 큰 기록 파일(80 MB)에 아무 줄도 안 맞는 src 로 찾기(답은 작고 조각은 다 읽음)를 보내 놓고
#    곧 파일을 줄이면 뒤 조각이 short read →
#    재시도 뒤 record failed(조각을 나눌 때 못 여는 파일은 건너뛰므로 권한 없는 파일로는 안 난다)
R=$(find "$D" -name '*.jsonl' -path '*record*' 2>/dev/null | head -1)
if [[ -n "$R" ]]; then
  big="$(dirname "$R")/0001-dwmap_big.jsonl"
  python3 - "$big" >> "$LOG" 2>&1 <<'PY'
import json, os, sys, threading, time, urllib.error, urllib.request
big = sys.argv[1]
line = json.dumps({"t": "2026-12-23T01:00:00Z", "type": "topic", "topic": "x", "pad": "y" * 200}) + "\n"
# 줄이는 때가 이르면(조각 나누기 전) 작은 파일로 끝나고, 늦으면 다 읽어 버린다 — failed 가 날 때까지 때를 바꿔 다시
for delay in (0.15, 0.05, 0.3, 0.02, 0.6, 1.0):
    with open(big, "w") as f:
        f.write(line * 300000)
    got = []
    def call():
        r = urllib.request.Request("http://127.0.0.1:8080/workers/record-manager/command", method="POST",
                                   data=json.dumps({"cmd": "record.find", "args": {"src": "dwmap-none", "limit": 10}}).encode(),
                                   headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(r, timeout=60) as x:
                got.append((x.status, x.read()[:160]))
        except urllib.error.HTTPError as e:
            got.append((e.code, e.read()[:160]))
    t = threading.Thread(target=call); t.start(); time.sleep(delay)
    os.truncate(big, 1000); t.join()
    if got and b'"failed"' in got[0][1]:
        break
os.remove(big)
print("record find(shrunk):", *got[0])
PY
  say "$(tail -1 "$LOG")"
else
  say "record file: none under $D"
fi
say "config versions: $(http POST /workers/config-manager/command '{"cmd": "config.versions", "args": {}}' | cut -c1-200)"
# 6) 지난 지표 명령줄(monitor/README 의 사용법 그대로): 시스템 모니터 기록에서 팬 지표를 기간별로
#    이 셸 자신은 기록기를 싣지 않았다(LD_PRELOAD 는 자식부터) — $(…) 안 exec 는 안 남으므로 bash -c 가 띄운다
say "history: $(bash -c 'python3 logger/workspace_history.py --dir "$1/records" --id system-monitor --minutes 60 --points 5 --keys fan_pct,fan_rpm' _ "$D" 2>&1 | tail -1 | cut -c1-160)"
# 7) 워커 자체 상태(get_status → Host::status → 모듈마다 status()): 영상 워커(스트림·탭)·시스템 모니터. 게이트웨이의
#    GET /workers/<id> 는 process-manager 가 아는 상태라 모듈 status() 를 안 부른다
for w in vidw system-monitor example; do
  say "get_status $w: $(http POST /workers/$w/command '{"cmd": "get_status", "args": {}}' | cut -c1-160)"
done

if [[ "$KEEP" == keep ]]; then
  say "workspace kept running (stop: pkill -u tester -f workspace-dev.sh …)"
  exit 0
fi
sleep 3
pkill -f workspace-dev.sh; sleep 4; pkill -u tester -f "process-manager|gateway|-worker|-manager|system-monitor|nginx|vfake8"; sleep 2
say "records: $(ls "$C" | wc -l)"
