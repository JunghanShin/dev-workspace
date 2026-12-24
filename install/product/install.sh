#!/bin/bash
# 제품 묶음 설치(장비에서 root로). 제품 빌드(화면 또는 dev/build-product.sh)가 만든 묶음 안에 들어간다(워크스페이스 design.md 11.4).
#
#   sudo bash install.sh [--prefix DIR] [--owner USER] [--no-start] [--trust-key FILE]   설치(또는 새 버전으로 갱신)
#     묶음 서명을 확인한다(verify-bundle.sh, 기준 S16): 처음 설치는 묶음의 키를 PREFIX/release.pub 에 고정하고
#     (--trust-key 면 그 파일을), 그 뒤 갱신은 고정한 키가 서명한 묶음만 받는다
#     지금 판보다 먼저 만든 묶음은 거절한다(기준 U5). 뜻한 되돌림은 --rollback 또는 --allow-downgrade
#   sudo bash install.sh --rollback [--prefix DIR]                     바로 전 버전으로 되돌림
#   sudo bash install.sh --status [--prefix DIR]                       설치된 버전·서비스 상태
#   sudo bash install.sh --uninstall [--purge] [--prefix DIR]          서비스·실행 파일 제거(--purge면 데이터도)
#   sudo bash install.sh --backup FILE [--prefix DIR]                  설정·상태(data/config·state)를 FILE(tar.gz, 0600)로 —
#     장비 밖(USB·PC)에 둔다(기준 D4, docs/operations.md 「백업·복원」). 기록(records/)은 넣지 않음. 비밀(사용자 파일·토큰·TLS 키)이 들어 있다
#   sudo bash install.sh --restore FILE [--prefix DIR]                 서비스를 멈추고 설정·상태를 FILE 로 바꾼 뒤 다시 띄워 건강 확인
#
# 놓는 곳(기본 PREFIX=/opt/<제품 이름>):
#   PREFIX/releases/<버전>/   이 묶음(읽기 전용, root 소유)          PREFIX/current → 쓰는 버전(링크)
#   PREFIX/data/              설정·상태·로그·기록(워커 실행 계정 소유). 처음 설치할 때 프로필로 채우고 첫 계정(admin)·원격 화면 토큰을 만든다
#   /etc/systemd/system/<이름>.service   자동 시작·자동 재시작(Restart=always), 제품 모드 환경
#   전원 모드: 제품 빌드에서 고른 모드(PRODUCT_POWER_MODE, keep이면 건드리지 않음)를 맞춘다
#   선택 부품: 묶음의 COMPONENTS(든 워커가 needs 로 선언한 것, docs/components.md)만 설치. 미디어 서버 실행 파일은
#     MEDIA_HOME(/opt/workspace-media, 이 보드의 제품들이 함께 씀). 지울 때 다른 제품이 쓰면 남긴다
set -euo pipefail

HERE="$(cd "$(dirname "$(readlink -f "$0")")" && pwd)"
NAME="$(cat "$HERE/PRODUCT_NAME")"
VERSION="$(cat "$HERE/VERSION")"
PREFIX="/opt/$NAME"
OWNER="${SUDO_USER:-}"
ACTION=install START=1 PURGE=0 TRUST_KEY="" ARCHIVE="" ALLOW_DOWNGRADE=0
while (( $# )); do
  case "$1" in
    --prefix) PREFIX="$2"; shift ;;
    --owner) OWNER="$2"; shift ;;
    --no-start) START=0 ;;
    --allow-downgrade) ALLOW_DOWNGRADE=1 ;;
    --rollback) ACTION=rollback ;;
    --status) ACTION=status ;;
    --uninstall) ACTION=uninstall ;;
    --purge) PURGE=1 ;;
    --trust-key) TRUST_KEY="$2"; shift ;;
    --backup) ACTION=backup; ARCHIVE="$2"; shift ;;
    --restore) ACTION=restore; ARCHIVE="$2"; shift ;;
    *) echo "unknown option $1" >&2; exit 2 ;;
  esac
  shift
