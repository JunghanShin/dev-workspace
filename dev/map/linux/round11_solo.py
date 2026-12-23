# 함수 실행 기록(dev/map) — 11차 판(혼자 띄우는 쪽): 9·10차까지 부르는 줄은 있는데 그 선이 안 지난 곳을, 워크스페이스 없이
# 실행 파일 하나씩 띄워 지나게 한다. 저장소 코드는 그대로이고, 판이 설정·신호·명령·고장 넣기(trace/fault_sys.c,
# trace/fault_poll.c)만 준다.
#   실행 파일마다: 모듈 이름 없는 명령(단일 모듈 단축)·없는 모듈 명령(route 가 모듈을 다 돈다)·SIGHUP 바로 적용(이름·reconfigure)
#   그 실행 파일의 스레드마다 poll 실패 → 모듈 failed() 가 스레드 이름·오류를 읽는다
#   그 밖: 가짜 tegrastats(첫 줄 없음·출력 닫음), helper·sim 이 끝남, 너무 긴 명령 줄·끊긴 연결, 녹화 폴더 정리 실패 등
#   python3 /src/dev/map/linux/round11_solo.py <로그>       (DWMAP_MODE=func 환경으로 — func_env.sh 를 source 한 셸에서)
import json, os, signal, socket, struct, subprocess, sys, tempfile, time

B = os.environ.get("DWMAP_BUILD", "/out/ibuild")
LOG = open(sys.argv[1] if len(sys.argv) > 1 else "/out/round11_solo.log", "a")
T = tempfile.mkdtemp(prefix="r11-")
SO_POLL, SO_SYS, SO_NEW = T + "/fp.so", T + "/fs.so", T + "/fn.so"
for src, so in (("fault_poll.c", SO_POLL), ("fault_sys.c", SO_SYS)):
    subprocess.run(["gcc", "-shared", "-fPIC", "-O1", "-o", so, "/src/dev/map/trace/" + src, "-ldl", "-lpthread"], check=True)
subprocess.run(["g++", "-shared", "-fPIC", "-O1", "-o", SO_NEW, "/src/dev/map/trace/fault_new.cpp", "-lpthread"], check=True)


def say(*a):
    line = " ".join(str(x) for x in a)
    print(line, flush=True)
    LOG.write(line + "\n"); LOG.flush()


def env_for(extra=None):
    e = {k: v for k, v in os.environ.items() if not k.startswith("WORKSPACE_")}
    e["XDG_RUNTIME_DIR"] = T
    e.update(extra or {})
    return e


class Proc:
    def __init__(self, exe, wid, cfg, extra=None, tag="", preexec=None):
        self.exe, self.wid, self.cfg = exe, wid, cfg
        self.cfg_path = "%s/%s%s.json" % (T, wid, tag)
        self.write(0)
        self.out = open("%s/%s%s.out" % (T, wid, tag), "w")
        self.p = subprocess.Popen([exe, "--config", self.cfg_path], cwd=T, env=env_for(extra), stdout=self.out, stderr=subprocess.STDOUT,
                                  preexec_fn=preexec)
        self.sock = "%s/%s.sock" % (T, wid)

    def write(self, version, cfg=None):
        doc = {"id": self.wid, "config": cfg if cfg is not None else self.cfg}
        if version: doc["config_version"] = version
        json.dump(doc, open(self.cfg_path, "w"))

    def wait_sock(self, s=6.0):
        end = time.time() + s
        while time.time() < end:
            if os.path.exists(self.sock): return True
            if self.p.poll() is not None: return False
            time.sleep(0.1)
        return False

    def call(self, obj, raw=None, timeout=5.0):
        try:
            c = socket.socket(socket.AF_UNIX); c.settimeout(timeout); c.connect(self.sock)
            c.sendall(raw if raw is not None else (json.dumps(obj) + "\n").encode())
            buf = b""
            while not buf.endswith(b"\n"):
                d = c.recv(65536)
                if not d: break
                buf += d
            c.close()
            return buf.decode("utf-8", "replace").strip()[:160]
        except Exception as e:
            return "ERR %s" % e

    def threads(self):
        names = []
        try:
            for t in os.listdir("/proc/%d/task" % self.p.pid):
                n = open("/proc/%d/task/%s/comm" % (self.p.pid, t)).read().strip()
                if n not in names: names.append(n)
        except OSError:
            pass
        return names

    def stop(self, sig=signal.SIGTERM, wait=8.0):
        if self.p.poll() is None:
            self.p.send_signal(sig)
        try:
            self.p.wait(wait)
        except subprocess.TimeoutExpired:
            self.p.kill(); self.p.wait()
        self.out.close()
        return self.p.returncode

    def tail(self, n=2):
        try:
            return " | ".join(open(self.out.name).read().strip().splitlines()[-n:])[:220]
        except OSError:
            return ""


