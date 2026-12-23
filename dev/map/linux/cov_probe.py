#!/usr/bin/env python3
"""줄 단위 실행 기록(dev/map) 판 — 단위 시험이 안 지나는 오류 갈래를 줄 기록 빌드(cov_run.sh 의 /out/cov)로 띄워 지나게 한다.
함수 기록은 throw 식·표준 함수만 부르는 줄을 못 보므로(부르기가 우리 함수가 아님) 줄 기록으로 확인한다.
  docker exec -u tester -e DWMAP_BUILD=/out/cov <컨테이너> python3 /src/dev/map/linux/cov_probe.py /out/cov_probe.log
끝나면 cov_run.sh 의 gcov 모으기를 다시 돌린다(같은 빌드 폴더에 .gcda 가 쌓인다). 저장소 코드는 그대로."""
import json, os, signal, socket, subprocess, sys, threading, time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import round11_ws as ws  # noqa: E402  (가짜 워크스페이스·게이트웨이 도우미)

T, say, Ws, Gw, call, wait_for = ws.T, ws.say, ws.Ws, ws.Gw, ws.call, ws.wait_for
B = ws.B
PROBE = B + "/probe_modules/probe-modules"


def build_probe():
    flags = "--coverage -O0 -fno-inline"
    r = subprocess.run("cmake -S /src/dev/map/linux/probe_modules -B %s/probe_modules -DWORKER_WORKSPACE=ON "
                       "-DCMAKE_BUILD_TYPE=Debug -DCMAKE_CXX_FLAGS='%s' -DCMAKE_EXE_LINKER_FLAGS=--coverage >%s/pm.cfg.log 2>&1 && "
                       "cmake --build %s/probe_modules -j4 >%s/pm.build.log 2>&1" % (B, flags, T, B, T), shell=True)
    say("probe build rc=%d" % r.returncode)
    return r.returncode == 0


def solo(wid, cfg, env=None, settle=2.5, then=None):
    """워커 단독(WORKSPACE_* 없음, XDG_RUNTIME_DIR=판 폴더) — 설정 오류면 곧 끝난다"""
    path = "%s/%s.json" % (T, wid)
    json.dump({"id": wid, "config": cfg}, open(path, "w"))
    e = {k: v for k, v in os.environ.items() if not k.startswith("WORKSPACE_")}
    e["XDG_RUNTIME_DIR"] = T
    e.update(env or {})
    out = "%s/%s.out" % (T, wid)
    p = subprocess.Popen([PROBE, "--config", path], cwd=T, env=e, stdout=open(out, "w"), stderr=subprocess.STDOUT)
    sock = "%s/%s.sock" % (T, wid)
    wait_for(lambda: p.poll() is not None or os.path.exists(sock), settle)
    res = then(sock) if then and p.poll() is None else None
    if p.poll() is None:
        p.send_signal(signal.SIGTERM)
        try:
            p.wait(10)
        except subprocess.TimeoutExpired:
            p.kill()
            p.wait()
    lines = [x for x in open(out, errors="replace").read().splitlines() if "config" in x or "fault" in x or "module" in x]
    say(wid, "rc=%s" % p.returncode, res if res is not None else "", lines[-2:])


def modules():
    if not build_probe():
        return
    solo("peerself", {"peer": {"peer": "peerself"}})                      # peer/module.cpp:20 자기 자신을 peer 로
    solo("procwin", {"processor": {"window": 1}})                          # processor/module.cpp:17 창 크기 2..10000 밖
    solo("streambad", {"stream": {"streams": "not-a-list"}})               # libvideo/module.cpp:13·15 송출 설정 틀림
    solo("tapbad", {"tap": {"no_such_key": 1}})                            # libvideo/tap.cpp:272 탭 설정 틀림
    solo("faultmod", {}, env={"WORKER_FAULT_INJECTION": "1"},              # host.cpp:648 고장 넣기의 모듈 이름 찾기
         then=lambda s: [call(s, {"cmd": "__fault", "args": {"kind": "throw", "module": "nope"}}),
                         call(s, {"cmd": "__fault", "args": {"kind": "throw", "module": "peer"}})])