done
MEDIA_HOME=/opt/workspace-media
comp_env() { env WORKSPACE_ROOT="$1" WORKSPACE_DATA="$DATA" WORKSPACE_OWNER="${OWNER:-root}" MEDIA_HOME="$MEDIA_HOME" MEDIA_KEEP_UNIT=1 "${@:2}"; }
UNIT="$NAME.service"
UNIT_FILE="/etc/systemd/system/$UNIT"
DATA="$PREFIX/data"
log() { echo "$NAME install: $*"; }
[[ "$(id -u)" -eq 0 ]] || { echo "run as root: sudo bash $0 $*" >&2; exit 1; }
# 건강 확인과 자동 되돌리기(아키텍처 기준 O4): 다시 띄운 뒤 /health 가 HEALTH_WAIT 초 안에 200 이 아니면 바로 전 판으로
HEALTH_WAIT="${WORKSPACE_HEALTH_WAIT:-90}"
[[ "$HEALTH_WAIT" =~ ^[1-9][0-9]*$ ]] || { log "error: invalid WORKSPACE_HEALTH_WAIT: $HEALTH_WAIT (must be a positive integer)"; exit 1; }
health_ok() {
  local port i
  port="$(sed -n 's/^WORKSPACE_REST_PORT=\([0-9][0-9]*\).*/\1/p' "$DATA/config/workspace.env" 2>/dev/null | tail -1)"
  command -v curl >/dev/null || { log "warning: no curl; health check skipped"; return 0; }
  for (( i = 0; i < HEALTH_WAIT; i++ )); do  # 보드 안(127.0.0.1)은 평문 그대로(HTTPS 로 넘기지 않음)
    [[ "$(curl -s -o /dev/null -w '%{http_code}' --max-time 2 "http://127.0.0.1:${port:-8080}/health")" == 200 ]] && return 0
    sleep 1
  done
  return 1
}

backup_to() {  # backup_to <파일>: 설정·상태만, root 만 읽게
  # state/ 는 첫 기동이 만든다: --no-start 로 깔고 아직 안 띄운 장비에는 이 폴더가 없다 → 있는 것만 묶는다(빈 state 를 설치가 만들어 두는 쪽은 이미 깔린 장비를 못 고친다)
  local parts=(config)
  [[ ! -d "$DATA/state" ]] || parts+=(state)
  ( umask 077; tar -C "$DATA" -czf "$1" "${parts[@]}" )
}

case "$ACTION" in
  status)
    echo "current: $(readlink "$PREFIX/current" 2>/dev/null || echo none)"
    echo "previous: $(cat "$PREFIX/previous" 2>/dev/null || echo none)"
    ls "$PREFIX/releases" 2>/dev/null | sed 's/^/release: /'
    systemctl --no-pager status "$UNIT" --lines=5 || true  # 보여 주기만(멈춰 있어도 3을 돌려줌)
    exit 0 ;;
  rollback)
    prev="$(cat "$PREFIX/previous" 2>/dev/null || true)"
    [[ -n "$prev" && -d "$PREFIX/releases/$prev" ]] || { log "no previous release"; exit 1; }
    cur="$(basename "$(readlink "$PREFIX/current")")"
    ln -sfn "releases/$prev" "$PREFIX/current.new" && mv -T "$PREFIX/current.new" "$PREFIX/current"
    echo "$cur" > "$PREFIX/previous"
    log "rolled back to $prev (previous: $cur)"
    systemctl restart "$UNIT"
    exit 0 ;;
  backup)
    [[ -n "$ARCHIVE" && -d "$DATA/config" ]] || { log "nothing to back up ($DATA/config) or no file given"; exit 1; }
    backup_to "$ARCHIVE"
    log "backup -> $ARCHIVE ($(du -k "$ARCHIVE" | cut -f1) KiB; keep it off this board — it holds the user file, tokens and TLS key)"
    exit 0 ;;
  restore)
    [[ -f "$ARCHIVE" ]] || { log "no backup file: $ARCHIVE"; exit 1; }
    # 들어 있는 것이 config/·state/ 아래뿐이어야 한다(절대 경로·.. 거절)
    bad="$(tar -tzf "$ARCHIVE" | grep -vE '^(config|state)(/|$)' | head -1 || true)"  # 다른 경로가 없으면 grep 이 1 — 빈 값이 정상
    [[ -z "$bad" ]] && ! tar -tzf "$ARCHIVE" | grep -q '\.\./' || { log "backup refused: unexpected path ${bad:-..}"; exit 1; }
    systemctl stop "$UNIT"
    stamp="$(date +%Y%m%d-%H%M%S)"
    for d in config state; do [[ -e "$DATA/$d" ]] && mv "$DATA/$d" "$DATA/$d.before-restore-$stamp"; done
    tar -C "$DATA" -xzf "$ARCHIVE"
    for d in config state; do  # 첫 기동 전에 뜬 백업에는 state 가 없다 — 풀린 것만 소유자를 맞춘다(state 는 다음 기동이 만든다)
      [[ ! -e "$DATA/$d" ]] || chown -R "$(stat -c %u "$DATA"):$(stat -c %g "$DATA")" "$DATA/$d"
    done
    systemctl start "$UNIT"
    if health_ok; then log "restored from $ARCHIVE (health ok; the replaced files are *.before-restore-$stamp)"; exit 0; fi
    log "error: not healthy after restore; the replaced files are $DATA/*.before-restore-$stamp"
    exit 1 ;;
  uninstall)
    systemctl disable --now "$UNIT" 2>/dev/null || true  # 이미 지운 서비스여도 계속 정리
    rm -f "$UNIT_FILE" "/etc/systemd/system.conf.d/$NAME-watchdog.conf"
    systemctl daemon-reexec
    systemctl daemon-reload
    # 선택 부품: 이 보드의 다른 제품(/opt/*/current/COMPONENTS)이 쓰지 않는 것만 지운다
    if [[ -f "$PREFIX/current/COMPONENTS" ]]; then
      while IFS=$'\t' read -r cname cinst; do
        [[ -n "$cname" ]] || continue
        users="$(grep -lP "^$cname\t" /opt/*/current/COMPONENTS 2>/dev/null | grep -v "^$PREFIX/current/" || true)"  # 다른 제품 없으면 빈 값
        if [[ -n "$users" ]]; then log "component $cname kept (used by: $(echo $users | tr ' ' ','))"
        else comp_env "$PREFIX/current" bash "$PREFIX/current/$cinst" --uninstall || log "warning: component $cname uninstall failed"; fi
      done < "$PREFIX/current/COMPONENTS"
    fi
    rm -rf "$PREFIX/releases" "$PREFIX/current" "$PREFIX/previous"
    if (( PURGE )); then rm -rf "$DATA" "$PREFIX/backups"; rm -f "$PREFIX/release.pub" "$PREFIX/first-account.txt"; rmdir "$PREFIX" 2>/dev/null || true; log "removed with data"  # rmdir: 다른 판이 남아 있으면 폴더는 둔다
    else log "removed (data kept: $DATA)"; fi
    exit 0 ;;
