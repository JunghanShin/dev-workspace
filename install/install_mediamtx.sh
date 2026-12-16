#!/bin/bash
# 로컬 미디어 서버(MediaMTX) 설치. install_workspace.sh가 호출한다. 혼자 실행해도 된다.
# 구성은 docs/local-ui-media.md.
#
#   sudo bash install_mediamtx.sh          설치(이미 있으면 건너뜀)
#   bash install_mediamtx.sh --check       상태만 확인. 아무것도 바꾸지 않는다(root 불필요)
#   sudo bash install_mediamtx.sh --uninstall   우리 서비스가 MEDIA_HOME 의 실행 파일을 쓰면 서비스와 MEDIA_HOME 을 지움(제품 지우기)
#
# 선택 부품 media(docs/components.md). 원격 중계 ffmpeg 는 따로(media_relay, install_media_relay.sh).
# 시스템에 남기는 것: 서비스 파일 1개(/etc/systemd/system/workspace-mediamtx.service).
# 실행 파일은 MEDIA_HOME(기본 install/mediamtx, 압축 파일에서 풂)에서 바로 실행하고, 설정은 데이터 폴더에 둔다.
# 제품 설치는 MEDIA_HOME=/opt/workspace-media(제품 여럿이 함께 씀), MEDIA_KEEP_UNIT=1(이미 있는 서비스는 그대로),
# WORKSPACE_OWNER(실행 계정, 묶음 폴더는 root 소유라)를 준다.
#
# 순서:
#   1. MediaMTX가 이미 설치되어 있거나 8554 포트를 다른 프로그램이 쓰고 있으면 건드리지 않는다
#   2. 압축 파일 sha256 확인(공식 배포 checksums.sha256과 같은 값) → 실행 파일 풀기
#   4. <데이터>/config/mediamtx.yml이 없을 때만 기본값 복사. 있으면 손대지 않는다
#   5. 서비스 등록·시작
# 재실행해도 된다. 워크스페이스 경로를 옮겼으면 다시 실행한다(우리 서비스 파일의 경로 갱신).
set -euo pipefail

HERE="$(cd "$(dirname "$(readlink -f "$0")")" && pwd)"
WORKSPACE_ROOT="${WORKSPACE_ROOT:-$(cd "$HERE/.." && pwd)}"
WORKSPACE_DATA="${WORKSPACE_DATA:-${WORKSPACE_ROOT}_data}"

UNIT=workspace-mediamtx.service
UNIT_PATH="/etc/systemd/system/$UNIT"
# 시험한 버전. 바꾸면 다시 시험하고 두 해시를 함께 고친다(압축 파일 해시 = 배포 페이지 checksums.sha256)
VERSION=v1.22.1
TARBALL="$HERE/mediamtx/mediamtx_${VERSION}_linux_arm64.tar.gz"
TARBALL_SHA256=8e87db9faa4f875a1edbae708cfc817ded30ea24a0a249a7f30ae46015d53bf7
MEDIA_HOME="${MEDIA_HOME:-$HERE/mediamtx}"
BIN="$MEDIA_HOME/mediamtx"
BIN_SHA256=f02bca188f6faef3e226fa2dcbe9bc0a472b00d479d4172a600b1c590ba89c4b
CONF="$WORKSPACE_DATA/config/mediamtx.yml"
DEFAULT_CONF="$HERE/config/mediamtx.yml"
RTSP_PORT=8554

CHECK=no
[[ "${1:-}" == --check ]] && CHECK=yes

# ---- --uninstall: 이 MEDIA_HOME 을 쓰는 우리 서비스만 지운다 --------------------------------
if [[ "${1:-}" == --uninstall ]]; then
  [[ "$(id -u)" -eq 0 ]] || { echo "Run as root: sudo bash $0 --uninstall" >&2; exit 1; }
  if [[ -f "$UNIT_PATH" ]] && grep -q "^ExecStart=$BIN " "$UNIT_PATH"; then
    systemctl disable --now "$UNIT" 2>/dev/null || true  # 이미 멈췄어도 계속
    rm -f "$UNIT_PATH"
    systemctl daemon-reload
    echo "mediamtx: removed $UNIT"
  else
    echo "mediamtx: $UNIT does not run $BIN; left as is"
  fi
  [[ "$MEDIA_HOME" == "$HERE/mediamtx" ]] || rm -rf "$MEDIA_HOME"
  exit 0
fi

log()  { echo "mediamtx: $*"; }
warn() { echo "mediamtx: warning: $*" >&2; }

