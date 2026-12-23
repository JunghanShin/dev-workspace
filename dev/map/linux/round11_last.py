#!/usr/bin/env python3
"""함수 실행 기록(dev/map) 11차 끝판 — round11_more.py 뒤에도 안 지난 실행 가능한 갈래.
게이트웨이: 스트림 상류 받기 오류(몇 번째 받기를 깨뜨릴지 훑음), 명령 기록 회전 실패(시작 전 무장), 영상 판정에서
없는 계정 + 비밀번호(시간 태우기), 목록 다시 배우기 실패(gw.mgr 스레드의 두 번째 연결).
process-manager: 쓰기 조작 안쪽 할당 실패·알림 처리 안쪽 할당 실패(건너뛸 할당 수를 훑음), 끝낼 때 남은 연결 닫기.
기록 매니저: 찾기 큐를 넓혀 결과 큐(8칸)를 넘기고 끝내기 → 답을 못 받은 찾기에 stopping.
  docker exec -u tester -e DWMAP_MODE=func -e DWMAP_TRACE=/out/trace11l <컨테이너> \\
      bash -c 'source /src/dev/map/linux/func_env.sh; python3 /src/dev/map/linux/round11_last.py /out/round11_last.log'"""
import json, os, secrets, shutil, signal, socket, subprocess, sys, threading, time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import round11_ws as ws  # noqa: E402

T, say, Ws, Gw, http, call, wait_for = ws.T, ws.say, ws.Ws, ws.Gw, ws.http, ws.call, ws.wait_for
B = ws.B
FN = T + "/fn.so"
subprocess.run(["g++", "-shared", "-fPIC", "-O1", "-o", FN, "/src/dev/map/trace/fault_new.cpp", "-lpthread"], check=True)


def gw_upstream():
    """상류 스레드(gw.up.<id>)의 k 번째 받기를 ECONNRESET — 줄 읽는 받기에 닿을 때까지 k 를 늘린다"""
    for k in range(2, 13):
        w = ws.gw_ws("up%d" % k)
        os.makedirs(w.data + "/run/stream", exist_ok=True)
        srv = socket.socket(socket.AF_UNIX)
        srv.bind(w.data + "/run/stream/wa.sock")
        srv.listen(8)

        def serve():
            while True:
                try:
                    c, _ = srv.accept()
                except OSError:
                    return
                try:
                    for _ in range(30):
                        c.sendall(b'{"seq":1,"kf":true,"topics":{"a":1}}\n')
                        time.sleep(0.1)
                except OSError:
                    pass
                c.close()
        threading.Thread(target=serve, daemon=True).start()
        open(w.dir + "/arm-up", "w").close()
        g = Gw(w, "up", fault="recv:socket:ECONNRESET:%d:1" % k, tname="gw.up.")
        g.up()
        try:
            import urllib.request
            with urllib.request.urlopen("http://127.0.0.1:%d/workers/wa/stream" % g.port, timeout=5) as r:
                end = time.time() + 3
                while time.time() < end and r.read(64):
                    pass
        except Exception:
            pass
        hit = g.tail("stream wa: Connection reset", 1)  # 매니저 묻기의 받기(manager unavailable)가 아니라 줄 읽기
        say("gw upstream recv", k, hit, "faults=%d" % g.faults(), "rc=%s" % g.stop())
        srv.close()
        w.stop()
        if hit:
            break


def gw_rotate():
    """기록 파일을 64 MB(성긴 파일)로 늘려 두고, 무장한 채 시작 → 첫 기록 줄에 회전 → 이름 바꾸기 EIO"""
    w = ws.gw_ws("rot")
    g = Gw(w, "rot0")
    g.up()
    http(g.port, "POST", "/workers/wa/stop", {})
    time.sleep(1)
    g.stop()
    rd = w.data + "/records/gateway"
    files = [f for f in os.listdir(rd) if f.endswith(".jsonl")]
    for f in files:
        os.truncate(rd + "/" + f, 64 << 20)
    open(w.dir + "/arm-rot", "w").close()
    g = Gw(w, "rot", fault="rename:records/gateway:EIO")
    g.up()
    http(g.port, "POST", "/workers/wa/stop", {})
    time.sleep(1.5)
    say("gw rotate", files, g.tail("rotate", 1), "faults=%d" % g.faults(), "rc=%s" % g.stop())
    w.stop()


