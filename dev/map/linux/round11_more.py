#!/usr/bin/env python3
"""함수 실행 기록(dev/map) 11차 덧판 — round11_solo.py·round11_ws.py 뒤에도 안 지난 갈래를 지나게 한다.
매니저 모듈(fault 대응을 보낼 곳 없음·구독 빠짐, status 첫 발행 전 질의, record 찾기 중 끝내기),
process-manager(주 루프 할당 실패, many 다시 쓰기, 보내기 EAGAIN, 입력 폴더 못 만듦),
게이트웨이(스트림 상류 끊김·줄 너무 김, git 멈춤, 명령 기록 열기·회전 실패, nginx 적용 못 띄움, 매니저 거절,
화면 묶음 못 읽음, 영상 판정, 목록 다시 배우기 실패).
  docker exec -u tester -e DWMAP_MODE=func -e DWMAP_TRACE=/out/trace11m <컨테이너> \\
      bash -c 'source /src/dev/map/linux/func_env.sh; python3 /src/dev/map/linux/round11_more.py /out/round11_more.log'"""
import json, os, shutil, signal, socket, subprocess, sys, threading, time, urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import round11_ws as ws  # noqa: E402  (가짜 워크스페이스·게이트웨이 도우미, 고장 .so)

T, say, Ws, Gw, http, call, wait_for = ws.T, ws.say, ws.Ws, ws.Gw, ws.http, ws.call, ws.wait_for
B = ws.B
FN = T + "/fn.so"
subprocess.run(["g++", "-shared", "-fPIC", "-O1", "-o", FN, "/src/dev/map/trace/fault_new.cpp", "-lpthread"], check=True)


class Solo:
    """매니저 단독 실행(XDG_RUNTIME_DIR=판 폴더, WORKSPACE_* 없음)"""

    def __init__(self, exe, wid, cfg, extra=None, tag=""):
        self.wid = wid
        self.cfg_path = "%s/%s%s.json" % (T, wid, tag)
        json.dump({"id": wid, "config": cfg}, open(self.cfg_path, "w"))
        e = {k: v for k, v in os.environ.items() if not k.startswith("WORKSPACE_")}
        e["XDG_RUNTIME_DIR"] = T
        e.update(extra or {})
        self.out = "%s/%s%s.out" % (T, wid, tag)
        self.p = subprocess.Popen([exe, "--config", self.cfg_path], cwd=T, env=e, stdout=open(self.out, "w"),
                                  stderr=subprocess.STDOUT)
        self.sock = "%s/%s.sock" % (T, wid)

    def wait_sock(self, s=6.0):
        return wait_for(lambda: os.path.exists(self.sock) or self.p.poll() is not None, s) and self.p.poll() is None

    def call(self, obj, timeout=5):
        return call(self.sock, obj, timeout=timeout)

    def stop(self):
        if self.p.poll() is None:
            self.p.send_signal(signal.SIGTERM)
            try:
                self.p.wait(15)
            except subprocess.TimeoutExpired:
                self.p.kill()
                self.p.wait()
        return self.p.returncode

    def tail(self, grep=None, n=2):
        lines = open(self.out, errors="replace").read().splitlines()
        return [x[-150:] for x in (lines if not grep else [x for x in lines if grep in x])[-n:]]


def stream_server(path, lines, hold=8.0):
    """가짜 스트림 상대: 붙는 대로 lines 를 보내고 hold 초 뒤 닫는다"""
    s = socket.socket(socket.AF_UNIX)
    s.bind(path)
    s.listen(8)

    def serve():
        while True:
            try:
                c, _ = s.accept()
            except OSError:
                return

            def one(c=c):
                try:
                    for ln in lines:
                        c.sendall((json.dumps(ln) + "\n").encode())
                        time.sleep(0.2)
                    time.sleep(hold)
                except OSError:
                    pass
                c.close()
            threading.Thread(target=one, daemon=True).start()
    threading.Thread(target=serve, daemon=True).start()
    return s