def hang_manager(path, stop):
    """연결은 받고 답은 안 하는 가짜 Manager — 게이트웨이 차단기가 열린다(응답 시간 초과 연달아)"""
    srv = socket.socket(socket.AF_UNIX)
    srv.bind(path)
    srv.listen(16)
    srv.settimeout(0.2)
    held = []
    while not stop.is_set():
        try:
            c, _ = srv.accept()
            held.append(c)
        except socket.timeout:
            pass
    for c in held:
        c.close()
    srv.close()


def gateway():
    w = Ws("gwcov", workers=("wa",))
    os.makedirs(w.root + "/dev", exist_ok=True)
    # 가짜 제품 빌드 스크립트: 빌드는 오래 걸린다(두 번째 시작이 바쁨) — 프로필 목록은 비어 있게
    open(w.root + "/dev/build_product.py", "w").write(
        "import json,sys,time\nif '--profiles' in sys.argv: print(json.dumps([])); sys.exit(0)\n"
        "if '--check' in sys.argv: print(json.dumps({'ok': True})); sys.exit(0)\nprint('building', flush=True); time.sleep(6)\n")
    w.start()
    say("pm up", bool(w.up()))
    g = Gw(w, "cov", env={"WORKSPACE_AUTH": "off"})
    say("gw up", bool(g.up()))
    say("streams", ws.http(g.port, "GET", "/streams?ids=wa", timeout=2)[:60])           # server.cpp:1290 MuxSession
    say("build1", ws.http(g.port, "POST", "/system/product-build", {"profile": "p1"})[:90])
    say("build2", ws.http(g.port, "POST", "/system/product-build", {"profile": "p1"})[:90])       # productbuild.cpp:160 Busy
    g.stop()
    w.stop()
    # 차단기: 답 없는 Manager 에 연달아 묻기
    hang = w.dir + "/hang.sock"
    stop = threading.Event()
    th = threading.Thread(target=hang_manager, args=(hang, stop), daemon=True)
    th.start()
    wait_for(lambda: os.path.exists(hang), 3)
    g2 = Gw(w, "brk", env={"WORKSPACE_AUTH": "off"}, args=["--manager-socket", hang])
    say("gw2 up", bool(g2.up()))
    for i in range(5):
        say("brk", i, ws.http(g2.port, "GET", "/workers", timeout=6)[:90])                 # sys.cpp:260 차단기 열림
    g2.stop()
    stop.set()


def preset():
    ge = T + "/gcov_exit.so"  # process-manager 는 _exit 로 끝나 .gcda 를 못 쓴다 — exit 로 바꿔 쓰게
    subprocess.run(["gcc", "-shared", "-fPIC", "-O1", "-o", ge, "/src/dev/map/trace/gcov_exit.c", "-ldl"], check=True)
    w = Ws("prcov", workers=("wa",))
    json.dump(["not", "an", "object"], open(w.root + "/workers/wa/workspace/presets/default.json", "w"))
    w.start(env={"LD_PRELOAD": ge})
    say("pm(bad preset) up", bool(w.up()), w.op({"op": "get", "id": "wa"})[:120])
    say("preset op", w.op({"op": "get_preset", "id": "wa", "name": "default"})[:120])     # worker_files.cpp:71
    w.stop()
    say("pm tail", w.tail(3, "preset"))


if __name__ == "__main__":
    pick = sys.argv[2:]  # 판 이름을 주면 그것만
    for name, fn in (("modules", modules), ("gateway", gateway), ("preset", preset)):
        if pick and name not in pick:
            continue
        try:
            fn()
        except Exception as e:  # 판 하나가 넘어져도 다음 판은 돈다
            say(name, "판 오류", repr(e))
