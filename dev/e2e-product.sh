#!/bin/bash
# 실기동 e2e(아키텍처 기준 Q2·O4): 묶음 만들기 → install.sh → 서비스 시작 → 바깥에서 닿는지, 그리고 고장 난 갱신이 되돌려지는지.
# root 가 돌린다(설치·계정·포트). systemd 는 없어도 된다: 가짜 systemctl 이 단위 파일의 Environment=·ExecStart= 로 서비스를
# 띄우고(restart·start) 내린다(stop). 플랫폼 C++ 는 지금 소스로 빌드해 묶음에 넣는다(확정본 대신 — --allow-dirty).
#   docker run --rm --user root -v "$PWD":/src:ro ws-check:24.04 bash -c 'cp -a /src /root/ws && cd /root/ws && bash dev/e2e-product.sh'
set -uo pipefail
ROOT="$(cd "$(dirname "$(readlink -f "$0")")/.." && pwd)"
[[ "$(id -u)" -eq 0 ]] || { echo "e2e: run as root"; exit 2; }
W="$(mktemp -d /tmp/e2e-XXXXXX)"; chmod 755 "$W"
fail() { echo "e2e: FAILED: $*"; [[ -f "$W/svc.log" ]] && tail -30 "$W/svc.log"; exit 1; }
git config --global --add safe.directory '*' 2>/dev/null