def managers_cases():
    # fault: 사건 규칙의 대응을 보낼 곳(mission 입력)이 없음 → 대응 실패 사건 · 여러 워커 목록에서 빠진 상대 구독 끊기
    ev = {"seq": 1, "kf": True, "topics": {},
          "events": [{"t_mono_ns": 1, "source": "pub11", "severity": "error", "code": "boom11", "text": "x"}]}
    ss = stream_server(T + "/pub11.stream.sock", [ev, dict(ev, seq=2)])
    inputs = T + "/fa-in.json"
    json.dump({"inputs": {}, "many": {"streams": [{"worker": "pub11"}]}}, open(inputs, "w"))
    rule = {"id": "r11", "when": {"event": {"code": "boom11"}}, "severity": "error", "text": "boom",
            "do": [{"target": "tgt11", "cmd": "nothing"}]}
    p = Solo(B + "/managers_fault/fault-manager", "fam11", {"fault": {"rules": [rule]}}, {"WORKSPACE_INPUTS_FILE": inputs})
    p.wait_sock()
    time.sleep(3)
    say("fault run_action", p.call({"cmd": "fault.run_action", "args": {"id": "r11"}})[:120])
    say("fault status", p.call({"cmd": "get_status"})[:160])
    tmp = inputs + ".tmp"
    json.dump({"inputs": {}, "many": {"streams": []}}, open(tmp, "w"))
    os.rename(tmp, inputs)
    time.sleep(2.5)
    say("fault drop sub rc=%s" % p.stop(), p.tail("action", 1))
    ss.close()

    # status: 첫 발행 전에 온 get_system(지금 값을 바로 만든다) — 소켓이 생기자마자 몰아 묻는다
    for k in range(4):
        p = Solo(B + "/managers_status/status-manager", "stm11", {}, tag="-%d" % k)
        got = []
        end = time.time() + 6
        while time.time() < end and not got:
            if os.path.exists(p.sock):
                r = p.call({"cmd": "get_system"}, timeout=2)
                if r and not r.startswith("ERR"):
                    got.append(r)
            time.sleep(0.001)
        say("status early get_system", k, (got or ["-"])[0][:60], "rc=%s" % p.stop())

    # record: 찾기가 도는 중(읽기가 느림)에 끝내기 → 기다리던 답에 stopping
    d = T + "/rec-stop"
    os.makedirs(d)
    line = (json.dumps({"t": "2026-12-23T00:00:00.000+00:00", "t_mono_ns": 1, "type": "topic", "src": "w", "topic": "x",
                        "data": {"v": 1}}) + "\n").encode()
    with open(d + "/record-00_00000000.jsonl", "wb") as f:
        f.write(line * 2000)
    p = Solo(B + "/managers_record/record-manager", "rsp11", {"record": {"dir": d}},
             {"LD_PRELOAD": ws.FS, "DWMAP_FAULT_SYS": "read:record-00_:SLEEP2500"})
    p.wait_sock()
    time.sleep(0.5)
    out = []
    t = threading.Thread(target=lambda: out.append(p.call({"cmd": "record.find", "args": {}}, timeout=10)))
    t.start()
    time.sleep(0.8)
    rc = p.stop()
    t.join(10)
    say("record stop while finding rc=%s" % rc, [x[:80] for x in out])