def gw_media():
    """로그인 켬 + 계정 하나(판이 만든 시험 계정) → 영상 판정 포트에 바깥 주소(되돌이 주소는 판정 없이 허락)의 없는 계정 + 비밀번호"""
    w = ws.gw_ws("media")
    e = dict(os.environ, WORKSPACE_DATA=w.data)
    pw = secrets.token_urlsafe(18)
    r = subprocess.run([ws.GW, "user", "add", "op11", "operator"], input=(pw + "\n") * 2, text=True, env=e, capture_output=True)
    port = 18790
    g = Gw(w, "media", env={"WORKSPACE_AUTH": "on", "WORKSPACE_MEDIA_AUTH_PORT": str(port)})
    g.up()
    time.sleep(0.5)
    body = {"user": "nouser11", "password": "x" * 12, "ip": "192.0.2.11", "action": "read", "path": "wa",
            "protocol": "webrtc", "id": None, "query": ""}
    say("gw media add rc=%d" % r.returncode, http(port, "POST", "/api/auth/media", body)[:40], "rc=%s" % g.stop())
    w.stop()


def gw_relearn():
    """gw.mgr 스레드: 첫 연결은 구독, 두 번째는 목록(list) 직접 묻기 → 그 연결을 ECONNREFUSED"""
    w = ws.gw_ws("relearn")
    for k in (2, 3):
        open(w.dir + "/arm-rl%d" % k, "w").close()
        g = Gw(w, "rl%d" % k, fault="connect:manager:ECONNREFUSED:%d:2" % k, tname="gw.mgr")
        g.up()
        time.sleep(3)
        hit = g.tail("list failed", 1)
        say("gw relearn", k, hit, "faults=%d" % g.faults(), "rc=%s" % g.stop())
        if hit:
            break
    w.stop()


NOTIFY = ("import os,signal,socket,sys,time\nsignal.signal(signal.SIGTERM, lambda *a: sys.exit(0))\n"
          "s=socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)\n"
          "while True:\n"
          "    try: s.sendto(b'WATCHDOG=1 STATUS=ok', os.environ['WORKSPACE_NOTIFY_SOCKET'])\n"
          "    except OSError: pass\n"
          "    time.sleep(0.05)\n")


OOM_TAGS = os.environ.get("DWMAP_OOM_TAGS", "write,notify").split(",")


def pm_oom():
    """주 스레드 할당 실패를 쓰기 조작·알림 처리 안쪽에 — 무장 뒤 건너뛸 할당 수를 늘려 가며 로그가 나올 때까지"""
    for tag, grep, skips in tuple(x for x in (("write", "op set_config failed", range(30, 400, 5)),
                             ("notify", "notify handler failed", range(18, 90, 3))) if x[0] in OOM_TAGS):
        found = None
        for skip in skips:
            w = Ws("oom2-%s-%d" % (tag, skip))
            arm = w.dir + "/arm"
            w.start(env={"LD_PRELOAD": FN, "DWMAP_FAULT_NEW_THREAD": "process-manager", "DWMAP_FAULT_NEW_AFTER_MS": "0",
                         "DWMAP_FAULT_NEW_ARM": arm, "DWMAP_FAULT_NEW_COUNT": "1", "DWMAP_FAULT_NEW_SKIP": str(skip)})
            w.up()
            if tag == "write":
                open(arm, "w").close()
                # 설정 저장: Supervisor 안(스키마 검사·기본값 빼기·계획)에서 할당이 많아 던질 창이 넓다
                w.op({"op": "set_config", "id": "wa", "config": {"a": {"b": [1, 2, 3], "c": "x" * 40}}})
            else:
                open(w.root + "/workers/wa/workspace/w.py", "w").write(NOTIFY)
                w.op({"op": "start", "id": "wa"})
                time.sleep(1.0)
                open(arm, "w").close()
                time.sleep(0.6)
            rc = w.stop()
            hit = w.tail(1, grep)
            if hit or skip in (skips[0], skips[-1]):
                say("pm oom2", tag, skip, hit, "rc=%s" % rc)
            if hit:
                found = skip
                break
        say("pm oom2", tag, "found skip", found)


