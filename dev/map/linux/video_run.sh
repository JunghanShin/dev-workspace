# 통로 실행 기록(dev/map) — 남은 실행 빈 곳 판: 영상 워커(libvideo 송출·탭 끊김/복구 사건), 명령 길 오류(connect·bad_reply),
# 매니저 API 없는 매니저(no_manager_api), 찾기 도중 멈춤(record failed), 게이트웨이가 모르는 HTTP 방법(not_implemented),
# Python 워커 틀 워치독(SIGALRM), 제품 점검 스크립트의 토큰(WORKSPACE_TOKEN).
# 일반 사용자(tester)로: docker exec -u tester dwmap bash /src/dev/map/linux/video_run.sh [판 이름]
# 작업 사본(/out/ws, ui_run.sh 가 만듦)만 바꾼다. 가짜 ffmpeg·gst(/tmp/vfake)는 libvideo 시험의 가짜와 같은 모양
set -u
[[ "${DWMAP_MODE:-}" == func ]] && source /src/dev/map/linux/func_env.sh  # 판 안 빌드도 계측판으로(아래 통로 기록기 뒤에 한 번 더)
RUN=${1:-video}
C=/out/chan-$RUN; D=/home/tester/wsdata-$RUN; LOG=/out/video-$RUN.log
rm -rf "$C" "$D"; mkdir -p "$C"; : > "$LOG"
bash /src/dev/map/linux/ui_run.sh >/dev/null 2>&1
cd /out/ws || exit 2
say() { echo "$*" | tee -a "$LOG"; }

# 1) 영상 워커 vidw: new-worker --video 뒤 README 대로 송출(StreamsModule)·탭(TapModule)을 붙인다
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
# 매니저 API 없는 매니저: 사본의 payload 종류에서 kind 를 빼면 process-manager 가 manager 소켓을 주지 않는다
p = "/out/ws/managers/payload/worker-types.json"; d = json.load(open(p))
for v in d.values():
    if isinstance(v, dict):
        v.pop("kind", None); v.pop("manager_api", None)
json.dump(d, open(p, "w"), ensure_ascii=False, indent=1)
PY
cmake -S "$W" -B ${DWMAP_BUILD:-/out/build}/vidw -DWORKER_WORKSPACE=ON -DCMAKE_BUILD_TYPE=Debug > ${DWMAP_BUILD:-/out/build}/vidw.cfg.log 2>&1 &&
  cmake --build ${DWMAP_BUILD:-/out/build}/vidw -j4 --target vidw-worker > ${DWMAP_BUILD:-/out/build}/vidw.build.log 2>&1 || { say "vidw build failed"; exit 3; }
mkdir -p "$W/build/native/install/bin"
ln -sf ${DWMAP_BUILD:-/out/build}/vidw/vidw-worker "$W/build/vidw-worker"
ln -sf ${DWMAP_BUILD:-/out/build}/vidw/vidw-worker "$W/build/native/install/bin/vidw-worker"

mkdir -p /tmp/vfake; rm -f /tmp/vfake/fexit /tmp/vfake/gexit
cat > /tmp/vfake/ffmpeg <<'SH'
#!/bin/sh
n=0
while :; do
  [ -e /tmp/vfake/fexit ] && exit 1
  n=$((n+6)); printf 'frame=%d\nfps=10.0\nprogress=continue\n' $n >&3; sleep 0.2
done
SH
cat > /tmp/vfake/gst <<'SH'
#!/bin/sh
while :; do
  [ -e /tmp/vfake/gexit ] && exit 1
  head -c 256 /dev/zero; sleep 0.1
done
SH
chmod +x /tmp/vfake/ffmpeg /tmp/vfake/gst

gcc -shared -fPIC -O1 -o /tmp/chan_hook.so /src/dev/map/trace/chan_hook.c -ldl
export DWMAP_CHAN=$C LD_PRELOAD=/tmp/chan_hook.so PYTHONPATH=/src/dev/map/trace/chanpy BASH_ENV=/src/dev/map/trace/chansh/bash_env.sh \
       WORKSPACE_MANAGER_BIN=${DWMAP_BUILD:-/out/build}/manager/process-manager WORKSPACE_GATEWAY_BIN=${DWMAP_BUILD:-/out/build}/gateway/gateway WORKSPACE_DATA=$D
