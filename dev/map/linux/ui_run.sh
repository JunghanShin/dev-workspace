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
for m in config fault mission payload record status; do rm -rf /out/ws/managers/$m/build; ln -s /out/build/managers_$m /out/ws/managers/$m/build; done
mkdir -p /out/ws/workers/_template/build /out/ws/workers/replay/build
chown -R tester /out/ws
for w in _template:example-worker replay:replay-worker; do d=${w%%:*}; e=${w#*:}
  b=workers__template-ON; [ $d = replay ] && b=workers_replay
  mkdir -p /out/ws/workers/$d/build/native/install/bin; ln -sf /out/build/$b/$e /out/ws/workers/$d/build/native/install/bin/$e; done
chown -R tester /out/ws
# 이어서(맥에서):
#   docker commit --pause=false dwmap dwmap:ui
#   docker run -d --name dwmap-ui -p 127.0.0.1:18080:8080 -v <저장소>:/src:ro -v <scratch>/linux:/out dwmap:ui sleep infinity
#   docker exec -d -u tester dwmap-ui bash -c 'cd /out/ws && WORKSPACE_MANAGER_BIN=/out/build/manager/process-manager \
#       WORKSPACE_GATEWAY_BIN=/out/build/gateway/gateway WORKSPACE_DATA=/home/tester/wsdata bash dev/workspace-dev.sh'
#   브라우저로 http://127.0.0.1:18080/ 의 패널·탭을 돌고 {rec:[...__dwRec], ran:[...__dwRan]} 를 JSON 으로 저장
#   python3 dev/map/ws_map.py jstrace <그 JSON>