def pm_close_conn():
    """끝낼 때 열린 연결(아무것도 안 보낸 손님)이 남아 있음 → 닫기"""
    w = Ws("closeconn")
    w.start()
    w.up()
    cs = []
    for _ in range(3):
        c = socket.socket(socket.AF_UNIX)
        c.connect(w.sock)
        cs.append(c)
    time.sleep(0.2)
    rc = w.stop()
    say("pm close conns at exit rc=%s" % rc)
    for c in cs:
        c.close()


def record_overflow():
    """찾기 큐 20(설정 split) + 읽기 느림 → 찾기 14개를 걸고 끝내기 → 멈춤 결과 14개가 결과 큐(8칸, 오래된 것 버림)를 넘음"""
    d = T + "/rec-of"
    os.makedirs(d)
    line = (json.dumps({"t": "2026-12-23T00:00:00.000+00:00", "t_mono_ns": 1, "type": "topic", "src": "w", "topic": "x",
                        "data": {"v": 1}}) + "\n").encode()
    with open(d + "/record-00_00000000.jsonl", "wb") as f:
        f.write(line * 2000)
    cfg = d + "/cfg.json"
    json.dump({"id": "rof11", "config": {"record": {"dir": d}, "split": {"record.find": {"queue": 20}}}}, open(cfg, "w"))
    e = {k: v for k, v in os.environ.items() if not k.startswith("WORKSPACE_")}
    e.update(XDG_RUNTIME_DIR=T, LD_PRELOAD=ws.FS, DWMAP_FAULT_SYS="read:record-00_:SLEEP3000", DWMAP_FAULT_LOG=d + "/fault.log")
    p = subprocess.Popen([B + "/managers_record/record-manager", "--config", cfg], cwd=T, env=e, stdout=open(d + "/out", "w"),
                         stderr=subprocess.STDOUT)
    sock = T + "/rof11.sock"
    wait_for(lambda: os.path.exists(sock) or p.poll() is not None, 6)
    out = []
    ts = [threading.Thread(target=lambda: out.append(call(sock, {"cmd": "record.find", "args": {}}, timeout=20))) for _ in range(14)]
    for t in ts:
        t.start()
        time.sleep(0.05)
    time.sleep(1.0)
    p.send_signal(signal.SIGTERM)
    try:
        p.wait(30)
    except subprocess.TimeoutExpired:
        p.kill()
        p.wait()
    for t in ts:
        t.join(20)
    kinds = sorted(set(x[:60] for x in out))
    say("record overflow rc=%s" % p.returncode, len(out), kinds, open(d + "/out", errors="replace").read()[-200:])


def main():
    ws.fake_tools()
    only = sys.argv[2:]  # 판 이름을 주면 그것만
    for f in (gw_upstream, gw_rotate, gw_media, gw_relearn, pm_oom, pm_close_conn, record_overflow):
        if only and f.__name__ not in only:
            continue
        try:
            f()
        except Exception as ex:  # 한 판이 넘어져도 나머지는 돈다
            say(f.__name__, "ERR", repr(ex)[:200])
    say("done")


if __name__ == "__main__":
    try:
        main()
    finally:
        shutil.rmtree(T, ignore_errors=True)