# 가짜 도구들(PATH 앞): tegrastats 두 가지, ffmpeg·gst 없음은 설정 경로로
FAKE = T + "/fake"; os.makedirs(FAKE)
LINE = ("RAM 3456/7620MB (lfb 2x4MB) SWAP 12/3810MB (cached 0MB) CPU [11%@1497,off,2%@729,3%@729] GR3D_FREQ 0%@[305] "
        "cpu@46.937C soc2@44.281C tj@47.125C GPU@-256C VDD_IN 4524mW/4524mW VDD_CPU_GPU_CV 486mW/486mW")
open(FAKE + "/tegrastats", "w").write("#!/bin/sh\n# DWMAP_TEGRA: silent = 첫 줄 없이 기다림, close = 출력을 닫고 기다림, 그 밖 = 1 s 마다 보통 줄\n"
                                      "[ \"$DWMAP_TEGRA\" = close ] && exec >&-\n[ -n \"$DWMAP_TEGRA\" ] && exec sleep 60\n"
                                      "while :; do echo '%s'; sleep 1; done\n" % LINE)
os.chmod(FAKE + "/tegrastats", 0o755)
PATH = FAKE + ":" + os.environ.get("PATH", "")

REC = T + "/rec"; os.makedirs(REC)
MGR, MGR_OK, MGR_EV, TGT, MGR_SLOW = T + "/mgr.sock", T + "/mgr-ok.sock", T + "/mgr-ev.sock", T + "/tgt11.sock", T + "/mgr-slow.sock"


def fake_manager(path, mode):
    # 가짜 process-manager. 구독 요청(op subscribe)에:
    #   bad: {"ok": "yes"} — 구독 스레드의 value("ok", false) 가 형 오류로 던져 그 스레드 실패
    #   ok:  {"ok": true} 뒤 아무것도 안 보냄(연결됨 사건만)
    #   ev:  {"ok": true} 뒤 0.5 s 마다 사건 — worker_status(tgt11·w1, 계속 있음) 와 worker_removed(w1)
    # 다른 요청: ev 는 list → 빈 목록, start·stop·restart 는 답 없음(대기), 그 밖 → {"ok": true, "data": {}}. ok·bad 는 {"ok": true}
    # silent: 누가 붙어도 읽기만 하고 답하지 않는 대상 워커(명령 소켓)
    import threading
    srv = socket.socket(socket.AF_UNIX); srv.bind(path); srv.listen(64)

    def serve(c):
        try:
            if mode == "silent":
                while c.recv(65536):
                    pass
                return
            req = json.loads(c.recv(65536).split(b"\n")[0] or b"{}")
            op = req.get("op")
            if op != "subscribe":
                if mode == "ev" and op in ("start", "stop", "restart"):
                    while c.recv(65536):
                        pass
                    return
                data = [] if op == "list" else {}
                if mode == "slow":
                    time.sleep(3)  # 답이 느림 — 그동안 요청이 큐에 쌓인다
                c.sendall((json.dumps({"ok": True, "data": data} if mode in ("ev", "slow") else {"ok": True}) + "\n").encode())
                return
            c.sendall({"bad": b'{"ok": "yes"}\n'}.get(mode, b'{"ok": true}\n'))
            if mode == "ev":
                n = 0
                while True:
                    n += 1
                    for ev in ({"event": "worker_status", "data": {"id": "tgt11", "actual_state": "running", "metrics": {"n": n}}},
                               {"event": "worker_status", "data": {"id": "w1", "actual_state": "running", "integration": {"x": n % 2}}},
                               {"event": "worker_removed", "data": {"id": "w1"}}):
                        c.sendall((json.dumps(ev) + "\n").encode())
                    time.sleep(0.5)
            while c.recv(65536):
                pass
        except (OSError, ValueError):
            pass
        finally:
            c.close()

    def loop():
        while True:
            c, _ = srv.accept()
            threading.Thread(target=serve, args=(c,), daemon=True).start()
    threading.Thread(target=loop, daemon=True).start()


