#!/usr/bin/env python3
"""함수 실행 기록(dev/map) 11차 — process-manager·게이트웨이의 오류 갈래를 실제로 지나게 한다.
워크스페이스 전체(workspace-dev.sh) 판으로는 안 생기는 상황: 깨진·못 읽는 설정 파일, 소켓 못 엶, 저장 실패·멈춤,
틀린 꼴의 요청 인자, 보낼 수 없는 연결, cgroup 못 만듦, 멈춘 스레드. 가짜 루트·데이터 폴더를 판마다 새로 만들고
고장은 dev/map/trace/fault_sys.c(LD_PRELOAD)로 넣는다 — 저장소 코드는 그대로.
  docker exec -u tester -e DWMAP_MODE=func -e DWMAP_TRACE=/out/trace11w <컨테이너> \\
      bash -c 'source /src/dev/map/linux/func_env.sh; python3 /src/dev/map/linux/round11_ws.py /out/round11_ws.log'
계측 빌드는 DWMAP_BUILD(기본 /out/ibuild)."""
import json, os, shutil, signal, socket, subprocess, sys, tempfile, threading, time

LOG = open(sys.argv[1] if len(sys.argv) > 1 else "/out/round11_ws.log", "w")
B = os.environ.get("DWMAP_BUILD", "/out/ibuild")
PM, GW = B + "/manager/process-manager", B + "/gateway/gateway"
T = tempfile.mkdtemp(prefix="r11ws-")
os.umask(0o077)
FS = T + "/fs.so"
subprocess.run(["gcc", "-shared", "-fPIC", "-O1", "-o", FS, "/src/dev/map/trace/fault_sys.c", "-ldl", "-lpthread"], check=True)


def say(*a):
    line = " ".join(str(x) for x in a)
    print(line, flush=True)
    LOG.write(line + "\n")
    LOG.flush()


def wait_for(fn, timeout=10.0):
    end = time.time() + timeout
    while time.time() < end:
        v = fn()
        if v:
            return v
        time.sleep(0.1)
    return None


def call(path, req, timeout=4, read=True):
    try:
        with socket.socket(socket.AF_UNIX) as s:
            s.settimeout(timeout)
            s.connect(path)
            s.sendall(((req if isinstance(req, str) else json.dumps(req)) + "\n").encode())
            if not read:
                return ""
            data = b""
            while not data.endswith(b"\n"):
                d = s.recv(65536)
                if not d:
                    break
                data += d
        return data.decode("utf-8", "replace").strip()
    except OSError as e:
        return "ERR %s" % e


SLEEPER = "import signal,sys,time\nsignal.signal(signal.SIGTERM, lambda *a: sys.exit(0))\nwhile True: time.sleep(0.2)\n"


