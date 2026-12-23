# 통로 실행 기록(dev/map) — 사건 상황 판: 실 워크스페이스를 기록기와 함께 띄워 scenario_run.py 로 상황을 만든다.
# 일반 사용자(tester)로: docker exec -u tester dwmap bash /src/dev/map/linux/scenario_ws.sh <판 이름> [operation]
#   operation: 운용 모드(WORKSPACE_ACCESS_MODE=operation) — 조건 막음·고장 대응 상한은 운용에서만
# 그 판은 설정 값도 넣어 둔다(HTTPS·지도·로그 JSON·시간 제한·화면 갱신) — 기본값이면 '읽었지만 값 없음' 으로만 지나는 이름들
# 작업 사본(/out/ws, ui_run.sh 가 만듦)만 바꾼다: autow 가 고장 규칙을 틀리게 선언(fault_rules_skipped),
# autow 가 받는 example 주제 정의에 없는 필드를 요구(input_mismatch), autow 의 uses 명령을 source.reset 만 두어 표에는 올라가되
# peer.set_rate 가 넘기는 source.set_rate 는 mission 이 거부(command_forbidden), 실행 파일 없는 워커 noexe(payload 켜기 실패 module_power_failed).
set -u
[[ "${DWMAP_MODE:-}" == func ]] && source /src/dev/map/linux/func_env.sh  # 판 안 빌드도 계측판으로(아래 통로 기록기 뒤에 한 번 더)
RUN=$1; MODE=${2:-development}
C=/out/chan-$RUN; D=/home/tester/wsdata-$RUN
rm -rf "$C" "$D"; mkdir -p "$C"
bash /src/dev/map/linux/ui_run.sh >/dev/null 2>&1
W=/out/ws/workers/autow
python3 - "$W" <<'PY'
import json, sys
w = sys.argv[1]
p = w + "/workspace/worker-types.json"; d = json.load(open(p))
# 매니저 검사(when·do 모양)는 지나고 고장 엔진 검사(for_s >= 0)에서만 걸리게 — 매니저가 먼저 거르면 고장 매니저는 못 본다
d["autow_worker"]["integration"]["faults"].append({"id": "dwmap_bad", "when": {"metric": {"name": "peer_lost", "above": 1}},
                                                   "for_s": -1, "severity": "warning", "text": "x"})
json.dump(d, open(p, "w"), ensure_ascii=False, indent=1)
p = w + "/io/uses/example.json"; d = json.load(open(p))
d["topics"]["source"]["schema"]["required"].append("dwmap_missing")
json.dump(d, open(p, "w"), ensure_ascii=False, indent=1)
p = w + "/io.json"; d = json.load(open(p))
d["uses"]["upstream"]["commands"] = ["source.reset"]
json.dump(d, open(p, "w"), ensure_ascii=False, indent=1)
# 이 기계에 없는 도구를 요구하는 워커("requires"): process-manager 가 disabled 로 두고 켜기를 거절 → module_power_failed
import shutil
nx = w.rsplit("/", 1)[0] + "/noexe"
shutil.rmtree(nx, ignore_errors=True)
shutil.copytree(w.rsplit("/", 1)[0] + "/_template", nx, ignore=shutil.ignore_patterns("build", "panel", "test"), symlinks=True)
p = nx + "/workspace/worker-types.json"; d = json.load(open(p))
d = {"noexe_worker": dict(d["example_worker"], requires=["dwmap-no-such-tool"])}
json.dump(d, open(p, "w"), ensure_ascii=False, indent=1)
# 설정 매니저 판본 대조: 사본 manager/bin/BUILD 의 첫 해시 한 글자를 바꿔 실행 파일과 어긋나게(build_mismatch)
import re
p = "/out/ws/manager/bin/BUILD"; t = open(p).read()
m = re.search(r"[0-9a-f]{64}", t)
open(p, "w").write(t[:m.start()] + ("0" if t[m.start()] != "0" else "1") + t[m.start() + 1:])
PY
# io 는 실행 파일에 박힌다: 바꾼 uses 로 따로 빌드한 autow(${DWMAP_BUILD:-/out/build}/autow-mis)가 있으면 그것으로(input_mismatch)
# 바꾼 io 로 다시 빌드(바뀐 것만). 빌드 폴더가 없으면(계측 판 DWMAP_BUILD 처음) 사본 autow 로 설정부터
[[ -f ${DWMAP_BUILD:-/out/build}/autow-mis/CMakeCache.txt ]] || cmake -S /out/ws/workers/autow -B ${DWMAP_BUILD:-/out/build}/autow-mis \
  -DWORKER_WORKSPACE=ON -DCMAKE_BUILD_TYPE=Debug > ${DWMAP_BUILD:-/out/build}/autow-mis.cfg.log 2>&1
cmake --build ${DWMAP_BUILD:-/out/build}/autow-mis -j4 --target example-worker > ${DWMAP_BUILD:-/out/build}/autow-mis.build.log 2>&1 || echo "autow-mis build failed" >&2
if [[ -x ${DWMAP_BUILD:-/out/build}/autow-mis/example-worker ]]; then
  ln -sf ${DWMAP_BUILD:-/out/build}/autow-mis/example-worker $W/build/example-worker
  ln -sf ${DWMAP_BUILD:-/out/build}/autow-mis/example-worker $W/build/native/install/bin/example-worker