def pm_cases():
    # 주 루프(주 스레드 이름 process-manager) 할당 실패(std::bad_alloc)를 요청 하나 처리하는 동안만: 읽기 조작·쓰기 조작·알림 처리의 '그 밖의 예외' 받기
    for tag, req in (("read", {"op": "get_schema", "id": "wa"}), ("write", {"op": "set_autostart", "id": "wa", "autostart": True}),
                     ("notify", None)):
        for skip in (3, 8, 16, 30, 60, 120, 250, 500):  # 요청 읽기·해석을 지나 처리 안쪽에서 던지게: 조건이 맞은 뒤 할당 몇 번을 둔다
            w = Ws("oom-%s-%d" % (tag, skip))
            arm = w.dir + "/arm"
            w.start(env={"LD_PRELOAD": FN, "DWMAP_FAULT_NEW_THREAD": "process-manager", "DWMAP_FAULT_NEW_AFTER_MS": "0",
                         "DWMAP_FAULT_NEW_ARM": arm, "DWMAP_FAULT_NEW_COUNT": "1", "DWMAP_FAULT_NEW_SKIP": str(skip)})
            w.up()
            open(arm, "w").close()
            if req:
                r = w.op(req)
            else:
                s = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
                s.sendto(b"READY=1\nSTATUS=" + b"x" * 200, w.run + "/notify.sock")
                time.sleep(0.5)
                r = "-"
            rc = w.stop()
            hit = w.tail(1, "failed")
            say("pm oom", tag, skip, r[:70], "rc=%s" % rc, hit)
            if hit:
                break

    # many 다시 쓰기: wa(역할 rb 를 여럿에서 받음)가 도는 중 wb 가 역할을 뗌 → 10 s 마다 계약 다시 읽기 → wa 입력 파일만 다시 씀(실패)
    w = Ws("many", workers=("wa", "wb"))
    # io.json 의 provides 는 역할 이름 목록, 역할 정의는 io/<역할>.json(test_manager_api 와 같은 꼴)
    w.add_worker("wa", io={"provides": [], "uses": {"s": {"from": "rb", "many": True}}})
    w.add_worker("wb", io={"provides": ["rb"]})
    os.makedirs(w.root + "/workers/wb/io", exist_ok=True)
    json.dump({"name": "rb", "version": "1.0", "topics": {}}, open(w.root + "/workers/wb/io/rb.json", "w"))
    w.start(fault="rename:inputs/wa.json:EIO:2")
    w.up()
    say("pm many start", w.op({"op": "start", "id": "wa"})[:60])
    time.sleep(1.5)
    json.dump({"provides": []}, open(w.root + "/workers/wb/io.json", "w"))
    wait_for(lambda: w.tail(1, "many inputs changed"), 25)
    time.sleep(1)
    say("pm many", w.tail(1, "many inputs changed"), w.tail(1, "inputs file write failed"), "rc=%s" % w.stop())

    # 보내기 EAGAIN: 답 일부를 POLLOUT 때 · 끝낼 때까지 못 보낸 연결은 끝내며 닫음
    w = Ws("eagain")
    w.start(fault="send:socket:EAGAIN:2:2")
    w.up()
    say("pm send eagain", w.op({"op": "list"})[:50], "faults=%d" % w.faults(), "rc=%s" % w.stop())
    w = Ws("eagain2")
    w.start(fault="send:socket:EAGAIN:2:0")
    w.up(5)
    out = []
    t = threading.Thread(target=lambda: out.append(w.op({"op": "list"}, timeout=6)))
    t.start()
    time.sleep(1.5)
    say("pm send stuck rc=%s" % w.stop(), "faults=%d" % w.faults())
    t.join(8)

    # 입력 파일 폴더가 지워짐 → 띄울 때 다시 만들다 실패(mkdir_p 오류 글)
    w = Ws("mkin")
    arm = w.dir + "/arm"
    w.start(fault="mkdir:run/inputs:EACCES", env={"DWMAP_FAULT_ARM": arm})
    w.up()
    shutil.rmtree(w.run + "/inputs", ignore_errors=True)
    open(arm, "w").close()
    say("pm mkdir inputs", w.op({"op": "start", "id": "wa"})[:60])
    time.sleep(1.5)
    say("pm mkdir inputs log", w.tail(1, "spawn failed"), "rc=%s" % w.stop())