class Ws:
    """가짜 워크스페이스: 루트(workers/<이름>/workspace) + 데이터(config/manager.json·worker-types.d)"""

    def __init__(self, tag, workers=("wa",), mj=None):
        self.dir = T + "/" + tag
        self.root, self.data = self.dir + "/ws", self.dir + "/data"
        os.makedirs(self.data + "/config/worker-types.d")
        for w in workers:
            self.add_worker(w)
        json.dump(mj if mj is not None else {}, open(self.data + "/config/manager.json", "w"))
        self.run = self.data + "/run"
        self.sock = self.run + "/manager.sock"
        self.p = None

    def add_worker(self, name, decl=None, io=None):
        ws = "%s/workers/%s/workspace" % (self.root, name)
        os.makedirs(ws + "/presets", exist_ok=True)
        open(ws + "/w.py", "w").write(SLEEPER)
        json.dump({"active": "default", "autostart": False}, open(ws + "/config.json", "w"))
        json.dump({"label": "기본", "config": {}}, open(ws + "/presets/default.json", "w"))
        d = {"exec": [sys.executable, ws + "/w.py"], "start_timeout_sec": 30, "stop_timeout_sec": 2}
        d.update(decl or {})
        json.dump({name + "_t": d}, open("%s/config/worker-types.d/%s.json" % (self.data, name), "w"))
        if io is not None:
            json.dump(io, open("%s/workers/%s/io.json" % (self.root, name), "w"))

    def start(self, env=None, args=None, fault=None):
        e = dict(os.environ, WORKSPACE_ROOT=self.root, WORKSPACE_DATA=self.data, PYTHONDONTWRITEBYTECODE="1")
        for k in list(e):
            if k.startswith("WORKSPACE_") and k not in ("WORKSPACE_ROOT", "WORKSPACE_DATA"):
                e.pop(k)
        if fault:
            e.update(LD_PRELOAD=FS, DWMAP_FAULT_SYS=fault, DWMAP_FAULT_EXE="process-manager",
                     DWMAP_FAULT_LOG=self.dir + "/fault.log")
        e.update(env or {})
        self.out = open(self.dir + "/pm.out", "w")
        self.p = subprocess.Popen([PM] + (args if args is not None else ["--data", self.data]), env=e,
                                  stdout=self.out, stderr=subprocess.STDOUT)
        return self

    def up(self, timeout=10):
        return wait_for(lambda: self.p.poll() is not None or (os.path.exists(self.sock) and "ok" in call(self.sock, {"op": "list"})),
                        timeout) and self.p.poll() is None

    def op(self, req, **kw):
        """읽기 조작은 manager.sock(읽기 전용), 쓰기는 manager-rest.sock(게이트웨이 자리)"""
        ro = isinstance(req, dict) and req.get("op") in ("list", "get", "get_config", "get_schema", "get_io", "system", "ping",
                                                         "get_connections", "get_integration")
        return call(self.sock if ro else self.run + "/manager-rest.sock", req, **kw)

    def stop(self):
        if self.p is None:
            return None
        if self.p.poll() is None:
            self.p.send_signal(signal.SIGTERM)
            try:
                self.p.wait(15)
            except subprocess.TimeoutExpired:
                self.p.kill()
                self.p.wait()
        rc = self.p.returncode
        self.p = None
        return rc

    def tail(self, n=3, grep=None):
        try:
            lines = open(self.dir + "/pm.out", errors="replace").read().splitlines()
        except OSError:
            return []
        if grep:
            lines = [x for x in lines if grep in x]
        return [x[-160:] for x in lines[-n:]]

    def faults(self):
        try:
            return len(open(self.dir + "/fault.log").read().splitlines())
        except OSError:
            return 0


def boot_case(tag, prep, env=None, args=None, fault=None, grep=None, settle=1.5, after=None):
    """한 번 띄워 보고(설정 파일 갈래는 시작 때 지난다) 끈다"""
    w = Ws(tag)
    prep(w)
    w.start(env=env, args=args, fault=fault)
    ok = w.up(8)
    time.sleep(settle)
    if after and ok:
        after(w)
    rc = w.stop()
    say("pm", tag, "up=%s rc=%s" % (bool(ok), rc), "faults=%d" % w.faults(), w.tail(2, grep))
    return w