fake_manager(MGR, "bad")
fake_manager(MGR_OK, "ok")
fake_manager(MGR_EV, "ev")
fake_manager(TGT, "silent")
fake_manager(MGR_SLOW, "slow")
T0 = time.time()


def calls(p, reqs, wait=0.0):
    # 연결 여럿을 한꺼번에(각자 답을 기다림) — 대기열을 채운다
    import threading
    out = [None] * len(reqs)

    def one(i, r):
        out[i] = p.call(r, timeout=8)
    ts = [threading.Thread(target=one, args=(i, r), daemon=True) for i, r in enumerate(reqs)]
    for t in ts:
        t.start(); time.sleep(wait)
    return ts, out


# 단일 모듈 실행 파일 + 여러 모듈(예제·영상) — 각 (id, 실행 파일, 설정, 바로 적용 때 바꿀 설정, 덧붙일 명령)
BIN = [
    ("st11", B + "/managers_status/status-manager", {}, None, []),
    ("fa11", B + "/managers_fault/fault-manager", {}, None, []),
    ("pa11", B + "/managers_payload/payload-manager", {}, None, []),
    ("mi11", B + "/managers_mission/mission-manager", {}, None, []),
    ("co11", B + "/managers_config/config-manager", {}, None, []),
    ("re11", B + "/managers_record/record-manager", {"record": {"dir": T + "/record"}}, None, []),
    ("rp11", B + "/workers_replay/replay-worker", {"replay": {"dir": REC}}, None, []),
    ("sy11", B + "/monitor/sysmon", {}, None, []),
    ("vw11", B + "/vidw/vidw-worker", {"source": {}, "processor": {}, "peer": {}}, None, ["tap.nothing", "stream.nothing"]),
    ("ex11", B + "/workers__template-OFF/example-worker", {"source": {}, "processor": {}},
     {"source": {"rate_hz": 3}, "processor": {"window": 5}}, []),
    ("ex11on", B + "/workers__template-ON/example-worker", {"source": {}, "processor": {}},
     {"source": {"rate_hz": 3}, "processor": {}}, []),
]


def per_binary():
    for wid, exe, cfg, recfg, extra_cmds in BIN:
        if not os.path.exists(exe):
            say(wid, "없음", exe); continue
        p = Proc(exe, wid, cfg, {"PATH": PATH})
        up = p.wait_sock()
        time.sleep(0.8)
        ths = p.threads()
        r = [p.call({"cmd": c}) for c in ["nothing", "zz.nothing"] + extra_cmds]
        # 바로 적용: 같은 호스트 칸, 판 번호만 올리거나(이름 고리) 모듈 칸을 바꿔(reconfigure)
        p.write(1, recfg)
        if p.p.poll() is None: p.p.send_signal(signal.SIGHUP)
        time.sleep(1.5)
        st = p.call({"cmd": "get_status"})
        rc = p.stop()
        say(wid, "up=%s" % up, "rc=%s" % rc, "threads=%s" % ",".join(ths), "cmds=%s" % [x[:60] for x in r], "status=%s" % st[:80],
            "tail=%s" % p.tail())
        # 스레드마다 poll 실패 → 그 모듈 failed()
        main = os.path.basename(exe)[:15]
        for th in ths:
            if th == main: continue
            for kind, env in (("poll", {"LD_PRELOAD": SO_POLL, "DWMAP_FAULT_THREAD": th, "DWMAP_FAULT_AFTER_MS": "300"}),
                              ("new", {"LD_PRELOAD": SO_NEW, "DWMAP_FAULT_NEW_THREAD": th, "DWMAP_FAULT_NEW_AFTER_MS": "300"})):
                env.update(PATH=PATH, WORKSPACE_MANAGER_SOCKET=MGR_EV)  # 매니저 구독·사건이 오가야 그 스레드가 할당한다
                q = Proc(exe, wid, cfg, env, tag="-%s-%s" % (kind, th.replace("/", "_")))
                q.wait_sock()
                q.call({"cmd": "get_status"})  # 명령·상태 길도 한 번(할당이 일어나게)
                try:
                    q.p.wait(6)
                except subprocess.TimeoutExpired:
                    pass
                rc = q.stop()
                say("  thread", kind, wid, th, "rc=%s" % rc, q.tail(1)[:140])


