#!/bin/bash
# 원격 중계 부품(media_relay = ffmpeg, docs/components.md). 미디어 서버가 원격 미디어 서버로 영상을 넘길 때 쓴다.
#
#   sudo bash install_media_relay.sh     설치(이미 있으면 건너뜀)
#   bash install_media_relay.sh --check  상태만
#   sudo bash install_media_relay.sh --uninstall   아무것도 지우지 않는다(OS 패키지라 다른 프로그램이 쓸 수 있음)
set -euo pipefail
log() { echo "media_relay: $*"; }
case "${1:-}" in
  --check) log "ffmpeg: $(command -v ffmpeg || echo 'not installed')"; exit 0 ;;
  --uninstall) log "ffmpeg is an OS package; left installed"; exit 0 ;;
esac
if command -v ffmpeg >/dev/null; then log "ffmpeg ok: $(command -v ffmpeg)"; exit 0; fi
[[ "$(id -u)" -eq 0 ]] || { echo "Run as root: sudo bash $0" >&2; exit 1; }
log "installing ffmpeg"
export DEBIAN_FRONTEND=noninteractive
{ apt-get update && apt-get install -y ffmpeg; } || { echo "media_relay: could not install ffmpeg (offline?)" >&2; exit 1; }
log "ffmpeg ok: $(command -v ffmpeg)"