def pm_boot_cases():
    def chmod0(p):
        os.chmod(p, 0)

    # 설정(manager.json): 없음·못 읽음·깨짐·객체 아님 → 기본값으로 뜬다
    boot_case("set-missing", lambda w: os.remove(w.data + "/config/manager.json"), grep="settings")
    boot_case("set-eacces", lambda w: chmod0(w.data + "/config/manager.json"), grep="settings")
    boot_case("set-broken", lambda w: open(w.data + "/config/manager.json", "w").write("{nope"), grep="settings")
    boot_case("set-array", lambda w: open(w.data + "/config/manager.json", "w").write("[]"), grep="settings")
    # 데이터 폴더 없이 --settings 만 → state_dir 등을 못 정해 끝(1)
    w = Ws("set-nodata")
    w.start(args=["--settings", w.data + "/config/manager.json"], env={"WORKSPACE_DATA": ""})
    try:
        w.p.wait(8)
    except subprocess.TimeoutExpired:
        pass
    say("pm set-nodata rc=%s" % w.stop(), w.tail(1))

    # 워커 종류 조각: 깨짐·객체 아님·항목이 객체 아님·exec 없음(0)·같은 워커 폴더 둘·하나도 없음
    def types_bad(w):
        d = w.data + "/config/worker-types.d"
        open(d + "/zz-broken.json", "w").write("{broken")
        open(d + "/zz-array.json", "w").write("[1, 2]")
        json.dump({"notobj_t": 5, "noexec_t": {"exec": 0}}, open(d + "/zz-misc.json", "w"))
        json.dump({"dup1_t": {"exec": ["/bin/true"], "_folder": "wa"}, "dup2_t": {"exec": ["/bin/true"], "_folder": "wa"}},
                  open(w.data + "/config/worker-types.json", "w"))
        # 옛 워커 구성 파일이 깨짐 → 옮기지 않음
        open(w.data + "/config/workers.json", "w").write("{not json")
    boot_case("types-bad", types_bad, grep="skipped")
    boot_case("types-none", lambda w: shutil.rmtree(w.data + "/config/worker-types.d"), grep="no worker types")

    # 플랫폼 부품 종류(<루트>/*/worker-types.json): 못 읽음·깨짐·exec 없음
    def builtin_bad(w):
        for n, text in (("pa", None), ("pb", "{bad"), ("pc", json.dumps({"x_t": {"builtin": {"id": "x"}}})), ("pd", "[]")):
            os.makedirs(w.root + "/" + n)
            p = w.root + "/" + n + "/worker-types.json"
            open(p, "w").write(text if text is not None else "{}")
            if text is None:
                os.chmod(p, 0)
    boot_case("builtin-bad", builtin_bad, grep="built-in")

    # 선택 부품 표(install/components.json): 배열 · 폴더(읽기 실패) · 못 엶 · 사라짐(열기 ENOENT) + 객체 needs(py_repr)
    def comps(text):
        def prep(w):
            os.makedirs(w.root + "/install", exist_ok=True)
            p = w.root + "/install/components.json"
            if text == "DIR":
                os.makedirs(p)
            else:
                open(p, "w").write(text)
                if text == "EACCES":
                    os.chmod(p, 0)
            w.add_worker("wn", {"needs": [{"odd": 1}, "nosuch"], "requires": ["no-such-tool-11"]})
        return prep
    boot_case("comps-array", comps("[1]"), grep="components")
    boot_case("comps-dir", comps("DIR"), grep="components")
    boot_case("comps-eacces", comps("EACCES"), grep="components")
    boot_case("comps-gone", comps("{}"), fault="open:install/components.json:ENOENT", grep="components")

    # manager_api 인데 워커 폴더가 없는 종류(워커 id 없음) → 무시한다고 적음 · command_guard 모르는 값
    def api_noid(w):
        json.dump({"api_noid_t": {"exec": ["/bin/true"], "manager_api": True}}, open(w.data + "/config/worker-types.json", "w"))
        json.dump({"command_guard": "bogus"}, open(w.data + "/config/manager.json", "w"))
    boot_case("api-noid", api_noid, grep="ignored")

    # 소켓 못 엶: API 소켓 bind 실패 → 1 로 끝 · 알림 소켓 bind 실패 · 실행 폴더 못 만듦
    boot_case("bind-api", lambda w: None, fault="bind:manager.sock:EADDRINUSE", grep="socket")
    boot_case("bind-notify", lambda w: None, fault="bind:notify.sock:EACCES", grep="notify")
    boot_case("mkdir-run", lambda w: None, fault="mkdir:run/frames:EACCES")
    # systemd 알림 소켓이 없는 자리 → 워치독 ping 실패 경고(자원 스레드)
    boot_case("sd-notify", lambda w: None, env={"NOTIFY_SOCKET": T + "/no-such-notify.sock"}, settle=3, grep="watchdog")
    # SIGHUP 은 무시한다고 적음
    boot_case("sighup", lambda w: None, after=lambda w: (w.p.send_signal(signal.SIGHUP), time.sleep(0.5)), grep="signal")


