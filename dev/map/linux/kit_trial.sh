# 화면 JS 실행 기록(dev/map) — 부품 시험 판 준비: video_run.sh 가 남긴 작업 사본(/out/ws, 계측 JS·영상 워커 vidw)에
# 시험 워커 kitw(패널 = kit_trial_panel.js, 설정 스키마에 고르기·show_if·목록·맵 칸)를 넣고 vidw 는 패널을 빼서 자동 상태 화면으로
# (vidw 의 지표 이름 stream_<송출>_fps 가 자동 패널의 <…> 자리 규칙을 지난다). 컨테이너 dwmap 안에서 root 로.
# 이어서 ui_run.sh 끝의 안내대로 화면 컨테이너를 띄우고 브라우저로 #/kitw · 보드 · 워크스페이스 탭을 돈다.
set -e
W=/out/ws/workers
[ -x /out/build/vidw/vidw-worker ] || { echo "video_run.sh 먼저"; exit 2; }
cp /src/managers/payload/worker-types.json /out/ws/managers/payload/worker-types.json  # video_run 이 바꾼 것 되돌림
rm -rf $W/vidw/workspace/panel
rm -rf $W/kitw; cp -r $W/_template $W/kitw
cp /src/dev/map/linux/kit_trial_panel.js $W/kitw/workspace/panel/panel.js
python3 - $W/kitw <<'PY'
import json, sys
w = sys.argv[1]
p = w + "/workspace/panel/panel.json"; d = json.load(open(p))
d.update(id="kitw", title="kitw", worker_types=["kitw_worker"])
json.dump(d, open(p, "w"), ensure_ascii=False)
p = w + "/workspace/worker-types.json"; d = json.load(open(p))
t = d.pop("example_worker")
t["config_schema"]["groups"].append({"title": "zz", "section": "zz", "fields": [
    {"key": "mode", "label": "zz.mode", "type": "enum", "options": [["a", "kit.044"], "b"], "default": "a"},
    {"key": "pick", "label": "zz.pick", "type": "enum", "options": ["x", "y"], "empty_label": "kit.075"},
    {"key": "key", "label": "zz.key", "type": "string", "show_if": {"mode": ["b"]}},
    {"key": "items", "label": "zz.items", "type": "list", "item_key": "name",
     "fields": [{"key": "name", "label": "zz.name", "type": "string", "required": True},
                {"key": "url", "label": "zz.url", "type": "string", "required": True}]},
    {"key": "tags", "label": "zz.tags", "type": "map", "value_type": "string"}]})
d["kitw_worker"] = t
json.dump(d, open(p, "w"), ensure_ascii=False, indent=1)
PY
mkdir -p $W/kitw/build/native/install/bin
ln -sf /out/build/workers__template-ON/example-worker $W/kitw/build/example-worker
ln -sf /out/build/workers__template-ON/example-worker $W/kitw/build/native/install/bin/example-worker
chown -R tester /out/ws