esac

# ---- 설치·갱신 -----------------------------------------------------------------------------
[[ -n "$OWNER" && "$OWNER" != root ]] || { log "give the account that runs the workers: --owner USER"; exit 1; }
id "$OWNER" >/dev/null || { log "no such user: $OWNER"; exit 1; }
PINNED="$PREFIX/release.pub"
if [[ -n "$TRUST_KEY" && ! -f "$PINNED" ]]; then  # 처음 설치를 미리 아는 키로
  mkdir -p "$PREFIX" && install -m 644 -o root -g root "$TRUST_KEY" "$PINNED"
fi
VERIFIER="$HERE/verify-bundle.sh"
[[ -f "$PREFIX/current/verify-bundle.sh" ]] && VERIFIER="$PREFIX/current/verify-bundle.sh"
bash "$VERIFIER" "$HERE" "$PINNED" || { log "bundle refused (see above)"; exit 1; }
[[ -f "$PINNED" ]] || { mkdir -p "$PREFIX" && install -m 644 -o root -g root "$HERE/release.pub" "$PINNED"; }
# 낮은 판 거절(기준 U5): 판 이름 앞부분(YYYYMMDD-HHMM, 묶음을 만든 시각)이 지금 판보다 이르면 아무것도 바꾸지 않고 멈춘다.
# 실수로 옛 묶음을 깔아 고친 결함이 되살아나지 않게. 뜻한 되돌림은 --rollback(바로 전 판) 또는 --allow-downgrade.
# 처음 설치, 같은 시각(같은 분), 그 꼴이 아닌 판 이름은 막지 않는다
if [[ -L "$PREFIX/current" ]]; then
  cur="$(basename "$(readlink "$PREFIX/current")")"
  new_t="${VERSION:0:13}" cur_t="${cur:0:13}"
  if [[ "$new_t" =~ ^[0-9]{8}-[0-9]{4}$ && "$cur_t" =~ ^[0-9]{8}-[0-9]{4}$ && "$new_t" < "$cur_t" ]]; then
    if (( ALLOW_DOWNGRADE )); then
      log "warning: installing $VERSION, older than the current $cur (--allow-downgrade)"
    else
      log "refused: $VERSION is older than the current $cur (go back with --rollback, or force with --allow-downgrade)"
      exit 1
    fi
  fi