def pm_run_cases():
    # 틀린 꼴의 인자: 읽기·쓰기 조작마다 id·인자를 엉뚱한 꼴로 → 대부분 bad_request, 몇은 안에서 예외(internal)
    w = Ws("ops", workers=("wa", "wb"))
    w.add_worker("wa", io={"provides": {"ra": {"version": "1.0", "topics": {}}},
                           "uses": {"s": {"from": "rb", "many": True}}})
    w.add_worker("wb", io={"provides": {"rb": {"version": "1.0", "topics": {}}}})
    w.add_worker("wc", io={"provides": 5, "uses": [1], "include": {"a": 1}, "commands": 7})  # 꼴이 틀린 io.json
    json.dump({"connections": []}, open(w.data + "/config/connections.json", "w"))
    w.start(env={"WORKSPACE_CGROUP": T + "/no-such-cgroup"}, fault="rename:inputs/wa.json:EIO:2,open:workers/wb/io.json:ENOENT:2:1")
    say("pm ops up", w.up())
    say("pm get_io wb-gone", w.op({"op": "get_io", "id": "wb"})[:120])  # 있다고 본 뒤 열 때 없음(두 번째 열기)
    say("pm get_io wc-shape", w.op({"op": "get_io", "id": "wc"})[:120])
    reads = ["get", "get_config", "get_schema", "get_io", "get_logs", "list_presets", "get_preset", "get_status"]
    writes = ["set_config", "apply_config", "save_preset", "rename_preset", "delete_preset", "set_autostart", "start", "stop",
              "restart", "select_preset"]
    seen = {}
    for op in reads + writes:
        for args in ({"id": 5}, {"id": {"a": 1}}, {"id": "wa", "config": 5, "preset": 5, "name": 5, "if_version": "x",
                                                  "autostart": "x", "lines": "x", "since": {"a": 1}},
                     {"id": "wa", "config": [1], "preset": {"label": 5, "config": "x"}, "name": {"a": 1}, "if_version": [1],
                      "autostart": 5}):
            r = w.op(dict(args, op=op))
            code = "ok" if '"ok":true' in r else (r.split('"code":"')[1].split('"')[0] if '"code":"' in r else r[:30])
            seen.setdefault(op, set()).add(code)
    say("pm ops codes", {k: sorted(v) for k, v in seen.items()})
    # 워커 폴더 없는 io(get_io: io.json 없음)·사본 · wa 를 띄운다(cgroup 못 만듦 경고) → wb 의 역할을 지우면 wa 의 many 가 바뀜
    say("pm get_io wb-none", w.op({"op": "get_io", "id": "wb"})[:100])
    say("pm start wa", w.op({"op": "start", "id": "wa"})[:80])
    time.sleep(2)
    json.dump({"provides": {}}, open(w.root + "/workers/wb/io.json", "w"))
    time.sleep(7)  # 명령 표 다시 읽기(kCommandsRefreshS) → 연결 다시 풀기 → many 바뀐 워커 파일 다시 씀(두 번째 쓰기 실패)
    say("pm many", w.tail(4, "many") + w.tail(2, "write failed"), "cgroup", w.tail(1, "cgroup"), "faults=%d" % w.faults())
    say("pm ops stop rc=%s" % w.stop())

    # 보낼 수 없는 연결: 답을 보내다 EAGAIN → POLLOUT 때 나머지 · 끝낼 때까지 못 보냄 → 끝내며 닫음
    w = Ws("send")
    w.start(fault="send:socket:EAGAIN:3:2")
    w.up()
    say("pm send eagain", w.op({"op": "list"})[:60], "faults=%d" % w.faults())
    w.stop()
    w = Ws("send2")
    w.start(fault="send:socket:EAGAIN:3:0")
    w.up(5)
    out = []
    t = threading.Thread(target=lambda: out.append(w.op({"op": "list"}, timeout=6)))
    t.start()
    time.sleep(1.5)
    say("pm send stuck stop rc=%s" % w.stop(), "faults=%d" % w.faults())
    t.join(8)

    # 저장 실패·멈춤: peers.json 쓰기 실패 · desired.json 쓰기 실패 · 저장 스레드가 멈춤(디스크) → 기다리던 요청 실패
    w = Ws("store")
    w.start(fault="rename:peers.json:EIO,rename:desired.json:EIO")
    w.up()
    say("pm store autostart", w.op({"op": "set_autostart", "id": "wa", "autostart": True})[:80])
    time.sleep(1)
    say("pm store", w.tail(3, "failed"), "rc=%s" % w.stop())
    w = Ws("stall")
    w.start(fault="fsync:*:SLEEP4500:3:1")
    w.up(12)
    say("pm stall", w.op({"op": "set_autostart", "id": "wa", "autostart": True}, timeout=10)[:80])
    time.sleep(1)
    say("pm stall log", w.tail(2, "stalled"), "rc=%s" % w.stop())
    # 띄울 때 입력 파일을 못 씀 → spawn failed(on_failure·emit)
    w = Ws("spawnfail")
    w.start(fault="rename:inputs/wa.json:EIO")
    w.up()
    say("pm spawn fail", w.op({"op": "start", "id": "wa"})[:80])
    time.sleep(1.5)
    say("pm spawn fail log", w.tail(1, "spawn failed"), "rc=%s" % w.stop())
    # 주 루프가 멈춤(파일 읽기가 4 s 걸림) → 자원 스레드가 'thread stalled' 로 끝(4)
    w = Ws("loopstall")
    w.add_worker("wa", io={"provides": {}})
    w.start(fault="open:workers/wa/io.json:SLEEP4500:2:1")  # 시작 때(1번째)는 두고, 10 s 뒤 다시 읽을 때
    w.up()
    try:
        w.p.wait(25)
    except subprocess.TimeoutExpired:
        pass
    say("pm loop stall rc=%s" % w.stop(), w.tail(1, "stalled"))
    # 프로세스가 통째로 멈췄다 풀림(SIGSTOP 4 s) → 자원 스레드가 'process stalled' 로 끝(4)
    w = Ws("sigstop")
    w.start()
    w.up()
    w.p.send_signal(signal.SIGSTOP)
    time.sleep(4)
    w.p.send_signal(signal.SIGCONT)
    try:
        w.p.wait(8)
    except subprocess.TimeoutExpired:
        pass
    say("pm sigstop rc=%s" % w.stop(), w.tail(1, "stalled"))
    # 알림(notify) 소켓에 이상한 글 → 처리 실패를 적고 계속
    w = Ws("notify")
    w.start()
    w.up()
    s = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
    for msg in (b"READY=1", b"WATCHDOG_USEC=abc\nSTATUS=x", b"\x00\xff=1", b"EXTEND_TIMEOUT_USEC=-5", b"=\n=\n"):
        try:
            s.sendto(msg, w.run + "/notify.sock")
        except OSError as e:
            say("pm notify send", e)
    time.sleep(1)
    say("pm notify", w.tail(2, "notify"), "rc=%s" % w.stop())