def gw_cases():
    ws.fake_tools()
    w = ws.gw_ws("gwm")
    # 스트림 상류: 상류 스레드의 받기만 ECONNRESET → 끊고 다시 붙음 → 두 번째는 줄 끝 없는 큰 자료(줄 너무 김)
    os.makedirs(w.data + "/run/stream", exist_ok=True)
    big = socket.socket(socket.AF_UNIX)
    big.bind(w.data + "/run/stream/wa.sock")
    big.listen(8)

    def up_server():
        for k in range(3):
            try:
                c, _ = big.accept()
            except OSError:
                return
            try:
                c.sendall(b'{"seq":1,"kf":true,"topics":{"a":1}}\n')
                if k >= 1:
                    c.sendall(b"y" * (9 << 20))
                time.sleep(3)
            except OSError:
                pass
            c.close()
    threading.Thread(target=up_server, daemon=True).start()
    g = Gw(w, "up", fault="recv:socket:ECONNRESET:2:1", tname="gw.up.")
    g.up()

    def sse(seconds):
        try:
            with urllib.request.urlopen("http://127.0.0.1:%d/workers/wa/stream" % g.port, timeout=seconds + 2) as r:
                end = time.time() + seconds
                while time.time() < end and r.read(64):
                    pass
        except Exception:
            pass
    g.armed(lambda: sse(9))  # 고장 규칙은 무장 파일이 있는 동안만(Gw 가 늘 DWMAP_FAULT_ARM 을 둔다)
    say("gw upstream", g.tail("stream wa", 4), "faults=%d" % g.faults(), "rc=%s" % g.stop())
    big.close()

    # git 이 출력을 닫고 오래 잠 → 시간 초과 → 죽이고 상태 풀기(새 게이트웨이 — 저장소 정보는 처음 한 번 읽음)
    open(T + "/git-hang", "w").close()
    g = Gw(w, "git")
    g.up()
    say("gw git hang", g.get("/system/workspace", timeout=20)[:90], "rc=%s" % g.stop())
    os.remove(T + "/git-hang")

    # 명령 기록: 쓰기 실패(파일 닫음) → 다음 줄에서 다시 열기 실패 · 64 MB 넘은 파일(성긴 파일) → 회전 rename 실패
    g = Gw(w, "rec", fault="write:records/gateway:ENOSPC:1:1,open:records/gateway:EACCES:1:1,rename:records/gateway:EIO")
    g.up()
    say("gw rec first", http(g.port, "POST", "/workers/wa/stop", {})[:40])
    # 기록은 기록 스레드가 나중에 쓴다: 무장을 1 s 더 둔다
    say("gw rec write fail", g.armed(lambda: (http(g.port, "POST", "/workers/wa/stop", {})[:40], time.sleep(1))[0]))
    say("gw rec open fail", g.armed(lambda: (http(g.port, "POST", "/workers/wa/stop", {})[:40], time.sleep(1))[0]))
    say("gw rec", g.tail("command log", 3), "rc=%s" % g.stop())
    rd = w.data + "/records/gateway"
    cur = sorted(f for f in os.listdir(rd) if f.endswith(".jsonl") and "-" in f)
    say("gw rec files", cur)
    g = Gw(w, "rot", fault="rename:records/gateway:EIO")
    g.up()
    http(g.port, "POST", "/workers/wa/stop", {})
    cur = [f for f in os.listdir(rd) if f.endswith(".jsonl")]
    for f in cur:
        if os.path.getsize(rd + "/" + f) > 0:
            os.truncate(rd + "/" + f, 64 << 20)  # 성긴 파일: 이어 쓸 때 크기 한도를 넘음
    g.stop()
    g = Gw(w, "rot2", fault="rename:records/gateway:EIO")
    g.up()
    say("gw rotate", g.armed(lambda: (http(g.port, "POST", "/workers/wa/stop", {})[:40], time.sleep(1.5))[0]), g.tail("rotate", 1),
        "rc=%s" % g.stop())

    # nginx 뒤(유닉스 소켓만): 바로 적용 스크립트를 못 띄움 · 매니저가 거절(읽기 전용 소켓) → 실패 글
    g = Gw(w, "nginx", fault="posix_spawnp:bash:ENOENT",
           env={"WORKSPACE_GATEWAY_SOCKET": w.data + "/run/gw11.sock", "WORKSPACE_GATEWAY_TCP": "0"})
    wait_for(lambda: os.path.exists(w.data + "/run/gw11.sock") or g.p.poll() is not None, 8)

    def unix_put(body):
        s = socket.socket(socket.AF_UNIX)
        s.settimeout(10)
        try:
            s.connect(w.data + "/run/gw11.sock")
            b = json.dumps(body).encode()
            s.sendall(b"PUT /workspace/settings HTTP/1.1\r\nHost: localhost\r\nContent-Type: application/json\r\nContent-Length: %d\r\n"
                      b"Connection: close\r\n\r\n" % len(b) + b)
            data = b""
            while True:
                d = s.recv(65536)
                if not d:
                    break
                data += d
            return data.decode("utf-8", "replace").split("\r\n\r\n", 1)[-1][:140]
        except OSError as e:
            return "ERR %s" % e
        finally:
            s.close()
    say("gw nginx apply", g.armed(lambda: unix_put({"WORKSPACE_HTTPS": "on"})))
    say("gw nginx rc=%s" % g.stop(), g.tail("nginx", 1))
    g = Gw(w, "ro", env={"WORKSPACE_MANAGER_SOCKET": w.run + "/manager.sock"})
    g.up()
    say("gw manager refuses", http(g.port, "PUT", "/workspace/settings", {"WORKSPACE_LOG_LEVEL": "WARNING"})[:160], "rc=%s" % g.stop())

    # 워커 화면 묶음(panel.json)을 못 읽음(로그인 끔)
    pd = w.root + "/workers/wa/workspace/panel"
    os.makedirs(pd, exist_ok=True)
    open(pd + "/panel.json", "w").write("{}")
    os.chmod(pd + "/panel.json", 0)
    g = Gw(w, "panel")
    g.up()
    say("gw panels", g.get("/api/panels")[:80], g.tail("panel", 1), "rc=%s" % g.stop())
    # 영상 판정: 로그인 켬 + 계정 하나(판이 만든 시험 계정, 비밀번호는 판 안에서만) → 없는 계정 + 비밀번호 → 시간 태우기
    import secrets
    e = dict(os.environ, WORKSPACE_DATA=w.data)
    subprocess.run([ws.GW, "user", "add", "op11", "operator"], input=(secrets.token_urlsafe(18) + "\n") * 2, text=True, env=e,
                   capture_output=True)
    g = Gw(w, "media", env={"WORKSPACE_AUTH": "on"})
    g.up()
    say("gw media auth", http(g.port, "POST", "/api/auth/media", {"user": "nouser11", "password": "not-a-password", "ip": "127.0.0.1",
                                                                  "action": "read", "path": "wa", "protocol": "webrtc",
                                                                  "id": None, "query": ""})[:80], "rc=%s" % g.stop())

    # 목록 다시 배우기 실패: 매니저가 모르는 워커가 든 사건을 보낸 뒤 목록 답이 늦음(게이트웨이 응답 한도 2 s 넘김)
    w.stop()
    w.add_worker("wz")
    arm = w.dir + "/pm-arm"
    w.start(env={"LD_PRELOAD": ws.FS, "DWMAP_FAULT_SYS": "send:socket:SLEEP2400", "DWMAP_FAULT_EXE": "process-manager",
                 "DWMAP_FAULT_ARM": arm})
    w.up()
    w.stop()
    g = Gw(w, "relearn")
    w.start(env={"LD_PRELOAD": ws.FS, "DWMAP_FAULT_SYS": "send:socket:SLEEP2400", "DWMAP_FAULT_EXE": "process-manager",
                 "DWMAP_FAULT_ARM": arm})
    g.up()
    w.stop()
    w.add_worker("wy")
    open(arm, "w").close()
    w.start(env={"LD_PRELOAD": ws.FS, "DWMAP_FAULT_SYS": "send:socket:SLEEP2400", "DWMAP_FAULT_EXE": "process-manager",
                 "DWMAP_FAULT_ARM": arm})
    time.sleep(12)
    os.remove(arm)
    say("gw relearn", g.tail("list failed", 1), "rc=%s" % g.stop())
    w.stop()


def main():
    managers_cases()
    pm_cases()
    gw_cases()
    say("done")


if __name__ == "__main__":
    try:
        main()
    finally:
        shutil.rmtree(T, ignore_errors=True)