fi
POWER_MODE="$(cat "$HERE/PRODUCT_POWER_MODE" 2>/dev/null || echo keep)"
if [[ "$POWER_MODE" != keep ]]; then  # 설치 전에: 이 장비에 없는 모드면 아무것도 바꾸지 않고 멈춘다
  bash "$HERE/install/bin/workspace-power-mode" --check "$POWER_MODE" \
    || { log "power mode $POWER_MODE is not available on this device (bundle built for another module?)"; exit 1; }
fi

# 갱신 전 설정·상태 스냅숏(장비 안 — 갱신이 설정을 망쳤을 때 --restore 로). 장비 밖 백업은 --backup(사람이 옮김). 최근 5개
if [[ -d "$DATA/config" ]]; then
  mkdir -p "$PREFIX/backups" && chmod 700 "$PREFIX/backups"
  backup_to "$PREFIX/backups/before-$VERSION.tar.gz"
  ls -1t "$PREFIX/backups"/before-*.tar.gz | tail -n +6 | xargs -r rm -f
fi

REL="$PREFIX/releases/$VERSION"
mkdir -p "$PREFIX/releases"
rm -rf "$REL.tmp"
cp -a "$HERE/." "$REL.tmp"
chown -R root:root "$REL.tmp"
chmod -R go-w "$REL.tmp"
rm -rf "$REL"
mv "$REL.tmp" "$REL"
log "release $VERSION -> $REL"