def pm_thread_cases():
    # 매니저 구독 스레드(<모듈>.pm)가 던짐 → 모듈 failed() 가 그 스레드 이름·오류를 읽고 호스트가 끝냄. 구독만 된 매니저도 한 번
    for sock, tag in ((MGR, "-pm"), (MGR_OK, "-pmok")):
        for wid, exe, cfg, _, _ in BIN[:6]:
            p = Proc(exe, wid, cfg, {"PATH": PATH, "WORKSPACE_MANAGER_SOCKET": sock}, tag=tag)
            try:
                p.p.wait(8)
            except subprocess.TimeoutExpired:
                pass
            say("pm thread", tag, wid, "rc=%s" % p.stop(), p.tail(1)[:400])


def event_cases():
    # 매니저 사건(worker_status·worker_removed)을 받는 매니저들: 지워진 워커를 목록에서 뺀다
    for wid, exe, cfg, _, _ in BIN[:6]:
        if wid == "re11": continue
        p = Proc(exe, wid, cfg, {"PATH": PATH, "WORKSPACE_MANAGER_SOCKET": MGR_SLOW if wid == "co11" else MGR_EV}, tag="-ev")
        p.wait_sock()
        if wid == "st11":
            say("status first get_system", p.call({"cmd": "status.get_system"})[:80])
        time.sleep(3)
        if wid == "pa11":
            # 전원 요청 → 매니저가 답하지 않음(대기) → 끝낼 때 기다리던 답에 stopping
            ts, out = calls(p, [{"cmd": "payload.power", "args": {"module": "tgt11", "on": True}}])
            time.sleep(1)
        if wid == "co11":
            # 스냅샷 요청이 io 스레드에 몰림(큐 8) → 넘치면 busy
            ts, out = calls(p, [{"cmd": "config.snapshot", "args": {}}] * 14)
            time.sleep(2)
            say("config flood", sorted(set(x[:50] for x in out if x)))
        say("events", wid, "rc=%s" % p.stop(), p.tail(1)[:160])


def mission_cases():
    exe = B + "/managers_mission/mission-manager"
    cfg = {"mission": {"queue": 1, "priority": {"default": 10, "origins": {"hi": 100, "lo": 1}}}}
    p = Proc(exe, "mq11", cfg, {"PATH": PATH, "WORKSPACE_MANAGER_SOCKET": MGR_EV})
    p.wait_sock(); time.sleep(1)
    send = lambda frm, c: {"cmd": "mission.send", "from": frm, "args": {"target": "tgt11", "cmd": c, "args": {}}}
    # 한 줄씩: 보내는 중 A(lo) · 기다림 B(lo) · 높은 C(hi) 가 B 를 밀어냄 → flush_refused
    ts, out = calls(p, [send("lo", "do_a"), send("lo", "do_b"), send("hi", "do_c")], wait=0.3)
    time.sleep(1)
    # 빠른 길(get_status): 대기열 8 을 넘게 몰아 넣음 → fast lane full
    ts2, out2 = calls(p, [send("lo", "get_status")] * 20)
    time.sleep(1.5)
    say("mission", "refused=%s" % [x[:70] for x in out if x], "fast=%s" % sorted(set(x[:60] for x in out2 if x)))
    say("mission stop with pending", "rc=%s" % p.stop(), p.tail(1)[:160])
    time.sleep(0.5)
    say("mission pending replies", [x[:70] for x in out if x])


def probe_cases():
    # 탐침 워커(dev/map/linux/probe_worker, 11차 명령): 출력 단계 상태·분할 빈 작업·출력 스레드 실패·처리 단위 실패
    exe = B + "/probe11/probe-worker"
    p = Proc(exe, "pr11", {"plain": {}, "probe": {}}, {"PATH": PATH})
    p.wait_sock(); time.sleep(1)
    say("probe status", p.call({"cmd": "get_status"})[:80], p.call({"cmd": "probe.split_empty"})[:60])
    say("probe boom", p.call({"cmd": "probe.boom"})[:60]); time.sleep(3)
    say("probe boom rc=%s" % p.stop(), p.tail(1)[:160])
    f = T + "/chunk.txt"; open(f, "w").write("a\nb\n")
    p = Proc(exe, "pf11", {"plain": {}, "probe": {}}, {"PATH": PATH})
    p.wait_sock(); time.sleep(0.5)
    say("probe split fatal", p.call({"cmd": "probe.split_fatal", "args": {"file": f}})[:60]); time.sleep(3)
    say("probe split fatal rc=%s" % p.stop(), p.tail(1)[:160])