# ---------------------------------------------------------------- 게이트웨이
import urllib.request, urllib.error

FAKEBIN = T + "/fakebin"


def fake_tools():
    """PATH 앞에 둘 가짜 journalctl·git·ps(게이트웨이 읽기가 부르는 바깥 도구). 표식 파일로 꼴을 바꾼다"""
    os.makedirs(FAKEBIN, exist_ok=True)
    tools = {
        "journalctl": "#!/bin/bash\necho 'Dec 23 10:00:00 host gateway[1]: line one'\necho 'Dec 23 10:00:01 host gateway[1]: line two'\n",
        # git: 표식 git-hang 이 있으면 출력을 닫고 오래 잠(시간 초과 → 죽임 → 상태 풀기)
        "git": "#!/bin/bash\nif [ -e %s/git-hang ]; then exec >&- 2>&-; sleep 8; fi\necho '  abc1234  '\n" % T,
        "ps": "#!/bin/bash\necho 'PID PGID STAT %CPU RSS ELAPSED COMMAND'\necho 'x y z w v u'\n",  # 수가 아닌 칸 → parse_ps 실패
    }
    for n, body in tools.items():
        open(FAKEBIN + "/" + n, "w").write(body)
        os.chmod(FAKEBIN + "/" + n, 0o755)


def http(port, method, path, body=None, timeout=8, raw=False):
    u = "http://127.0.0.1:%d%s" % (port, path)
    b = json.dumps(body).encode() if body is not None and not isinstance(body, bytes) else body
    try:
        with urllib.request.urlopen(urllib.request.Request(u, data=b, method=method, headers={"Content-Type": "application/json"}),
                                    timeout=timeout) as r:
            return "%d %s" % (r.status, r.read(160).decode("utf-8", "replace"))
    except urllib.error.HTTPError as e:
        return "%d %s" % (e.code, e.read()[:160].decode("utf-8", "replace"))
    except Exception as e:
        return "ERR %s" % e