# 데이터 폴더: 처음이면 프로필 파일, 장비별 토큰(REST 인증). 있으면 그대로 둔다(현장 값 유지)
mkdir -p "$DATA/config"
for f in "$REL"/profile/*; do
  [[ -e "$f" ]] || continue
  [[ -e "$DATA/config/$(basename "$f")" ]] || cp "$f" "$DATA/config/"
done
ENV_FILE="$DATA/config/workspace.env"
touch "$ENV_FILE"
grep -q '^WORKSPACE_UI=' "$ENV_FILE" || printf 'WORKSPACE_UI=%s\n' "$(cat "$REL/PRODUCT_UI")" >> "$ENV_FILE"
# 포트(기준 C14): 묶음이 선언한 포트를 처음 한 번 넣는다. 이 보드의 다른 제품이 같은 포트를 쓰면 설치를 멈춘다
while IFS= read -r kv; do
  [[ -n "$kv" ]] && ! grep -q "^${kv%%=*}=" "$ENV_FILE" && echo "$kv" >> "$ENV_FILE"
done < <(cat "$REL/PRODUCT_PORTS" 2>/dev/null)
ports_of() {  # ports_of <workspace.env> → "REST HTTPS"(기본 8080 8443)
  local r h
  r="$(sed -n 's/^WORKSPACE_REST_PORT=\([0-9][0-9]*\).*/\1/p' "$1" 2>/dev/null | tail -1)"
  h="$(sed -n 's/^WORKSPACE_HTTPS_PORT=\([0-9][0-9]*\).*/\1/p' "$1" 2>/dev/null | tail -1)"
  echo "${r:-8080} ${h:-8443}"
}
MY_PORTS="$(ports_of "$ENV_FILE")"
for u in /etc/systemd/system/*.service; do
  [[ -f "$u" && "$u" != "$UNIT_FILE" ]] && grep -q '^Environment=WORKSPACE_PRODUCT=1' "$u" || continue
  odata="$(sed -n 's/^Environment=WORKSPACE_DATA=//p' "$u" | head -1)"
  [[ -n "$odata" && "$odata" != "$DATA" ]] || continue
  for p in $MY_PORTS; do
    for q in $(ports_of "$odata/config/workspace.env"); do
      if [[ "$p" == "$q" ]]; then
        log "error: port $p is already used by $(basename "$u" .service) on this board; give this product other ports (product.json ports, or WORKSPACE_REST_PORT / WORKSPACE_HTTPS_PORT in $ENV_FILE)"
        exit 1
      fi
    done
  done
done
if ! systemctl is-active "$UNIT" >/dev/null 2>&1 && command -v ss >/dev/null; then  # 처음 띄울 때: 이미 다른 프로그램이 듣는 포트
  for p in $MY_PORTS; do
    [[ -z "$(ss -ltnH "sport = :$p" 2>/dev/null)" ]] || { log "error: port $p is already in use on this board (ss -ltnp 'sport = :$p')"; exit 1; }
  done
fi
chmod 600 "$ENV_FILE"
chown -R "$(id -u "$OWNER"):$(id -g "$OWNER")" "$DATA"

# 첫 계정(docs/gateway.md 3장): 로그인을 넣은 묶음(PRODUCT_LOGIN=on, 빌드에서 고름)만. 그때는 사용자 파일(config/users.json)이 있어야 열린다.
# 사용자가 하나도 없으면 관리 계정 admin(maintainer)과 원격 화면용 토큰 remote를 만들어 root 만 읽는 파일(<PREFIX>/first-account.txt)에 둔다.
# 나중에 바꾸기: sudo -u <계정> WORKSPACE_DATA=<데이터> <PREFIX>/current/gateway/bin/gateway user passwd admin / token add …
GW="$REL/gateway/bin/gateway"
# 계정 권한으로(시작 셸과 같은 setpriv — sudo 가 없는 장비에서도)
gw_cli() { setpriv --reuid="$(id -u "$OWNER")" --regid="$(id -g "$OWNER")" --init-groups env WORKSPACE_DATA="$DATA" HOME="$(getent passwd "$OWNER" | cut -d: -f6)" "$GW" "$@"; }
LOGIN="$(cat "$REL/PRODUCT_LOGIN" 2>/dev/null || echo off)"
if [[ "$LOGIN" == on && -x "$GW" ]] && [[ -z "$(gw_cli user list 2>/dev/null)" ]]; then
  PASS="$(head -c 12 /dev/urandom | od -An -tx1 | tr -d ' \n')"
  if printf '%s\n%s\n' "$PASS" "$PASS" | gw_cli user add admin maintainer >/dev/null \
     && RTOKEN="$(gw_cli token add admin remote 2>/dev/null)"; then
    # 비밀번호·토큰은 화면·로그에 찍지 않는다(설치 출력이 기록에 남는다, 기준 S3): root 만 읽는 파일 하나에
    FIRST="$PREFIX/first-account.txt"
    ( umask 077; printf 'user: admin\npassword: %s\nremote UI token (Authorization: Bearer): %s\n' "$PASS" "$RTOKEN" > "$FIRST" )
    chown root:root "$FIRST"; chmod 600 "$FIRST"
    log "first account created: user admin — password and remote token are in $FIRST (root only). Read it, change the password, then delete the file"
  else
    log "warning: could not create the first account; add one: sudo -u $OWNER WORKSPACE_DATA=$DATA $GW user add <name> maintainer"
  fi
fi

# 워커 시스템 설치(udev, SDK 등). 워커 폴더의 install.sh를 제품 경로로
for inst in "$REL"/workers/*/workspace/install.sh; do
  [[ -f "$inst" ]] || continue
  w="$(basename "$(dirname "$(dirname "$inst")")")"
  if WORKSPACE_ROOT="$REL" WORKSPACE_DATA="$DATA" WORKSPACE_OWNER="$OWNER" bash "$inst"; then log "worker $w installed"
  else log "warning: worker $w install failed"; fi
done

# 선택 부품(docs/components.md): 든 워커가 선언한 것만. 이미 있으면(다른 제품·수동 설치) 각 스크립트가 건너뛴다
while IFS=$'\t' read -r cname cinst; do
  [[ -n "$cname" ]] || continue
  if comp_env "$REL" bash "$REL/$cinst"; then log "component $cname installed"
  else log "warning: component $cname install failed (workers that need it stay disabled)"; fi
done < <(cat "$REL/COMPONENTS" 2>/dev/null)