def peer_cases():
    # 상대(tgt11)가 답하지 않음 → set_rate 가 기다리는 중에 끝냄 → stop 이 기다리던 답에 stopping
    exe = B + "/workers__template-ON/example-worker"
    p = Proc(exe, "pe11", {"source": {}, "processor": {}, "peer": {"peer": "tgt11"}}, {"PATH": PATH})
    p.wait_sock(); time.sleep(1)
    ths = p.threads()
    ts, out = calls(p, [{"cmd": "peer.set_rate", "args": {"hz": 5}}])
    time.sleep(0.5)
    say("peer pending stop rc=%s" % p.stop(), "threads=%s" % ths)
    for t in ts: t.join(5)
    say("peer pending reply", [x[:70] for x in out if x])
    for th in ths:
        if not th.startswith("peer"): continue
        q = Proc(exe, "pe11", {"source": {}, "processor": {}, "peer": {"peer": "tgt11"}},
                 {"PATH": PATH, "LD_PRELOAD": SO_NEW, "DWMAP_FAULT_NEW_THREAD": th, "DWMAP_FAULT_NEW_AFTER_MS": "300"}, tag="-" + th)
        try:
            q.p.wait(8)
        except subprocess.TimeoutExpired:
            pass
        say("  peer thread", th, "rc=%s" % q.stop(), q.tail(1)[:140])


def record_cases():
    exe = B + "/managers_record/record-manager"
    d = T + "/rfind"; os.makedirs(d)
    line = (json.dumps({"t": "2026-12-23T00:00:00.000+00:00", "t_mono_ns": 1, "type": "topic", "src": "w", "topic": "x",
                        "data": {"v": "y" * 200}}) + "\n").encode()
    for i in range(6):
        with open("%s/record-%02d_00000000.jsonl" % (d, i), "wb") as f:
            f.write(line * 120000)  # 파일마다 약 30 MB
    p = Proc(exe, "rf11", {"record": {"dir": d}}, {"PATH": PATH})
    p.wait_sock(); time.sleep(0.5)
    ts, out = calls(p, [{"cmd": "record.find", "args": {"limit": 1000000}}] * 12)
    time.sleep(0.8)
    p.p.send_signal(signal.SIGTERM)
    for t in ts: t.join(10)
    say("record find flood", sorted(set(x[:60] for x in out if x)), "rc=%s" % p.stop())


def worker_cli_cases():
    # 워크스페이스판 worker-cli 를 데이터 폴더 없이(기본 소켓 경로 — 명령·스트림)
    cli = B + "/libworker/worker-cli"
    ex = Proc(B + "/workers__template-ON/example-worker", "wc11", {"source": {}, "processor": {}}, {"PATH": PATH})
    ex.wait_sock(); time.sleep(0.5)
    r1 = subprocess.run([cli, "--worker", "wc11", "status"], env=env_for(), capture_output=True, text=True, timeout=10)
    try:
        r2 = subprocess.run([cli, "--worker", "wc11", "--timeout", "1", "watch"], env=env_for(), capture_output=True, text=True, timeout=3)
        r2 = r2.returncode
    except subprocess.TimeoutExpired:
        r2 = "timeout"
    say("worker-cli", r1.returncode, r1.stdout[:60], "watch=%s" % r2, "rc=%s" % ex.stop())


def sysmon_cases():
    exe = B + "/monitor/sysmon"
    for mode in ("silent", "close"):
        p = Proc(exe, "sm11" + mode, {}, {"PATH": PATH, "DWMAP_TEGRA": mode})
        try:
            p.p.wait(25)
        except subprocess.TimeoutExpired:
            pass
        say("sysmon", mode, "rc=%s" % p.stop(), p.tail(1))