# 1) 플랫폼 C++ 를 지금 소스로 빌드해 */bin 에(묶음이 가져가는 자리)
build() {  # build <폴더> <실행 파일>
  cmake -S "$ROOT/$1" -B "$W/b/$1" -DCMAKE_BUILD_TYPE=Release -DBUILD_TESTING=OFF >"$W/build.log" 2>&1 \
    && cmake --build "$W/b/$1" -j"$(nproc)" >>"$W/build.log" 2>&1 || fail "build $1 ($W/build.log)"
  install -m 755 "$W/b/$1/$2" "$ROOT/$1/bin/$2"
}
build gateway gateway; build manager process-manager; build monitor sysmon
for m in "$ROOT"/managers/*/CMakeLists.txt; do d="$(basename "$(dirname "$m")")"; build "managers/$d" "$d-manager"; done
# 시험 워커(replay): 묶음의 확정본(workspace/bin)은 Jetson(aarch64)용이라 이 PC 에서는 안 뜬다 → PC 용을 빌드해 두고
# 설치 뒤 개발 빌드 자리(build/native/install/bin, prepare.sh 의 x86_64 후보)에 넣는다(4단계)
cmake -S "$ROOT/workers/replay" -B "$W/b/replay" -DCMAKE_BUILD_TYPE=Release -DBUILD_TESTING=OFF >"$W/build.log" 2>&1 \
  && cmake --build "$W/b/replay" -j"$(nproc)" >>"$W/build.log" 2>&1 \
  && cmake --install "$W/b/replay" --prefix "$W/replay" >>"$W/build.log" 2>&1 || fail "build replay ($W/build.log)"
echo "e2e: platform built"

# 2) 묶음: 시험용 프로필(replay 워커 하나, 화면·로그인 넣음)
mkdir -p "$ROOT/install/profiles/e2e"
cat > "$ROOT/install/profiles/e2e/product.json" <<'JSON'
{"name": "e2e", "ui": true, "login": true, "power_mode": "keep", "workers": {"replay": {"preset": "default", "autostart": true}}}
JSON
export WORKSPACE_RELEASE_KEY="$W/keys/release.pem"
bundle_make() {  # bundle_make <출력 폴더> → 묶음 경로
  python3 "$ROOT/dev/build_product.py" e2e --local --skip-compile --allow-dirty --out "$1" >"$W/bundle.log" 2>&1 \
    || { tail -15 "$W/bundle.log"; fail "bundle ($W/bundle.log)"; }
  ls "$1"/e2e-*.tar.gz | head -1
}
bundle="$(bundle_make "$W/dist")"
echo "e2e: bundle $(basename "$bundle")"

# 3) 가짜 systemctl: 단위 파일대로 띄우고 내린다
mkdir -p "$W/fakebin"
cat > "$W/fakebin/systemctl" <<SH
#!/bin/bash
echo "systemctl \$*" >> "$W/systemctl.log"
pidf="$W/svc-\${2:-x}.pid"
running() { [[ -f "\$pidf" ]] && kill -0 "\$(cat "\$pidf")" 2>/dev/null; }
stop() {
  running || return 0
  local p; p="\$(cat "\$pidf")"
  kill -TERM "\$p"
  for _ in \$(seq 1 90); do kill -0 "\$p" 2>/dev/null || break; sleep 0.5; done
  kill -KILL -- -"\$p" 2>/dev/null
  rm -f "\$pidf"
}
start() {
  local unit="/etc/systemd/system/\$1" envs=() cmd
  while IFS= read -r l; do envs+=("\${l#Environment=}"); done < <(grep '^Environment=' "\$unit")
  cmd="\$(sed -n 's/^ExecStart=//p' "\$unit")"
  setsid env PATH="$W/fakebin:\$PATH" "\${envs[@]}" \$cmd >> "$W/svc.log" 2>&1 &
  echo \$! > "\$pidf"
}
case "\$1" in
  is-active) running && exit 0 || exit 3 ;;
  restart) stop; start "\$2" ;;
  start) running || start "\$2" ;;
  stop) stop ;;
  disable) [[ "\$2" == --now ]] && stop ;;
esac
exit 0
SH
chmod 755 "$W/fakebin/systemctl"
export PATH="$W/fakebin:$PATH"

# 4) 설치 → 건강 확인까지 install.sh 가 한다
id ws >/dev/null 2>&1 || useradd -m ws
unpack() { rm -rf "$W/x" && mkdir -p "$W/x" && tar -C "$W/x" -xzf "$1" && dirname "$(find "$W/x" -maxdepth 2 -name install.sh | head -1)"; }
inst="$(unpack "$bundle")"
bash "$inst/install.sh" --prefix /opt/e2e --owner ws >"$W/install.log" 2>&1 || { tail -15 "$W/install.log"; fail "install.sh ($W/install.log)"; }
grep -q "health ok" "$W/install.log" || fail "install did not see the service healthy"
grep -q "^Delegate=yes" /etc/systemd/system/e2e.service || fail "unit has no Delegate=yes"
[[ -f /opt/e2e/first-account.txt && "$(stat -c %a /opt/e2e/first-account.txt)" == 600 ]] || fail "first account file missing or not 0600"
grep -E "password: [0-9a-f]{8}" "$W/install.log" && fail "install output shows the password"
v1="$(basename "$(readlink /opt/e2e/current)")"
install -D -o ws -g ws -m 755 "$W/replay/bin/replay-worker" "/opt/e2e/current/workers/replay/build/native/install/bin/replay-worker"
systemctl restart e2e.service  # prepare.sh 가 시작할 때 실행 파일을 고른다
for _ in $(seq 1 60); do [[ "$(curl -sk -o /dev/null -w '%{http_code}' https://127.0.0.1:8443/health)" == 200 ]] && break; sleep 1; done
echo "e2e: installed $v1"

# 5) 바깥에서
[[ "$(curl -sk -o /dev/null -w '%{http_code}' https://127.0.0.1:8443/health)" == 200 ]] || fail "HTTPS /health"
token="$(sed -n 's/^remote UI token (Authorization: Bearer): //p' /opt/e2e/first-account.txt)"
[[ "$(curl -sk -o /dev/null -w '%{http_code}' https://127.0.0.1:8443/api/board/workers)" == 401 ]] || fail "API open without login"
ws_json="$(curl -sk -H "Authorization: Bearer $token" https://127.0.0.1:8443/api/board/workers)"
echo "$ws_json" | grep -q '"replay"' || fail "replay worker not listed: $ws_json"
[[ "$(curl -sk -o /dev/null -w '%{http_code}' https://127.0.0.1:8443/)" == 200 ]] || fail "screen not served"
# 공급망(O11·O12): 실행 중 판 = 설치한 판, 묶음에 SBOM·실행 파일 해시
curl -sk https://127.0.0.1:8443/health | grep -q "\"release\": \"$v1\"" || fail "health does not report the installed release $v1"
python3 - /opt/e2e/current <<'PY' || fail "SBOM or binary hashes missing"
import json, sys, os, hashlib
r = sys.argv[1]
sbom = json.load(open(os.path.join(r, "SBOM.json")))
names = {c["name"] for c in sbom["components"]}
assert {"nlohmann-json", "cpp-httplib"} <= names, names
manifest = json.load(open(os.path.join(r, "MANIFEST.json")))
# 미디어 서버는 든 워커가 needs 로 선언할 때만 묶음에 들어간다(docs/components.md)
assert ("mediamtx" in names) == ("media" in manifest["components"]), (names, manifest["components"])
bins = manifest["binaries"]
assert "gateway/bin/gateway" in bins, sorted(bins)
for rel, b in bins.items():
    assert hashlib.sha256(open(os.path.join(r, rel), "rb").read()).hexdigest() == b["sha256"], rel
PY
# 판 들고 다니기(U2): MANIFEST 의 워커 libworker 판 = 돌고 있는 워커가 READY 로 알린 판, 기록 시작 줄에 설치한 판
lw_ok() {
  curl -sk -H "Authorization: Bearer $token" https://127.0.0.1:8443/api/board/workers | python3 -c '
import json, sys
m = json.load(open("/opt/e2e/current/MANIFEST.json"))["workers"]["replay"]
assert m.get("libworker") and m.get("io"), m
ws = json.load(sys.stdin)
ws = ws.get("workers", ws) if isinstance(ws, dict) else ws
w = next(x for x in ws if x.get("id") == "replay")
assert w.get("libworker") == m["libworker"], (w.get("libworker"), m["libworker"])'
}
for _ in $(seq 1 30); do lw_ok 2>/dev/null && break; sleep 1; done; lw_ok || { fail "MANIFEST worker libworker version differs from the running worker"; }
grep -h '"type":"logger"' /opt/e2e/data/records/*.jsonl | grep '"event":"start"' | tail -1 | grep -q "\"release\":\"$v1\"" \
  || fail "record start line does not carry release $v1"
echo "e2e: running (HTTPS, login, workers listed, release $v1, SBOM, worker versions)"

# 5a) 자원 예산(C9·O8): 쉬는 동안 플랫폼(워크스페이스 계정 프로세스)의 메모리·CPU, 동시 요청 응답 시간
sleep 5
rss_kb="$(ps -u ws -o rss= | awk '{s+=$1} END {print s}')"
t0="$(ps -u ws -o times= | awk '{s+=$1} END {print s}')"; sleep 10; t1="$(ps -u ws -o times= | awk '{s+=$1} END {print s}')"
cpu_pct=$(( (t1 - t0) * 100 / 10 ))
p95_ms="$(python3 - "$token" <<'PY'
import ssl, sys, time, urllib.request, concurrent.futures as cf
ctx = ssl._create_unverified_context(); tok = sys.argv[1]
def one(_):
    t = time.monotonic()
    req = urllib.request.Request("https://127.0.0.1:8443/api/board/workers", headers={"Authorization": "Bearer " + tok})
    try:
        urllib.request.urlopen(req, context=ctx, timeout=10).read()
        return (time.monotonic() - t) * 1000
    except Exception:
        return 1e9
with cf.ThreadPoolExecutor(16) as ex:
    ts = sorted(ex.map(one, range(400)))
print(int(ts[int(len(ts) * 0.95)]))
PY
)"
echo "e2e: idle platform rss $((rss_kb / 1024)) MB, cpu ${cpu_pct}% of a core; 16 clients x 400 requests p95 ${p95_ms} ms"
# 예산(docs/operations.md 「자원 예산」): 넘으면 실패
(( rss_kb / 1024 <= 256 )) || fail "idle platform memory $((rss_kb / 1024)) MB over the 256 MB budget"
(( cpu_pct <= 10 )) || fail "idle platform cpu ${cpu_pct}% over the 10% budget"
(( p95_ms <= 300 )) || fail "API p95 ${p95_ms} ms over the 300 ms budget"

# 5b) 바깥망 없이(O10): 루프백만 있는 네트워크 이름공간에서 띄워도 화면·API·워커가 돈다(러너의 망은 건드리지 않음)
systemctl stop e2e.service
if command -v unshare >/dev/null && unshare -n ip link set lo up 2>/dev/null; then  # 이름공간을 만들고 루프백을 올릴 수 있을 때만
  cat > "$W/offline.sh" <<SH
#!/bin/bash
ip link set lo up
env WORKSPACE_DATA=/opt/e2e/data WORKSPACE_UNIT=e2e.service WORKSPACE_OWNER=ws WORKSPACE_PRODUCT=1 WORKSPACE_CONFIG_WRITE=0 \\
  bash /opt/e2e/current/workspace-start.sh --service >> "$W/svc-offline.log" 2>&1 &
sp=\$!
ok=0
for _ in \$(seq 1 60); do [[ "\$(curl -sk -o /dev/null -w '%{http_code}' https://127.0.0.1:8443/health)" == 200 ]] && { ok=1; break; }; sleep 1; done
w="\$(curl -sk -H 'Authorization: Bearer $token' https://127.0.0.1:8443/api/board/workers)"
echo "offline: health=\$ok workers=\${w:0:120}"
kill -TERM \$sp; wait \$sp 2>/dev/null
(( ok )) && grep -q '"replay"' <<<"\$w"
SH
  unshare -n bash "$W/offline.sh" || fail "does not run without an outside network ($W/svc-offline.log)"
  echo "e2e: runs with no outside network"
else
  echo "e2e: no network namespaces here; offline step skipped"
fi
systemctl start e2e.service
for _ in $(seq 1 60); do [[ "$(curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:8080/health)" == 200 ]] && break; sleep 1; done

# 5c) 나란히 설치(C14): 포트를 달리 선언한 두 번째 제품이 같은 보드에서 함께 돈다. 같은 포트를 선언한 제품은 설치가 멈춘다
side() {  # side <이름> <rest> <https> → 묶음
  mkdir -p "$ROOT/install/profiles/$1"
  printf '{"name": "%s", "ui": true, "login": true, "power_mode": "keep", "ports": {"rest": %s, "https": %s}, "workers": {"replay": {"preset": "default", "autostart": true}}}\n' "$1" "$2" "$3" > "$ROOT/install/profiles/$1/product.json"
  python3 "$ROOT/dev/build_product.py" "$1" --local --skip-compile --allow-dirty --out "$W/dist-$1" >"$W/bundle-$1.log" 2>&1 || fail "bundle $1"
  unpack "$(ls "$W/dist-$1"/$1-*.tar.gz | head -1)"
}
inst_b="$(side e2eb 8081 8444)"
bash "$inst_b/install.sh" --prefix /opt/e2eb --owner ws >"$W/install-b.log" 2>&1 || { tail -15 "$W/install-b.log"; fail "second product install"; }
[[ "$(curl -sk -o /dev/null -w '%{http_code}' https://127.0.0.1:8444/health)" == 200 ]] || fail "second product HTTPS /health"
[[ "$(curl -sk -o /dev/null -w '%{http_code}' https://127.0.0.1:8443/health)" == 200 ]] || fail "first product stopped answering beside the second"
inst_c="$(side e2ec 8081 8445)"
bash "$inst_c/install.sh" --prefix /opt/e2ec --owner ws >"$W/install-c.log" 2>&1 && fail "install with a taken port reported success"
grep -q "port 8081 is already used by e2eb" "$W/install-c.log" || { tail -5 "$W/install-c.log"; fail "taken port not named"; }
systemctl stop e2eb.service
echo "e2e: two products side by side; a taken port is refused"

# 5d) 복원 훈련(D4): 장비 밖 백업 → 설정을 잃음(사용자 파일 지움) → 복원 → 같은 토큰으로 다시 들어감. 걸린 시간 ≤ RTO(120 s)
bash /opt/e2e/current/install.sh --backup "$W/offboard.tar.gz" --prefix /opt/e2e >"$W/backup.log" 2>&1 || { cat "$W/backup.log"; fail "backup"; }
[[ "$(stat -c %a "$W/offboard.tar.gz")" == 600 ]] || fail "backup file is not 0600"
rm -f /opt/e2e/data/config/users.json
r0="$(date +%s)"
bash /opt/e2e/current/install.sh --restore "$W/offboard.tar.gz" --prefix /opt/e2e >"$W/restore.log" 2>&1 || { tail -5 "$W/restore.log"; fail "restore"; }
rto=$(( $(date +%s) - r0 ))
[[ "$(curl -sk -o /dev/null -w '%{http_code}' -H "Authorization: Bearer $token" https://127.0.0.1:8443/api/board/workers)" == 200 ]] || fail "token does not work after restore"
(( rto <= 120 )) || fail "restore took ${rto}s, over the 120 s RTO"
printf 'evil\n' > "$W/evil.txt"; tar -C "$W" -czf "$W/evil.tar.gz" evil.txt
bash /opt/e2e/current/install.sh --restore "$W/evil.tar.gz" --prefix /opt/e2e >/dev/null 2>&1 && fail "restore took an archive with other paths"
echo "e2e: restore drill ${rto}s (RTO 120 s); foreign archive refused"

# 5e) 계정 삭제(D5): 사용자를 만들어 로그인 → 지움 → 그 세션은 거절, 설정·상태 저장소 어디에도 이름이 없다
#     (감사 기록 gw.log·저널은 남긴다 — docs/data-map.md 의 보관 기간까지)
gw_as_ws() { setpriv --reuid="$(id -u ws)" --regid="$(id -g ws)" --init-groups env WORKSPACE_DATA=/opt/e2e/data HOME=/home/ws /opt/e2e/current/gateway/bin/gateway "$@"; }
printf 'e2e-pass-1234\ne2e-pass-1234\n' | gw_as_ws user add e2edel viewer >/dev/null || fail "user add"
cookie=""
for _ in $(seq 1 10); do  # 게이트웨이가 사용자 파일을 바뀐 시각으로 다시 읽을 때까지
  cookie="$(curl -sk -D - -o /dev/null -H 'Content-Type: application/json' -d '{"name": "e2edel", "password": "e2e-pass-1234"}' \
    https://127.0.0.1:8443/api/board/api/auth/login | sed -n 's/^[Ss]et-[Cc]ookie: \(workspace_session=[^;]*\).*/\1/p')"
  [[ -n "$cookie" ]] && break; sleep 0.5