fi
gcc -shared -fPIC -O1 -o /tmp/chan_hook.so /src/dev/map/trace/chan_hook.c -ldl
mkdir -p "$D/config/tls"
cat > "$D/config/workspace.env" <<EOF
WORKSPACE_HTTPS=on
WORKSPACE_HTTPS_PORT=18443
WORKSPACE_HTTP_REDIRECT=off
WORKSPACE_MAPS=on
WORKSPACE_MAPS_ONLINE=off
EOF
export DWMAP_CHAN=$C LD_PRELOAD=/tmp/chan_hook.so PYTHONPATH=/src/dev/map/trace/chanpy BASH_ENV=/src/dev/map/trace/chansh/bash_env.sh \
       WORKSPACE_MANAGER_BIN=${DWMAP_BUILD:-/out/build}/manager/process-manager WORKSPACE_GATEWAY_BIN=${DWMAP_BUILD:-/out/build}/gateway/gateway WORKSPACE_DATA=$D \
       WORKSPACE_LOG_FORMAT=json WORKSPACE_REST_CONNECT_TIMEOUT=3 WORKSPACE_REST_RESPONSE_TIMEOUT=30 \
       WORKSPACE_UI_REFRESH_MS=1500 WORKSPACE_UI_MEDIA_URL=/media/{path}/ WORKSPACE_ALLOWED_HOSTS=127.0.0.1,localhost \
       WORKSPACE_AUTH=on
[[ "${DWMAP_MODE:-}" == func ]] && source /src/dev/map/linux/func_env.sh  # 함수 실행 기록 판
# 로그인 켠 판: 시험 계정 하나(maintainer)와 토큰 하나를 이 판 데이터 폴더에만(값은 파일로만, 찍지 않음)
umask 077
pw=$(head -c 24 /dev/urandom | base64 | tr -d '/+=')
printf '%s\n%s\n' "$pw" "$pw" | ${DWMAP_BUILD:-/out/build}/gateway/gateway user add dwmap maintainer >/dev/null 2>&1
printf '%s' "$pw" > "$D/.dwmap_pw"; unset pw
# 두 번째 계정은 인증 앱(TOTP)을 켜 둔다 → 비밀번호만으로 로그인하면 otp_required
pw=$(head -c 24 /dev/urandom | base64 | tr -d '/+=')
printf '%s\n%s\n' "$pw" "$pw" | ${DWMAP_BUILD:-/out/build}/gateway/gateway user add dwmapotp viewer >/dev/null 2>&1
${DWMAP_BUILD:-/out/build}/gateway/gateway user totp dwmapotp >/dev/null 2>&1
printf '%s' "$pw" > "$D/.dwmap_pw2"; unset pw
${DWMAP_BUILD:-/out/build}/gateway/gateway token add dwmap dwmapremote 2>/dev/null > "$D/.dwmap_tok"
umask 022
# 컨테이너에 curl 이 없다 — 작은 Python(토큰으로)
http() { python3 - "$D/.dwmap_tok" "$@" <<'PY'
import sys, urllib.request
tok = open(sys.argv[1]).read().strip()
m, u = sys.argv[2], sys.argv[3]
b = sys.argv[4].encode() if len(sys.argv) > 4 else None
try:
    urllib.request.urlopen(urllib.request.Request(u, data=b, method=m, headers={"Content-Type": "application/json",
                                                                                "Authorization": "Bearer " + tok}), timeout=10)
except Exception as e:
    sys.exit(1)
PY
}
cd /out/ws
up() {  # up <모드>: 기록기와 함께 띄우고 기다림
  WORKSPACE_ACCESS_MODE=$1 bash dev/workspace-dev.sh >> /out/scenario-$RUN.log 2>&1 &
  for _ in $(seq 1 60); do http GET http://127.0.0.1:8080/health && break; sleep 1; done
  sleep 8
}
down() {
  pkill -f workspace-dev.sh; sleep 4; pkill -u tester -f "process-manager|gateway|-worker|-manager|system-monitor|nginx"; sleep 2
}
drive() {  # drive <scenario_run 모드>
  ( unset LD_PRELOAD BASH_ENV; python3 /src/dev/map/linux/scenario_run.py http://127.0.0.1:8080 "$D" "$1" >> /out/scenario-$RUN.out 2>&1 )
}
: > /out/scenario-$RUN.log; : > /out/scenario-$RUN.out
# 모드는 시작할 때 정해지고(PUT /mode 없음) 운용에서는 설정 쓰기·워커 시작이 막힌다:
# 운용 판은 개발로 먼저 띄워 설정·자동 시작을 넣고(prep) 같은 데이터 폴더로 운용 모드로 다시 띄운다
up development
http PUT http://127.0.0.1:8080/workers/autow/config '{"source": {}, "processor": {}, "peer": {"peer": "example"}}'
for w in example autow replay; do http POST http://127.0.0.1:8080/workers/$w/start '{}'; done
sleep 12
if [[ $MODE == operation ]]; then
  drive prep
  down
  up operation
  sleep 12
fi
drive "$MODE"
sleep 5
down
ls "$C" | wc -l
