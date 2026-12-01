#!/bin/bash
# 실기동 e2e(아키텍처 기준 Q2): 묶음 만들기 → install.sh → 서비스와 같은 환경으로 시작 → 바깥에서 닿는지까지 한 번에.
# root 가 돌린다(설치·계정·포트). systemd 는 없어도 된다: systemctl 은 기록만 하는 가짜, 서비스 시작은 설치된 시작 셸을
# 서비스 단위와 같은 환경 변수로 직접 띄운다. 플랫폼 C++ 는 지금 소스로 빌드해 묶음에 넣는다(확정본 대신 — --allow-dirty).
#   docker run --rm --user root -v "$PWD":/src:ro ws-check:24.04 bash -c 'cp -a /src /root/ws && cd /root/ws && bash dev/e2e-product.sh'
set -uo pipefail
ROOT="$(cd "$(dirname "$(readlink -f "$0")")/.." && pwd)"
[[ "$(id -u)" -eq 0 ]] || { echo "e2e: run as root"; exit 2; }
W="$(mktemp -d /tmp/e2e-XXXXXX)"; chmod 755 "$W"
fail() { echo "e2e: FAILED: $*"; [[ -f "$W/start.log" ]] && tail -30 "$W/start.log"; exit 1; }
git config --global --add safe.directory '*' 2>/dev/null

# 1) 플랫폼 C++ 를 지금 소스로 빌드해 */bin 에(묶음이 가져가는 자리)
build() {  # build <폴더> <실행 파일>
  cmake -S "$ROOT/$1" -B "$W/b/$1" -DCMAKE_BUILD_TYPE=Release -DBUILD_TESTING=OFF >"$W/build.log" 2>&1 \
    && cmake --build "$W/b/$1" -j"$(nproc)" >>"$W/build.log" 2>&1 || fail "build $1 ($W/build.log)"
  install -m 755 "$W/b/$1/$2" "$ROOT/$1/bin/$2"
}
build gateway gateway; build manager process-manager; build monitor sysmon
for m in "$ROOT"/managers/*/CMakeLists.txt; do d="$(basename "$(dirname "$m")")"; build "managers/$d" "$d-manager"; done
echo "e2e: platform built"

# 2) 묶음: 시험용 프로필(replay 워커 하나, 화면·로그인 넣음)
mkdir -p "$ROOT/install/profiles/e2e"
cat > "$ROOT/install/profiles/e2e/product.json" <<'JSON'
{"name": "e2e", "ui": true, "login": true, "power_mode": "keep", "workers": {"replay": {"preset": "default", "autostart": true}}}
JSON
export WORKSPACE_RELEASE_KEY="$W/keys/release.pem"
python3 "$ROOT/dev/build_product.py" e2e --local --skip-compile --allow-dirty --out "$W/dist" >"$W/bundle.log" 2>&1 || { tail -15 "$W/bundle.log"; fail "bundle ($W/bundle.log)"; }
bundle="$(ls "$W"/dist/e2e-*.tar.gz | head -1)"
[[ -f "$bundle" ]] || fail "no bundle"
echo "e2e: bundle $(basename "$bundle")"

# 3) 설치(가짜 systemctl: 하는 일을 적기만, is-active 는 '안 돎')
mkdir -p "$W/fakebin"
cat > "$W/fakebin/systemctl" <<SH
#!/bin/bash
echo "systemctl \$*" >> "$W/systemctl.log"
[[ "\$1" == is-active ]] && exit 3
exit 0
SH
chmod 755 "$W/fakebin/systemctl"
id ws >/dev/null 2>&1 || useradd -m ws
mkdir -p "$W/x" && tar -C "$W/x" -xzf "$bundle"
inst="$(dirname "$(find "$W/x" -maxdepth 2 -name install.sh | head -1)")"  # 묶음 맨 위의 제품 install.sh(워커 install.sh 말고)
PATH="$W/fakebin:$PATH" bash "$inst/install.sh" --prefix /opt/e2e --owner ws >"$W/install.log" 2>&1 || fail "install.sh ($W/install.log)"
grep -q "systemctl enable e2e.service" "$W/systemctl.log" || fail "install did not enable the service"
grep -q "^Delegate=yes" /etc/systemd/system/e2e.service || fail "unit has no Delegate=yes"
[[ -f /opt/e2e/first-account.txt && "$(stat -c %a /opt/e2e/first-account.txt)" == 600 ]] || fail "first account file missing or not 0600"
grep -q "password" "$W/install.log" && grep -E "password: [0-9a-f]{8}" "$W/install.log" && fail "install output shows the password"
echo "e2e: installed"

# 4) 서비스와 같은 환경으로 시작
env PATH="$W/fakebin:$PATH" WORKSPACE_DATA=/opt/e2e/data WORKSPACE_UNIT=e2e.service WORKSPACE_OWNER=ws WORKSPACE_PRODUCT=1 \
  WORKSPACE_CONFIG_WRITE=0 bash /opt/e2e/current/workspace-start.sh --service >"$W/start.log" 2>&1 &
SH_PID=$!
ok=0
for _ in $(seq 1 60); do
  [[ "$(curl -sk -o /dev/null -w '%{http_code}' https://127.0.0.1:8443/health)" == 200 ]] && { ok=1; break; }
  sleep 1
done
(( ok )) || fail "HTTPS /health did not answer"
token="$(sed -n 's/^remote UI token (Authorization: Bearer): //p' /opt/e2e/first-account.txt)"
[[ "$(curl -sk -o /dev/null -w '%{http_code}' https://127.0.0.1:8443/api/board/workers)" == 401 ]] || fail "API open without login"
ws_json="$(curl -sk -H "Authorization: Bearer $token" https://127.0.0.1:8443/api/board/workers)"
echo "$ws_json" | grep -q '"replay"' || fail "replay worker not listed: $ws_json"
[[ "$(curl -sk -o /dev/null -w '%{http_code}' https://127.0.0.1:8443/)" == 200 ]] || fail "screen not served"
echo "e2e: running (HTTPS, login, workers listed)"

# 5) 끝내기: 시작 셸이 순서대로 내린다
kill -TERM "$SH_PID"
for _ in $(seq 1 60); do kill -0 "$SH_PID" 2>/dev/null || break; sleep 0.5; done
kill -0 "$SH_PID" 2>/dev/null && fail "start shell did not stop"
pgrep -u ws -f "process-manager|gateway" >/dev/null && fail "platform processes left after stop"
echo "e2e: OK"