class Gw:
    port_next = 18610

    def __init__(self, ws, tag, env=None, fault=None, args=(), tname=None, cwd=None):
        Gw.port_next += 1
        self.port, self.ws, self.tag = Gw.port_next, ws, tag
        self.arm = ws.dir + "/arm-" + tag
        self.log = ws.dir + "/gw-" + tag + ".out"
        e = dict(os.environ, WORKSPACE_ROOT=ws.root, WORKSPACE_DATA=ws.data, WORKSPACE_REST_PORT=str(self.port),
                 WORKSPACE_REST_BIND="127.0.0.1", WORKSPACE_MEDIA_AUTH_PORT="0", WORKSPACE_LOG_LEVEL="DEBUG",
                 PATH=FAKEBIN + ":" + os.environ.get("PATH", "/usr/bin:/bin"))
        for k in list(e):
            if k.startswith("WORKSPACE_") and k not in ("WORKSPACE_ROOT", "WORKSPACE_DATA", "WORKSPACE_REST_PORT", "WORKSPACE_REST_BIND",
                                                        "WORKSPACE_MEDIA_AUTH_PORT", "WORKSPACE_LOG_LEVEL"):
                e.pop(k)
        if fault:
            e.update(LD_PRELOAD=FS, DWMAP_FAULT_SYS=fault, DWMAP_FAULT_EXE="gateway", DWMAP_FAULT_ARM=self.arm,
                     DWMAP_FAULT_LOG=ws.dir + "/gwfault-" + tag + ".log")
            if tname:
                e["DWMAP_FAULT_TNAME"] = tname
        e.update(env or {})
        self.p = subprocess.Popen([GW] + list(args), env=e, stdout=open(self.log, "w"), stderr=subprocess.STDOUT, cwd=cwd)

    def up(self, timeout=10):
        return wait_for(lambda: self.p.poll() is not None or http(self.port, "GET", "/health", timeout=1).startswith("200"),
                        timeout) and self.p.poll() is None

    def get(self, path, **kw):
        return http(self.port, "GET", path, **kw)

    def armed(self, fn):
        open(self.arm, "w").close()
        try:
            return fn()
        finally:
            os.remove(self.arm)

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
        try:
            lines = open(self.log, errors="replace").read().splitlines()
        except OSError:
            return []
        if grep:
            lines = [x for x in lines if grep in x]
        return [x[-150:] for x in lines[-n:]]

    def faults(self):
        try:
            return len(open(self.ws.dir + "/gwfault-" + self.tag + ".log").read().splitlines())
        except OSError:
            return 0


def gw_ws(tag):
    w = Ws(tag)
    os.makedirs(w.root + "/install/config")
    shutil.copy("/src/install/config/workspace-settings.json", w.root + "/install/config/")
    w.start()
    w.up()
    return w


def gw_boot_cases():
    w = gw_ws("gwboot")
    # 인자 꼴 틀림 → 2
    g = Gw(w, "arg", args=["--connect-timeout", "abc"])
    g.p.wait(10)
    say("gw bad arg rc=%s" % g.p.returncode, g.tail("invalid float", 1))
    # TCP 포트를 이미 누가 씀 → 시작 실패
    busy = socket.socket()
    busy.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    busy.bind(("127.0.0.1", Gw.port_next + 1))
    busy.listen(1)
    g = Gw(w, "port")
    try:
        g.p.wait(10)
    except subprocess.TimeoutExpired:
        pass
    say("gw port busy rc=%s" % g.stop(), g.tail("bind", 1))
    busy.close()
    # 유닉스 소켓 자리(폴더가 없음) → bind 실패
    g = Gw(w, "unix", env={"WORKSPACE_GATEWAY_SOCKET": T + "/no-such-dir/gw.sock"})
    try:
        g.p.wait(10)
    except subprocess.TimeoutExpired:
        pass
    say("gw unix bind rc=%s" % g.stop(), g.tail("bind", 1))
    # 상대 경로 루트(현재 폴더 기준으로 풀기)
    g = Gw(w, "relroot", env={"WORKSPACE_ROOT": "ws"}, cwd=w.dir)
    say("gw relative root up=%s" % bool(g.up()), "rc=%s" % g.stop())
    w.stop()


def gw_read_cases():
    fake_tools()
    w = gw_ws("gwread")
    # 설정 정의를 아직 안 둔 루트(첫 판) — 정의 못 읽음
    os.rename(w.root + "/install/config/workspace-settings.json", w.root + "/install/config/ws-settings.off")
    open(w.data + "/config/profile.json", "w").write("{broken")
    g = Gw(w, "read")
    say("gw read up", bool(g.up()))
    say("gw settings no def", g.get("/workspace/settings")[:110])
    os.rename(w.root + "/install/config/ws-settings.off", w.root + "/install/config/workspace-settings.json")
    open(w.data + "/config/workspace.env", "w").write("WORKSPACE_UI_TITLE=x\n")
    os.chmod(w.data + "/config/workspace.env", 0)
    say("gw settings env eacces GET", g.get("/workspace/settings")[:110])
    say("gw settings env eacces PUT", http(g.port, "PUT", "/workspace/settings", {"WORKSPACE_UI_TITLE": "y"})[:110])
    os.chmod(w.data + "/config/workspace.env", 0o600)
    say("gw logs service", g.get("/logs/service?lines=5")[:100])
    say("gw power modes", g.get("/system/power_modes")[:100])
    say("gw workspace (profile broken, git ok)", g.get("/system/workspace")[:140])
    open(w.data + "/config/profile.json", "w").write("[1]")
    say("gw workspace (profile not object)", g.get("/system/workspace")[:120])
    say("gw remote workspace-less processes", g.get("/api/remote/processes")[:120], g.get("/system/processes")[:100])
    open(T + "/git-hang", "w").close()
    os.remove(w.data + "/config/profile.json")
    say("gw workspace (git hangs)", g.get("/system/workspace", timeout=20)[:100])
    os.remove(T + "/git-hang")
    # 화면 묶음(panel.json) 못 읽음
    os.makedirs(w.root + "/workers/wa/panel", exist_ok=True)
    open(w.root + "/workers/wa/panel/panel.json", "w").write("{}")
    os.chmod(w.root + "/workers/wa/panel/panel.json", 0)
    say("gw panels", g.get("/api/panels")[:120], g.tail("panel", 1))
    # 만든 묶음 파일을 못 엶 → 내려받기 500
    os.makedirs(w.data + "/dist", exist_ok=True)
    open(w.data + "/dist/p11.tar.gz", "w").write("x")
    os.chmod(w.data + "/dist/p11.tar.gz", 0)
    say("gw download", g.get("/system/product-build/download")[:100])
    # 운영자 매니저가 사라짐 → 다음 목록 배우기 실패(DEBUG)
    w.stop()
    time.sleep(1)
    say("gw manager gone", g.get("/workers")[:80])
    time.sleep(3)
    say("gw relearn", g.tail("list failed", 1), "rc=%s" % g.stop())


