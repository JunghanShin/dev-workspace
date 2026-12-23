# 화면 JS 실행 기록(dev/map): 계측 사본(/out/jsi, trace/js_instr.js) 으로 워크스페이스를 띄울 준비. 컨테이너 dwmap 안에서 root 로.
# 화면 실행 기록용: 저장소 사본(/out/ws)에 계측 JS(/out/jsi)를 덮고, 매니저 build 는 /out/build 로 잇고 workspace-dev.sh 로 띄운다.
set -e
rm -rf /out/jsi && mkdir -p /out/jsi
cd /src && git -c safe.directory=* ls-files ui/web "workers/*/workspace/panel/*" | tar -cf - -T - | tar -xf - -C /out/jsi
(cd /out/jsi && find . -name "*.js" | sed "s#^\./##" > /out/jsi.list)
NODE_PATH=/usr/share/nodejs node /src/dev/map/trace/js_instr.js /out/jsi /out/jsi.list
rm -rf /out/ws; mkdir -p /out/ws
cd /src && git -c safe.directory=* ls-files | tar -cf - -T - | tar -xf - -C /out/ws
cp -r /out/jsi/. /out/ws/
for m in config fault mission payload record status; do rm -rf /out/ws/managers/$m/build; ln -s ${DWMAP_BUILD:-/out/build}/managers_$m /out/ws/managers/$m/build; done
mkdir -p /out/ws/workers/_template/build /out/ws/workers/replay/build
chown -R tester /out/ws
# 예제 워커 두 벌: example(자기 패널) · autow(패널 없음 → 자동 상태 화면). _template 은 틀이라 등록 안 됨
cp -r /out/ws/workers/_template /out/ws/workers/example
cp -r /out/ws/workers/_template /out/ws/workers/autow && rm -rf /out/ws/workers/autow/workspace/panel
sed -i 's/"example_worker"/"autow_worker"/' /out/ws/workers/autow/workspace/worker-types.json  # 같은 type 이면 한 워커로 합쳐짐
for w in example:example-worker autow:example-worker replay:replay-worker; do d=${w%%:*}; e=${w#*:}
  b=workers__template-ON; [ $d = replay ] && b=workers_replay
  mkdir -p /out/ws/workers/$d/build/native/install/bin
  ln -sf ${DWMAP_BUILD:-/out/build}/$b/$e /out/ws/workers/$d/build/native/install/bin/$e   # x86_64 후보
  ln -sf ${DWMAP_BUILD:-/out/build}/$b/$e /out/ws/workers/$d/build/$e; done                 # aarch64 후보(컨테이너가 arm 이면 이쪽)
# 시스템 모니터: 후보 첫째 monitor/build/sysmon 을 빌드한 판으로(없으면 저장소 실행 파일 monitor/bin — 계측 판이 아님)
rm -rf /out/ws/monitor/build; ln -s ${DWMAP_BUILD:-/out/build}/monitor /out/ws/monitor/build
chown -R tester /out/ws
# 이어서(맥에서):
#   docker commit --pause=false dwmap dwmap:ui
#   docker run -d --name dwmap-ui -p 127.0.0.1:18080:8080 -v <저장소>:/src:ro -v <scratch>/linux:/out dwmap:ui sleep infinity
#   docker exec -d -u tester dwmap-ui bash -c 'mkdir -p /out/chan-live; cd /out/ws && DWMAP_CHAN=/out/chan-live \
#       LD_PRELOAD=/out/chan_hook.so PYTHONPATH=/src/dev/map/trace/chanpy BASH_ENV=/src/dev/map/trace/chansh/bash_env.sh \
#       WORKSPACE_MANAGER_BIN=${DWMAP_BUILD:-/out/build}/manager/process-manager WORKSPACE_GATEWAY_BIN=${DWMAP_BUILD:-/out/build}/gateway/gateway \
#       WORKSPACE_DATA=/home/tester/wsdata bash dev/workspace-dev.sh'   (통로 기록을 붙인 채로 — 실 워커 통로·topic)
#   브라우저로 http://127.0.0.1:18080/ 의 패널·탭을 돌고 {rec:[...__dwRec], ran:[...__dwRan]} 를 JSON 으로 저장
#   python3 dev/map/ws_map.py jstrace <그 JSON>