[[ "${DWMAP_MODE:-}" == func ]] && source /src/dev/map/linux/func_env.sh  # 함수 실행 기록 판
B=http://127.0.0.1:8080
http() {  # http <방법> <경로> [본문] → 상태 줄과 본문 앞부분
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
bash dev/workspace-dev.sh >> /out/video-$RUN.ws.log 2>&1 &
for _ in $(seq 1 60); do [[ "$(http GET /health)" == 200* ]] && break; sleep 1; done
sleep 8

# 영상: 설정(송출 하나·탭) → 켜기 → 가짜 도구를 끝내 끊김 → 다시 살려 복구
say "vidw config: $(http PUT /workers/vidw/config '{"source": {}, "processor": {}, "peer": {}, "stream": {"streams": [{"name": "main", "url": "rtsp://127.0.0.1:8554/vidw", "mode": "relay", "source": "rtsp://127.0.0.1:8554/cam", "ffmpeg": "/tmp/vfake/ffmpeg", "gst_launch": "/tmp/vfake/gst", "retry_sec": 1, "stall_sec": 2}]}, "tap": {"enabled": true, "source": "rtsp://127.0.0.1:8554/cam", "width": 16, "height": 16, "pixel": "GRAY8", "gst_launch": "/tmp/vfake/gst", "retry_sec": 1, "stall_sec": 2}}')"
say "vidw start: $(http POST /workers/vidw/start '{}')"
sleep 8
say "vidw status: $(http GET /workers/vidw | cut -c1-200)"
touch /tmp/vfake/fexit /tmp/vfake/gexit; sleep 5
rm -f /tmp/vfake/fexit /tmp/vfake/gexit; sleep 8
say "vidw status2: $(http GET /workers/vidw | cut -c1-200)"

# 명령 길 오류: example 을 멈추고 autow 의 peer.set_rate(→ example 로 source.set_rate) → connect,
# example 의 명령 소켓 자리에 줄바꿈 뒤 JSON 이 아닌 글을 답하는 소켓 → bad_reply
http PUT /workers/autow/config '{"source": {}, "processor": {}, "peer": {"peer": "example"}}' > /dev/null
for w in example autow; do http POST /workers/$w/start '{}' > /dev/null; done
sleep 6
EXS=$(find "$D/run" -name 'example.sock' 2>/dev/null | head -1)
say "example socket: ${EXS:-none}"
http POST /workers/example/stop '{}' > /dev/null; sleep 3
say "connect: $(http POST /workers/autow/command '{"cmd": "peer.set_rate", "args": {"hz": 5}}')"
if [[ -n "$EXS" ]]; then
  python3 - "$EXS" <<'PY' &
import os, socket, sys
p = sys.argv[1]
try: os.unlink(p)
except OSError: pass
s = socket.socket(socket.AF_UNIX); s.bind(p); s.listen(4); s.settimeout(20)
try:
    while True:
        c, _ = s.accept(); c.recv(65536); c.sendall(b"not json\n"); c.close()
except Exception:
    pass
PY
  GP=$!; sleep 1
  say "bad_reply: $(http POST /workers/autow/command '{"cmd": "peer.set_rate", "args": {"hz": 5}}')"
  kill $GP 2>/dev/null; rm -f "$EXS"
fi

# 매니저 API 없는 payload-manager: 켜고 끄기 요청
say "payload list: $(http POST /workers/payload-manager/command '{"cmd": "payload.list", "args": {}}' | cut -c1-200)"
say "payload power: $(http POST /workers/payload-manager/command '{"cmd": "payload.power", "args": {"module": "replay", "on": false}}' | cut -c1-200)"

# 찾기 도중 멈춤: record.find 를 보내 놓고 바로 record-manager 를 멈춤
( http POST /workers/record-manager/command '{"cmd": "record.find", "args": {"limit": 5}}' >> "$LOG" ) &
RP=$!; sleep 0.05; http POST /workers/record-manager/stop '{}' >> "$LOG"; wait $RP  # 띄운 workspace-dev.sh 는 기다리지 않는다
http POST /workers/record-manager/start '{}' > /dev/null

# 게이트웨이가 모르는 HTTP 방법
say "PATCH: $(http PATCH /health '{}')"
say "OPTIONS: $(http OPTIONS /health)"

# 제품 점검(토큰 칸) — 개발 판이라 토큰은 쓰이지 않지만 읽는 자리를 지난다
WORKSPACE_TOKEN=dwmap-not-a-token bash dev/system-check.sh $B >> "$LOG" 2>&1; say "system-check rc=$?"

# Python 워커 틀의 자체 워치독(SIGALRM 기본 동작으로 되돌려 두고 커널 타이머)
python3 -c "
import sys; sys.path.insert(0, 'workers/_template/python')
import workspace_worker as w
d = w.Watchdog(5); d.kick(); d.stop(); print('watchdog ok')" >> "$LOG" 2>&1

sleep 3
pkill -f workspace-dev.sh; sleep 4; pkill -u tester -f "process-manager|gateway|-worker|-manager|system-monitor|nginx|vfake"; sleep 2
say "records: $(ls "$C" | wc -l)"