def gw_fault_cases():
    fake_tools()
    w = gw_ws("gwfault")
    os.makedirs(w.root + "/dev", exist_ok=True)
    # 가짜 제품 빌드 스크립트: --profiles 는 JSON, --check 는 JSON 아님, 빌드는 이상한 꼴의 단계·오류를 내고 실패
    open(w.root + "/dev/build_product.py", "w").write(
        "import json, sys\nif '--profiles' in sys.argv: print(json.dumps([{'name': 'p11'}])); sys.exit(0)\n"
        "if '--check' in sys.argv: print('boom: not json'); sys.exit(1)\n"
        "print(json.dumps({'step': 5, 'error': 7}), flush=True); print(json.dumps({'step': {'id': 's'}, 'error': [1]}), flush=True)\n"
        "sys.exit(3)\n")
    g = Gw(w, "f", fault=",".join([
        "getrandom:*:EIO:1:1",                       # 요청 id 만들기 실패 → 요청 실패(500)
        "posix_spawnp:python3:ENOENT:1:3",           # 제품 빌드 도구를 못 띄움(목록·점검·시작)
        "posix_spawnp:bash:ENOENT:1:1",              # nginx 적용 스크립트를 못 띄움
        "open:records/gateway:EACCES:1:1",           # 명령 기록 파일 못 엶
        "write:records/gateway:ENOSPC:1:1",          # 명령 기록 쓰기 실패
        "mkdir:/dist:EACCES:1:1",                    # 제품 빌드 출력 폴더 못 만듦
    ]))
    say("gw fault up", bool(g.up()))
    say("gw getrandom", g.armed(lambda: g.get("/health")), g.tail("request failed", 1))
    say("gw build status (spawn fail)", g.armed(lambda: g.get("/system/product-build"))[:100])
    say("gw build check (spawn fail)", g.armed(lambda: g.get("/system/product-build/check?profile=p11"))[:100])
    say("gw build start (mkdir fail)", g.armed(lambda: http(g.port, "POST", "/system/product-build", {"profile": "p11"}))[:100])
    say("gw build start (spawn fail)", g.armed(lambda: http(g.port, "POST", "/system/product-build", {"profile": "p11"}))[:100])
    say("gw build check (not json)", g.get("/system/product-build/check?profile=p11")[:120])
    say("gw build start (real, bad shapes)", http(g.port, "POST", "/system/product-build", {"profile": "p11"})[:100])
    time.sleep(2)
    say("gw build status (after)", g.get("/system/product-build")[:160])
    say("gw nginx apply", g.armed(lambda: http(g.port, "PUT", "/workspace/settings", {"WORKSPACE_HTTPS": "on"}))[:120])
    say("gw cmd log open", g.armed(lambda: http(g.port, "POST", "/workers/wa/stop", {})[:80]))
    say("gw cmd log write", g.armed(lambda: http(g.port, "POST", "/workers/wa/stop", {})[:80]))
    say("gw log level", http(g.port, "PUT", "/workspace/settings", {"WORKSPACE_LOG_LEVEL": "WARNING"})[:140])
    say("gw fault", "faults=%d" % g.faults(), g.tail("command log", 2), "rc=%s" % g.stop())

    # 매니저 연결 고장: 보내기 EAGAIN(기다렸다 이어 보냄) · 보내기 EPIPE · 받기 ECONNRESET
    for tag, rule in (("eagain", "send:socket:EAGAIN:1:1"), ("epipe", "send:socket:EPIPE:1:1"),
                      ("reset", "recv:socket:ECONNRESET:1:1")):
        g = Gw(w, "m-" + tag, fault=rule, env={"WORKSPACE_GATEWAY_CACHE": "0"})
        g.up()
        say("gw manager", tag, g.armed(lambda: g.get("/workers"))[:90], "faults=%d" % g.faults(), "rc=%s" % g.stop())

    # 워커 명령 소켓: 받은 요청을 안 읽고 닫음 → 게이트웨이 받기가 ECONNRESET(유닉스 소켓: 안 읽은 자료가 남은 채 닫힘)
    os.makedirs(w.data + "/run/cmd", exist_ok=True)
    cs = socket.socket(socket.AF_UNIX)
    cs.bind(w.data + "/run/cmd/wa.sock")
    cs.listen(4)

    def rst_server():
        try:
            c, _ = cs.accept()
            time.sleep(0.5)
            c.close()
        except OSError:
            pass
    threading.Thread(target=rst_server, daemon=True).start()
    g = Gw(w, "wcmd")
    g.up()
    say("gw worker command reset", http(g.port, "POST", "/workers/wa/command", {"cmd": "nothing"})[:120])
    # 스트림 상류: 받기 ECONNRESET(상류 스레드에서만) → 다시 붙음 → 줄 끝 없는 큰 자료(줄 너무 김)
    os.makedirs(w.data + "/run/stream", exist_ok=True)
    ss = socket.socket(socket.AF_UNIX)
    ss.bind(w.data + "/run/stream/wa.sock")
    ss.listen(4)

    def stream_server():
        try:
            for k in range(2):
                c, _ = ss.accept()
                c.sendall(b'{"seq":1,"kf":true,"topics":{"a":1}}\n')
                if k == 1:
                    try:
                        c.sendall(b"x" * (4 << 20))
                    except OSError:
                        pass
                time.sleep(2)
                c.close()
        except OSError:
            pass
    threading.Thread(target=stream_server, daemon=True).start()
    g.stop()
    g = Gw(w, "stream", fault="recv:socket:ECONNRESET:2:1", tname="gw.up.")
    g.up()

    def sse():
        try:
            with urllib.request.urlopen("http://127.0.0.1:%d/workers/wa/stream" % g.port, timeout=8) as r:
                end = time.time() + 7
                while time.time() < end:
                    if not r.read(64):
                        break
        except Exception:
            pass
    open(g.arm, "w").close()
    sse()
    os.remove(g.arm)
    say("gw stream", g.tail("stream wa", 3), "faults=%d" % g.faults(), "rc=%s" % g.stop())
    cs.close()
    ss.close()

    # 로그인 켬: 사용자 파일 못 읽음 · 빈 사용자 파일 + 영상 판정(없는 계정 → 비밀번호 시간 태우기)
    open(w.data + "/config/users.json", "w").write("{}")
    os.chmod(w.data + "/config/users.json", 0)
    g = Gw(w, "auth-eacces", env={"WORKSPACE_AUTH": "on"})
    g.up()
    say("gw auth users eacces", g.get("/workers")[:90], g.tail("users", 1), "rc=%s" % g.stop())
    os.chmod(w.data + "/config/users.json", 0o600)
    mport = Gw.port_next + 50
    g = Gw(w, "auth-media", env={"WORKSPACE_AUTH": "on", "WORKSPACE_MEDIA_AUTH_PORT": str(mport)})
    g.up()
    time.sleep(0.5)
    say("gw media auth", http(mport, "POST", "/", {"user": "nouser11", "password": "pw-not-real", "ip": "127.0.0.1",
                                                    "action": "read", "path": "wa", "protocol": "webrtc", "id": None,
                                                    "query": ""})[:80], "rc=%s" % g.stop())
    w.stop()


def main():
    pm_boot_cases()
    pm_run_cases()
    gw_boot_cases()
    gw_read_cases()
    gw_fault_cases()
    say("done")


if __name__ == "__main__":
    try:
        main()
    finally:
        shutil.rmtree(T, ignore_errors=True)