# 전원 모드(제품 빌드에서 고름)
if [[ "$POWER_MODE" != keep ]]; then
  bash "$REL/install/bin/workspace-power-mode" "$POWER_MODE" | sed "s/^/$NAME install: /"
fi

# 서비스: 제품 모드(설정 잠금 여부는 묶음이 정함), 자동 재시작
cat > "$UNIT_FILE" <<UNIT
[Unit]
Description=$NAME (product $VERSION)
Wants=network-online.target
After=network-online.target NetworkManager.service

[Service]
# 워커 스레드 실시간 우선순위·워커 nice 낮추기 허용(제공 도구, design.md 6.6.9). 일반 계정으로 낮춰도 이어짐
LimitRTPRIO=95
LimitNICE=40
Type=simple
Environment=WORKSPACE_DATA=$DATA
Environment=WORKSPACE_UNIT=$UNIT
Environment=WORKSPACE_OWNER=$OWNER
Environment=WORKSPACE_PRODUCT=1
Environment=WORKSPACE_CONFIG_WRITE=$(cat "$REL/PRODUCT_CONFIG_WRITE")
ExecStart=/bin/bash $PREFIX/current/workspace-start.sh --service
KillMode=mixed
# 워커 격리·상한(기준 C7·C8): 이 서비스의 cgroup 을 시작 셸에 맡긴다(shell·m/manager·m/workers)
Delegate=yes
TimeoutStopSec=45
Restart=always
RestartSec=3
# 워치독(기준 F2, design.md 11.4): Manager 가 모든 스레드가 살아 있을 때만 1 s 마다 WATCHDOG=1 — 60 s 끊기면 다시 띄운다.
# 알림은 Manager 가 보낸다(시작 셸의 자식이라 all). 첫 알림까지 시작 셸 준비(nginx·인증서)가 들어가 넉넉히
WatchdogSec=60
NotifyAccess=all

[Install]
WantedBy=multi-user.target
UNIT

# 쓰는 버전 바꾸기(링크를 한 번에). 전 버전은 되돌리기용으로 기록
if [[ -L "$PREFIX/current" ]]; then
  cur="$(basename "$(readlink "$PREFIX/current")")"
  [[ "$cur" != "$VERSION" ]] && echo "$cur" > "$PREFIX/previous"
fi
ln -sfn "releases/$VERSION" "$PREFIX/current.new" && mv -T "$PREFIX/current.new" "$PREFIX/current"
# 보드 워치독(기준 F2): systemd 가 하드웨어 워치독(Jetson tegra wdt)을 먹이게 — systemd 자체가 멈추면 보드가 리셋된다.
# 이 장비는 이 제품 전용이라 장비 설정으로 둔다. 장치가 없으면 systemd 가 건너뛴다
WD_CONF="/etc/systemd/system.conf.d/$NAME-watchdog.conf"
mkdir -p "$(dirname "$WD_CONF")"
printf '[Manager]\nRuntimeWatchdogSec=60\nRebootWatchdogSec=5min\n' > "$WD_CONF"
systemctl daemon-reexec  # system.conf 를 다시 읽는다(서비스는 그대로)
systemctl daemon-reload
systemctl enable "$UNIT" >/dev/null
if (( START )); then
  systemctl restart "$UNIT"
  if health_ok; then
    log "started $UNIT (health ok)"
  else
    prev="$(cat "$PREFIX/previous" 2>/dev/null || true)"
    if [[ -n "$prev" && -d "$PREFIX/releases/$prev" ]]; then
      log "error: $VERSION did not become healthy in ${HEALTH_WAIT}s; rolling back to $prev"
      ln -sfn "releases/$prev" "$PREFIX/current.new" && mv -T "$PREFIX/current.new" "$PREFIX/current"
      echo "$VERSION" > "$PREFIX/previous"
      systemctl restart "$UNIT"
      if health_ok; then log "rolled back to $prev (health ok)"; else log "error: $prev is not healthy either"; fi
    else
      log "error: $VERSION did not become healthy in ${HEALTH_WAIT}s and there is no previous release"
    fi
    exit 1
  fi
else
  log "installed (not started): systemctl start $UNIT"
fi
log "done: $NAME $VERSION (rollback: sudo bash $REL/install.sh --rollback --prefix $PREFIX)"