done
[[ -n "$cookie" ]] || fail "login as the new user"
sleep 1.2  # 사용자 파일 다시 읽기(바뀐 시각)
[[ "$(curl -sk -o /dev/null -w '%{http_code}' -b "$cookie" https://127.0.0.1:8443/api/board/workers)" == 200 ]] || fail "new user session"
gw_as_ws user del e2edel >/dev/null || fail "user del"
sleep 1.2
[[ "$(curl -sk -o /dev/null -w '%{http_code}' -b "$cookie" https://127.0.0.1:8443/api/board/workers)" == 401 ]] || fail "deleted user's session still works"
grep -rl e2edel /opt/e2e/data/config /opt/e2e/data/state 2>/dev/null && fail "deleted user's name left in config or state"
echo "e2e: deleted account gone from config and state, its session refused"

# 5f) 장애 행렬(Q3, docs/fault-matrix.md 가 장부): 표의 번호·상한을 읽어 행마다 fault_<번호> 를 돌린다.
#     표에 있는데 시험이 없거나, 시험이 있는데 표에 없으면 실패. 결과는 $W/fault-results.tsv
#     E2E_FAULT_SKIP="F10 ..." 은 그 행을 SKIP 으로(예: WSL — 가상 디스크라 F10 이 호스트 드라이브를 채움)
#     기준 C2(목표·실제 상태와 수렴): 프로세스를 kill -9 로 흔든 뒤 표의 상한 안에 다시 뜨고(F01~F09),
#     replay 는 상태의 actual_state 가 running 으로 돌아와야 한다(F01·F09) — 목표 상태 칸(desired_state)은 여기서 안 본다
API="https://127.0.0.1:8443"
pid_of() { pgrep -u ws -x "$1" | head -1; }
rec_lines() { cat /opt/e2e/data/records/*.jsonl 2>/dev/null | wc -l; }
health_ok() { [[ "$(curl -sk -m 2 -o /dev/null -w '%{http_code}' "$API/health")" == 200 ]]; }
api_ok() { [[ "$(curl -sk -m 2 -o /dev/null -w '%{http_code}' -H "Authorization: Bearer $token" "$API/api/board/workers")" == 200 ]]; }
replay_field() {  # replay_field <칸>: 워커 목록에서 replay 의 칸 값(없으면 빈 줄)
  curl -sk -m 3 -H "Authorization: Bearer $token" "$API/api/board/workers" | python3 -c '
import json, sys
d = json.load(sys.stdin)
ws = d.get("workers", d) if isinstance(d, dict) else d
if isinstance(ws, dict): ws = [dict(v, id=k) for k, v in ws.items() if isinstance(v, dict)]
w = next((x for x in ws if isinstance(x, dict) and x.get("id") == "replay"), {})
print(w.get(sys.argv[1], ""))' "$1" 2>/dev/null
}
replay_running() { [[ "$(replay_field actual_state)" == running ]]; }
replay_restarts() { local n; n="$(replay_field restart_count)"; echo "${n:-0}"; }
replay_restarted() { (( $(replay_restarts) > $1 )) && replay_running; }
# until_ok <상한 s> <명령...>: 명령이 성공할 때까지(0.5 s 간격). 상한 안이면 0
until_ok() { local lim="$1" t0="$SECONDS"; shift; while (( SECONDS - t0 < lim )); do "$@" && return 0; sleep 0.5; done; return 1; }
new_pid() { local p; p="$(pid_of "$1")"; [[ -n "$p" && "$p" != "$2" ]] && kill -0 "$p" 2>/dev/null; }
grows() { (( $(rec_lines) > $1 )); }

kill_restarted() {  # kill_restarted <프로세스 이름> <상한>
  local p; p="$(pid_of "$1")"; [[ -n "$p" ]] || { echo "  $1 not running"; return 1; }
  kill -9 "$p"; until_ok "$2" new_pid "$1" "$p"
}
fault_F01() { local n; n="$(replay_restarts)"; kill_restarted replay-worker "$1" && until_ok "$1" replay_restarted "$n"; }
fault_F02() { kill_restarted config-manager "$1"; }
fault_F03() { kill_restarted fault-manager "$1"; }
fault_F04() { kill_restarted mission-manager "$1"; }
fault_F05() { kill_restarted payload-manager "$1"; }
fault_F06() { local n; n="$(rec_lines)"; kill_restarted record-manager "$1" && until_ok "$1" grows "$n"; }
fault_F07() { kill_restarted status-manager "$1"; }
fault_F08() { local p; p="$(pid_of gateway)"; kill -9 "$p"; sleep 0.5; until_ok "$1" new_pid gateway "$p" && until_ok "$1" health_ok && until_ok "$1" api_ok; }
fault_F09() {
  local p; p="$(pid_of process-manager)"; kill -9 "$p"
  # 시작 셸이 전부 내리고 끝남 → systemd 가 다시 띄움(가짜 systemctl 은 스스로 다시 띄우지 않으므로 대신 start)
  until_ok 20 bash -c '! systemctl is-active e2e.service >/dev/null' || { echo "  service shell did not exit"; return 1; }
  systemctl start e2e.service
  until_ok "$1" health_ok && until_ok "$1" api_ok && until_ok "$1" replay_running
}
fault_F10() {
  local p n avail fill=/opt/e2e/data/e2e-fill
  p="$(pid_of record-manager)"; n="$(rec_lines)"
  avail="$(df --output=avail -B1 /opt/e2e/data | tail -1)"
  fallocate -l "$(( avail - 65536 ))" "$fill" || { echo "  fallocate failed"; rm -f "$fill"; return 1; }
  local ok=0
  for _ in 1 2 3 4 5; do sleep 1; kill -0 "$p" 2>/dev/null || ok=1; health_ok || ok=1; done
  rm -f "$fill"
  (( ok == 0 )) || { echo "  record-manager died or REST stopped while the disk was full"; return 1; }
  [[ "$(pid_of record-manager)" == "$p" ]] || { echo "  record-manager restarted"; return 1; }
  until_ok "$1" grows "$(rec_lines)"
}
fault_F11() {
  local p n slow=0 t
  p="$(pid_of record-manager)"; kill -STOP "$p"
  for _ in 1 2 3 4 5; do
    t="$(curl -sk -m 5 -o /dev/null -w '%{time_total}' -H "Authorization: Bearer $token" "$API/api/board/workers")"
    awk -v t="$t" 'BEGIN { exit !(t < 2.0) }' || slow=1; sleep 1
  done
  kill -CONT "$p" 2>/dev/null
  (( slow == 0 )) || { echo "  REST slower than 2 s while record-manager was stopped"; return 1; }
  n="$(rec_lines)"; until_ok "$1" grows "$n"
}
fault_F12() {
  local starts; starts="$(cat /opt/e2e/data/records/*.jsonl 2>/dev/null | grep -c '"event":"start"')"
  systemctl stop e2e.service; systemctl start e2e.service
  until_ok "$1" health_ok && until_ok "$1" api_ok && until_ok "$1" replay_running &&
    until_ok "$1" bash -c "(( \$(cat /opt/e2e/data/records/*.jsonl 2>/dev/null | grep -c '\"event\":\"start\"') > $starts ))"
}

mapfile -t rows < <(grep -E '^\| F[0-9]+ \|' "$ROOT/docs/fault-matrix.md" | awk -F'|' '{gsub(/ /,"",$2); gsub(/ /,"",$6); print $2" "$6}')
(( ${#rows[@]} > 0 )) || fail "fault matrix: no rows in docs/fault-matrix.md"
for f in $(declare -F | awk '{print $3}' | grep '^fault_F'); do
  printf '%s\n' "${rows[@]}" | grep -q "^${f#fault_} " || fail "fault matrix: $f has no row in docs/fault-matrix.md"
done
: > "$W/fault-results.tsv"; bad=0
for r in "${rows[@]}"; do
  id="${r%% *}"; lim="${r##* }"
  declare -F "fault_$id" >/dev/null || fail "fault matrix: row $id has no test (fault_$id)"
  if [[ " ${E2E_FAULT_SKIP:-} " == *" $id "* ]]; then printf '%s\tSKIP\t0s\n' "$id" | tee -a "$W/fault-results.tsv"; continue; fi
  until_ok 60 health_ok || fail "fault matrix: not healthy before $id"
  t0="$SECONDS"
  if "fault_$id" "$lim"; then res=PASS; else res=FAIL; bad=1; fi
  printf '%s\t%s\t%ss\n' "$id" "$res" "$(( SECONDS - t0 ))" | tee -a "$W/fault-results.tsv"
done
(( bad == 0 )) || { cat "$W/fault-results.tsv"; fail "fault matrix: see $W/fault-results.tsv"; }
echo "e2e: fault matrix $(grep -c $'\tPASS\t' "$W/fault-results.tsv") PASS, $(grep -c $'\tSKIP\t' "$W/fault-results.tsv") skipped of ${#rows[@]} (docs/fault-matrix.md)"

# 5b) 낮은 판 거절(기준 U5): 먼저 만든 묶음은 아무것도 바꾸지 않고 거절, --allow-downgrade 면 깔리고, --rollback 으로 돌아온다
bundle0="$(SOURCE_DATE_EPOCH=946684800 bundle_make "$W/dist0")"  # 2000-01-01 에 만든 묶음
v0="$(basename "$bundle0" .tar.gz)"; v0="${v0#e2e-}"
[[ "$v0" == 20000101-0000-* ]] || fail "SOURCE_DATE_EPOCH did not set the bundle version ($v0)"
inst0="$(unpack "$bundle0")"
bash "$inst0/install.sh" --prefix /opt/e2e --owner ws >"$W/install0.log" 2>&1 && fail "older bundle installed without --allow-downgrade"
grep -q "refused: $v0 is older than the current $v1" "$W/install0.log" || { tail -5 "$W/install0.log"; fail "older bundle: no refusal"; }
[[ "$(basename "$(readlink /opt/e2e/current)")" == "$v1" && ! -d "/opt/e2e/releases/$v0" ]] || fail "refused install changed the device"
bash "$inst0/install.sh" --prefix /opt/e2e --owner ws --allow-downgrade >"$W/install0b.log" 2>&1 || { tail -15 "$W/install0b.log"; fail "--allow-downgrade install"; }
[[ "$(basename "$(readlink /opt/e2e/current)")" == "$v0" ]] || fail "--allow-downgrade did not switch to $v0"
bash /opt/e2e/current/install.sh --rollback --prefix /opt/e2e >"$W/rollback0.log" 2>&1 || { cat "$W/rollback0.log"; fail "rollback to $v1"; }
[[ "$(basename "$(readlink /opt/e2e/current)")" == "$v1" ]] || fail "rollback did not return to $v1"
until_ok 90 health_ok || fail "not healthy after rollback to $v1"
echo "e2e: older bundle refused, forced with --allow-downgrade, rolled back to $v1"

# 6) 고장 난 갱신(게이트웨이가 바로 끝남)은 install.sh 가 건강 확인에서 잡아 바로 전 판으로 되돌린다(O4)
printf '#!/bin/sh\nexit 1\n' > "$ROOT/gateway/bin/gateway"
git -C "$ROOT" add -A >/dev/null 2>&1
git -C "$ROOT" -c user.email=e2e@local -c user.name=e2e commit -qm "e2e: broken gateway" >/dev/null 2>&1  # 판 이름(커밋)이 달라지게
bundle2="$(bundle_make "$W/dist2")"
inst2="$(unpack "$bundle2")"
WORKSPACE_HEALTH_WAIT=20 bash "$inst2/install.sh" --prefix /opt/e2e --owner ws >"$W/install2.log" 2>&1 && fail "broken update reported success"
grep -q "rolling back to $v1" "$W/install2.log" || { tail -10 "$W/install2.log"; fail "no rollback"; }
[[ "$(basename "$(readlink /opt/e2e/current)")" == "$v1" ]] || fail "current is not back on $v1"
grep -q "rolled back to $v1 (health ok)" "$W/install2.log" || fail "rolled-back release is not healthy"
ls /opt/e2e/backups/before-*.tar.gz >/dev/null 2>&1 || fail "no settings snapshot before the update"
echo "e2e: broken update rolled back to $v1"

# 7) 끝내기: 서비스를 내리면 플랫폼 프로세스가 남지 않는다
systemctl stop e2e.service
pgrep -u ws -f "process-manager|gateway" >/dev/null && fail "platform processes left after stop"
echo "e2e: OK"