sha() { sha256sum "$1" | cut -d' ' -f1; }
bin_ok() { [[ -f "$BIN" ]] && [[ "$(sha "$BIN")" == "$BIN_SHA256" ]]; }
# 시험한 판을 MEDIA_HOME 에 푼다(압축 파일 해시 → 풀기 → 실행 파일 해시). 실패하면 끝낸다
extract() {
  [[ -f "$TARBALL" ]] || { echo "missing $TARBALL" >&2; exit 1; }
  if [[ "$(sha "$TARBALL")" != "$TARBALL_SHA256" ]]; then
    echo "checksum mismatch: $TARBALL is not the official MediaMTX $VERSION release" >&2
    exit 1
  fi
  mkdir -p "$MEDIA_HOME"
  tar -xzf "$TARBALL" -C "$MEDIA_HOME" mediamtx
  bin_ok || { echo "extracted $BIN does not match the tested build" >&2; exit 1; }
}

# 원격 중계 대상(설정의 runOnAvailable 끝 주소). relay_target <설정 파일>
relay_target() {
  grep -E '^[[:space:]]*runOnAvailable:' "$1" 2>/dev/null | grep -oE 'rtsps?://[^ ]+$' | grep -v 127.0.0.1 | head -1 || true  # 원격 중계 주소가 없을 수 있다(빈 값)
}