def example_cases():
    exe = B + "/workers__template-OFF/example-worker"
    # helper 가 곧 끝남 → check_helper 가 끝을 적고 2 s 뒤 다시 띄움 · sim 이 곧 끝남 → sim_tick 이 끝을 적음
    p = Proc(exe, "exh11", {"source": {"helper_cmd": "true"}, "processor": {}, "sim": {"cmd": "true"}}, {"PATH": PATH})
    p.wait_sock(); time.sleep(5.5)
    # 너무 긴 명령 줄(64 KiB 넘게 줄바꿈 없이) · 보낸 뒤 RST 로 끊기(recv 오류 → drop)
    big = p.call(None, raw=b"x" * (70 * 1024))
    try:
        c = socket.socket(socket.AF_UNIX); c.connect(p.sock); c.sendall(b'{"cmd": "get_')
        c.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0)); c.close()
    except OSError as e:
        say("rst", e)
    time.sleep(0.5)
    st = p.call({"cmd": "get_status"})
    say("example helper/sim", "big=%s" % big[:80], "rc=%s" % p.stop(), "status=%s" % st[:120], p.tail(3))
    # 명령 연결의 recv 가 오류(ECONNRESET) → 그 연결을 버림
    p = Proc(exe, "exr11", {"source": {}, "processor": {}}, {"PATH": PATH, "LD_PRELOAD": SO_SYS, "DWMAP_FAULT_SYS": "recv:socket:ECONNRESET:1:1"})
    p.wait_sock(); time.sleep(0.5)
    say("example recv fail", p.call({"cmd": "get_status"})[:60], p.call({"cmd": "get_status"})[:40], "rc=%s" % p.stop())
    # 받은 칸이 정의와 다름: 가짜 상대(pub11) 스트림이 주제 source 를 정의(객체)와 다른 꼴(수)로 보냄 → 입력 검사가 어긋남을
    # 모아 호스트가 input_mismatch 사건을 낸다(ON 빌드 — io 정의 uses.upstream 이 실행 파일 안에 있다)
    import threading
    ss = socket.socket(socket.AF_UNIX); ss.bind(T + "/pub11.stream.sock"); ss.listen(4)

    def stream():
        try:
            c, _ = ss.accept()
            for n in range(40):
                c.sendall((json.dumps({"seq": n + 1, "kf": True, "topics": {"source": 12345, "other": {"x": 1}}}) + "\n").encode())
                time.sleep(0.1)
            c.close()
        except OSError:
            pass
    threading.Thread(target=stream, daemon=True).start()
    p = Proc(B + "/workers__template-ON/example-worker", "exm11",
             {"source": {}, "processor": {}, "peer": {"peer": "pub11"}, "inputs": {"upstream": {"worker": "pub11"}}}, {"PATH": PATH})
    p.wait_sock(); time.sleep(3)
    st = p.call({"cmd": "get_status"})
    say("example input mismatch", "input_check" in st, st[st.find("input_check"):][:120] if "input_check" in st else st[:80], "rc=%s" % p.stop())
    ss.close()
    # 입력(다른 워커 id → 기본 소켓 경로, 대기열 독립판) · 입력 칸 검사(<이름> 꼴 주제)
    p = Proc(exe, "exi11", {"source": {}, "processor": {}, "inputs": {"up": {"worker": "nobody11"}}}, {"PATH": PATH})
    p.wait_sock(); time.sleep(1.5)
    say("example inputs", "rc=%s" % p.stop(), p.tail(2))


