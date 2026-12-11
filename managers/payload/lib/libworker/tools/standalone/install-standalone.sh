#!/bin/bash
# 워커 하나를 워크스페이스 없이 쓰도록 단독 빌드해서 폴더 하나에 설치한다(PROTOCOL.md).
#
#   install-standalone.sh <워커 폴더> [--dest DIR] [--id ID] [--preset NAME] [--exec NAME] [--jobs N]
#
#   --dest   설치할 곳(기본: 지금 폴더). 그 아래 <워커 폴더 이름>/ 을 만든다
#   --id     워커 id(기본: 워커 폴더 이름). 소켓 이름이 된다(<id>.sock)
#   --preset 설정에 쓸 프리셋(기본 default, presets/<이름>.json 또는 workspace/presets/<이름>.json)
#   --exec   실행 파일 이름(기본: 설치된 bin/*-worker 하나)
#
# 결과(<dest>/<이름>/):
#   bin/          워커 실행 파일, 가짜 장치 프로그램(있으면), worker-cli
#   config.json   {"id", "config_version": 1, "config": 프리셋} — 고쳐 쓴다(설정 칸은 io/self.json·worker-types.json)
#   io/           입출력 정의(io.json, io/*.json, common.json)와 PROTOCOL.md
#   <이름>.service systemd 서비스(Type=notify, WatchdogSec, Restart=on-failure). 등록은 파일 맨 위 줄대로(sudo)
#   run.sh        서비스 없이 앞에서 띄우기
# 이미 있으면 bin/·io/·service·run.sh만 바꾸고 config.json은 그대로 둔다. root 권한은 쓰지 않는다.
set -euo pipefail

usage() { sed -n '2,19p' "$0" | sed 's/^# \{0,1\}//'; exit 2; }
[[ $# -ge 1 ]] || usage
SRC="$(cd "$1" && pwd)"; shift
DEST="$(pwd)"; ID=""; PRESET="default"; EXEC=""; JOBS="$(nproc 2>/dev/null || echo 2)"
while [[ $# -gt 0 ]]; do
  case "$1" in
    --dest) DEST="$2"; shift 2 ;;
    --id) ID="$2"; shift 2 ;;
    --preset) PRESET="$2"; shift 2 ;;
    --exec) EXEC="$2"; shift 2 ;;
    --jobs) JOBS="$2"; shift 2 ;;
    *) usage ;;
  esac
done
[[ -f "$SRC/CMakeLists.txt" ]] || { echo "no CMakeLists.txt in $SRC" >&2; exit 1; }
NAME="$(basename "$SRC")"
[[ -n "$ID" ]] || ID="$NAME"
mkdir -p "$DEST"
OUT="$(cd "$DEST" && pwd)/$NAME"
HERE="$(cd "$(dirname "$(readlink -f "$0")")" && pwd)"
BUILD="$(mktemp -d "${TMPDIR:-/tmp}/standalone-$NAME.XXXXXX")"
trap 'rm -rf "${BUILD:?}"' EXIT

echo "== build $NAME (WORKER_WORKSPACE=OFF)"
cmake -S "$SRC" -B "$BUILD" -DCMAKE_BUILD_TYPE=Release -DWORKER_WORKSPACE=OFF -DBUILD_TESTING=OFF >/dev/null
cmake --build "$BUILD" -j"$JOBS" >/dev/null
mkdir -p "$OUT"
rm -rf "${OUT:?}/bin" "${OUT:?}/io"
cmake --install "$BUILD" --prefix "$OUT" >/dev/null

if [[ -z "$EXEC" ]]; then
  mapfile -t cands < <(cd "$OUT/bin" && ls -- *-worker 2>/dev/null)
  [[ ${#cands[@]} -eq 1 ]] || { echo "pick the worker executable with --exec (found: ${cands[*]:-none})" >&2; exit 1; }
  EXEC="${cands[0]}"
fi
[[ -x "$OUT/bin/$EXEC" ]] || { echo "no executable bin/$EXEC" >&2; exit 1; }

mkdir -p "$OUT/io"
[[ -f "$SRC/io.json" ]] && cp "$SRC/io.json" "$OUT/io/"
[[ -d "$SRC/io" ]] && cp -r "$SRC/io/." "$OUT/io/"
cp "$SRC/lib/libworker/io/common.json" "$SRC/lib/libworker/PROTOCOL.md" "$OUT/io/"

if [[ ! -f "$OUT/config.json" ]]; then
  pf=""
  for p in "$SRC/workspace/presets/$PRESET.json" "$SRC/presets/$PRESET.json"; do [[ -f "$p" ]] && { pf="$p"; break; }; done
  [[ -n "$pf" ]] || { echo "no preset '$PRESET' (presets/ or workspace/presets/)" >&2; exit 1; }
  python3 - "$pf" "$ID" "$OUT/config.json" <<'PY'
import json, sys
p = json.load(open(sys.argv[1], encoding="utf-8"))
json.dump({"id": sys.argv[2], "config_version": 1, "config": p.get("config", {})},
          open(sys.argv[3], "w", encoding="utf-8"), ensure_ascii=False, indent=2)
open(sys.argv[3], "a").write("\n")
PY
  echo "== wrote config.json from preset $PRESET (edit it)"
fi

sed -e "s|@NAME@|$NAME|g" -e "s|@DIR@|$OUT|g" -e "s|@EXEC@|$EXEC|g" -e "s|@USER@|$(id -un)|g" \
  "$HERE/worker.service.in" > "$OUT/$NAME.service"
cat > "$OUT/run.sh" <<RUN
#!/bin/bash
# 서비스 없이 앞에서 띄우기(Ctrl-C로 끝). 소켓: \${XDG_RUNTIME_DIR:-/tmp}/$ID.sock
exec "$OUT/bin/$EXEC" --config "$OUT/config.json" "\$@"
RUN
chmod +x "$OUT/run.sh"

echo "== installed $OUT"
echo "   run:     $OUT/run.sh   (fake device: install again with --preset sim into another --dest)"
echo "   talk:    $OUT/bin/worker-cli --worker $ID status"
echo "   service: sudo cp $OUT/$NAME.service /etc/systemd/system/ && sudo systemctl daemon-reload && sudo systemctl enable --now $NAME"