# ---- 1. 이미 설치되어 있는지 ------------------------------------------------------------
# 우리 서비스가 아닌 MediaMTX 서비스(수동 설치 등), 서비스 밖에서 도는 mediamtx, 8554를 쓰는 다른 프로그램
foreign_units=()
declare -A seen_units=()
for f in /etc/systemd/system/*mediamtx*.service /lib/systemd/system/*mediamtx*.service \
         /usr/lib/systemd/system/*mediamtx*.service; do
  [[ -f "$f" ]] || continue
  real="$(readlink -f "$f")"   # /lib -> /usr/lib 링크로 같은 파일이 두 번 잡히지 않게
  if [[ "$(basename "$f")" != "$UNIT" && -z "${seen_units[$real]:-}" ]]; then
    seen_units[$real]=1
    foreign_units+=("$f")
  fi
done
ours_active=no
systemctl is-active --quiet "$UNIT" 2>/dev/null && ours_active=yes
ours_pid="$(systemctl show -p MainPID --value "$UNIT" 2>/dev/null || echo 0)"
foreign_pids=()
while read -r pid; do
  if [[ -n "$pid" && "$pid" != "$ours_pid" ]]; then foreign_pids+=("$pid"); fi
done < <(pgrep -x mediamtx || true)  # 떠 있는 것이 없으면 빈 목록
port_user=""
if [[ "$ours_active" == no ]] && ss -Hltn "sport = :$RTSP_PORT" 2>/dev/null | grep -q .; then
  port_user="$(ss -Hltnp "sport = :$RTSP_PORT" 2>/dev/null | grep -oE 'users:\(\("[^"]+"' | head -1 | cut -d'"' -f2)"
  port_user="${port_user:-unknown (run with sudo to see)}"
fi

if (( ${#foreign_units[@]} > 0 || ${#foreign_pids[@]} > 0 )) || [[ -n "$port_user" ]]; then
  log "a media server is already installed outside the workspace; leaving it as is"
  for f in "${foreign_units[@]}"; do
    log "  service: $f ($(systemctl is-active "$(basename "$f")" 2>/dev/null || true))"  # 상태 글만 보여 줌
  done
  for pid in "${foreign_pids[@]}"; do
    log "  process: $pid $(tr '\0' ' ' < "/proc/$pid/cmdline" 2>/dev/null || true)"
  done
  [[ -z "$port_user" ]] || log "  port $RTSP_PORT in use by: $port_user"
  log "  workers can send to rtsp://127.0.0.1:$RTSP_PORT/<path> if that server accepts it."
  log "  remote relay and local WebRTC (:8889) depend on that server's config"
  exit 0
fi

# ---- --check: 상태만 출력 ----------------------------------------------------------------
if [[ "$CHECK" == yes ]]; then
  log "not installed outside the workspace"
  log "service $UNIT: $([[ -f "$UNIT_PATH" ]] && systemctl is-active "$UNIT" 2>/dev/null || echo 'not installed')"
  if bin_ok; then
    log "binary: $BIN ($VERSION, ok)"
  elif [[ -f "$TARBALL" ]]; then
    log "binary: not extracted yet ($TARBALL present)"
  else
    warn "missing $TARBALL"
  fi
  if [[ -f "$CONF" ]]; then
    t="$(relay_target "$CONF")"
    log "config: $CONF (remote relay: ${t:-off})"
  else
    log "config: $CONF (not created yet)"
  fi
  exit 0
fi

if [[ "$(id -u)" -ne 0 ]]; then
  echo "Run as root: sudo bash $0   (status only: bash $0 --check)" >&2
  exit 1
fi
if [[ "$WORKSPACE_ROOT" =~ [[:space:]] || "$WORKSPACE_DATA" =~ [[:space:]] ]]; then
  echo "workspace/data path must not contain spaces" >&2
  exit 1
fi
OWNER="${WORKSPACE_OWNER:-$(stat -c %U "$WORKSPACE_ROOT")}"
OWNER_GRP="$(id -gn "$OWNER")"

# 제품(MEDIA_KEEP_UNIT=1): 보드에 하나를 함께 쓴다. 이미 서비스가 있으면 그것을 쓰고 서비스는 바꾸지 않는다.
# 단 그 서비스가 이 MEDIA_HOME 의 실행 파일을 쓰고 이 묶음의 판이 더 새것이면 실행 파일만 올리고 다시 띄운다
# (고친 것이 장비까지 닿게, 기준 U5). 옛 묶음이 함께 쓰는 서버를 내리지는 않는다
if [[ "${MEDIA_KEEP_UNIT:-0}" == 1 && -f "$UNIT_PATH" ]]; then
  if grep -q "^ExecStart=$BIN " "$UNIT_PATH" && ! bin_ok; then
    have="$("$BIN" --version 2>/dev/null | head -1 || true)"  # 없거나 깨진 실행 파일이면 빈 값
    if [[ -z "$have" || "$(printf '%s\n%s\n' "$have" "$VERSION" | sort -V | tail -1)" == "$VERSION" ]]; then
      extract
      systemctl restart "$UNIT"
      log "shared $UNIT updated: ${have:-none} -> $VERSION"
      exit 0
    fi
    log "shared $UNIT runs $have (newer than $VERSION); not changed"
    exit 0
  fi
  systemctl enable --now "$UNIT" >/dev/null 2>&1 || true  # 켜기만 시도, 상태는 아래 줄로 알림
  log "shared $UNIT already installed ($(systemctl is-active "$UNIT" 2>/dev/null || true)); not changed"
  exit 0
fi

# ---- 2. 실행 파일 -----------------------------------------------------------------------
REPLACED=0  # 새 판을 풀었으면 도는 서비스를 다시 띄운다(아래 5)
if bin_ok; then
  log "binary ok: $BIN ($VERSION)"
else
  extract
  REPLACED=1
  [[ "$MEDIA_HOME" != "$HERE/mediamtx" ]] || chown "$OWNER:$OWNER_GRP" "$BIN"  # 제품 MEDIA_HOME 은 root 소유 그대로
  log "extracted $BIN ($VERSION)"
fi
chmod 755 "$BIN"

# ---- 4. 설정(없을 때만) --------------------------------------------------------------------
mkdir -p "$WORKSPACE_DATA/config"
chown "$OWNER:$OWNER_GRP" "$WORKSPACE_DATA" "$WORKSPACE_DATA/config"
if [[ -f "$CONF" ]]; then
  log "config exists, not changed: $CONF"
else
  install -m 644 -o "$OWNER" -g "$OWNER_GRP" "$DEFAULT_CONF" "$CONF"
  log "config created: $CONF"
fi
t="$(relay_target "$CONF")"
log "remote relay: ${t:-off} (edit $CONF to change)"

# ---- 5. 서비스 ----------------------------------------------------------------------------
tmp="$(mktemp)"
trap 'rm -f "$tmp"' EXIT
sed -e "s|@MEDIA_BIN@|$BIN|g" -e "s|@WORKSPACE_ROOT@|$WORKSPACE_ROOT|g" -e "s|@WORKSPACE_DATA@|$WORKSPACE_DATA|g" -e "s|@WORKSPACE_USER@|$OWNER|g" \
  "$HERE/systemd/$UNIT" > "$tmp"
if [[ -f "$UNIT_PATH" ]] && cmp -s "$tmp" "$UNIT_PATH"; then
  systemctl enable "$UNIT" >/dev/null 2>&1
  if systemctl is-active --quiet "$UNIT" && (( REPLACED )); then
    systemctl restart "$UNIT"
    log "restarted $UNIT on the new binary ($VERSION)"
  elif systemctl is-active --quiet "$UNIT"; then
    log "already installed and running: $UNIT (not restarted)"
  else
    systemctl start "$UNIT"
    log "started $UNIT"
  fi
else
  install -m 644 "$tmp" "$UNIT_PATH"
  systemctl daemon-reload
  systemctl enable "$UNIT" >/dev/null 2>&1
  systemctl restart "$UNIT"
  log "installed $UNIT_PATH and started"
fi

sleep 3
if systemctl is-active --quiet "$UNIT"; then
  log "running: $(journalctl -u "$UNIT" -b --no-pager -o cat 2>/dev/null | grep -m1 'RTSP\] started' || echo 'see journalctl -u '"$UNIT")"
  log "workers send to rtsp://127.0.0.1:$RTSP_PORT/<path>; view at http://<jetson>:8889/<path>"
else
  echo "mediamtx: $UNIT is not running. journalctl -u $UNIT -n 50" >&2
  exit 1
fi