def replay_cases():
    exe = B + "/workers_replay/replay-worker"
    now = int(time.time())
    # 오래된 녹화 둘: 하나는 지워지고, 하나는 폴더에 딴 파일이 있어 rmdir 실패(remove → err)
    for name, extra in (("old-a", None), ("old-b", "keep.txt")):
        d = REC + "/" + name; os.makedirs(d, exist_ok=True)
        json.dump({"width": 0, "height": 0, "stride": 0, "slot_bytes": 64, "pixel": "u8x64", "source": "src",
                   "created": "2026-01-01T00:00:00Z", "frames": 0, "bytes": 0, "duration_ns": 0}, open(d + "/meta.json", "w"))
        open(d + "/frames.bin", "wb").close()
        if extra: open(d + "/" + extra, "w").write("x")
        for f in os.listdir(d) + [""]:
            os.utime(os.path.join(d, f), (now - 40 * 86400, now - 40 * 86400))
    # 생산자: 예제 워커(source 의 프레임 버스)
    src = Proc(B + "/workers__template-OFF/example-worker", "exs11", {"source": {"rate_hz": 50}, "processor": {}}, {"PATH": PATH})
    src.wait_sock(); time.sleep(1)
    bus = T + "/exs11.frames.sock"
    p = Proc(exe, "rpx11", {"replay": {"dir": REC, "keep_days": 1}}, {"PATH": PATH})
    p.wait_sock(); time.sleep(1.5)
    say("replay prune", "list=%s" % p.call({"cmd": "replay.list"})[:160])
    say("replay record", p.call({"cmd": "replay.record_start", "args": {"name": "r1", "socket": bus, "seconds": 1}}))
    time.sleep(0.3)
    say("replay delete busy", p.call({"cmd": "replay.delete", "args": {"name": "r1"}}))
    time.sleep(2.5)
    say("replay play loop", p.call({"cmd": "replay.play_start", "args": {"name": "r1", "loop": True, "speed": 8}}))
    time.sleep(3)
    p.call({"cmd": "replay.play_stop"}); time.sleep(0.5)
    m = json.load(open(REC + "/r1/meta.json")); m.update(width=0, height=0, stride=0); json.dump(m, open(REC + "/r1/meta.json", "w"))
    say("replay play raw", p.call({"cmd": "replay.play_start", "args": {"name": "r1", "speed": 8}})[:120])
    time.sleep(1)
    say("replay status", p.call({"cmd": "get_status"})[:200])
    say("replay rc=%s" % p.stop(), p.tail(3))
    # 녹화 중 소비자가 갑자기 죽음 → 생산자 publish 가 그 소비자를 뺀다(drop_consumer)
    k = Proc(exe, "rpk11", {"replay": {"dir": REC}}, {"PATH": PATH})
    k.wait_sock(); time.sleep(0.5)
    say("replay kill consumer", k.call({"cmd": "replay.record_start", "args": {"name": "k1", "socket": bus, "seconds": 5}}))
    time.sleep(1); k.stop(signal.SIGKILL); time.sleep(1)
    say("producer after kill", src.call({"cmd": "get_status"})[:200])
    # meta.json.tmp 를 못 엶(fopen 실패) → write_meta 오류
    p = Proc(exe, "rpw11", {"replay": {"dir": REC}}, {"PATH": PATH, "LD_PRELOAD": SO_SYS, "DWMAP_FAULT_SYS": "fopen:meta.json.tmp:EACCES"})
    p.wait_sock(); time.sleep(0.5)
    say("replay meta fail", p.call({"cmd": "replay.record_start", "args": {"name": "mf1", "socket": bus, "seconds": 1}}))
    time.sleep(2.5)
    say("replay meta fail status", p.call({"cmd": "get_status"})[:240], "rc=%s" % p.stop(), p.tail(2))
    # 녹화 스레드 poll 실패(붙어 받는 중) → replay failed()
    q = Proc(exe, "rpf11", {"replay": {"dir": REC}}, {"PATH": PATH, "LD_PRELOAD": SO_NEW, "DWMAP_FAULT_NEW_THREAD": "replay.rec",
                                                    "DWMAP_FAULT_NEW_AFTER_MS": "1500"})
    q.wait_sock(); time.sleep(0.3)
    say("replay rec fault", q.call({"cmd": "replay.record_start", "args": {"name": "f1", "socket": bus, "seconds": 5}})[:60])
    try:
        q.p.wait(8)
    except subprocess.TimeoutExpired:
        pass
    say("replay rec fault rc=%s" % q.stop(), q.tail(1)[:160])
    say("producer rc=%s" % src.stop(), src.tail(1))
    # 생산자 쪽 보내기 실패(소비자 하나에 sendmsg EPIPE) → 그 소비자를 뺌
    src = Proc(B + "/workers__template-OFF/example-worker", "exd11", {"source": {"rate_hz": 50}, "processor": {}},
               {"PATH": PATH, "LD_PRELOAD": SO_SYS, "DWMAP_FAULT_SYS": "sendmsg:socket:EPIPE:30:3,send:socket:EPIPE:30:3"})
    src.wait_sock(); time.sleep(0.5)
    k = Proc(exe, "rpd11", {"replay": {"dir": REC}}, {"PATH": PATH})
    k.wait_sock()
    say("framebus drop", k.call({"cmd": "replay.record_start", "args": {"name": "d1", "socket": T + "/exd11.frames.sock", "seconds": 2}})[:60])
    time.sleep(3)
    say("framebus drop status", src.call({"cmd": "get_status"})[:60], "rc=%s/%s" % (k.stop(), src.stop()))


def video_cases():
    exe = B + "/vidw/vidw-worker"
    base = {"source": {}, "processor": {}, "peer": {}}
    # 파이프를 못 만듦(pipe2 실패) → Stream·Tap start 가 failed
    cfg = dict(base, stream={"streams": [{"name": "m", "url": "rtsp://127.0.0.1:1/x", "mode": "relay", "source": "rtsp://127.0.0.1:1/c",
                                          "ffmpeg": "/nonexistent/ffmpeg", "gst_launch": "/nonexistent/gst", "retry_sec": 1}]},
               tap={"enabled": True, "source": "rtsp://127.0.0.1:1/c", "width": 16, "height": 16, "pixel": "GRAY8",
                    "gst_launch": "/nonexistent/gst", "retry_sec": 1})
    for k in range(2, 9):
        p = Proc(exe, "vp11", cfg, {"PATH": PATH, "LD_PRELOAD": SO_SYS, "DWMAP_FAULT_SYS": "pipe2:*:EMFILE:%d" % k}, tag="-%d" % k)
        p.wait_sock(); time.sleep(2.5)
        st = p.call({"cmd": "get_status"})
        say("video pipe2 from", k, "rc=%s" % p.stop(), st[:60], p.tail(2)[:200])
    # 프레임 버스 입력인데 생산자가 없음 → connect 실패 → failed
    cfg = dict(base, stream={"streams": [{"name": "fb", "url": "rtsp://127.0.0.1:1/x", "mode": "encode", "input": "framebus",
                                          "source": T + "/none.frames.sock", "ffmpeg": "/nonexistent/ffmpeg",
                                          "gst_launch": "/nonexistent/gst", "retry_sec": 1}]})
    p = Proc(exe, "vf11", cfg, {"PATH": PATH})
    p.wait_sock(); time.sleep(3)
    say("video framebus", p.call({"cmd": "get_status"})[:200], "rc=%s" % p.stop(), p.tail(2))
    # SRT 송출 주소(rtsp → srt 형식 바꿈)
    cfg = dict(base, stream={"streams": [{"name": "s", "url": "rtsp://127.0.0.1:1/x", "transport": "srt", "mode": "relay",
                                          "source": "rtsp://127.0.0.1:1/c", "ffmpeg": "/nonexistent/ffmpeg", "retry_sec": 1}]})
    p = Proc(exe, "vs11", cfg, {"PATH": PATH})
    p.wait_sock(); time.sleep(2)
    say("video srt", p.call({"cmd": "get_status"})[:100], "rc=%s" % p.stop(), p.tail(1))
    # 인코드인데 프로그램을 못 띄움(fork 실패) → pid < 0 → kill_wait
    cfg = dict(base, stream={"streams": [{"name": "en", "url": "rtsp://127.0.0.1:1/x", "mode": "encode", "source": "videotestsrc",
                                          "ffmpeg": "/nonexistent/ffmpeg", "gst_launch": "/nonexistent/gst", "retry_sec": 1}]})
    p = Proc(exe, "ve11", cfg, {"PATH": PATH, "LD_PRELOAD": SO_SYS, "DWMAP_FAULT_SYS": "fork:*:EAGAIN:1:2"})
    p.wait_sock(); time.sleep(3)
    say("video fork", p.call({"cmd": "get_status"})[:200], "rc=%s" % p.stop(), p.tail(2))


RECLONG = Proc(B + "/managers_record/record-manager", "rl11", {"record": {"dir": T + "/rlong"}},
               {"PATH": PATH, "WORKSPACE_MANAGER_SOCKET": MGR_EV}, tag="-long")
for f in (per_binary, pm_thread_cases, event_cases, mission_cases, probe_cases, peer_cases, record_cases, worker_cli_cases, sysmon_cases, example_cases, replay_cases, video_cases):
    try:
        f()
    except Exception as e:
        say(f.__name__, "판 오류", repr(e))
# 기록 매니저가 쓰는 동안 정리 주기(600 s)를 넘김 → RecordFile::write 가 prune
left = 615 - (time.time() - T0)
if left > 0:
    say("record long: %.0f s 더 기다림" % left); time.sleep(left)
say("record long", "rc=%s" % RECLONG.stop(), RECLONG.tail(1)[:160])
subprocess.run(["rm", "-rf", T])
