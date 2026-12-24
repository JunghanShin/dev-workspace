"""게이트웨이 수락 시험(HTTP 블랙박스, 표준 라이브러리만, Linux). C++ 게이트웨이(docs/gateway.md)의 바깥 동작을 본다.

    cd rest && REST_BIN=<게이트웨이 실행 파일> python3 -m unittest test_rest_accept -v

가짜 Manager 소켓·가짜 워커(명령·스트림 소켓)·임시 워크스페이스/데이터 폴더를 만들고, 서버를 같은 인자·환경 변수로 띄운다.
정답이 복잡한 읽기는 기준 코드와 비교한다: 워크스페이스 정보는 reference_profile.py(옛 Python REST의 것, 시험 기준으로만 남김),
지난 지표는 logger의 workspace_history, 로그 끝부분은 아래 tail(). REST_BIN이 없으면 전부 건너뛴다(0.54부터 Python REST 없음).
"""
import datetime
import http.client
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
REST_BIN = os.environ.get("REST_BIN")
if not REST_BIN:
    raise unittest.SkipTest("REST_BIN(C++ 게이트웨이 실행 파일)이 있어야 함")
START_TIMEOUT = float(os.environ.get("REST_START_TIMEOUT", "20"))
COMMAND_TIMEOUT = 0.5

T = {}  # 모듈 전체가 쓰는 임시 폴더·가짜들(setUpModule)


# ---- 도우미 -----------------------------------------------------------------------------------

def wait_for(cond, timeout=5.0, step=0.02):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(step)
    return cond()


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def write(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    mode = "wb" if isinstance(data, bytes) else "w"
    with open(path, mode, **({} if mode == "wb" else {"encoding": "utf-8", "newline": ""})) as f:
        f.write(data)


CRLF = bytes([13, 10])
CRLF2 = CRLF + CRLF


def raw_request(port, data, timeout=5.0):
    """원시 요청 → (상태 코드, 본문). 응답이 끝날 때(연결 닫힘·Content-Length)까지 읽는다"""
    s = socket.create_connection(("127.0.0.1", port), timeout)
    try:
        s.sendall(data)
        buf = b""
        while True:
            if CRLF2 in buf:
                head, body = buf.split(CRLF2, 1)
                for line in head.split(CRLF)[1:]:
                    k, _, v = line.partition(b":")
                    if k.strip().lower() == b"content-length" and len(body) >= int(v):
                        return int(head.split()[1]), body[:int(v)]
            chunk = s.recv(65536)
            if not chunk:
                break
            buf += chunk
        head, body = buf.split(CRLF2, 1)
        return int(head.split()[1]), body
    finally:
        s.close()


class UnixServer:
    """Unix 소켓 서버(연결마다 스레드). handle(conn)은 하위 클래스가 정한다."""

    def __init__(self, path):
        self.path = path
        if os.path.exists(path):
            os.unlink(path)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        self.srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.srv.bind(path)
        self.srv.listen(16)
        self.srv.settimeout(0.1)
        self.stop = False
        self.t = threading.Thread(target=self._accept, daemon=True)
        self.t.start()

    def _accept(self):
        while not self.stop:
            try:
                c, _ = self.srv.accept()
            except (socket.timeout, OSError):
                continue
            threading.Thread(target=self._wrap, args=(c,), daemon=True).start()

    def _wrap(self, c):
        try:
            self.handle(c)
        except OSError:
            pass
        finally:
            try:
                c.close()
            except OSError:
                pass

    @staticmethod
    def read_line(c, timeout=2.0):
        c.settimeout(timeout)
        buf = b""
        while b"\n" not in buf:
            chunk = c.recv(4096)
            if not chunk:
                break
            buf += chunk
        return buf.split(b"\n", 1)[0]

    def close(self):
        self.stop = True
        self.t.join()
        self.srv.close()
        try:
            os.unlink(self.path)
        except OSError:
            pass


WORKERS = {
    "w1": {},                                     # 명령 소켓: 기본 위치
    "w2": None,                                   # 명령 소켓: 설정 command_socket(setUpModule에서 채움)
    "w3": {},                                     # 명령 소켓 없음(꺼진 워커)
    "s1": {}, "s2": {}, "s3": {}, "q1": {}, "q2": {}, "slowr": {},  # 스트림 워커
    "x1": {}, "x2": {},                           # 묶은 스트림(/streams)
}


class FakeManager(UnixServer):
    """Manager API 자리: 요청 한 줄 → 응답 한 줄. mode로 고장을 흉내 낸다."""

    def __init__(self, path):
        self.requests = []
        self.subs = 0      # 구독 시도(C++ 게이트웨이의 캐시 gw.mgr). 이 가짜는 구독을 모른다고 답해 캐시가 쓰이지 않는다
        self.mode = None   # None | "slow" | "garbage" | "close" | "huge" | "partial"(반 줄 보내고 매달림)
        self.mission = False  # 명령 입구 매니저 "mm"이 있다고 답함(managers/mission/design.md 2장)
        super().__init__(path)

    def handle(self, c):
        line = self.read_line(c)
        req = json.loads(line)
        if req.get("op") == "subscribe":  # requests에 넣지 않음(요청 모양 시험이 1초마다 오는 재시도와 섞이지 않게)
            self.subs += 1
            c.sendall(b'{"ok": false, "error": {"code": "bad_request", "message": "unknown op subscribe"}}\n')
            return
        self.requests.append(req)
        mode = self.mode
        if mode == "slow":
            time.sleep(3.0)
        if mode == "close":
            return
        if mode == "partial":  # 일부 응답 뒤 매달림(기준 Q7): 줄 끝 없이 반만 보내고 멈춤
            c.sendall(b'{"ok": true, "data": {"wor')
            time.sleep(3.0)
            return
        if mode == "garbage":
            c.sendall(b"this is not json\n")
            return
        if mode == "huge":
            c.sendall(json.dumps({"ok": True, "data": {"x": "a" * 70000}}).encode() + b"\n")
            return
        c.sendall(json.dumps(self.reply(req), ensure_ascii=False).encode("utf-8") + b"\n")

    def reply(self, req):
        op, wid = req.get("op"), req.get("id")
        if op == "ping":
            return {"ok": True, "data": {"pong": True}}
        if op == "system":
            return {"ok": True, "data": {"uptime": 12.5, "이름": "보드"}}
        if op == "list":
            if self.mission:  # 진짜 process-manager처럼 상태 목록(kind 칸)
                return {"ok": True, "data": [{"id": w, "kind": "worker"} for w in sorted(WORKERS)] + [{"id": "mm", "kind": "manager"}]}
            return {"ok": True, "data": {"workers": sorted(WORKERS)}}
        if self.mission and wid == "mm" and op == "get_io":
            return {"ok": True, "data": {"id": "mm", "provides": {"mission": {"commands": {"mission.send": {"operate": True}}}}}}
        if self.mission and wid == "mm" and op == "get_config":
            return {"ok": True, "data": {"config": {}, "preset": "default"}}
        if isinstance(wid, str) and wid.startswith("e_"):
            code = wid[2:]
            return {"ok": False, "error": {"code": code, "message": "fake %s" % code, "fields": {"a": "b"}}}
        if op == "get" and wid == "nodata":
            return {"ok": True}
        if op in ("get", "get_config", "get_schema", "get_io") and wid not in WORKERS:
            return {"ok": False, "error": {"code": "not_found", "message": "unknown worker %s" % wid}}
        if op == "get_config":
            return {"ok": True, "data": {"config": WORKERS[wid] or {}, "preset": "default"}}
        if op == "get_io" and wid == "w2":  # 명령 종류(docs/command-path.md 3장)
            return {"ok": True, "data": {"id": "w2", "common": {"commands": {"get_status": {}}},
                                         "self": {"commands": {"diag.dump": {}, "stream.start": {"operate": True},
                                                                   "slow": {"read": True, "timeout_s": 2}}}, "includes": {},
                                         "provides": {"example": {"commands": {"source.set_rate": {},
                                                                               "source.get": {"read": True},
                                                                               "source.reset": {"confirm": "카운터를 0으로?"}}}},
                                         "uses": {}}}
        return {"ok": True, "data": {"echo": req}}


class FakeCommandWorker(UnixServer):
    """워커 명령 소켓 자리"""

    def __init__(self, path, name):
        self.name = name
        self.requests = []
        self.traces = []  # 게이트웨이가 붙인 추적용 요청 ID(trace_id, O2) — requests 모양 시험과 섞이지 않게 따로
        super().__init__(path)

    def handle(self, c):
        req = json.loads(self.read_line(c))
        self.traces.append(req.pop("trace_id", None))
        self.requests.append(req)
        cmd = req.get("cmd")
        if cmd == "slow":
            time.sleep(COMMAND_TIMEOUT * 3)
            reply = {"ok": True, "data": {"late": True}}
        elif cmd == "close":
            return
        elif cmd == "partial":  # 일부 응답 뒤 매달림(Q7)
            c.sendall(b'{"ok": true, "da')
            time.sleep(COMMAND_TIMEOUT * 3)
            return
        elif cmd == "garbage":
            c.sendall(b"nope\n")
            return
        elif cmd == "nodata":
            reply = {"ok": True}
        elif cmd.startswith("err_"):
            reply = {"ok": False, "error": {"code": cmd[4:], "message": "worker says no"}}
        else:
            reply = {"ok": True, "data": {"worker": self.name, "cmd": cmd, "args": req.get("args")}}
        c.sendall(json.dumps(reply).encode() + b"\n")


class FakeStreamWorker:
    """워커 스트림 소켓 자리: 붙은 구독자에게 기준 상태를 먼저, send()로 변경분."""

    def __init__(self, path):
        self.path = path
        if os.path.exists(path):
            os.unlink(path)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        self.conns = []
        self.seq = 0
        self.state = {"device": {"mode": "RUN", "roll": 0}}
        self.events = [{"seq": 1, "text": "device found"}]
        self.lock = threading.Lock()
        self.srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.srv.bind(path)
        self.srv.listen(8)
        self.srv.settimeout(0.1)
        self.stop = False
        self.accepted = 0
        self.t = threading.Thread(target=self._accept, daemon=True)
        self.t.start()

    def _line(self, msg):
        self.seq += 1
        msg["seq"] = self.seq
        msg["t"] = round(time.time(), 3)
        return (json.dumps(msg, ensure_ascii=False) + "\n").encode()

    def _accept(self):
        while not self.stop:
            try:
                c, _ = self.srv.accept()
            except (socket.timeout, OSError):
                continue
            with self.lock:
                self.accepted += 1
                c.sendall(self._line({"kf": True, "topics": dict(self.state), "events": list(self.events),
                                      "events_next": len(self.events) + 1}))
                self.conns.append(c)

    def send(self, topics=None, events=None):
        with self.lock:
            msg = {"kf": False, "topics": topics or {}}
            if topics:
                self.state.update(topics)
            if events:
                self.events.extend(events)
                msg["events"] = events
                msg["events_next"] = self.events[-1]["seq"] + 1
            data = self._line(msg)
            for c in list(self.conns):
                try:
                    c.settimeout(2.0)
                    c.sendall(data)
                except OSError:
                    self.conns.remove(c)

    def alive(self):
        """아직 열린(구독자가 닫지 않은) 연결 수"""
        n = 0
        with self.lock:
            for c in list(self.conns):
                try:
                    if c.recv(1, socket.MSG_DONTWAIT | socket.MSG_PEEK) == b"":
                        continue
                except BlockingIOError:
                    pass
                except OSError:
                    continue
                n += 1
        return n

    def close(self):
        self.stop = True
        self.t.join()
        with self.lock:
            for c in self.conns:
                c.close()
            self.conns = []
        self.srv.close()
        os.unlink(self.path)


class Server:
    """게이트웨이 프로세스(REST_BIN)"""

    def __init__(self, env=None, args=None, name="rest", unix_only=None, dev=True):
        self.unix_only = unix_only  # TCP 없이 Unix 소켓만 여는 서버면 그 경로(뜬 것을 소켓 파일로 봄)
        self.port = int((env or {}).get("WORKSPACE_REST_PORT") or free_port())
        e = dict(os.environ)
        e.update({
            "WORKSPACE_DATA": T["data"], "WORKSPACE_ROOT": T["root"], "WORKSPACE_REST_BIND": "127.0.0.1",
            "WORKSPACE_REST_PORT": str(self.port), "WORKSPACE_REST_COMMAND_TIMEOUT": str(COMMAND_TIMEOUT),
            "WORKSPACE_LOG_LEVEL": "WARNING", "WORKSPACE_UI_TITLE": "Test WS", "PYTHONPATH": HERE,
            "WORKSPACE_MEDIA_AUTH_PORT": "0",  # 영상 로그인 판정 포트(기본 8079)는 보는 시험만 연다(docs/media-auth.md)
        })
        for k in ("WORKSPACE_REST_TOKEN", "WORKSPACE_UI", "WORKSPACE_PRODUCT", "WORKSPACE_UI_DIR",
                  "WORKSPACE_MANAGER_SOCKET", "WORKSPACE_GATEWAY_SOCKET", "WORKSPACE_GATEWAY_THREADS", "WORKSPACE_GATEWAY_TCP",
                  "WORKSPACE_AUTH", "WORKSPACE_GATEWAY_CACHE", "WORKSPACE_NGINX_DIR"):
            e.pop(k, None)
        # 모드는 시작할 때 정한다(docs/modes.md): 워크스페이스 기본 development. 운용 동작을 보는 시험은 dev=False
        if not dev:
            e.setdefault("WORKSPACE_ACCESS_MODE", "operation")
        e.update(env or {})
        cmd = [REST_BIN]
        self.log_path = os.path.join(T["tmp"], "%s-%d.log" % (name, self.port))
        self.log = open(self.log_path, "wb")
        self.proc = subprocess.Popen(cmd + list(args or []), cwd=HERE, env=e, stdout=self.log, stderr=self.log)
        if not wait_for(self._up, START_TIMEOUT, 0.05):
            self.stop()
            raise RuntimeError("server did not start: %s" % open(self.log_path, errors="replace").read()[-2000:])

    def _up(self):
        if self.proc.poll() is not None:
            raise RuntimeError("server exited %s: %s" % (self.proc.returncode, open(self.log_path, errors="replace").read()[-2000:]))
        if self.unix_only:
            return os.path.exists(self.unix_only)
        try:
            socket.create_connection(("127.0.0.1", self.port), 0.2).close()
            return True
        except OSError:
            return False

    def stop(self):
        if self.proc.poll() is None:
            self.proc.send_signal(signal.SIGTERM)
            try:
                self.proc.wait(10)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait()
        self.log.close()

    def request(self, method, path, body=None, headers=None, timeout=10.0, raw_body=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=timeout)
        try:
            data = raw_body if raw_body is not None else (None if body is None else json.dumps(body).encode())
            conn.request(method, path, body=data, headers=headers or {})
            r = conn.getresponse()
            return r.status, {k.lower(): v for k, v in r.getheaders()}, r.read()
        finally:
            conn.close()

    def json(self, method, path, body=None, headers=None, **kw):
        status, hdrs, data = self.request(method, path, body, headers, **kw)
        return status, (json.loads(data) if data else None), hdrs


class SSE:
    """SSE 클라이언트(원시 소켓). 길이 없는 응답과 chunked 둘 다 읽는다."""

    def __init__(self, port, path, rcvbuf=None, headers=None):
        self.s = socket.socket()
        if rcvbuf:
            self.s.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, rcvbuf)
        self.s.settimeout(5.0)
        self.s.connect(("127.0.0.1", port))
        extra = "".join("%s: %s\r\n" % kv for kv in (headers or {}).items())
        self.s.sendall(("GET %s HTTP/1.1\r\nHost: 127.0.0.1\r\nAccept: text/event-stream\r\n%s\r\n" % (path, extra)).encode())
        self.raw = b""
        self.body = b""
        self.eof = False
        while b"\r\n\r\n" not in self.raw:
            self._fill(5.0)
            if self.eof:
                raise OSError("closed before headers")
        head, self.raw = self.raw.split(b"\r\n\r\n", 1)
        lines = head.decode("latin-1").split("\r\n")
        self.status = int(lines[0].split()[1])
        self.headers = {}
        for line in lines[1:]:
            k, _, v = line.partition(":")
            self.headers[k.strip().lower()] = v.strip()
        self.chunked = self.headers.get("transfer-encoding", "").lower() == "chunked"
        self._decode()

    def _fill(self, timeout):
        self.s.settimeout(max(timeout, 0.01))
        try:
            data = self.s.recv(1 << 20)
        except socket.timeout:
            return
        except ConnectionResetError:
            data = b""
        if not data:
            self.eof = True
        self.raw += data

    def _decode(self):
        if not self.chunked:
            self.body += self.raw
            self.raw = b""
            return
        while True:
            if b"\r\n" not in self.raw:
                return
            size_line, rest = self.raw.split(b"\r\n", 1)
            size = int(size_line.split(b";")[0] or b"0", 16)
            if len(rest) < size + 2:
                return
            self.body += rest[:size]
            self.raw = rest[size + 2:]
            if size == 0:
                self.eof = True
                return

    def block(self, timeout=5.0):
        """다음 SSE 블록(빈 줄로 끝나는 줄들) 또는 None(시간 초과·끝)"""
        end = time.monotonic() + timeout
        while b"\n\n" not in self.body:
            left = end - time.monotonic()
            if left <= 0 or self.eof:
                return None
            self._fill(left)
            self._decode()
        blk, self.body = self.body.split(b"\n\n", 1)
        return blk.decode("utf-8")

    def msg(self, timeout=5.0):
        """다음 data 메시지(dict). ping·retry 블록은 건너뛴다. 없으면 None"""
        end = time.monotonic() + timeout
        while True:
            blk = self.block(max(0.0, end - time.monotonic()))
            if blk is None:
                return None
            if blk.startswith("data: "):
                return json.loads(blk[6:])

    def wait_msg(self, pred, timeout=5.0):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            m = self.msg(end - time.monotonic())
            if m is None:
                return None
            if pred(m):
                return m
        return None

    def close(self):
        self.s.close()


# ---- 임시 워크스페이스 ---------------------------------------------------------------------------

FAKE_BUILD = r'''import json, os, sys, time
a = sys.argv[1:]
if "--profiles" in a:
    print(json.dumps(["fail", "p1", "slow"]))
    sys.exit(0)
out = a[a.index("--out") + 1] if "--out" in a else "."
prof = a[0]
if "--check" in a:
    print("checking " + prof)
    print(json.dumps({"ok": prof != "bad", "profile": prof, "items": [{"key": "k", "label": "점검", "ok": True, "detail": "fine"}]}))
    sys.exit(0)
os.makedirs(out, exist_ok=True)
with open(os.path.join(out, "args.json"), "w") as f:
    json.dump(a, f)
print("##PROGRESS 10 준비", flush=True)
if prof == "slow":
    time.sleep(60)
    sys.exit(0)
if prof == "fail":
    print("##ERROR boom")
    sys.exit(3)
print("plain log line")
print("")
path = os.path.join(out, prof + "-bundle.tar.gz")
with open(path, "wb") as f:
    f.write(b"BUNDLE" * 1000)
pm = a[a.index("--power-mode") + 1] if "--power-mode" in a else None
print("##PROGRESS 100 끝")
print("##RESULT " + json.dumps({"file": os.path.basename(path), "power_mode": pm}))
'''


APP_JSON = '{\n  "password": "pw1",\n  "name": "x"\n}\n'


def iso_ago(minutes):
    return (datetime.datetime.now().astimezone() - datetime.timedelta(minutes=minutes)).isoformat(timespec="milliseconds")


def build_tree():
    tmp = tempfile.mkdtemp(prefix="ra")
    root, data = os.path.join(tmp, "ws"), os.path.join(tmp, "d")
    T.update(tmp=tmp, root=root, data=data)
    web = os.path.join(root, "ui", "web")
    write(os.path.join(web, "shell.html"), "<!doctype html><title>셸</title>\n")
    write(os.path.join(web, "kit.js"), "export const x = 1;\n")
    write(os.path.join(web, "shell.css"), "body{}\n")
    write(os.path.join(web, "data.json"), '{"a": 1}\n')
    write(os.path.join(web, "icon.svg"), "<svg/>\n")
    write(os.path.join(web, "img.png"), b"\x89PNG\r\n\x1a\nxxxx")
    write(os.path.join(web, "file.zzz"), b"\x00\x01")
    write(os.path.join(web, "sub", "page.html"), "<p>sub</p>")
    write(os.path.join(web, "panels", "board", "panel.json"), json.dumps({"title": "Board", "order": 1}))
    write(os.path.join(web, "panels", "board", "panel.js"), "// board\n")
    write(os.path.join(web, "panels", "logs", "panel.json"), json.dumps({"id": "ignored", "title": "Logs", "order": 5}))
    write(os.path.join(web, "panels", "bad", "panel.json"), "{not json")
    write(os.path.join(web, "panels", "nomanifest", "panel.js"), "//\n")
    wk = os.path.join(root, "workers")
    write(os.path.join(wk, "alpha", "workspace", "panel", "panel.json"), json.dumps({"title": "Alpha", "id": "alpha-panel", "order": 3, "worker_types": ["a"]}))
    write(os.path.join(wk, "alpha", "workspace", "panel", "panel.js"), "// alpha\n")
    write(os.path.join(wk, "beta", "workspace", "panel", "panel.json"), json.dumps({"title": "Beta"}))
    write(os.path.join(wk, "_template", "workspace", "panel", "panel.json"), json.dumps({"title": "T"}))
    write(os.path.join(wk, "dup", "workspace", "panel", "panel.json"), json.dumps({"id": "board", "title": "Dup"}))
    write(os.path.join(wk, "broken", "workspace", "panel", "panel.json"), "[1,")
    os.makedirs(os.path.join(wk, "nopanel"))
    os.makedirs(os.path.join(root, "logger"))
    shutil.copy(os.path.join(REPO, "logger", "workspace_history.py"), os.path.join(root, "logger"))
    write(os.path.join(root, "dev", "build_product.py"), FAKE_BUILD)

    # 워크스페이스 기본 설정 + 프로필 + 보드 설정
    cfgd = os.path.join(root, "install", "config")
    write(os.path.join(cfgd, "workspace.env"),
          "## 화면\n# 화면 제목\nWORKSPACE_UI_TITLE=Workspace\n\n# 포트\n# (기본 8080)\nWORKSPACE_REST_PORT=8080\n"
          "## 비밀\n# 토큰 예시\n# WORKSPACE_REST_TOKEN=abc\nAPI_KEY_X=defaultsecret\nPLAIN=1\n")
    write(os.path.join(cfgd, "app.json"), APP_JSON)
    write(os.path.join(cfgd, "same.conf"), "a=1\n")
    write(os.path.join(cfgd, "README.md"), "x")
    write(os.path.join(cfgd, "worker-types.json"), "{}")
    write(os.path.join(cfgd, ".hidden"), "x")
    prof = os.path.join(root, "install", "profiles", "p1")
    write(os.path.join(prof, "workspace.env"), "WORKSPACE_UI_TITLE=P1\nAPI_KEY_X=profsecret\n")
    write(os.path.join(prof, "app.json"), APP_JSON)
    write(os.path.join(prof, "extra.yaml"), "token: abc\r\nname: 이름\r\n  db_password = q\nnothing\n")
    write(os.path.join(prof, "product.json"), "{}")
    write(os.path.join(root, "install", "profiles", "p2", "app.json"), "{}")
    dcfg = os.path.join(data, "config")
    write(os.path.join(dcfg, "workspace.env"), "WORKSPACE_UI_TITLE=Board\nAPI_KEY_X=boardsecret\nEXTRA_ONLY=7\nMY_TOKEN=t\n")
    write(os.path.join(dcfg, "app.json"), APP_JSON)
    write(os.path.join(dcfg, "extra.yaml"), "token: abc\nname: 이름\n  db_password = changed\nnothing\n")
    write(os.path.join(dcfg, "same.conf"), "a=1\n")
    write(os.path.join(dcfg, "profile.json"), json.dumps({"name": "p1", "source": "install/profiles/p1"}))

    # 워커 로그
    lines = ["line %d 한글" % i for i in range(300)]
    write(os.path.join(data, "state", "logs", "w1.log"), ("\n".join(lines) + "\r\nCRLF end\n").encode() + b"bad \xff byte\n")
    # 기록: 파일 4개(명령은 마지막 3개에서만)
    rec = os.path.join(data, "records")
    def recl(t, typ, wid=None, metrics=None, **kw):
        d = {"t": t, "type": typ}
        if wid:
            d["id"] = wid
        if metrics is not None:
            d["metrics"] = metrics
        d.update(kw)
        return json.dumps(d, separators=(",", ":"), ensure_ascii=False)
    write(os.path.join(rec, "2026-01-01_aaaa.jsonl"), recl(iso_ago(5000), "command", op="old") + "\n")
    write(os.path.join(rec, "2026-01-02_bbbb.jsonl"), recl(iso_ago(3000), "command", op="b1") + "\n" +
          recl(iso_ago(52), "worker", "sysmon", {"cpu": 10, "mem": 1.5, "name": "x"}, resources={"cpu_pct": 3}, restart_count=1) + "\n")
    write(os.path.join(rec, "2026-01-03_cccc.jsonl"), "\n".join([
        recl(iso_ago(50), "worker", "sysmon", {"cpu": 20, "mem": 2.5, "flag": True}, resources={"cpu_pct": 5}, restart_count=2),
        recl(iso_ago(49), "worker", "other", {"cpu": 99}),
        recl(iso_ago(48), "system", "sysmon", {"cpu": 99}),
        "{broken json \"id\":\"sysmon\" \"type\":\"worker\"",
        recl(iso_ago(47), "command", op="c1"),
        recl(iso_ago(37), "worker", "sysmon", {"cpu": 30, "gpu": 1}),
        recl(iso_ago(35), "worker", "sysmon", {"cpu": 40, "gpu": 3, "도": 1}),
        recl(iso_ago(200), "worker", "sysmon", {"cpu": 1}),
    ]) + "\r\n")
    write(os.path.join(rec, "2026-01-04_dddd.jsonl"), "\n".join([
        recl(iso_ago(22), "worker", "sysmon", {"cpu": 50.25}),
        recl(iso_ago(7), "worker", "sysmon", {"cpu": 60, "mem": 3}, restart_count=3),
        recl(iso_ago(6), "command", op="d1", text="명령"),
        recl(iso_ago(5), "command", op="d2"),
    ]) + "\n")
    os.makedirs(os.path.join(data, "run", "cmd"), exist_ok=True)
    os.makedirs(os.path.join(data, "run", "stream"), exist_ok=True)


def setUpModule():
    build_tree()
    data = T["data"]
    T["mgr"] = FakeManager(os.path.join(data, "run", "manager-rest.sock"))
    custom = os.path.join(T["tmp"], "custom-w2.sock")
    WORKERS["w2"] = {"command_socket": custom}
    T["w1"] = FakeCommandWorker(os.path.join(data, "run", "cmd", "w1.sock"), "w1")
    T["w2"] = FakeCommandWorker(custom, "w2")
    T["srv"] = Server()


def tearDownModule():
    T["srv"].stop()
    for k in ("mgr", "w1", "w2"):
        T[k].close()
    shutil.rmtree(T["tmp"], ignore_errors=True)


def tail(path, n):
    """파일 끝 n줄(잘못된 UTF-8은 대체 문자, 줄 끝 CR 제거). 게이트웨이 로그 읽기의 기준"""
    try:
        with open(path, "rb") as f:
            data = f.read()
    except FileNotFoundError:
        return []
    return data.decode("utf-8", "replace").splitlines()[-n:]


def oracle(module):
    """기준 코드: profile(reference_profile.py), history(logger의 workspace_history)"""
    os.environ["WORKSPACE_ROOT"] = T["root"]
    if HERE not in sys.path:
        sys.path.insert(0, HERE)
    if module == "history":
        sys.path.insert(0, os.path.join(T["root"], "logger"))
        try:
            import workspace_history
        finally:
            sys.path.pop(0)
        return workspace_history
    import reference_profile
    return reference_profile


# ---- 신분 확인 도우미(C++ 게이트웨이 전용, docs/gateway.md 3장) ---------------------------------------

PASSWORDS = {"v1": "viewer-pass-1", "o1": "operator-pass-1", "m1": "maint-pass-1"}
ROLES = {"v1": "viewer", "o1": "operator", "m1": "maintainer"}
AUTH_USERS_TOKEN = {}  # 데이터 폴더 → m1의 토큰 "ci"(원문, 시험만 앎)


def slurp(path):
    with open(path, encoding="utf-8", errors="replace") as f:
        return f.read()


def gw_cli(data, *args, stdin=None):
    """게이트웨이 설정 명령(gateway user …/token …). 반복 수는 시험이 빨리 돌게 줄인다"""
    env = dict(os.environ, WORKSPACE_DATA=data, WORKSPACE_AUTH_ITERATIONS="1000")
    return subprocess.run([REST_BIN] + list(args), input=stdin, capture_output=True, text=True, env=env, timeout=60)


def add_user(data, name, role, password):
    r = gw_cli(data, "user", "add", name, role, stdin="%s\n%s\n" % (password, password))
    assert r.returncode == 0, r.stderr
    return r


def auth_data_dir():
    """임시 데이터 폴더 + 사용자 v1·o1·m1 + m1의 토큰 ci"""
    data = tempfile.mkdtemp(prefix="auth", dir=T["tmp"])
    for name, pw in PASSWORDS.items():
        add_user(data, name, ROLES[name], pw)
    r = gw_cli(data, "token", "add", "m1", "ci")
    assert r.returncode == 0, r.stderr
    AUTH_USERS_TOKEN[data] = r.stdout.strip()
    return data


def auth_env(data, **extra):
    env = {"WORKSPACE_DATA": data, "WORKSPACE_MANAGER_SOCKET": T["mgr"].path, "WORKSPACE_AUTH": "on"}
    env.update(extra)
    return env


def users_count(srv, token=None):
    """게이트웨이가 지금 들고 있는 사용자 수(/health?detail=1)"""
    hdrs = {"Authorization": "Bearer " + token} if token else None
    return srv.json("GET", "/health?detail=1", headers=hdrs)[1]["gateway"]["users"]["users"]


def log_lines(data):
    out = []
    d = os.path.join(data, "records", "gateway")
    for name in sorted(os.listdir(d)) if os.path.isdir(d) else []:
        with open(os.path.join(d, name), encoding="utf-8") as f:
            out += [json.loads(line) for line in f if line.strip()]
    return out


def log_text(data):
    d = os.path.join(data, "records", "gateway")
    text = ""
    for name in sorted(os.listdir(d)) if os.path.isdir(d) else []:
        with open(os.path.join(d, name), encoding="utf-8") as f:
            text += f.read()
    return text


class Session:
    """한 사용자(쿠키 세션 또는 토큰)로 요청"""

    def __init__(self, srv, token=None):
        self.srv, self.cookie, self.token = srv, None, token

    def headers(self, extra=None):
        h = dict(extra or {})
        if self.cookie:
            h["Cookie"] = "workspace_session=" + self.cookie
        if self.token:
            h["Authorization"] = "Bearer " + self.token
        return h

    def json(self, method, path, body=None, headers=None):
        return self.srv.json(method, path, body, headers=self.headers(headers))

    def login(self, name, password):
        st, hdrs, data = self.srv.request("POST", "/api/auth/login", {"name": name, "password": password})
        if st == 200:
            cookie = hdrs["set-cookie"]
            self.cookie = cookie.split(";", 1)[0].split("=", 1)[1]
        return st, (json.loads(data) if data else None), hdrs


class UnixHTTPConnection(http.client.HTTPConnection):
    def __init__(self, path, timeout=10):
        super().__init__("localhost", timeout=timeout)
        self.unix_path = path

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(self.unix_path)


def unix_json(path, method, target, body=None, headers=None):
    conn = UnixHTTPConnection(path)
    try:
        conn.request(method, target, body=None if body is None else json.dumps(body).encode(), headers=headers or {})
        r = conn.getresponse()
        data = r.read()
        return r.status, (json.loads(data) if data else None)
    finally:
        conn.close()


class SubManager(UnixServer):
    """구독을 아는 가짜 Manager(캐시 시험): 0.3 s마다 워커 전체 + system. stall이면 구독은 조용하고 요청은 3 s 늦음"""

    def __init__(self, path):
        self.workers = [{"id": "w2", "actual_state": "running", "metrics": {"도": 1.5}, "pid": 12},
                        {"id": "w1", "actual_state": "stopped", "metrics": {}, "pid": None}]
        self.system = {"clients": {"rest": "subscribed"}, "access_mode": "operation", "이름": "보드"}
        self.stall = False
        self.ops = []
        self.lock = threading.Lock()
        super().__init__(path)

    def count(self, op):
        with self.lock:
            return sum(1 for r in self.ops if r.get("op") == op)

    def handle(self, c):
        req = json.loads(self.read_line(c))
        op = req.get("op")
        with self.lock:
            self.ops.append(req)
        send = lambda obj: c.sendall(json.dumps(obj, ensure_ascii=False).encode("utf-8") + b"\n")
        if op == "subscribe":
            send({"ok": True, "data": {"subscribed": ["manager", "workers"]}})
            while not self.stop:
                if not self.stall:
                    for w in self.workers:
                        send({"event": "worker_status", "data": w})
                    send({"event": "manager_status", "data": self.system})
                time.sleep(0.3)
            return
        if self.stall:
            time.sleep(3.0)
        if op == "list":
            send({"ok": True, "data": self.workers})
        elif op == "get":
            hit = [w for w in self.workers if w["id"] == req.get("id")]
            send({"ok": True, "data": hit[0]} if hit else {"ok": False, "error": {"code": "not_found", "message": "unknown"}})
        elif op == "system":
            send({"ok": True, "data": self.system})
        elif op == "set_access_mode":
            send({"ok": True, "data": {"access_mode": req.get("mode")}})
        else:
            send({"ok": True, "data": {"pong": True}})


# ---- 시험 --------------------------------------------------------------------------------------

class ManagerRoutes(unittest.TestCase):
    """Manager op 번역: 경로·메서드·상태 코드·요청 모양"""

    def setUp(self):
        self.srv, self.mgr = T["srv"], T["mgr"]
        self.mgr.mode = None

    def call(self, method, path, body=None, **kw):
        n = len(self.mgr.requests)
        status, obj, hdrs = self.srv.json(method, path, body, **kw)
        req = self.mgr.requests[-1] if len(self.mgr.requests) > n else None
        return status, obj, req, hdrs

    def test_route_table(self):
        table = [
            ("GET", "/system", None, 200, {"op": "system"}),
            ("GET", "/workers", None, 200, {"op": "list"}),
            ("GET", "/workers/w1", None, 200, {"op": "get", "id": "w1"}),
            ("GET", "/workers/w1/config", None, 200, {"op": "get_config", "id": "w1"}),
            ("PUT", "/workers/w1/config", {"a": 1}, 202, {"op": "set_config", "id": "w1", "config": {"a": 1}}),
            ("POST", "/workers/w1/config/apply", {"b": 2}, 202, {"save": False, "op": "set_config", "id": "w1", "config": {"b": 2}}),
            ("POST", "/workers/w1/presets", {"name": "x"}, 202, {"op": "save_preset", "id": "w1", "preset": {"name": "x"}}),
            ("POST", "/workers/w1/presets/p-1_a/use", None, 202, {"op": "use_preset", "id": "w1", "name": "p-1_a"}),
            ("PUT", "/workers/w1/presets/p-1", {"name": "p2"}, 202, {"op": "rename_preset", "id": "w1", "name": "p-1", "preset": {"name": "p2"}}),
            ("DELETE", "/workers/w1/presets/p-1", None, 202, {"op": "delete_preset", "id": "w1", "name": "p-1"}),
            # 설정 창: 고른 프리셋에 저장 / 그 프리셋으로 적용만(파일은 그대로)
            ("PUT", "/workers/w1/presets/p-1/config", {"c": 3}, 202, {"op": "set_config", "id": "w1", "name": "p-1", "config": {"c": 3}}),
            ("POST", "/workers/w1/presets/p-1/apply", {"d": 4}, 202, {"save": False, "op": "set_config", "id": "w1", "name": "p-1", "config": {"d": 4}}),
            ("GET", "/integration", None, 200, {"op": "get_integration"}),
            ("GET", "/workers/w1/schema", None, 200, {"op": "get_schema", "id": "w1"}),
            ("GET", "/workers/w1/io", None, 200, {"op": "get_io", "id": "w1"}),
            ("PUT", "/workers/w1/autostart", {"autostart": True}, 202, {"op": "set_autostart", "id": "w1", "autostart": {"autostart": True}}),
            ("POST", "/workers/w1/start", None, 202, {"op": "start", "id": "w1"}),
            ("POST", "/workers/w1/stop", None, 202, {"op": "stop", "id": "w1"}),
        ]
        for method, path, body, code, expect in table:
            for prefix in ("", "/api/board"):
                for suffix in ("", "/"):
                    with self.subTest(method=method, path=prefix + path + suffix):
                        status, obj, req, hdrs = self.call(method, prefix + path + suffix, body)
                        self.assertEqual(status, code)
                        self.assertEqual(req, expect)
                        self.assertEqual(hdrs["content-type"], "application/json; charset=utf-8")
                        if expect["op"] == "system":
                            self.assertEqual(obj, {"uptime": 12.5, "이름": "보드"})
                        elif expect["op"] == "list":
                            self.assertEqual(obj, {"workers": sorted(WORKERS)})
                        elif expect["op"] == "get_config":
                            self.assertEqual(obj, {"config": {}, "preset": "default"})
                        else:
                            self.assertEqual(obj, {"echo": expect})

    def test_body_variants(self):
        # 본문 없음 → None, 잘못된 JSON → 400, 크기 초과 → 400
        status, obj, req, _ = self.call("PUT", "/workers/w1/config")
        self.assertEqual((status, req), (202, {"op": "set_config", "id": "w1", "config": None}))
        status, obj, req, _ = self.call("PUT", "/workers/w1/config", raw_body=b"{bad")
        self.assertEqual(status, 400)
        self.assertEqual(obj["error"]["code"], "bad_request")
        self.assertIsNone(req)
        # 크기 초과: 본문을 읽지 않고 400(본문은 보내지 않아 RST 없이 답을 받는다)
        st, body = raw_request(self.srv.port, CRLF.join([b"PUT /workers/w1/config HTTP/1.1", b"Host: localhost",
                                                          b"Content-Length: 70000", b"", b""]))
        self.assertEqual(st, 400)
        self.assertEqual(json.loads(body)["error"], {"code": "bad_request", "message": "invalid JSON body: body too large"})
        st, body = raw_request(self.srv.port, CRLF.join([b"POST /workers/w1/command HTTP/1.1", b"Host: localhost",
                                                          b"Content-Length: 65537", b"", b""]))
        self.assertEqual(st, 400)
        # 한글·배열 본문 그대로
        status, obj, req, _ = self.call("POST", "/workers/w1/presets", ["가", 1, None])
        self.assertEqual(req["preset"], ["가", 1, None])

    def test_if_match_carries_the_version(self):
        """설정 쓰기의 If-Match(화면이 읽은 config_version)는 Manager 요청 if_version 으로(기준 D2). 이상한 값은 400"""
        for path, method in (("/workers/w1/config", "PUT"), ("/workers/w1/config/apply", "POST"), ("/workers/w1/presets", "POST")):
            with self.subTest(path=path):
                status, obj, req, _ = self.call(method, path, {"a": 1}, headers={"If-Match": "7"})
                self.assertEqual((status, req["if_version"]), (202, 7))
                status, obj, req, _ = self.call(method, path, {"a": 1}, headers={"If-Match": '"8"'})
                self.assertEqual(req["if_version"], 8)
                status, obj, req, _ = self.call(method, path, {"a": 1})
                self.assertNotIn("if_version", req)
                for bad in ("*", "-1", "v1", '""'):
                    status, obj, req, _ = self.call(method, path, {"a": 1}, headers={"If-Match": bad})
                    self.assertEqual((status, obj["error"]["code"], req), (400, "bad_request", None))
        status, obj, req, _ = self.call("PUT", "/workers/w1/autostart", {"autostart": True}, headers={"If-Match": "7"})
        self.assertNotIn("if_version", req)  # 설정 쓰기만

    def test_cross_origin_writes(self):
        """다른 웹페이지가 쿠키·익명 권한으로 보내는 쓰기는 Manager 까지 가지 않는다(S4). 이 보드 화면·도구·토큰은 그대로"""
        host = "127.0.0.1:%d" % self.srv.port
        for hdrs, code in (({"Origin": "http://evil.example", "Content-Type": "application/json"}, 403),
                           ({"Sec-Fetch-Site": "cross-site", "Content-Type": "application/json"}, 403),
                           ({"Origin": "null"}, 403),
                           ({"Content-Type": "text/plain"}, 415),
                           ({"Content-Type": "application/x-www-form-urlencoded"}, 415),
                           ({"Origin": "http://" + host, "Sec-Fetch-Site": "same-origin", "Content-Type": "application/json"}, 202),
                           ({}, 202),
                           ({"Origin": "http://evil.example", "Host": "evil.example", "Content-Type": "application/json"}, 403),
                           ({"Host": "evil.example", "Content-Type": "application/json"}, 403),
                           ({"Origin": "http://evil.example", "Authorization": "Bearer anything"}, 202)):
            with self.subTest(hdrs=hdrs):
                n = len(self.mgr.requests)
                status, obj, req, _ = self.call("PUT", "/workers/w1/config", {"a": 1}, headers=hdrs)
                self.assertEqual(status, code)
                if code != 202:
                    self.assertIsNone(req, "거절한 요청이 Manager 에 닿았다")
                    self.assertEqual(obj["error"]["code"], "cross_origin" if code == 403 else "unsupported_media_type")
                self.assertEqual(len(self.mgr.requests), n + (code == 202))

    def test_errors(self):
        for code, status in (("bad_request", 400), ("forbidden", 403), ("not_found", 404), ("conflict", 409),
                             ("internal", 500), ("whatever", 500)):
            with self.subTest(code=code):
                st, obj, req, _ = self.call("POST", "/workers/e_%s/start" % code)
                self.assertEqual(st, status)
                self.assertEqual(obj, {"error": {"code": code, "message": "fake %s" % code, "fields": {"a": "b"}}})
        st, obj, _, _ = self.call("GET", "/workers/nope")
        self.assertEqual((st, obj["error"]["code"]), (404, "not_found"))
        st, obj, _, _ = self.call("GET", "/workers/nodata")
        self.assertEqual((st, obj), (200, None))

    def test_method_and_route_errors(self):
        for method, path in (("DELETE", "/workers/w1"), ("GET", "/workers/w1/start"), ("POST", "/workers"),
                             ("PUT", "/system"), ("GET", "/workers/w1/command"), ("POST", "/workers/w1/stream"),
                             ("DELETE", "/workers/w1/config/apply"), ("POST", "/api/board/workers/w1")):
            with self.subTest(method=method, path=path):
                st, obj, req, _ = self.call(method, path)
                self.assertEqual(st, 405)
                self.assertEqual(obj["error"], {"code": "method_not_allowed",
                                                "message": "%s not allowed on %s" % (method, path.replace("/api/board", ""))})
                self.assertIsNone(req)
        for method, path in (("GET", "/nope"), ("POST", "/workers/w1/presets/BAD/use"), ("PUT", "/workers/w1/presets/a/b"),
                             ("GET", "/workers/w1/zzz"), ("POST", "/health"), ("POST", "/logs/service"),
                             ("POST", "/api/panels"), ("GET", "/api/board/nope"), ("GET", "/workers/w1/presets/x/use/more")):
            with self.subTest(method=method, path=path):
                st, obj, req, _ = self.call(method, path)
                self.assertEqual(st, 404)
                self.assertEqual(obj["error"], {"code": "not_found", "message": "no route %s" % path.replace("/api/board", "")})

    def test_manager_faults(self):
        for mode in ("garbage", "close", "huge", "slow", "partial"):
            with self.subTest(mode=mode):
                self.mgr.mode = mode
                t0 = time.monotonic()
                st, obj, _, _ = self.call("GET", "/workers")
                self.assertEqual(st, 503)
                self.assertEqual(obj["error"]["code"], "unavailable")
                self.assertTrue(obj["error"]["message"].startswith("manager unavailable: "))
                if mode in ("slow", "partial"):  # 응답 상한(2 s) 안에 끊는다 — 반쯤 온 줄도 기다리지 않음
                    self.assertLess(time.monotonic() - t0, 2.9)
                    self.assertGreater(time.monotonic() - t0, 1.5)
        self.mgr.mode = None

    def test_manager_breaker(self):
        """Manager 가 떠 있는데 답을 안 하면 세 번 기다린 뒤 5 s 동안 바로 503(HTTP 스레드가 묶이지 않게, 기준 B12), 지나면 다시 묻는다"""
        self.mgr.mode = "slow"
        try:
            for _ in range(3):
                st, obj, _, _ = self.call("GET", "/workers")
                self.assertEqual(st, 503)
            n = len(self.mgr.requests)
            t0 = time.monotonic()
            st, obj, _, _ = self.call("GET", "/workers")
            self.assertEqual((st, obj["error"]["code"]), (503, "unavailable"))
            self.assertLess(time.monotonic() - t0, 0.5)
            self.assertIn("not answering", obj["error"]["message"])
            self.assertEqual(len(self.mgr.requests), n, "열린 동안 Manager 에 묻지 않는다")
        finally:
            self.mgr.mode = None
        time.sleep(5.2)
        st, obj, _, _ = self.call("GET", "/workers")  # 반열림 한 건이 되면 닫힘
        self.assertEqual(st, 200)
        self.assertEqual(self.call("GET", "/workers")[0], 200)

    def test_health(self):
        st, obj, _, _ = self.call("GET", "/health")
        self.assertEqual((st, obj), (200, {"rest": "ok", "manager": "ok"}))
        st, obj, _, _ = self.call("GET", "/api/board/health/")
        self.assertEqual((st, obj), (200, {"rest": "ok", "manager": "ok"}))


class Commands(unittest.TestCase):
    """POST /workers/{id}/command → 워커 명령 소켓"""

    def setUp(self):
        self.srv = T["srv"]
        T["mgr"].mode = None

    def test_ok_default_and_custom_socket(self):
        st, obj, _ = self.srv.json("POST", "/workers/w1/command", {"cmd": "source.set_rate", "args": {"hz": 20}})
        self.assertEqual((st, obj), (200, {"worker": "w1", "cmd": "source.set_rate", "args": {"hz": 20}}))
        self.assertEqual(T["w1"].requests[-1], {"cmd": "source.set_rate", "args": {"hz": 20}, "from": "screen"})
        st, obj, _ = self.srv.json("POST", "/api/board/workers/w2/command/", {"cmd": "x"})
        self.assertEqual((st, obj), (200, {"worker": "w2", "cmd": "x", "args": {}}))
        self.assertEqual(T["w2"].requests[-1], {"cmd": "x", "args": {}, "from": "screen"})
        st, obj, _ = self.srv.json("POST", "/workers/w1/command", {"cmd": "nodata", "args": None})
        self.assertEqual((st, obj), (200, None))

    def test_request_id_reaches_the_worker(self):
        """같은 요청 한 번만(기준 I5): 화면이 붙인 request_id 는 워커까지 그대로, 모양이 틀리면 400(워커에 안 감)"""
        st, _, _ = self.srv.json("POST", "/workers/w1/command", {"cmd": "x", "request_id": "r-1"})
        self.assertEqual(st, 200)
        self.assertEqual(T["w1"].requests[-1], {"cmd": "x", "args": {}, "from": "screen", "request_id": "r-1"})
        # 추적용 요청 ID(O2): 호출자가 준 X-Request-Id 가 워커 명령까지(없으면 게이트웨이가 만든 것)
        st, _, _ = self.srv.json("POST", "/workers/w1/command", {"cmd": "x"}, headers={"X-Request-Id": "trace-abcdef12"})
        self.assertEqual(T["w1"].traces[-1], "trace-abcdef12")
        n = len(T["w1"].requests)
        for bad in (7, "", "x" * 129):
            with self.subTest(bad=bad):
                self.assertEqual(self.srv.json("POST", "/workers/w1/command", {"cmd": "x", "request_id": bad})[0], 400)
        self.assertEqual(len(T["w1"].requests), n)

    def test_confirm_needs_the_mark(self):
        """계약에 confirm 이 있는 명령은 확인 표시(confirmed: true)가 있어야 워커에 간다(기준 F3) — 화면만 묻던 것을 게이트웨이도"""
        n = len(T["w2"].requests)
        st, obj, _ = self.srv.json("POST", "/workers/w2/command", {"cmd": "source.reset"})
        self.assertEqual((st, obj["error"]["code"]), (428, "confirmation_required"))
        self.assertEqual(self.srv.json("POST", "/workers/w2/command", {"cmd": "source.reset", "confirmed": "yes"})[0], 428)
        self.assertEqual(len(T["w2"].requests), n)
        st, _, _ = self.srv.json("POST", "/workers/w2/command", {"cmd": "source.reset", "confirmed": True})
        self.assertEqual(st, 200)
        self.assertEqual(T["w2"].requests[-1]["cmd"], "source.reset")
        self.assertEqual(self.srv.json("POST", "/workers/w2/command", {"cmd": "source.set_rate"})[0], 200)  # 표시 없는 명령은 그대로

    def test_command_timeout_from_contract(self):
        """계약의 timeout_s(docs/command-path.md 3장): 그 명령만 기본 제한 시간보다 더 기다림. 없는 워커(w1)는 기본대로 504"""
        t0 = time.monotonic()
        st, obj, _ = self.srv.json("POST", "/workers/w2/command", {"cmd": "slow"})
        self.assertEqual((st, obj), (200, {"late": True}))
        self.assertGreater(time.monotonic() - t0, COMMAND_TIMEOUT * 2)

    def test_worker_errors(self):
        for code, status in (("bad_request", 400), ("unavailable", 503), ("timeout", 504), ("internal", 500),
                             ("busy", 409), ("forbidden", 403), ("in_progress", 409), ("conflict", 409)):  # 0.86: busy 409·forbidden 403(예전 500)
            with self.subTest(code=code):
                st, obj, _ = self.srv.json("POST", "/workers/w1/command", {"cmd": "err_" + code})
                self.assertEqual(st, status)
                self.assertEqual(obj, {"error": {"code": code, "message": "worker says no"}})

    def test_transport_faults(self):
        st, obj, _ = self.srv.json("POST", "/workers/w3/command", {"cmd": "x"})
        self.assertEqual(st, 503)
        self.assertEqual(obj["error"], {"code": "unavailable", "message": "worker w3 is not running (no command socket)"})
        t0 = time.monotonic()
        st, obj, _ = self.srv.json("POST", "/workers/w1/command", {"cmd": "slow"})
        self.assertEqual(st, 504)
        self.assertEqual(obj["error"], {"code": "timeout", "message": "worker w1 did not answer"})
        self.assertLess(time.monotonic() - t0, COMMAND_TIMEOUT + 1.0)
        t0 = time.monotonic()  # 일부 응답 뒤 매달림: 명령 상한 안에 504
        st, obj, _ = self.srv.json("POST", "/workers/w1/command", {"cmd": "partial"})
        self.assertEqual((st, obj["error"]["code"]), (504, "timeout"))
        self.assertLess(time.monotonic() - t0, COMMAND_TIMEOUT + 1.0)
        for cmd in ("close", "garbage"):
            st, obj, _ = self.srv.json("POST", "/workers/w1/command", {"cmd": cmd})
            self.assertEqual(st, 503)
            self.assertEqual(obj["error"]["code"], "unavailable")
            self.assertTrue(obj["error"]["message"].startswith("worker w1: "))
        # 소켓 파일은 있는데 아무도 안 받음
        dead = os.path.join(T["data"], "run", "cmd", "dead.sock")
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.bind(dead)
        s.close()
        WORKERS["dead"] = {}
        try:
            st, obj, _ = self.srv.json("POST", "/workers/dead/command", {"cmd": "x"})
            self.assertEqual(st, 503)
            self.assertTrue(obj["error"]["message"].startswith("worker dead: "))
        finally:
            del WORKERS["dead"]
            os.unlink(dead)

    def test_bad_requests(self):
        for body in (b"[1]", b'{"args": {}}', b'{"cmd": 3}', b"{bad", b""):
            with self.subTest(body=body):
                st, obj, _ = self.srv.json("POST", "/workers/w1/command", raw_body=body)
                self.assertEqual(st, 400)
                self.assertEqual(obj["error"]["code"], "bad_request")
        st, obj, _ = self.srv.json("POST", "/workers/nope/command", {"cmd": "x"})
        self.assertEqual((st, obj["error"]["code"]), (404, "not_found"))
        st, obj, _ = self.srv.json("POST", "/workers/e_forbidden/command", {"cmd": "x"})
        self.assertEqual(st, 403)


class Ui(unittest.TestCase):
    """화면 제공: 파일, /api/panels, /api/ui, /api/remote"""

    def setUp(self):
        self.srv = T["srv"]

    def test_static_files(self):
        cases = [
            ("/", "shell.html", "text/html; charset=utf-8"),
            ("/index.html", "shell.html", "text/html; charset=utf-8"),
            ("/kit.js", "kit.js", "text/javascript; charset=utf-8"),
            ("/shell.css", "shell.css", "text/css; charset=utf-8"),
            ("/data.json", "data.json", "application/json; charset=utf-8"),
            ("/icon.svg", "icon.svg", "image/svg+xml; charset=utf-8"),
            ("/img.png", "img.png", "image/png"),
            ("/file.zzz", "file.zzz", "application/octet-stream"),
            ("/sub/page.html", "sub/page.html", "text/html; charset=utf-8"),
            ("/sub/./x/../page.html?v=3", "sub/page.html", "text/html; charset=utf-8"),
            ("/panels/board/panel.js", "panels/board/panel.js", "text/javascript; charset=utf-8"),
        ]
        web = os.path.join(T["root"], "ui", "web")
        for path, rel, ctype in cases:
            with self.subTest(path=path):
                st, hdrs, data = self.srv.request("GET", path)
                self.assertEqual(st, 200)
                self.assertEqual(hdrs["content-type"], ctype)
                self.assertEqual(hdrs.get("cache-control"), "no-store")
                with open(os.path.join(web, rel), "rb") as f:
                    self.assertEqual(data, f.read())
        wk = os.path.join(T["root"], "workers")
        for path, file in (("/panels/alpha-panel/panel.js", os.path.join(wk, "alpha", "workspace", "panel", "panel.js")),
                           ("/panels/beta/panel.json", os.path.join(wk, "beta", "workspace", "panel", "panel.json"))):
            st, hdrs, data = self.srv.request("GET", path)
            self.assertEqual(st, 200)
            with open(file, "rb") as f:
                self.assertEqual(data, f.read())

    def test_path_traversal(self):
        for path in ("/../../etc/passwd", "/sub/../../ws/logger/workspace_history.py", "/%2e%2e/%2e%2e/etc/passwd",
                     "/panels/alpha-panel/../../../../../etc/passwd", "/panels/alpha-panel//etc/passwd",
                     "/panels/nosuch/panel.js", "/panels/", "/sub", "/..", "/panels/_template/panel.json"):
            with self.subTest(path=path):
                st, hdrs, data = self.srv.request("GET", path)
                self.assertEqual(st, 404)
                self.assertEqual(json.loads(data)["error"]["code"], "not_found")

    def test_panels(self):
        st, obj, _ = self.srv.json("GET", "/api/panels")
        self.assertEqual(st, 200)
        self.assertEqual(obj, [
            {"title": "Board", "order": 1, "id": "board"},
            {"title": "Alpha", "id": "alpha-panel", "order": 3, "worker_types": ["a"]},
            {"id": "logs", "title": "Logs", "order": 5},
            {"title": "Beta", "id": "beta"},
        ])
        self.assertEqual([list(p) for p in obj][2], ["id", "title", "order"])  # 키 순서도 그대로
        st, obj2, _ = self.srv.json("GET", "/api/board/../api/panels")
        self.assertEqual(st, 404)

    def test_ui_info(self):
        for host, media in (("Example.COM:8080", "http://example.com:8889/{path}"), ("[::1]:8080", "http://[::1]:8889/{path}"),
                            ("board.test", "http://board.test:8889/{path}")):
            with self.subTest(host=host):
                st, obj, _ = self.srv.json("GET", "/api/ui", headers={"Host": host})
                self.assertEqual(st, 200)
                self.assertEqual(obj["media"], {"url": media})
                self.assertEqual(obj["title"], "Test WS")
                self.assertIs(obj["product"], False)
                self.assertEqual(obj["refresh_ms"], 1000)
                self.assertEqual(obj["board"], {"data_dir": T["data"]})
                self.assertIsNone(obj["rest_last_error"])
                self.assertLess(abs(obj["rest_last_ok"] - time.time()), 5)
                self.assertEqual(list(obj), ["title", "product", "refresh_ms", "media", "board", "rest_last_ok", "rest_last_error"])
        # HTTP 규칙에 맞지 않는 Host(사용자 정보 user@, 또는 HTTP/1.1 인데 Host 없음)는 400 — cpp-httplib 0.66 이 거른다(RFC 9112 3.2)
        self.assertEqual(self.srv.json("GET", "/api/ui", headers={"Host": "user@h:1"})[0], 400)
        conn = http.client.HTTPConnection("127.0.0.1", self.srv.port, timeout=5)
        conn.putrequest("GET", "/api/ui", skip_host=True)
        conn.endheaders()
        self.assertEqual(conn.getresponse().status, 400)
        conn.close()

    def test_remote(self):
        log = os.path.join(T["data"], "state", "logs", "w1.log")
        st, obj, _ = self.srv.json("GET", "/api/remote/worker_log?id=w1&lines=4")
        self.assertEqual((st, obj), (200, {"ok": True, "lines": tail(log, 4)}))
        st, obj, _ = self.srv.json("GET", "/api/remote/worker_log?id=w1")
        self.assertEqual(obj["lines"], tail(log, 200))
        st, obj, _ = self.srv.json("GET", "/api/remote/commands?lines=2")
        self.assertEqual(obj["ok"], True)
        self.assertLessEqual(len(obj["lines"]), 2)
        st, obj, _ = self.srv.json("GET", "/api/remote/processes?lines=3")
        self.assertTrue(obj["ok"])
        self.assertLessEqual(len(obj["lines"]), 3)
        for line in obj["lines"]:
            parts = line.split(" ")
            self.assertEqual(len(parts), 5)
            int(parts[0]), float(parts[2]), float(parts[3]), int(parts[4])
            self.assertRegex(parts[2], r"^\d+\.\d$")
        st, obj, _ = self.srv.json("GET", "/api/remote/power_modes")
        self.assertEqual(st, 200)
        self.assertTrue(obj["ok"])
        st, obj, _ = self.srv.json("GET", "/api/remote/service_log?lines=3")
        self.assertEqual(st, 200)
        self.assertIn("ok", obj)
        st, obj, _ = self.srv.json("GET", "/api/remote/metrics_history?id=sysmon&points=0&keys=cpu&csv=1")
        self.assertTrue(obj["ok"])
        self.assertEqual(obj["lines"][0], "time,cpu")
        self.assertEqual(len(obj["lines"]), 7)
        for path, st_, body in (("/api/remote/nope", 404, {"error": "unknown remote command"}),
                                ("/api/remote/workspace", 404, {"error": "unknown remote command"}),
                                ("/api/remote/worker_log", 400, {"error": "bad worker id"}),
                                ("/api/remote/worker_log?id=-x", 400, {"error": "bad worker id"}),
                                ("/api/remote/worker_log?id=a%2Fb", 400, {"error": "bad worker id"}),
                                ("/api/remote/worker_log?id=w1&lines=abc", 400, {"error": "lines must be an integer"}),
                                ("/api/remote/metrics_history?id=s&keys=A", 400, {"error": "bad keys"})):
            with self.subTest(path=path):
                st, obj, _ = self.srv.json("GET", path)
                self.assertEqual((st, obj), (st_, body))
        st, obj, _ = self.srv.json("POST", "/api/remote/worker_log?id=w1")
        self.assertEqual(st, 404)


class Reads(unittest.TestCase):
    """읽기 전용 보드 조회(reads.py)"""

    def setUp(self):
        self.srv = T["srv"]

    def test_worker_log(self):
        log = os.path.join(T["data"], "state", "logs", "w1.log")
        for q, n in (("", 200), ("?lines=1", 1), ("?lines=0", 1), ("?lines=3", 3), ("?lines=99999", 5000),
                     ("?lines=", 200), ("?lines=7&lines=2", 2)):
            with self.subTest(q=q):
                st, obj, _ = self.srv.json("GET", "/logs/workers/w1" + q)
                self.assertEqual((st, obj), (200, {"lines": tail(log, n)}))
        self.assertEqual(self.srv.json("GET", "/logs/workers/w1?lines=2")[1]["lines"], ["CRLF end", "bad \ufffd byte"])
        st, obj, _ = self.srv.json("GET", "/logs/workers/none/")
        self.assertEqual((st, obj), (200, {"lines": []}))
        st, obj, _ = self.srv.json("GET", "/logs/workers/-bad")
        self.assertEqual((st, obj), (400, {"error": {"code": "bad_request", "message": "bad worker id"}}))
        st, obj, _ = self.srv.json("GET", "/logs/workers/w1?lines=x")
        self.assertEqual((st, obj), (400, {"error": {"code": "bad_request", "message": "lines must be an integer"}}))

    def test_commands(self):
        # 자기 데이터 폴더: 게이트웨이 명령 기록 두 파일(이름 순서와 반대로 수정 시각을 줌)
        data = tempfile.mkdtemp(prefix="cmdlog", dir=T["tmp"])
        gw = os.path.join(data, "records", "gateway")
        gl = lambda cmd: json.dumps({"t": "x", "user": "-", "method": "POST", "path": "/workers/w1/command", "cmd": cmd, "code": 200})
        write(os.path.join(gw, "gateway-zzzz-1.jsonl"), "\n".join(gl(c) for c in ("b1", "c1")) + "\n")
        write(os.path.join(gw, "gateway-aaaa.jsonl"), "\n".join(gl(c) for c in ("d1", "get_status", "d2", "get_status")) + "\r\n")
        os.utime(os.path.join(gw, "gateway-zzzz-1.jsonl"), (1000, 1000))
        srv = Server({"WORKSPACE_DATA": data, "WORKSPACE_MANAGER_SOCKET": T["mgr"].path}, name="cmdlog")
        try:
            self._commands(srv)
        finally:
            srv.stop()

    def _commands(self, srv):
        st, obj, _ = srv.json("GET", "/records/commands")
        self.assertEqual(st, 200)
        # 게이트웨이 명령 기록(records/gateway)의 끝: 새 파일(수정 시각) 끝부터, 모자라면 앞 파일
        self.assertEqual([json.loads(x)["cmd"] for x in obj["lines"]], ["b1", "c1", "d1", "d2"])
        self.assertFalse(any(x.endswith("\r") for x in obj["lines"]))
        st, obj, _ = srv.json("GET", "/api/board/records/commands?lines=1")
        self.assertEqual([json.loads(x)["cmd"] for x in obj["lines"]], ["d2"])
        st, obj, _ = srv.json("GET", "/records/commands?lines=3")
        self.assertEqual([json.loads(x)["cmd"] for x in obj["lines"]], ["c1", "d1", "d2"])

    def test_processes_and_power(self):
        st, obj, _ = self.srv.json("GET", "/system/processes?lines=5")
        self.assertEqual(st, 200)
        self.assertTrue(1 <= len(obj["processes"]) <= 5)
        for p in obj["processes"]:
            self.assertEqual(list(p), ["pid", "name", "cpu", "mem", "rss_kb"])
            self.assertIsInstance(p["pid"], int)
            self.assertIsInstance(p["cpu"], float)
            self.assertIsInstance(p["rss_kb"], int)
        st, obj, _ = self.srv.json("GET", "/system/power_modes")
        self.assertEqual(st, 200)
        self.assertIsInstance(obj["modes"], dict)
        st, obj, _ = self.srv.json("GET", "/logs/service?lines=2")
        self.assertIn(st, (200, 503))
        if st == 200:
            self.assertIsInstance(obj["lines"], list)
        else:
            self.assertEqual(obj["error"]["code"], "unavailable")

    def test_worker_tasks(self):
        p = subprocess.Popen(["sleep", "30"], start_new_session=True)
        try:
            time.sleep(0.1)
            st, obj, _ = self.srv.json("GET", "/workers/anything/tasks?pid=%d" % p.pid)
            self.assertEqual(st, 200)
            self.assertEqual(obj["pid"], p.pid)
            self.assertEqual(len(obj["processes"]), 1)
            pr = obj["processes"][0]
            self.assertEqual(list(pr), ["pid", "ppid", "name", "rss_mb", "cpu", "thread_count", "threads"])
            self.assertEqual((pr["pid"], pr["name"], pr["thread_count"]), (p.pid, "sleep", 1))
            th = pr["threads"][0]
            self.assertEqual(list(th), ["tid", "name", "cpu", "policy", "rt_priority", "nice", "cpus"])
            self.assertEqual((th["tid"], th["name"], th["cpu"], th["policy"], th["rt_priority"]), (p.pid, "sleep", 0.0, "normal", 0))
            self.assertIsInstance(th["cpus"], str)
        finally:
            p.kill()
            p.wait()
        for q in ("", "?pid=1", "?pid=abc"):
            st, obj, _ = self.srv.json("GET", "/workers/w1/tasks" + q)
            self.assertEqual(st, 400)
        st, obj, _ = self.srv.json("GET", "/workers/w1/tasks?pid=999999")
        self.assertEqual((st, obj), (200, {"pid": 999999, "processes": []}))

    def test_workspace_info(self):
        profile = oracle("profile")
        expect = profile.info(T["root"], T["data"])
        st, obj, _ = self.srv.json("GET", "/system/workspace")
        self.assertEqual(st, 200)
        self.assertEqual(obj, json.loads(json.dumps(expect)))
        self.assertEqual(list(obj), list(expect))
        self.assertEqual([list(e) for e in obj["env"]], [list(e) for e in expect["env"]])
        # 비밀값 가림 확인(정답과 별개로)
        files = {f["name"]: f for f in obj["files"]}
        self.assertIn('"password": ••••', files["app.json"]["text"])
        self.assertEqual(files["extra.yaml"]["text"], "token: ••••\nname: 이름\n  db_password = ••••\nnothing\n")
        self.assertEqual(files["extra.yaml"]["origin"], "changed")
        self.assertEqual(files["app.json"]["origin"], "profile")
        self.assertEqual(files["same.conf"]["origin"], "default")
        env = {e["key"]: e for e in obj["env"]}
        self.assertEqual(env["API_KEY_X"]["value"], "••••")
        self.assertEqual(env["API_KEY_X"]["default"], "••••")
        self.assertEqual(env["MY_TOKEN"]["value"], "••••")
        self.assertEqual(env["WORKSPACE_REST_TOKEN"]["example"], "abc")

    def test_workspace_guess_profile(self):
        # profile.json이 없으면 가장 많이 같은 프로필을 추정
        pj = os.path.join(T["data"], "config", "profile.json")
        os.rename(pj, pj + ".off")
        try:
            profile = oracle("profile")
            expect = profile.info(T["root"], T["data"])
            st, obj, _ = self.srv.json("GET", "/system/workspace")
            self.assertEqual(obj, json.loads(json.dumps(expect)))
            self.assertEqual(obj["profile"]["name"], "p1")
            self.assertTrue(obj["profile"]["guessed"])
        finally:
            os.rename(pj + ".off", pj)

    def test_history(self):
        hist = oracle("history")
        recdir = os.path.join(T["data"], "records")
        for q, keys, csv in (("points=0", None, False), ("points=0&keys=cpu,res.cpu_pct,zz", ["cpu", "res.cpu_pct", "zz"], False),
                             ("points=0&csv=1", None, True), ("points=0&keys=mem,cpu&csv=1", ["mem", "cpu"], True),
                             ("minutes=30&points=0", None, False)):
            with self.subTest(q=q):
                minutes = 30 if "minutes=30" in q else 60
                expect = hist.render(hist.query(recdir, "sysmon", minutes, 0, keys), keys, csv)
                st, obj, _ = self.srv.json("GET", "/history/sysmon?" + q)
                self.assertEqual((st, obj), (200, {"lines": expect}))
        # 칸 평균(칸 경계는 지금 시각에 따라 조금 움직이므로 값·개수만 정확히, 시각은 근사)
        expect = hist.query(recdir, "sysmon", 60, 4, None)
        st, obj, _ = self.srv.json("GET", "/history/sysmon?minutes=60&points=4")
        got = [json.loads(x) for x in obj["lines"]]
        self.assertEqual([g["m"] for g in got], [m for _, m in expect])
        self.assertEqual([list(g["m"]) for g in got], [list(m) for _, m in expect])
        for g, (t, _) in zip(got, expect):
            self.assertLess(abs(datetime.datetime.fromisoformat(g["t"]).timestamp() - t), 5)
        self.assertEqual(got[0]["m"]["cpu"], 15.0)
        st, obj, _ = self.srv.json("GET", "/history/nobody")
        self.assertEqual((st, obj), (200, {"lines": []}))
        st, obj, _ = self.srv.json("GET", "/history/nobody?csv=1")
        self.assertEqual((st, obj), (200, {"lines": ["time"]}))
        for q in ("minutes=x", "points=y", "keys=A"):
            st, obj, _ = self.srv.json("GET", "/history/sysmon?" + q)
            self.assertEqual(st, 400)


class Streams(unittest.TestCase):
    """GET /workers/{id}/stream: 워커 스트림 → SSE"""

    def setUp(self):
        self.srv = T["srv"]
        T["mgr"].mode = None
        self.sse = []
        self.workers = []

    def tearDown(self):
        for s in self.sse:
            s.close()
        for w in self.workers:
            try:
                w.close()
            except OSError:
                pass

    def worker(self, wid):
        w = FakeStreamWorker(os.path.join(T["data"], "run", "stream", wid + ".sock"))
        self.workers.append(w)
        return w

    def open(self, wid, hz=None, **kw):
        s = SSE(self.srv.port, "/workers/%s/stream%s" % (wid, "" if hz is None else "?hz=%s" % hz), **kw)
        self.sse.append(s)
        return s

    def test_keyframe_merge_restart(self):
        w = self.worker("s1")
        a = self.open("s1", hz=20)
        self.assertEqual(a.status, 200)
        self.assertEqual(a.headers["content-type"], "text/event-stream; charset=utf-8")
        self.assertEqual(a.headers["cache-control"], "no-store")
        self.assertEqual(a.headers["x-accel-buffering"], "no")
        self.assertEqual(a.block(), "retry: 2000")
        first = a.msg()
        self.assertTrue(first["kf"])
        self.assertEqual(first["seq"], 1)
        kf = first if first.get("stream") == "up" else a.wait_msg(lambda m: m.get("stream") == "up")
        self.assertTrue(kf["kf"])
        self.assertEqual(kf["topics"], {"device": {"mode": "RUN", "roll": 0}})
        self.assertEqual(kf["events"], [{"seq": 1, "text": "device found"}])
        self.assertEqual(kf["events_next"], 2)
        self.assertIn("t", kf)
        self.assertEqual(list(kf)[:3], ["seq", "kf", "topics"])

        # 변경분: 주제는 최신 값, 이벤트는 모두
        w.send({"device": {"mode": "RUN", "roll": 1}})
        w.send({"device": {"mode": "IDLE", "roll": 2}}, [{"seq": 2, "text": "RUN -> IDLE"}])
        w.send({"link": {"loss_pct": 1.5}})
        topics, events = {}, []
        while "link" not in topics:
            m = a.msg(3.0)
            self.assertIsNotNone(m)
            self.assertFalse(m["kf"])
            topics.update(m["topics"])
            events += m.get("events", [])
        self.assertEqual(topics["device"], {"mode": "IDLE", "roll": 2})
        self.assertEqual([e["seq"] for e in events], [2])

        # 두 번째 화면: 위쪽 연결은 하나, 바로 최신 기준 상태
        b = self.open("s1", hz=50)
        self.assertEqual(b.block(), "retry: 2000")
        kb = b.msg()
        self.assertTrue(kb["kf"])
        self.assertEqual(kb["stream"], "up")
        self.assertEqual(kb["topics"]["device"]["mode"], "IDLE")
        self.assertEqual(kb["topics"]["link"], {"loss_pct": 1.5})
        self.assertEqual([e["seq"] for e in kb["events"]], [1, 2])
        self.assertEqual(kb["events_next"], 3)
        self.assertEqual(w.accepted, 1)

        # 워커가 다시 시작: down 한 번, 다시 붙으면 새 기준 상태
        w.close()
        self.workers.remove(w)
        down = a.wait_msg(lambda m: m.get("stream") == "down", 5)
        self.assertEqual(down["topics"], {})
        self.assertFalse(down["kf"])
        self.assertIsNotNone(b.wait_msg(lambda m: m.get("stream") == "down", 5))
        w = self.worker("s1")
        up = a.wait_msg(lambda m: m.get("stream") == "up", 6)
        self.assertTrue(up["kf"])
        self.assertEqual([e["seq"] for e in up["events"]], [1])
        self.assertEqual(up["topics"], {"device": {"mode": "RUN", "roll": 0}})

        # 화면이 모두 떠나면 위쪽 연결을 닫는다(5 s 뒤). 끊긴 화면은 쓰기에 실패해야 알므로 변경분을 몇 번 보낸다
        a.close()
        b.close()
        for i in range(6):
            w.send({"bye": {"i": i}})
            time.sleep(0.2)
        self.assertTrue(wait_for(lambda: w.alive() == 0, 12.0, 0.2))

    def test_hz_merge(self):
        w = self.worker("s2")
        a = self.open("s2", hz=2)
        self.assertIsNotNone(a.wait_msg(lambda m: m.get("stream") == "up", 5))
        for i in range(1, 31):
            w.send({"device": {"mode": "M", "roll": i}}, [{"seq": i + 1, "text": "e%d" % i}])
            time.sleep(0.01)
        msgs = []
        end = time.monotonic() + 2.2
        while time.monotonic() < end:
            m = a.msg(max(0.05, end - time.monotonic()))
            if m:
                msgs.append(m)
        self.assertTrue(1 <= len(msgs) <= 4, len(msgs))
        self.assertEqual(msgs[-1]["topics"]["device"]["roll"], 30)
        self.assertEqual([e["seq"] for m in msgs for e in m.get("events", [])], list(range(2, 32)))
        self.assertEqual(msgs[-1]["events_next"], 32)
        seqs = [m["seq"] for m in msgs]
        self.assertEqual(seqs, sorted(seqs))

    def test_absent_unknown_bad(self):
        a = self.open("q2", hz=10)    # Manager는 아는데 소켓이 없음 → 스트림은 열고 down
        self.assertEqual(a.status, 200)
        m = a.msg()
        self.assertEqual((m["kf"], m["stream"], m["topics"]), (True, "down", {}))
        self.assertNotIn("events", m)
        st, obj, _ = self.srv.json("GET", "/workers/nobody/stream")
        self.assertEqual((st, obj["error"]["code"]), (404, "not_found"))
        st, obj, _ = self.srv.json("GET", "/workers/s1/stream?hz=fast")
        self.assertEqual(st, 400)
        self.assertEqual(obj["error"], {"code": "bad_request", "message": "hz must be a number"})

    def test_ping(self):
        self.worker("q1")
        a = self.open("q1", hz=10)
        self.assertIsNotNone(a.wait_msg(lambda m: m.get("stream") == "up", 5))
        t0 = time.monotonic()
        blk = a.block(18.0)
        self.assertEqual(blk, ": ping")
        self.assertGreater(time.monotonic() - t0, 12.0)

    def test_slow_reader_dropped(self):
        w = self.worker("slowr")
        slow = self.open("slowr", hz=50, rcvbuf=4096)
        fast = self.open("slowr", hz=50)
        self.assertIsNotNone(fast.wait_msg(lambda m: m.get("stream") == "up", 5))
        big = "x" * 65536
        stop = []

        def flood():
            i = 0
            while not stop:
                i += 1
                w.send({"big": {"i": i, "pad": big}})
                time.sleep(0.01)
        t = threading.Thread(target=flood, daemon=True)
        t.start()
        try:
            last, gaps, count = time.monotonic(), 0.0, 0
            end = time.monotonic() + 11.0
            while time.monotonic() < end:
                m = fast.msg(3.0)
                self.assertIsNotNone(m, "fast reader starved")
                now = time.monotonic()
                gaps = max(gaps, now - last)
                last = now
                count += 1
            self.assertLess(gaps, 2.0)
            self.assertGreater(count, 50)
        finally:
            stop.append(1)
            t.join()
        # 느린 화면은 서버가 끊었다: 쌓인 것을 다 읽으면 끝(EOF)
        slow.s.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 1 << 20)
        end = time.monotonic() + 20
        while not slow.eof and time.monotonic() < end:
            slow._fill(1.0)
            slow.raw = slow.raw[-10:]
        self.assertTrue(slow.eof, "slow reader was not dropped")
        # 빠른 화면은 계속 받는다
        w.send({"after": {"ok": True}})
        self.assertIsNotNone(fast.wait_msg(lambda m: "after" in m["topics"], 3))


@unittest.skipUnless(REST_BIN, "C++ 게이트웨이 전용(/streams)")
class StreamsMux(unittest.TestCase):
    """GET /streams?ids=a:2,b: 여러 워커 스트림을 한 SSE로(docs/stream-mux.md)"""

    def setUp(self):
        self.srv = T["srv"]
        T["mgr"].mode = None
        self.sse = []
        self.workers = {}

    def tearDown(self):
        for s in self.sse:
            s.close()
        for w in self.workers.values():
            try:
                w.close()
            except OSError:
                pass

    def worker(self, wid):
        w = FakeStreamWorker(os.path.join(T["data"], "run", "stream", wid + ".sock"))
        self.workers[wid] = w
        return w

    def open(self, query, path="/streams", **kw):
        s = SSE(self.srv.port, path + "?" + query, **kw)
        self.sse.append(s)
        return s

    def collect(self, s, pred, timeout=5.0):
        """pred가 참이 될 때까지 받은 메시지 목록(마지막이 맞은 것). 시간 초과면 None"""
        got, end = [], time.monotonic() + timeout
        while time.monotonic() < end:
            m = s.msg(max(0.05, end - time.monotonic()))
            if m is None:
                return None
            got.append(m)
            if pred(m):
                return got
        return None

    def up(self, wid):
        return lambda m: m.get("worker") == wid and m.get("stream") == "up" and m.get("kf")

    def test_two_workers_tagged(self):
        a, b = self.worker("x1"), self.worker("x2")
        s = self.open("ids=x1:20,x2:20", path="/api/board/streams")
        self.assertEqual(s.status, 200)
        self.assertEqual(s.headers["content-type"], "text/event-stream; charset=utf-8")
        self.assertEqual(s.headers["cache-control"], "no-store")
        self.assertEqual(s.headers["x-accel-buffering"], "no")
        self.assertEqual(s.block(), "retry: 2000")
        seen = {}
        end = time.monotonic() + 6
        while len(seen) < 2 and time.monotonic() < end:
            m = s.msg(3)
            self.assertIsNotNone(m)
            self.assertIn(m.get("worker"), ("x1", "x2"))
            if m.get("stream") == "up":
                seen[m["worker"]] = m
        self.assertEqual(sorted(seen), ["x1", "x2"])
        kf = seen["x1"]
        # 워커 줄 그대로 + "worker"(끝에)
        self.assertEqual(list(kf)[:3], ["seq", "kf", "topics"])
        self.assertEqual(list(kf)[-1], "worker")
        self.assertEqual(kf["topics"], {"device": {"mode": "RUN", "roll": 0}})
        self.assertEqual(kf["events"], [{"seq": 1, "text": "device found"}])
        a.send({"device": {"mode": "A", "roll": 1}})
        b.send({"device": {"mode": "B", "roll": 1}}, [{"seq": 2, "text": "b event"}])
        modes = {}
        end = time.monotonic() + 5
        while len(modes) < 2 and time.monotonic() < end:
            m = s.msg(3)
            self.assertIsNotNone(m)
            mode = m.get("topics", {}).get("device", {}).get("mode")
            if mode in ("A", "B"):
                modes[m["worker"]] = (mode, [e["seq"] for e in m.get("events", [])])
        self.assertEqual(modes, {"x1": ("A", []), "x2": ("B", [2])})
        # 위쪽 연결은 워커마다 하나(허브를 같이 씀): /workers/{id}/stream을 더 열어도 그대로
        one = SSE(self.srv.port, "/workers/x1/stream?hz=10")
        self.sse.append(one)
        self.assertIsNotNone(one.wait_msg(lambda m: m.get("stream") == "up", 5))
        self.assertEqual((a.accepted, b.accepted), (1, 1))

    def test_down_continue_back(self):
        a, b = self.worker("x1"), self.worker("x2")
        s = self.open("ids=x1,ghost,x2&hz=20")  # ghost: Manager가 모름 → 그 워커만 down
        got = self.collect(s, self.up("x1"))
        self.assertIsNotNone(got)
        self.assertIsNotNone(self.collect(s, self.up("x2")))
        a.close()
        del self.workers["x1"]
        got = self.collect(s, lambda m: m.get("worker") == "x1" and "down" in m)
        self.assertIsNotNone(got)
        self.assertEqual(got[-1], {"worker": "x1", "down": True})
        b.send({"device": {"mode": "STILL", "roll": 3}})
        got = self.collect(s, lambda m: m.get("worker") == "x2" and m.get("topics", {}).get("device", {}).get("mode") == "STILL")
        self.assertIsNotNone(got, "x2 stopped when x1 went down")
        a = self.worker("x1")
        got = self.collect(s, self.up("x1"), 6)
        self.assertIsNotNone(got)
        self.assertEqual(got[-1]["topics"], {"device": {"mode": "RUN", "roll": 0}})
        self.assertEqual(got[-1]["events"], [{"seq": 1, "text": "device found"}])
        # 없는 워커: down 줄은 한 번만(2초 넘게 다시 붙기를 되풀이해도)
        end = time.monotonic() + 2.5
        while time.monotonic() < end:
            m = s.msg(0.5)
            if m:
                got.append(m)
        downs = [m for m in got if m.get("worker") == "x1" and m.get("down")]
        self.assertEqual(len(downs), 0)  # 다시 온 뒤로는 down 없음

    def test_ghost_once(self):
        s = self.open("ids=ghost")
        self.assertEqual(s.status, 200)
        self.assertEqual(s.msg(), {"worker": "ghost", "down": True})
        self.assertIsNone(s.msg(2.5))  # 되풀이하지 않음

    def test_hz_per_worker(self):
        a, b = self.worker("x1"), self.worker("x2")
        s = self.open("ids=x1:50,x2:2")
        # 두 워커의 up 은 어느 쪽이 먼저 올지 모른다 — 한 번에 기다린다(하나씩 기다리면 먼저 온 다른 쪽 up 을 읽어 버린다)
        seen = set()
        self.assertIsNotNone(self.collect(s, lambda m: (self.up("x1")(m) and seen.add("x1")) or (self.up("x2")(m) and seen.add("x2"))
                                          or seen == {"x1", "x2"}))
        # 보내는 동안에도 받으며 센다(다 보낸 뒤에 받기 시작하면 부하가 있을 때 쌓인 줄이 한 창에 몰려 흔들렸다)
        n = {"x1": 0, "x2": 0}
        last = {}

        def take(timeout):
            m = s.msg(timeout)
            if m and m.get("worker") in n:
                n[m["worker"]] += 1
                last[m["worker"]] = m["topics"].get("device", {}).get("roll", last.get(m["worker"]))
        t0 = time.monotonic()
        for i in range(1, 41):
            a.send({"device": {"mode": "M", "roll": i}})
            b.send({"device": {"mode": "M", "roll": i}})
            end = time.monotonic() + 0.03
            while time.monotonic() < end:
                take(max(0.005, end - time.monotonic()))
        end = time.monotonic() + 3.0
        while time.monotonic() < end and last.get("x2") != 40:  # x2 는 2 Hz 로 합쳐 마지막 값까지
            take(0.1)
        elapsed = time.monotonic() - t0
        self.assertGreater(n["x1"], 10)
        self.assertLessEqual(n["x2"], int(2 * elapsed) + 2, "x2 rate above 2 Hz (%d in %.1f s)" % (n["x2"], elapsed))
        self.assertEqual(last["x2"], 40)  # 합쳐서 최신 값

    def test_bad(self):
        for q, why in (("", "ids is required"), ("ids=", "ids is required"), ("ids=a,,b", "bad worker id"),
                       ("ids=-x", "bad worker id"), ("ids=x1:fast", "hz must be a number"),
                       ("ids=x1,x1:2", "duplicate"), ("ids=x1&hz=fast", "hz must be a number"),
                       ("ids=" + ",".join("w%d" % i for i in range(33)), "too many ids (max 32)")):
            with self.subTest(q=q):
                st, obj, _ = self.srv.json("GET", "/streams" + ("?" + q if q else ""))
                self.assertEqual((st, obj["error"]["code"]), (400, "bad_request"))
                self.assertIn(why, obj["error"]["message"])
        self.assertEqual(self.srv.json("POST", "/streams?ids=x1")[0], 405)
        s = self.open("ids=" + ",".join("w%d" % i for i in range(32)))
        self.assertEqual(s.status, 200)


class Modes(unittest.TestCase):
    """제품 모드·토큰·화면 끔·Manager 없음·화면 파일 없음(서버를 따로 띄움)"""

    def test_restart_same_port(self):
        """게이트웨이가 요청을 받은 뒤 끝나고, 바로 같은 포트로 다시 띄운다. 앞 서버가 먼저 끊은 연결이 TIME-WAIT로
        남아도 열려야 한다(SO_REUSEADDR. 보드에서 Python REST → C++ 게이트웨이로 바꿀 때 bind 실패로 드러났던 일)"""
        first = Server(name="restart-a")
        port = first.port
        try:
            for _ in range(20):
                self.assertEqual(first.request("GET", "/health")[0], 200)
        finally:
            first.stop()
        second = Server({"WORKSPACE_REST_PORT": str(port)}, name="restart-b")
        try:
            self.assertEqual(second.request("GET", "/health")[0], 200)
        finally:
            second.stop()

    def test_product_mode(self):
        env, hdrs = {"WORKSPACE_PRODUCT": "1"}, {}
        if REST_BIN:
            # C++ 게이트웨이는 제품 모드면 신분 확인을 늘 켠다(docs/gateway.md 3장): 관리자 토큰으로 같은 것을 본다
            data = auth_data_dir()
            env.update(auth_env(data))
            hdrs = {"Authorization": "Bearer " + AUTH_USERS_TOKEN[data]}
        srv = Server(env, name="product")
        try:
            for method, path in (("GET", "/system/product-build"), ("POST", "/system/product-build"),
                                 ("GET", "/system/product-build/download"), ("DELETE", "/api/board/system/product-build/")):
                st, obj, _ = srv.json(method, path, headers=hdrs)
                self.assertEqual((st, obj), (404, {"error": {"code": "not_found", "message": "not available in product mode"}}))
            st, obj, _ = srv.json("GET", "/api/ui", headers=hdrs)
            self.assertIs(obj["product"], True)
            st, obj, _ = srv.json("GET", "/workers", headers=hdrs)
            self.assertEqual(st, 200)
        finally:
            srv.stop()

    @unittest.skipUnless(REST_BIN, "C++ 게이트웨이")
    def test_open_product_is_not_silent(self):
        """로그인을 뺀 제품에 토큰도 없으면 매 시작 오류 줄(아키텍처 기준 O7·S5). 토큰이 있으면 그 줄은 없다"""
        line = b"product without login and without WORKSPACE_REST_TOKEN"
        for env, expect in (({"WORKSPACE_PRODUCT": "1", "WORKSPACE_AUTH": "off"}, True),
                            ({"WORKSPACE_PRODUCT": "1", "WORKSPACE_AUTH": "off", "WORKSPACE_REST_TOKEN": "s3cret"}, False),
                            ({"WORKSPACE_AUTH": "off"}, False)):
            with self.subTest(env=env):
                srv = Server(env, name="openprod")
                try:
                    self.assertEqual(srv.json("GET", "/health")[0], 200)
                    self.assertEqual(line in open(srv.log_path, "rb").read(), expect)
                finally:
                    srv.stop()

    def test_token(self):
        srv = Server({"WORKSPACE_REST_TOKEN": "s3cret"}, name="token")
        try:
            for path, hdrs, code in (("/health", {}, 200), ("/api/board/health", {}, 200), ("/workers", {}, 401),
                                     ("/workers", {"Authorization": "Bearer s3cret"}, 200),
                                     ("/workers", {"Authorization": "Bearer nope"}, 401),
                                     ("/workers", {"Cookie": "a=b; workspace_token=s3cret"}, 200),
                                     ("/workers?token=s3cret", {}, 200), ("/workers?token=x", {}, 401),
                                     ("/kit.js", {}, 200), ("/", {}, 200), ("/api/ui", {}, 401),
                                     ("/logs/workers/w1.js", {}, 401), ("/nofile.js", {}, 404)):
                with self.subTest(path=path, hdrs=hdrs):
                    st, _, data = srv.request("GET", path, headers=hdrs)
                    self.assertEqual(st, code)
                    if code == 401:
                        self.assertEqual(json.loads(data), {"error": {"code": "unauthorized", "message": "token required (Authorization: Bearer <token>)"}})
        finally:
            srv.stop()

    def test_ui_off(self):
        srv = Server({"WORKSPACE_UI": "0"}, name="uioff")
        try:
            for path in ("/", "/index.html", "/api/panels", "/api/ui", "/api/remote/commands"):
                st, obj, _ = srv.json("GET", path)
                self.assertEqual((st, obj), (404, {"error": {"code": "not_found", "message": "board UI disabled (WORKSPACE_UI=0)"}}))
            self.assertEqual(srv.json("GET", "/api/board/workers")[0], 200)
            self.assertEqual(srv.request("GET", "/kit.js")[0], 200)
            self.assertEqual(srv.json("POST", "/api/board/workers/w1/start")[0], 202)
        finally:
            srv.stop()

    def test_no_ui_files(self):
        empty = os.path.join(T["tmp"], "emptyweb")
        os.makedirs(empty, exist_ok=True)
        srv = Server({"WORKSPACE_UI_DIR": empty}, name="noui")
        try:
            st, obj, _ = srv.json("GET", "/")
            self.assertEqual((st, obj), (404, {"error": {"code": "not_found", "message": "UI files not found in %s" % empty}}))
            st, obj, _ = srv.json("GET", "/api/panels")
            self.assertEqual((st, obj), (200, [{"title": "Alpha", "id": "alpha-panel", "order": 3, "worker_types": ["a"]},
                                               {"title": "Beta", "id": "beta"},
                                               {"id": "board", "title": "Dup"}]))
        finally:
            srv.stop()

    def test_manager_down(self):
        srv = Server({"WORKSPACE_MANAGER_SOCKET": os.path.join(T["tmp"], "nomgr.sock")}, name="nomgr")
        try:
            st, obj, _ = srv.json("GET", "/health")
            self.assertEqual((st, obj), (200, {"rest": "ok", "manager": "unreachable"}))
            for method, path, body in (("GET", "/workers", None), ("POST", "/workers/w1/start", None),
                                       ("POST", "/workers/w1/command", {"cmd": "x"}), ("GET", "/workers/s1/stream", None)):
                st, obj, _ = srv.json(method, path, body)
                self.assertEqual(st, 503)
                self.assertEqual(obj["error"]["code"], "unavailable")
                self.assertEqual(obj["error"]["message"], "manager unavailable: connect: [Errno 2] No such file or directory")
            self.assertEqual(srv.json("GET", "/logs/workers/w1?lines=1")[0], 200)
            self.assertEqual(srv.json("GET", "/api/panels")[0], 200)
        finally:
            srv.stop()

    def test_manager_socket_arg(self):
        srv = Server({"WORKSPACE_MANAGER_SOCKET": os.path.join(T["tmp"], "nomgr.sock")},
                     args=["--manager-socket", T["mgr"].path], name="mgrarg")
        try:
            self.assertEqual(srv.json("GET", "/health")[1], {"rest": "ok", "manager": "ok"})
        finally:
            srv.stop()


class ProductBuild(unittest.TestCase):
    """개발 모드 제품 빌드(dev/build_product.py --local을 자식으로)"""

    def test_flow(self):
        srv = T["srv"]
        out = os.path.join(T["data"], "dist")
        st, obj, _ = srv.json("GET", "/system/product-build")
        self.assertEqual(st, 200)
        self.assertEqual(obj["state"], "idle")
        self.assertEqual(obj["log"], [])
        self.assertIsNone(obj["last"])
        self.assertEqual(obj["profiles"], ["fail", "p1", "slow"])
        st, obj, _ = srv.json("GET", "/system/product-build/download")
        self.assertEqual((st, obj["error"]), (404, {"code": "not_found", "message": "no product bundle yet"}))
        st, obj, _ = srv.json("GET", "/system/product-build/check?profile=p1")
        self.assertEqual((st, obj), (200, {"ok": True, "profile": "p1", "items": [{"key": "k", "label": "점검", "ok": True, "detail": "fine"}]}))
        for q in ("", "?profile=", "?profile=a/b"):
            self.assertEqual(srv.json("GET", "/system/product-build/check" + q)[0], 400)
        for body in (b"{bad", b'{"x": 1}', b'{"profile": "a b"}', b'{"profile": "p1", "power_mode": "bad mode"}', b'{"profile": "p1", "login": "yes"}', b'[1]'):
            with self.subTest(body=body):
                st, obj, _ = srv.json("POST", "/system/product-build", raw_body=body)
                self.assertEqual((st, obj["error"]["code"]), (400, "bad_request"))
        for method, path, code in (("PUT", "/system/product-build", 405), ("POST", "/system/product-build/check", 405),
                                   ("DELETE", "/system/product-build/download", 405), ("GET", "/system/product-build/zzz", 404),
                                   ("GET", "/system/product-builder", 404)):
            st, obj, _ = srv.json(method, path)
            self.assertEqual(st, code)

        # 취소
        st, obj, _ = srv.json("POST", "/system/product-build", {"profile": "slow"})
        self.assertEqual((st, obj["state"], obj["profile"], obj["step"]["id"]), (202, "running", "slow", "srv.build.p.start"))
        st, obj, _ = srv.json("POST", "/system/product-build/", {"profile": "p1"})
        self.assertEqual((st, obj["error"]["code"]), (409, "conflict"))
        self.assertTrue(wait_for(lambda: srv.json("GET", "/system/product-build")[1]["pct"] == 10, 10))
        st, obj, _ = srv.json("DELETE", "/system/product-build")
        self.assertEqual((st, obj), (200, {"cancelled": True}))
        self.assertTrue(wait_for(lambda: srv.json("GET", "/system/product-build")[1].get("finished"), 10))
        obj = srv.json("GET", "/system/product-build")[1]
        self.assertEqual((obj["state"], obj["error"]["id"]), ("cancelled", "srv.build.cancelled"))
        self.assertEqual(srv.json("DELETE", "/system/product-build")[1], {"cancelled": False})

        # 실패
        srv.json("POST", "/system/product-build", {"profile": "fail"})
        self.assertTrue(wait_for(lambda: srv.json("GET", "/system/product-build")[1]["state"] != "running", 10))
        obj = srv.json("GET", "/system/product-build")[1]
        self.assertEqual((obj["state"], obj["error"]), ("failed", "boom"))

        # 성공 → 내려받기
        st, obj, _ = srv.json("POST", "/system/product-build", {"profile": "p1", "power_mode": "MAXN"})
        self.assertEqual(st, 202)
        self.assertTrue(wait_for(lambda: srv.json("GET", "/system/product-build")[1]["state"] != "running", 10))
        obj = srv.json("GET", "/system/product-build")[1]
        self.assertEqual(obj["state"], "done")
        self.assertEqual(obj["pct"], 100)
        self.assertEqual(obj["step"], "끝")
        self.assertEqual(obj["power_mode"], "MAXN")
        self.assertEqual(obj["result"], {"file": "p1-bundle.tar.gz", "power_mode": "MAXN"})
        self.assertEqual(obj["log"], ["· 준비", "plain log line", "· 끝"])
        self.assertIsNone(obj["error"])
        self.assertIsInstance(obj["elapsed"], float)
        self.assertEqual(obj["last"]["file"], "p1-bundle.tar.gz")
        self.assertEqual(obj["last"]["mb"], 0.0)
        self.assertEqual(obj["last"]["path"], os.path.join(out, "p1-bundle.tar.gz"))
        self.assertRegex(obj["last"]["created"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d$")
        self.assertIsNone(obj["login"])  # 고르지 않음 = product.json
        self.assertEqual(list(obj)[:10], ["state", "profile", "power_mode", "login", "pct", "step", "started", "finished", "error", "result"])
        with open(os.path.join(out, "args.json")) as f:
            self.assertEqual(json.load(f), ["p1", "--local", "--replace", "--out", out, "--power-mode", "MAXN"])
        st, hdrs, data = srv.request("GET", "/system/product-build/download")
        self.assertEqual(st, 200)
        self.assertEqual(hdrs["content-type"], "application/gzip")
        self.assertEqual(hdrs["content-disposition"], 'attachment; filename="p1-bundle.tar.gz"')
        self.assertEqual(hdrs["cache-control"], "no-store")
        self.assertEqual(data, b"BUNDLE" * 1000)


@unittest.skipUnless(REST_BIN, "C++ 게이트웨이 전용(동시 요청 상한, Unix 소켓)")
class GatewayOnly(unittest.TestCase):
    def test_concurrency_limit(self):
        w = FakeStreamWorker(os.path.join(T["data"], "run", "stream", "s3.sock"))
        srv = Server({"WORKSPACE_GATEWAY_THREADS": "2"}, name="limit")
        try:
            a = SSE(srv.port, "/workers/s3/stream")
            b = SSE(srv.port, "/workers/s3/stream")
            st, obj, hdrs = srv.json("GET", "/workers")
            self.assertEqual(st, 503)
            self.assertEqual(obj["error"]["code"], "unavailable")
            self.assertEqual(hdrs.get("retry-after"), "1")  # 다시 해 볼 때(기준 B14)
            a.close()
            self.assertTrue(wait_for(lambda: srv.json("GET", "/workers")[0] == 200, 5))
            g = srv.json("GET", "/health?detail=1")[1]["gateway"]["requests"]
            self.assertEqual((g["limit"], g["rejected"] >= 1), (2, True))  # 거절 수를 센다
            self.assertTrue(wait_for(lambda: srv.json("GET", "/workers")[0] == 200, 5))
            b.close()
        finally:
            srv.stop()
            w.close()

    def test_unix_socket(self):
        path = os.path.join(T["tmp"], "gw.sock")
        srv = Server({"WORKSPACE_GATEWAY_SOCKET": path}, name="unix")
        try:
            self.assertTrue(wait_for(lambda: os.path.exists(path), 5))
            s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            s.settimeout(5)
            s.connect(path)
            s.sendall(b"GET /health HTTP/1.1\r\nHost: x\r\n\r\n")
            buf = b""
            while True:
                chunk = s.recv(4096)
                if not chunk:
                    break
                buf += chunk
            s.close()
            head, body = buf.split(b"\r\n\r\n", 1)
            self.assertTrue(head.startswith(b"HTTP/1.1 200"))
            self.assertEqual(json.loads(body), {"rest": "ok", "manager": "ok"})
            self.assertEqual(srv.json("GET", "/health")[0], 200)  # TCP도 그대로
        finally:
            srv.stop()

    def test_unix_only(self):
        """WORKSPACE_GATEWAY_TCP=0(nginx 뒤): TCP 포트는 열지 않고 Unix 소켓으로만 답한다. 소켓 없이 0이면 시작 실패"""
        path = os.path.join(T["tmp"], "gw-only.sock")
        srv = Server({"WORKSPACE_GATEWAY_SOCKET": path, "WORKSPACE_GATEWAY_TCP": "0"}, name="unixonly", unix_only=path)
        try:
            with self.assertRaises(OSError):
                socket.create_connection(("127.0.0.1", srv.port), 0.5).close()
            s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            s.settimeout(5)
            s.connect(path)
            s.sendall(b"GET /health HTTP/1.1\r\nHost: x\r\n\r\n")
            buf = b""
            while True:
                chunk = s.recv(4096)
                if not chunk:
                    break
                buf += chunk
            s.close()
            self.assertTrue(buf.startswith(b"HTTP/1.1 200"))
        finally:
            srv.stop()
        with self.assertRaises(RuntimeError):
            Server({"WORKSPACE_GATEWAY_TCP": "0"}, name="unixonly-bad", unix_only=os.path.join(T["tmp"], "never.sock"))


# ---- 4단계: 신분 확인·역할·운용/정비 모드·명령 기록·Manager 캐시 (C++ 게이트웨이만, docs/gateway.md 3장) ----

UNAUTH = {"code": "unauthorized", "message": "login required (POST /api/auth/login or Authorization: Bearer <token>)"}


@unittest.skipUnless(REST_BIN, "C++ 게이트웨이 전용(신분 확인)")
class AuthOn(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = auth_data_dir()
        cls.srv = Server(auth_env(cls.data), name="auth")

    @classmethod
    def tearDownClass(cls):
        cls.srv.stop()

    def setUp(self):
        T["mgr"].mode = None

    def test_auth_off_unchanged(self):
        """WORKSPACE_AUTH=off(기본): 지금처럼 누구나, me는 auth off·maintainer, 로그인은 400"""
        srv = T["srv"]
        st, obj, _ = srv.json("GET", "/api/auth/me")
        self.assertEqual((st, obj), (200, {"auth": "off", "name": None, "role": "maintainer", "mode": "development"}))
        self.assertEqual(srv.json("GET", "/workers")[0], 200)
        self.assertEqual(srv.json("POST", "/workers/w1/start")[0], 202)
        st, obj, _ = srv.json("POST", "/api/auth/login", {"name": "m1", "password": "x"})
        self.assertEqual((st, obj["error"]["code"]), (400, "bad_request"))
        self.assertEqual(srv.json("POST", "/api/board/auth/logout")[0], 200)

    def test_anonymous(self):
        srv = self.srv
        for method, path, code in (("GET", "/workers", 401), ("GET", "/api/board/system", 401), ("GET", "/api/ui", 401),
                                   ("GET", "/api/panels", 401), ("GET", "/workers/s1/stream", 401),
                                   ("GET", "/streams?ids=s1", 401), ("GET", "/api/board/streams?ids=s1", 401),
                                   ("POST", "/workers/w1/command", 401), ("POST", "/workers/w1/start", 401),
                                   ("PUT", "/api/mode", 405), ("GET", "/health", 200), ("GET", "/api/board/health", 200),
                                   ("GET", "/", 200), ("GET", "/kit.js", 200), ("GET", "/shell.css", 200)):
            with self.subTest(method=method, path=path):
                st, _, data = srv.request(method, path, {"cmd": "x"} if method == "POST" else None)
                self.assertEqual(st, code)
                if code == 401:
                    self.assertEqual(json.loads(data), {"error": UNAUTH})
        st, obj, _ = srv.json("GET", "/api/auth/me")
        self.assertEqual((st, obj), (401, {"error": {"code": "unauthorized", "message": "login required"}, "auth": "on"}))

    # 기준 S13 가운데 로그인하면 수명(Max-Age)이 있는 세션 쿠키가 나오고 로그아웃하면 폐기된다(지운 세션은 401). 비밀번호 변경 때 폐기는 test_users_file_reload
    def test_login_logout(self):
        s = Session(self.srv)
        for name, pw in (("m1", "wrong-pass"), ("nobody", "maint-pass-1")):
            st, obj, _ = s.login(name, pw)
            self.assertEqual((st, obj["error"]["code"]), (401, "unauthorized"))
        for body in ({"name": "m1"}, {"password": "x"}, [1], {"name": 1, "password": "x"}):
            st, obj, _ = self.srv.json("POST", "/api/auth/login", body)
            self.assertEqual(st, 400, body)
        st, obj, hdrs = s.login("m1", PASSWORDS["m1"])
        self.assertEqual((st, obj), (200, {"auth": "on", "name": "m1", "role": "maintainer", "mode": "development"}))
        cookie = hdrs["set-cookie"]
        for part in ("HttpOnly", "SameSite=Strict", "Path=/", "Max-Age=604800"):
            self.assertIn(part, cookie)
        self.assertEqual(len(s.cookie), 64)
        self.assertNotIn("Secure", cookie)  # 평문(앞의 nginx가 HTTPS라고 알리지 않음)
        st, hdrs, _ = self.srv.request("POST", "/api/auth/login", {"name": "m1", "password": PASSWORDS["m1"]},
                                       headers={"X-Forwarded-Proto": "https"})
        self.assertEqual(st, 200)
        self.assertIn("; Secure", hdrs["set-cookie"])  # HTTPS로 온 로그인(docs/https.md)
        st, obj, _ = s.json("GET", "/api/auth/me")
        self.assertEqual((st, obj), (200, {"auth": "on", "name": "m1", "role": "maintainer", "mode": "development", "via": "session"}))
        self.assertEqual(s.json("GET", "/workers")[0], 200)
        self.assertEqual(s.json("GET", "/api/board/workers/w1")[0], 200)
        st, hdrs, _ = self.srv.request("POST", "/api/auth/logout", headers=s.headers())
        self.assertEqual(st, 200)
        self.assertIn("Max-Age=0", hdrs["set-cookie"])
        self.assertEqual(s.json("GET", "/workers")[0], 401)  # 지운 세션은 다시 못 씀
        self.assertEqual(Session(self.srv).json("GET", "/workers", headers={"Cookie": "workspace_session=" + "0" * 64})[0], 401)

    # 기준 S2 가운데 역할까지: 요청마다 역할(viewer·operator·maintainer)을 확인해 모자라면 403 forbidden — 경로 종류마다 세 역할로.
    # 제어 소유권(임대·우선순위)은 managers/mission/lib/mission/test/test_core.cpp 의 test_priority·test_hold
    def test_role_matrix(self):
        sample = [  # (메서드, 경로, 본문, 필요한 권한)
            ("GET", "/workers", None, "read"), ("GET", "/api/board/system", None, "read"), ("GET", "/api/mode", None, "read"),
            ("GET", "/logs/workers/w1?lines=1", None, "read"), ("GET", "/api/panels", None, "read"),
            ("GET", "/api/ui", None, "read"), ("GET", "/workers/w1/io", None, "read"),
            ("POST", "/workers/w2/command", {"cmd": "x"}, "operate"), ("POST", "/api/board/workers/w2/command", {"cmd": "y"}, "operate"),
            ("POST", "/workers/w1/start", None, "maintain"), ("POST", "/workers/w1/stop", None, "maintain"),
            ("PUT", "/workers/w1/config", {"a": 1}, "maintain"), ("PUT", "/workers/w1/autostart", {"autostart": True}, "maintain"),
            ("POST", "/workers/w1/presets", {"name": "x"}, "maintain"),
            ("GET", "/system/product-build", None, "maintain"),
        ]
        allowed = {"viewer": {"read"}, "operator": {"read", "operate"}, "maintainer": {"read", "operate", "maintain"}}
        for name, role in ROLES.items():
            s = Session(self.srv)
            self.assertEqual(s.login(name, PASSWORDS[name])[0], 200)
            for method, path, body, need in sample:
                with self.subTest(user=name, method=method, path=path):
                    st, obj, _ = s.json(method, path, body)
                    if need in allowed[role]:
                        self.assertLess(st, 300, obj)
                    else:
                        self.assertEqual(st, 403, obj)
                        self.assertEqual(obj["error"]["code"], "forbidden")
                        self.assertIn("role " + role, obj["error"]["message"])

    def test_streams_auth(self):
        """/streams: /workers/{id}/stream과 같은 규칙(읽기 권한, 쿠키 세션 또는 ?token=)"""
        tok = AUTH_USERS_TOKEN[self.data]
        v = Session(self.srv)
        self.assertEqual(v.login("v1", PASSWORDS["v1"])[0], 200)
        for path, headers in (("/api/board/streams?ids=s1", v.headers()), ("/streams?ids=s1&token=" + tok, None),
                              ("/workers/s1/stream?token=" + tok, None)):
            with self.subTest(path=path.split("token=")[0]):
                s = SSE(self.srv.port, path, headers=headers)
                try:
                    self.assertEqual(s.status, 200)
                    self.assertEqual(s.block(), "retry: 2000")
                finally:
                    s.close()
        for path, headers in (("/streams?ids=s1&token=nope", None),
                              ("/streams?ids=s1", {"Cookie": "workspace_session=" + "0" * 64})):
            st, _, _ = self.srv.request("GET", path, headers=headers)
            self.assertEqual(st, 401)

    def test_bearer_token(self):
        tok = AUTH_USERS_TOKEN[self.data]
        s = Session(self.srv, token=tok)
        st, obj, _ = s.json("GET", "/api/auth/me")
        self.assertEqual((st, obj["name"], obj["role"], obj["via"]), (200, "m1", "maintainer", "token"))
        self.assertEqual(s.json("POST", "/workers/w1/start")[0], 202)
        self.assertEqual(self.srv.json("GET", "/workers?token=" + tok)[0], 200)  # EventSource용(GET만)
        self.assertEqual(self.srv.json("POST", "/workers/w1/start?token=" + tok)[0], 401)
        self.assertEqual(Session(self.srv, token=tok[:-1] + "x").json("GET", "/workers")[0], 401)
        # 틀린 토큰이면 쿠키가 맞아도 익명(섞어 쓰지 않음)
        c = Session(self.srv)
        c.login("v1", PASSWORDS["v1"])
        c.token = "nope"
        self.assertEqual(c.json("GET", "/workers")[0], 401)
        # 다른 토큰을 만들고 지우면 다시 시작하지 않아도 바로(1 s 안팎) 거절
        r = gw_cli(self.data, "token", "add", "o1", "tmp")
        self.assertEqual(r.returncode, 0, r.stderr)
        t2 = r.stdout.strip()
        self.assertEqual(len(t2), 64)
        self.assertNotIn(t2, slurp(os.path.join(self.data, "config", "users.json")))  # 파일에는 해시만
        s2 = Session(self.srv, token=t2)
        self.assertTrue(wait_for(lambda: s2.json("GET", "/workers")[0] == 200, 5))
        self.assertEqual(s2.json("POST", "/workers/w1/start")[0], 403)  # o1은 operator
        self.assertEqual(gw_cli(self.data, "token", "del", "o1", "tmp").returncode, 0)
        self.assertTrue(wait_for(lambda: s2.json("GET", "/workers")[0] == 401, 5))
        self.assertEqual(s.json("GET", "/workers")[0], 200)  # 다른 토큰은 그대로

    def test_users_file_reload(self):
        """사용자 파일을 바꾸면 다시 시작하지 않아도 반영: 새 사용자, 비밀번호 바꿈·지움은 그 세션을 끝냄(기준 S13 — 비밀번호 변경 때 폐기)"""
        # 다시 읽었는지는 /health?detail=1의 사용자 수로 본다(로그인을 되풀이하면 실패 제한에 걸림)
        tok = AUTH_USERS_TOKEN[self.data]
        n = users_count(self.srv, tok)
        add_user(self.data, "late", "viewer", "late-pass-1")
        self.assertTrue(wait_for(lambda: users_count(self.srv, tok) == n + 1, 5))
        s = Session(self.srv)
        self.assertEqual(s.login("late", "late-pass-1")[0], 200)
        self.assertEqual(s.json("GET", "/workers")[0], 200)
        r = gw_cli(self.data, "user", "passwd", "late", stdin="late-pass-2\nlate-pass-2\n")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(wait_for(lambda: s.json("GET", "/workers")[0] == 401, 5))
        self.assertEqual(Session(self.srv).login("late", "late-pass-1")[0], 401)
        s2 = Session(self.srv)
        self.assertEqual(s2.login("late", "late-pass-2")[0], 200)
        self.assertEqual(gw_cli(self.data, "user", "del", "late").returncode, 0)
        self.assertTrue(wait_for(lambda: s2.json("GET", "/workers")[0] == 401, 5))
        self.assertEqual(users_count(self.srv, tok), n)
        # 설정 명령의 오류: 짧은 비밀번호, 다른 두 번, 있는 이름, 없는 역할
        for args, stdin in ((("user", "add", "x1", "viewer"), "short\nshort\n"), (("user", "add", "x1", "viewer"), "abcdefgh1\nabcdefgh2\n"),
                            (("user", "add", "m1", "viewer"), "abcdefgh1\nabcdefgh1\n"), (("user", "add", "x1", "admin"), "abcdefgh1\nabcdefgh1\n"),
                            (("user", "del", "nobody"), None), (("token", "add", "nobody", "t"), None)):
            r = gw_cli(self.data, *args, stdin=stdin)
            self.assertEqual(r.returncode, 1, (args, r.stdout, r.stderr))
        self.assertEqual(gw_cli(self.data, "user").returncode, 2)
        r = gw_cli(self.data, "user", "list")
        self.assertIn("m1\tmaintainer\tpassword\ttokens: ci", r.stdout)
        users = json.loads(slurp(os.path.join(self.data, "config", "users.json")))
        self.assertEqual(os.stat(os.path.join(self.data, "config", "users.json")).st_mode & 0o777, 0o600)
        m1 = [u for u in users["users"] if u["name"] == "m1"][0]
        self.assertTrue(m1["password_hash"].startswith("pbkdf2-sha256$1000$"))
        self.assertNotIn(PASSWORDS["m1"], json.dumps(users))

    def test_totp_login_and_recovery(self):
        """다중 인증(기준 S14): 고른 계정은 비밀번호 + 6자리 코드, 같은 코드 두 번 거절, 앱을 잃으면 장비 셸에서 off(복구)"""
        import base64, hashlib, hmac, struct, urllib.parse

        def code(secret, t):
            key = base64.b32decode(secret + "=" * (-len(secret) % 8))
            h = hmac.new(key, struct.pack(">Q", int(t) // 30), hashlib.sha1).digest()
            o = h[19] & 15
            return "%06d" % ((struct.unpack(">I", h[o:o + 4])[0] & 0x7fffffff) % 1000000)
        tok = AUTH_USERS_TOKEN[self.data]
        before = users_count(self.srv, tok)
        add_user(self.data, "mfa1", "maintainer", "mfa-pass-1")
        r = gw_cli(self.data, "user", "totp", "mfa1")
        self.assertEqual(r.returncode, 0, r.stderr)
        uri = r.stdout.strip()
        self.assertTrue(uri.startswith("otpauth://totp/Workspace:mfa1?"), uri)
        secret = urllib.parse.parse_qs(urllib.parse.urlparse(uri).query)["secret"][0]
        self.assertIn("mfa1\tmaintainer\tpassword\ttokens: -\tauthenticator", gw_cli(self.data, "user", "list").stdout)
        time.sleep(1.2)  # 사용자 파일 다시 읽기
        st, obj, _ = self.srv.json("POST", "/api/auth/login", {"name": "mfa1", "password": "mfa-pass-1"})
        self.assertEqual((st, obj["error"]["code"]), (401, "otp_required"))
        st, _, _ = self.srv.json("POST", "/api/auth/login", {"name": "mfa1", "password": "mfa-pass-1", "otp": "000000"
                                                             if code(secret, time.time()) != "000000" else "111111"})
        self.assertEqual(st, 401)
        c = code(secret, time.time())
        st, _, _ = self.srv.json("POST", "/api/auth/login", {"name": "mfa1", "password": "mfa-pass-1", "otp": c})
        self.assertEqual(st, 200)
        st, _, _ = self.srv.json("POST", "/api/auth/login", {"name": "mfa1", "password": "mfa-pass-1", "otp": c})
        self.assertEqual(st, 401)  # 같은 코드 다시
        st, _, _ = self.srv.json("POST", "/api/auth/login", {"name": "mfa1", "password": "wrong", "otp": code(secret, time.time())})
        self.assertEqual(st, 401)  # 코드가 맞아도 비밀번호가 틀리면
        # 복구: 장비 계정 셸에서 off → 비밀번호만으로 다시
        self.assertEqual(gw_cli(self.data, "user", "totp", "mfa1", "off").returncode, 0)
        time.sleep(1.2)
        st, _, _ = self.srv.json("POST", "/api/auth/login", {"name": "mfa1", "password": "mfa-pass-1"})
        self.assertEqual(st, 200)
        self.assertEqual(gw_cli(self.data, "user", "del", "mfa1").returncode, 0)
        self.assertTrue(wait_for(lambda: users_count(self.srv, tok) == before, 5))  # 다음 시험이 사용자 수를 센다

    def test_default_iterations(self):
        """반복 수를 정하지 않으면 200000(docs/gateway.md 3장)"""
        data = tempfile.mkdtemp(prefix="iter", dir=T["tmp"])
        env = dict(os.environ, WORKSPACE_DATA=data)
        env.pop("WORKSPACE_AUTH_ITERATIONS", None)
        r = subprocess.run([REST_BIN, "user", "add", "a1", "viewer"], input="pass-word-1\npass-word-1\n",
                           capture_output=True, text=True, env=env, timeout=120)
        self.assertEqual(r.returncode, 0, r.stderr)
        h = json.loads(slurp(os.path.join(data, "config", "users.json")))["users"][0]["password_hash"]
        self.assertTrue(h.startswith("pbkdf2-sha256$200000$"), h)


@unittest.skipUnless(REST_BIN, "C++ 게이트웨이 전용(신분 확인)")
class AuthLimits(unittest.TestCase):
    def test_rate_limit(self):
        """기준 S7(이 용도에서는 로그인 무차별 대입 방어만): 주소마다 5번 틀리면 30 s 막힘. X-Forwarded-For는 nginx 소켓(Unix)으로 온 것만 믿는다"""
        data = auth_data_dir()
        sock = os.path.join(data, "gw.sock")
        srv = Server(auth_env(data, WORKSPACE_GATEWAY_SOCKET=sock), name="ratelimit")
        try:
            for i in range(5):
                st, obj, _ = Session(srv).login("o1", "wrong-%d" % i)
                self.assertEqual(st, 401)
            st, obj, hdrs = Session(srv).login("o1", PASSWORDS["o1"])
            self.assertEqual((st, obj["error"]["code"]), (429, "too_many_requests"))
            self.assertTrue(1 <= int(hdrs["retry-after"]) <= 30)
            # TCP로 온 X-Forwarded-For는 무시(직접 붙은 쪽이 꾸밀 수 있음)
            st, _, _ = srv.request("POST", "/api/auth/login", {"name": "o1", "password": PASSWORDS["o1"]},
                                   headers={"X-Forwarded-For": "10.1.2.3"})
            self.assertEqual(st, 429)
            # nginx(Unix 소켓) 뒤의 다른 주소는 막히지 않음, 같은 주소는 막힘
            self.assertTrue(wait_for(lambda: os.path.exists(sock), 5))
            body = {"name": "o1", "password": PASSWORDS["o1"]}
            self.assertEqual(unix_json(sock, "POST", "/api/auth/login", body, {"X-Forwarded-For": "10.1.2.3"})[0], 200)
            for i in range(5):
                unix_json(sock, "POST", "/api/auth/login", {"name": "o1", "password": "bad"}, {"X-Forwarded-For": "10.9.9.9"})
            self.assertEqual(unix_json(sock, "POST", "/api/auth/login", body, {"X-Forwarded-For": "10.9.9.9"})[0], 429)
            self.assertEqual(unix_json(sock, "POST", "/api/auth/login", body, {"X-Forwarded-For": "10.1.2.4"})[0], 200)
        finally:
            srv.stop()
        lines = log_lines(data)
        self.assertIn("10.9.9.9", {l["remote"] for l in lines})
        self.assertIn("127.0.0.1", {l["remote"] for l in lines})

    def test_product_login_chosen_at_build(self):
        """제품 모드도 로그인은 빌드에서 고른 값(시작 셸이 WORKSPACE_AUTH로 넘김, docs/modes.md). 강제로 켜지 않는다.
        넣은 묶음(on)은 사용자 파일이 없으면 /health 말고 모두 503, 사용자를 넣으면 다시 시작 없이 열림"""
        data = tempfile.mkdtemp(prefix="prodoff", dir=T["tmp"])
        off = Server(auth_env(data, WORKSPACE_PRODUCT="1", WORKSPACE_AUTH="off"), name="prodoff")
        try:
            self.assertEqual(off.json("GET", "/workers")[0], 200)  # 로그인 없음
            self.assertEqual(off.json("GET", "/api/auth/me")[1]["auth"], "off")
            self.assertNotIn("forced on", slurp(off.log_path))
        finally:
            off.stop()
        data = tempfile.mkdtemp(prefix="prod", dir=T["tmp"])
        srv = Server(auth_env(data, WORKSPACE_PRODUCT="1", WORKSPACE_AUTH="on", WORKSPACE_LOG_LEVEL="INFO"), name="prodauth")
        try:
            self.assertEqual(srv.json("GET", "/health")[0], 200)
            self.assertEqual(srv.json("GET", "/api/board/health")[0], 200)
            for method, path in (("GET", "/workers"), ("GET", "/"), ("GET", "/kit.js"), ("GET", "/api/auth/me"),
                                 ("POST", "/api/auth/login"), ("PUT", "/api/mode")):
                with self.subTest(path=path):
                    st, obj, _ = srv.json(method, path)
                    self.assertEqual((st, obj["error"]["code"]), (503, "unavailable"))
            self.assertIn("no users in", slurp(srv.log_path))
            add_user(data, "m1", "maintainer", PASSWORDS["m1"])
            self.assertTrue(wait_for(lambda: srv.json("GET", "/workers")[0] == 401, 5))
            s = Session(srv)
            self.assertEqual(s.login("m1", PASSWORDS["m1"])[0], 200)
            self.assertEqual(s.json("GET", "/workers")[0], 200)
            self.assertEqual(srv.json("GET", "/workers")[0], 401)
        finally:
            srv.stop()


@unittest.skipUnless(REST_BIN, "C++ 게이트웨이 전용(모드)")
class AccessMode(unittest.TestCase):
    """모드는 배포 형태가 정하고 바꾸지 않는다(docs/modes.md)"""

    def test_mode_fixed(self):
        data = auth_data_dir()
        srv = Server(auth_env(data), name="mode")  # 워크스페이스: development
        try:
            m = Session(srv)
            m.login("m1", PASSWORDS["m1"])
            st, obj, _ = m.json("GET", "/api/mode")
            self.assertEqual((st, obj["mode"], obj["by"], obj["fixed"]), (200, "development", "workspace", True))
            self.assertEqual(m.json("GET", "/api/auth/me")[1]["mode"], "development")
            for method in ("PUT", "DELETE"):
                self.assertEqual(m.json(method, "/api/mode", {"mode": "operation"})[0], 405)
        finally:
            srv.stop()
        srv = Server(auth_env(data), name="mode2", dev=False)  # 운용(제품 동작을 미리 봄)
        try:
            s = Session(srv)
            s.login("v1", PASSWORDS["v1"])
            self.assertEqual(s.json("GET", "/api/mode")[1]["mode"], "operation")
        finally:
            srv.stop()
        srv = Server(dict(auth_env(data), WORKSPACE_PRODUCT="1", WORKSPACE_ACCESS_MODE="development"), name="mode3")
        try:
            s = Session(srv)
            s.login("v1", PASSWORDS["v1"])
            st, obj, _ = s.json("GET", "/api/mode")
            self.assertEqual((obj["mode"], obj["by"]), ("operation", "product"))  # 제품은 늘 운용
        finally:
            srv.stop()

    def test_bad_mode_env(self):
        with self.assertRaises(RuntimeError):
            Server({"WORKSPACE_ACCESS_MODE": "maint"}, name="modebad")

    def test_manager_resync(self):
        """process-manager가 다시 떠서 운용으로 돌아가면 gw.mgr가 게이트웨이 값(development)을 다시 알림"""
        data = tempfile.mkdtemp(prefix="modemgr", dir=T["tmp"])
        path = os.path.join(data, "sub-manager.sock")
        srv = Server({"WORKSPACE_DATA": data, "WORKSPACE_MANAGER_SOCKET": path}, name="modemgr")
        try:
            fake = SubManager(path)  # 운용 모드로 뜬 Manager
            try:
                self.assertTrue(wait_for(lambda: fake.count("set_access_mode") >= 1, 8))
                with fake.lock:
                    self.assertEqual([r for r in fake.ops if r.get("op") == "set_access_mode"][0]["mode"], "development")
            finally:
                fake.close()
        finally:
            srv.stop()


@unittest.skipUnless(REST_BIN, "C++ 게이트웨이 전용(명령 길)")
class CommandPathModes(unittest.TestCase):
    """운용/개발 모드 × 명령 종류, 보낸 곳 from(docs/command-path.md 2·3·5장 ①)"""

    def test_operation_vs_development(self):
        srv = Server(name="modes", dev=False)  # 신분 확인 꺼짐: 모두 화면
        need = (403, {"error": {"code": "forbidden", "message": "development mode required"}, "need": "development"})
        try:
            cmd = lambda c, wid="w2": srv.json("POST", "/workers/%s/command" % wid, {"cmd": c, "args": {}})[:2]
            # 운용 모드: 읽기·역할 명령만
            self.assertEqual(cmd("source.set_rate")[0], 200)
            self.assertEqual(T["w2"].requests[-1]["from"], "screen")
            self.assertEqual(cmd("source.get")[0], 200)
            self.assertEqual(cmd("stream.start")[0], 200)  # 워커 전용이지만 operate
            self.assertEqual(cmd("get_status")[0], 200)
            self.assertEqual(cmd("diag.dump"), need)       # 워커 전용
            self.assertEqual(cmd("no.such.cmd"), need)     # 계약에 없음
            self.assertEqual(cmd("source.set_rate", "w1"), need)  # 계약 없는 워커(가짜 Manager가 계약을 안 줌)
            self.assertEqual(cmd("get_status", "w1")[0], 200)
            for method, path, body in (("POST", "/workers/w1/start", None), ("POST", "/workers/w1/stop", None),
                                       ("PUT", "/workers/w1/config", {"k": 1}), ("PUT", "/workers/w1/autostart", True),
                                       ("POST", "/workers/w1/presets", {"name": "a"}), ("PUT", "/connections", {})):
                with self.subTest(method=method, path=path):
                    self.assertEqual(srv.json(method, path, body)[:2], need)
            self.assertEqual(srv.json("GET", "/connections")[0], 200)
            self.assertEqual(srv.json("GET", "/api/board/workers/w1/config")[0], 200)  # 읽기는 그대로
            # 없는 경로·메서드는 모드보다 먼저 404/405
            self.assertEqual(srv.json("POST", "/workers/w1/nothing")[0], 404)
            self.assertEqual(srv.json("DELETE", "/workers/w1")[0], 405)
        finally:
            srv.stop()
        srv = Server(name="modes-dev")  # 개발 모드(워크스페이스 기본): 전부
        try:
            cmd = lambda c, wid="w2": srv.json("POST", "/workers/%s/command" % wid, {"cmd": c, "args": {}})[:2]
            self.assertEqual(cmd("diag.dump")[0], 200)
            self.assertEqual(srv.json("POST", "/workers/w1/start")[0], 202)
            n = len(T["mgr"].requests)
            st, obj, _ = srv.json("PUT", "/api/board/connections", {"commanders": {"w2": ["w1"]}})
            self.assertEqual(st, 200)
            self.assertIn({"op": "set_connections", "connections": {"commanders": {"w2": ["w1"]}}}, T["mgr"].requests[n:])
        finally:
            srv.stop()

    def test_remote_token_from(self):
        data = auth_data_dir()
        srv = Server(auth_env(data), name="remote", dev=False)
        try:
            m = Session(srv, token=AUTH_USERS_TOKEN[data])  # m1의 토큰 "ci"
            self.assertEqual(m.json("POST", "/workers/w2/command", {"cmd": "source.set_rate", "args": {}})[0], 200)
            self.assertEqual(T["w2"].requests[-1]["from"], "remote:ci")
            s = Session(srv)
            s.login("o1", PASSWORDS["o1"])
            self.assertEqual(s.json("POST", "/workers/w2/command", {"cmd": "source.set_rate", "args": {"from": "x"}})[0], 200)
            self.assertEqual(T["w2"].requests[-1]["from"], "screen")
            self.assertEqual(s.json("POST", "/workers/w2/command", {"cmd": "diag.dump"})[0], 403)  # 운용 모드
        finally:
            srv.stop()


class MissionRoute(unittest.TestCase):
    """명령 입구(managers/mission/design.md 2장): 역할 mission을 내보내는 매니저가 있으면 읽기가 아닌 워커 명령은 그리로"""

    def test_through_mission(self):
        T["mgr"].mission = True
        mm = None
        srv = Server(name="mission")
        try:
            # 설치됐는데 떠 있지 않음(명령 소켓 없음): 503, 우회하지 않음. 읽기 명령은 늘 바로
            st, obj, _ = srv.json("POST", "/workers/w2/command", {"cmd": "source.set_rate", "args": {"hz": 1}})
            self.assertEqual((st, obj["error"]["code"]), (503, "unavailable"))
            self.assertIn("mm is not running", obj["error"]["message"])
            n = len(T["w2"].requests)
            self.assertEqual(srv.json("POST", "/workers/w2/command", {"cmd": "source.get"})[0], 200)
            self.assertEqual(T["w2"].requests[n:], [{"cmd": "source.get", "args": {}, "from": "screen"}])
            # 떠 있음: mission.send로 넘기고 그 답을 그대로
            mm = FakeCommandWorker(os.path.join(T["data"], "run", "cmd", "mm.sock"), "mm")
            st, obj, _ = srv.json("POST", "/workers/w2/command", {"cmd": "source.set_rate", "args": {"hz": 2}})
            self.assertEqual(st, 200)
            sent = json.loads(json.dumps(mm.requests[-1]))
            deadline = sent["args"].pop("deadline_ms")  # 게이트웨이의 남은 시간(명령 상한 − 답 몫 200 ms, 기준 B13)
            self.assertEqual(sent, {"cmd": "mission.send", "from": "screen",
                                    "args": {"target": "w2", "cmd": "source.set_rate", "args": {"hz": 2}}})
            self.assertEqual(deadline, max(100, int(COMMAND_TIMEOUT * 1000) - 200))
            self.assertEqual(obj["cmd"], "mission.send")
            self.assertEqual(len(T["w2"].requests), n + 1)  # 워커에 바로 가지 않음
        finally:
            T["mgr"].mission = False
            srv.stop()
            if mm:
                mm.close()


    @unittest.skipUnless(REST_BIN, "C++ 게이트웨이 전용(감싸기 판정)")
    def test_wrapped_send_is_judged(self):
        """명령 입구에 직접 보낸 mission.send 도 안쪽 명령을 직접 보낼 때와 같이 판정(운용 모드 403·확인 428).
        2026-12-17 점검: 바깥 mission.send 만 보고 넘겨 운용에서 워커 전용·confirm 명령이 그대로 나갔다"""
        T["mgr"].mission = True
        srv = Server(name="mwrap", dev=False)  # 운용 모드
        mm = FakeCommandWorker(os.path.join(T["data"], "run", "cmd", "mm.sock"), "mm")
        try:
            def send(inner, **extra):
                n = len(mm.requests)
                body = {"cmd": "mission.send", "args": {"target": "w2", "cmd": inner, "args": {}}}
                body.update(extra)
                st, obj, _ = srv.json("POST", "/workers/mm/command", body)
                return st, (obj.get("error") or {}).get("code"), len(mm.requests) - n
            self.assertEqual(srv.json("POST", "/workers/w2/command", {"cmd": "diag.dump"})[0], 403)  # 직접: 기준
            self.assertEqual(send("diag.dump"), (403, "forbidden", 0))      # 워커 전용: 운용에서 막힘
            self.assertEqual(send("source.reset"), (428, "confirmation_required", 0))  # confirm: 표시 없음
            self.assertEqual(send("source.reset", confirmed=True)[::2], (200, 1))      # 표시 있음: 넘김
            self.assertEqual(send("source.set_rate")[::2], (200, 1))                   # 역할 명령: 넘김
            # 모양이 틀린 감싸기는 판정하지 않고 mission 이 bad_request(게이트웨이는 그대로 넘김)
            self.assertEqual(srv.json("POST", "/workers/mm/command", {"cmd": "mission.send", "args": {"target": 1}})[0], 200)
        finally:
            T["mgr"].mission = False
            srv.stop()
            mm.close()
        # 개발 모드에서도 단일 모듈 단축 이름(send·reset)으로 confirm 428 을 우회할 수 없다
        T["mgr"].mission = True
        d_srv = Server(name="mwrapdev", dev=True)
        mm2 = FakeCommandWorker(os.path.join(T["data"], "run", "cmd", "mm.sock"), "mm")
        try:
            self.assertEqual(d_srv.json("POST", "/workers/w2/command", {"cmd": "reset"})[0], 428)
            self.assertEqual(d_srv.json("POST", "/workers/mm/command",
                                        {"cmd": "send", "args": {"target": "w2", "cmd": "source.reset", "args": {}}})[0], 428)
            self.assertEqual(d_srv.json("POST", "/workers/mm/command",
                                        {"cmd": "mission.send", "args": {"target": "w2", "cmd": "reset", "args": {}}})[0], 428)
            self.assertEqual(d_srv.json("POST", "/workers/mm/command",
                                        {"cmd": "send", "args": {"target": "w2", "cmd": "reset", "args": {}}, "confirmed": True})[0], 200)
        finally:
            T["mgr"].mission = False
            d_srv.stop()
            mm2.close()


@unittest.skipUnless(REST_BIN, "C++ 게이트웨이 전용(명령 기록)")
class CommandLog(unittest.TestCase):
    def test_log_lines(self):
        data = auth_data_dir()
        tok = AUTH_USERS_TOKEN[data]
        srv = Server(auth_env(data), name="cmdlog", dev=False)
        try:
            Session(srv).login("m1", "secret-wrong-pass")       # 틀린 비밀번호(있는 이름)
            Session(srv).login("ghost-name", "another-secret")   # 없는 이름: 이름도 남기지 않음
            o = Session(srv)
            o.login("o1", PASSWORDS["o1"])
            self.assertEqual(o.json("POST", "/workers/w2/command", {"cmd": "source.set_rate", "args": {"password": "argsecret"}})[0], 200)
            self.assertEqual(o.json("POST", "/workers/w2/command", {"cmd": "get_status"})[0], 200)  # 읽기: 기록 안 함
            self.assertEqual(o.json("POST", "/workers/w2/command", {"cmd": "source.get"})[0], 200)  # 계약의 read: 기록 안 함
            self.assertEqual(o.json("POST", "/workers/w1/start")[0], 403)
            m = Session(srv, token=tok)
            self.assertEqual(m.json("PUT", "/workers/w1/config?token=" + tok, {"key": "v"})[0], 403)  # 운용 모드
            self.assertEqual(m.json("POST", "/workers/w1/stop")[0], 403)  # 운용
            self.assertEqual(srv.json("POST", "/workers/w1/start")[0], 401)
            for _ in range(3):
                o.json("GET", "/workers")  # 읽기는 남기지 않음
            self.assertEqual(srv.request("POST", "/api/auth/logout", headers=o.headers())[0], 200)
            # 로그인 켬이면 익명 /health?detail=1 은 내부 gateway 상세를 숨기고, 인증된 요청에만 내보낸다
            st0, obj0, _ = srv.json("GET", "/health?detail=1")
            self.assertEqual(st0, 200)
            self.assertNotIn("gateway", obj0)
            st, obj, _ = m.json("GET", "/health?detail=1")
            g = obj["gateway"]
            self.assertEqual((g["auth"], g["mode"]["mode"], g["log"]["dropped"]), ("on", "operation", 0))
            self.assertTrue(wait_for(lambda: m.json("GET", "/health?detail=1")[1]["gateway"]["log"]["written"] >= 9, 5))
        finally:
            srv.stop()
        lines = log_lines(data)
        keys = {"t", "user", "role", "mode", "remote", "method", "path", "cmd", "from", "code", "ms", "rid"}
        for l in lines:
            self.assertEqual(set(l), keys, l)
            self.assertRegex(l["rid"], r"^[0-9a-f]{16}$")  # nginx 없이 직접: 게이트웨이가 만든 요청 ID
        got = [(l["user"], l["role"], l["mode"], l["method"], l["path"], l["cmd"], l["code"]) for l in lines]
        self.assertEqual(got, [
            ("m1", "-", "operation", "POST", "/api/auth/login", "login", 401),
            ("?", "-", "operation", "POST", "/api/auth/login", "login", 401),
            ("o1", "operator", "operation", "POST", "/api/auth/login", "login", 200),
            ("o1", "operator", "operation", "POST", "/workers/w2/command", "source.set_rate", 200),
            ("o1", "operator", "operation", "POST", "/workers/w1/start", None, 403),
            ("m1", "maintainer", "operation", "PUT", "/workers/w1/config", "set_config", 403),
            ("m1", "maintainer", "operation", "POST", "/workers/w1/stop", "stop", 403),
            ("-", "-", "operation", "POST", "/workers/w1/start", None, 401),
            ("o1", "operator", "operation", "POST", "/api/auth/logout", "logout", 200),
        ])
        self.assertEqual({l["remote"] for l in lines}, {"127.0.0.1"})
        self.assertEqual([l["from"] for l in lines if l["cmd"] == "source.set_rate"], ["screen"])  # 세션 = 화면
        self.assertEqual({l["from"] for l in lines if l["cmd"] != "source.set_rate"}, {None})
        text = log_text(data)
        for secret in list(PASSWORDS.values()) + [tok, "secret-wrong-pass", "another-secret", "ghost-name", "argsecret", "token="]:
            self.assertNotIn(secret, text)
        name = os.listdir(os.path.join(data, "records", "gateway"))
        self.assertEqual(len(name), 1)
        self.assertRegex(name[0], r"^gateway-[0-9a-f]{8}\.jsonl$")
        self.assertFalse([f for f in os.listdir(os.path.join(data, "records")) if f.endswith(".jsonl")])  # logger 폴더와 나눔
        self.assertEqual(os.stat(os.path.join(data, "records", "gateway", name[0])).st_mode & 0o777, 0o600)


@unittest.skipUnless(REST_BIN, "C++ 게이트웨이 전용(Manager 캐시)")
class ManagerCache(unittest.TestCase):
    def test_cache(self):
        data = tempfile.mkdtemp(prefix="cache", dir=T["tmp"])
        path = os.path.join(data, "sub-manager.sock")
        fake = SubManager(path)
        srv = Server({"WORKSPACE_DATA": data, "WORKSPACE_MANAGER_SOCKET": path}, name="cache")
        try:
            detail = lambda: srv.json("GET", "/health?detail=1")[1]["gateway"]["cache"]
            self.assertTrue(wait_for(lambda: detail()["fresh"], 8), detail())
            # 직접 부른 답과 같은 모양(GET /workers는 list 순서 그대로)
            lists = fake.count("list")
            for _ in range(10):
                st, _, body = srv.request("GET", "/workers")
                self.assertEqual(st, 200)
                self.assertEqual(json.loads(body), fake.workers)
            self.assertEqual(body.decode(), json.dumps(fake.workers, ensure_ascii=False))
            self.assertEqual(srv.json("GET", "/api/board/workers/w1")[1], fake.workers[1])
            self.assertEqual(srv.json("GET", "/system")[1], fake.system)
            self.assertEqual(fake.count("list"), lists)  # 화면 요청이 Manager list로 가지 않음
            self.assertEqual(fake.count("system"), 0)
            # 없는 워커는 Manager에 직접(not_found)
            self.assertEqual(srv.json("GET", "/workers/nope")[0], 404)
            # Manager가 잠깐 멈춤: 3 s 안에는 캐시로 바로 답한다
            fake.stall = True
            t0 = time.monotonic()
            self.assertEqual(srv.json("GET", "/workers")[0], 200)
            self.assertLess(time.monotonic() - t0, 0.5)
            # 오래되면 직접 묻는다(지금처럼): 멈춘 Manager라 응답 상한(2 s) 뒤 503
            time.sleep(3.3)
            self.assertFalse(detail()["fresh"])
            st, obj, _ = srv.json("GET", "/workers")
            self.assertEqual((st, obj["error"]["code"]), (503, "unavailable"))
            fake.stall = False
            self.assertTrue(wait_for(lambda: detail()["fresh"], 10))
            self.assertEqual(srv.json("GET", "/workers")[1], fake.workers)
            # 쓰기는 늘 직접
            n = fake.count("start")
            self.assertEqual(srv.json("POST", "/workers/w1/start")[0], 202)
            self.assertEqual(fake.count("start"), n + 1)
        finally:
            srv.stop()
            fake.close()

    def test_cache_off(self):
        data = tempfile.mkdtemp(prefix="nocache", dir=T["tmp"])
        path = os.path.join(data, "sub-manager.sock")
        fake = SubManager(path)
        srv = Server({"WORKSPACE_DATA": data, "WORKSPACE_MANAGER_SOCKET": path, "WORKSPACE_GATEWAY_CACHE": "0"}, name="nocache")
        try:
            for _ in range(3):
                self.assertEqual(srv.json("GET", "/workers")[1], fake.workers)
            self.assertEqual(fake.count("list"), 3)
            self.assertEqual(fake.count("subscribe"), 0)
            self.assertIsNone(srv.json("GET", "/health?detail=1")[1]["gateway"]["cache"])
        finally:
            srv.stop()
            fake.close()


SETTINGS_ENV = (
    "# 머리 주석\n"
    "## 화면\n"
    "# 화면 제목\n"
    "#WORKSPACE_UI_TITLE=Workspace\n"
    "WORKSPACE_REST_PORT=8080\n"
    "\n"
    "## 로그\n"
    "# 로그 수준\n"
    "WORKSPACE_LOG_LEVEL=WARNING\n"
    "OTHER=1\n"
)


class Settings(unittest.TestCase):
    """워크스페이스 설정 GET·PUT /workspace/settings(ui/workspace-screen.md 2장, docs/gateway.md 3장)"""

    @classmethod
    def setUpClass(cls):
        # 정의는 실제 파일(install/config/workspace-settings.json)을 쓴다. 워크스페이스 뿌리는 따로(다른 읽기 시험과 섞이지 않게)
        cls.root = tempfile.mkdtemp(prefix="setroot", dir=T["tmp"])
        dst = os.path.join(cls.root, "install", "config")
        os.makedirs(dst)
        shutil.copy(os.path.join(REPO, "install", "config", "workspace-settings.json"), dst)
        with open(os.path.join(dst, "workspace-settings.json"), encoding="utf-8") as f:
            cls.defn = json.load(f)

    def start(self, env=None, data=None, **kw):
        self.data = data or tempfile.mkdtemp(prefix="set", dir=T["tmp"])
        self.env_path = os.path.join(self.data, "config", "workspace.env")
        write(self.env_path, SETTINGS_ENV)
        os.chmod(self.env_path, 0o640)
        e = {"WORKSPACE_DATA": self.data, "WORKSPACE_ROOT": self.root, "WORKSPACE_MANAGER_SOCKET": T["mgr"].path}
        e.update(env or {})
        srv = Server(e, name="settings", **kw)
        self.addCleanup(srv.stop)
        return srv

    def fields(self, obj):
        return {f["key"]: f for g in obj["groups"] for f in g["fields"]}

    def test_get_shape(self):
        srv = self.start()
        st, obj, _ = srv.json("GET", "/workspace/settings")
        self.assertEqual(st, 200)
        self.assertEqual(list(obj), ["groups", "pending", "file", "product"])
        self.assertEqual([g["title"] for g in obj["groups"]], ["set.group0.title", "set.group1.title", "set.group2.title", "set.group3.title"])  # 글은 셸 팩(I6)
        self.assertEqual((obj["pending"], obj["file"], obj["product"]), ([], self.env_path, False))
        # 칸마다 정의 그대로 + value·effective·pending
        for g, dg in zip(obj["groups"], self.defn["groups"]):
            for f, df in zip(g["fields"], dg["fields"]):
                self.assertEqual({k: v for k, v in f.items() if k not in ("value", "effective", "pending")}, df)
                self.assertEqual(list(f)[-3:], ["value", "effective", "pending"])
        fs = self.fields(obj)
        self.assertNotIn("WORKSPACE_REST_PORT", fs)  # 화면이 끊길 수 있는 값은 없음
        self.assertEqual((fs["WORKSPACE_UI_TITLE"]["value"], fs["WORKSPACE_UI_TITLE"]["effective"]), (None, "Test WS"))
        self.assertEqual((fs["WORKSPACE_REST_COMMAND_TIMEOUT"]["value"], fs["WORKSPACE_REST_COMMAND_TIMEOUT"]["effective"]),
                         (None, COMMAND_TIMEOUT))
        self.assertEqual(fs["WORKSPACE_UI_MEDIA_URL"]["effective"], "http://{host}:8889/{path}")
        lv = fs["WORKSPACE_LOG_LEVEL"]
        self.assertEqual((lv["value"], lv["effective"], lv["pending"]), ("WARNING", "WARNING", False))
        hp = fs["WORKSPACE_HTTPS_PORT"]
        self.assertEqual((hp["value"], hp["effective"], hp["pending"]), (None, 8443, False))
        self.assertEqual(srv.json("GET", "/api/board/workspace/settings/")[1], obj)
        self.assertEqual(srv.json("POST", "/workspace/settings")[0], 405)

    def test_put_live(self):
        srv = self.start()
        st, obj, _ = srv.json("PUT", "/workspace/settings", {"WORKSPACE_UI_TITLE": "새 제목", "WORKSPACE_REST_COMMAND_TIMEOUT": 2})
        both = ["WORKSPACE_UI_TITLE", "WORKSPACE_REST_COMMAND_TIMEOUT"]
        self.assertEqual((st, obj), (200, {"saved": both, "live": both, "restart": [], "applied": both, "failed": {}}))
        self.assertEqual(srv.json("GET", "/api/ui")[1]["title"], "새 제목")  # 바로
        # 주석 줄을 풀어 그 자리에서 바꾸고, 없던 키는 끝에. 나머지·주석·순서·권한 그대로
        self.assertEqual(slurp(self.env_path), SETTINGS_ENV.replace("#WORKSPACE_UI_TITLE=Workspace", "WORKSPACE_UI_TITLE=새 제목")
                         + "WORKSPACE_REST_COMMAND_TIMEOUT=2\n")
        self.assertEqual(os.stat(self.env_path).st_mode & 0o777, 0o640)
        fs = self.fields(srv.json("GET", "/workspace/settings")[1])
        self.assertEqual((fs["WORKSPACE_UI_TITLE"]["value"], fs["WORKSPACE_UI_TITLE"]["effective"]), ("새 제목", "새 제목"))
        self.assertEqual(fs["WORKSPACE_REST_COMMAND_TIMEOUT"]["effective"], 2)
        # 영상 주소 틀도 바로
        self.assertEqual(srv.json("PUT", "/api/board/workspace/settings", {"WORKSPACE_UI_MEDIA_URL": "http://m:1/{path}"})[0], 200)
        self.assertEqual(srv.json("GET", "/api/ui")[1]["media"], {"url": "http://m:1/{path}"})
        # null·"" = 지움(기본값으로): 줄은 주석으로
        st, obj, _ = srv.json("PUT", "/workspace/settings", {"WORKSPACE_UI_TITLE": None, "WORKSPACE_UI_MEDIA_URL": ""})
        self.assertEqual(obj["saved"], ["WORKSPACE_UI_TITLE", "WORKSPACE_UI_MEDIA_URL"])
        self.assertEqual(srv.json("GET", "/api/ui")[1]["title"], "Workspace")
        text = slurp(self.env_path)
        self.assertIn("\n#WORKSPACE_UI_TITLE=새 제목\n", text)
        self.assertIn("\n#WORKSPACE_UI_MEDIA_URL=http://m:1/{path}\n", text)
        self.assertTrue(text.startswith("# 머리 주석\n## 화면\n# 화면 제목\n"))
        self.assertIsNone(self.fields(srv.json("GET", "/workspace/settings")[1])["WORKSPACE_UI_TITLE"]["value"])
        # 명령 기록에 남김
        self.assertTrue(wait_for(lambda: len([l for l in log_lines(self.data) if l.get("cmd") == "settings"]) == 3))
        line = [l for l in log_lines(self.data) if l.get("cmd") == "settings"][0]
        self.assertEqual((line["method"], line["code"]), ("PUT", 200))

    def test_no_restart_fields(self):
        """docs/live-settings.md: 모든 칸이 바로 적용(apply live), 다시 시작을 기다리는 칸 없음"""
        self.assertEqual({f["apply"] for g in self.defn["groups"] for f in g["fields"]}, {"live"})

    def test_put_log_level_and_https_live(self):
        """로그 수준은 게이트웨이·process-manager에 바로. HTTPS 칸은 nginx 뒤가 아니면 저장만 하고 failed "needs nginx" """
        srv = self.start()
        T["mgr"].requests.clear()
        st, obj, _ = srv.json("PUT", "/workspace/settings", {"WORKSPACE_LOG_LEVEL": "DEBUG", "WORKSPACE_HTTPS_PORT": "443"})
        self.assertEqual(st, 200)
        self.assertEqual((obj["saved"], obj["live"], obj["restart"], obj["applied"]),
                         (["WORKSPACE_LOG_LEVEL", "WORKSPACE_HTTPS_PORT"], ["WORKSPACE_LOG_LEVEL", "WORKSPACE_HTTPS_PORT"], [],
                          ["WORKSPACE_LOG_LEVEL"]))
        self.assertEqual(list(obj["failed"]), ["WORKSPACE_HTTPS_PORT"])
        self.assertIn("needs nginx", obj["failed"]["WORKSPACE_HTTPS_PORT"])
        self.assertIn({"op": "set_log_level", "level": "DEBUG"}, T["mgr"].requests)  # process-manager에도
        obj = srv.json("GET", "/workspace/settings")[1]
        self.assertEqual(obj["pending"], [])
        fs = self.fields(obj)
        self.assertEqual([fs["WORKSPACE_LOG_LEVEL"][k] for k in ("value", "effective", "pending")], ["DEBUG", "DEBUG", False])
        self.assertEqual([fs["WORKSPACE_HTTPS_PORT"][k] for k in ("value", "effective", "pending")], [443, 8443, False])
        # 바로 적용: 시작 수준(WARNING)에서는 안 남던 요청 줄(INFO)이 남음
        self.assertTrue(wait_for(lambda: '"GET /workspace/settings" 200' in slurp(srv.log_path), 5))
        self.assertIn("\nWORKSPACE_LOG_LEVEL=DEBUG\nOTHER=1\nWORKSPACE_HTTPS_PORT=443\n", slurp(self.env_path))
        srv.json("PUT", "/workspace/settings", {"WORKSPACE_LOG_LEVEL": "WARNING", "WORKSPACE_HTTPS_PORT": None})
        self.assertEqual(self.fields(srv.json("GET", "/workspace/settings")[1])["WORKSPACE_LOG_LEVEL"]["effective"], "WARNING")

    def test_no_login_setting(self):
        """로그인은 설정 탭에 없다(docs/modes.md: 워크스페이스는 늘 없음, 제품은 빌드에서 고름)"""
        srv = self.start(data=auth_data_dir())
        self.assertNotIn("WORKSPACE_AUTH", self.fields(srv.json("GET", "/workspace/settings")[1]))
        st, obj, _ = srv.json("PUT", "/workspace/settings", {"WORKSPACE_AUTH": "on"})
        self.assertEqual((st, obj["error"]["fields"]), (400, {"WORKSPACE_AUTH": "unknown setting"}))
        self.assertEqual(srv.json("GET", "/workers")[0], 200)  # 그대로 꺼짐
        self.assertEqual(srv.request("GET", "/api/auth/check")[0], 204)

    def test_bad_values(self):
        srv = self.start()
        before = slurp(self.env_path)
        st, obj, _ = srv.json("PUT", "/workspace/settings", {
            "WORKSPACE_UI_TITLE": 5, "WORKSPACE_REST_COMMAND_TIMEOUT": 100, "WORKSPACE_LOG_LEVEL": "LOUD",
            "WORKSPACE_HTTPS_PORT": 1.5, "WORKSPACE_REST_PORT": 1, "WORKSPACE_AUTH": "on"})
        self.assertEqual(st, 400)
        self.assertEqual(obj["error"]["code"], "bad_request")
        self.assertEqual(obj["error"]["fields"], {
            "WORKSPACE_UI_TITLE": "must be a string", "WORKSPACE_REST_COMMAND_TIMEOUT": "out of range (min 0.5, max 60)",
            "WORKSPACE_LOG_LEVEL": "must be one of DEBUG, INFO, WARNING, ERROR", "WORKSPACE_HTTPS_PORT": "must be an integer",
            "WORKSPACE_REST_PORT": "unknown setting", "WORKSPACE_AUTH": "unknown setting"})
        for body in ([1], "x", {"WORKSPACE_UI_TITLE": "a#b"}, {"WORKSPACE_REST_COMMAND_TIMEOUT": True},
                     {"WORKSPACE_REST_TOKEN": "t"}, {"WORKSPACE_HTTPS_PORT": 70000}):
            with self.subTest(body=body):
                st, obj, _ = srv.json("PUT", "/workspace/settings", body)
                self.assertEqual((st, obj["error"]["code"]), (400, "bad_request"))
                self.assertEqual("fields" in obj["error"], isinstance(body, dict))
        self.assertEqual(srv.request("PUT", "/workspace/settings", raw_body=b"{bad")[0], 400)
        self.assertEqual(slurp(self.env_path), before)  # 하나도 쓰지 않음
        self.assertEqual(srv.json("GET", "/api/ui")[1]["title"], "Test WS")

    def test_operation_mode(self):
        srv = self.start(dev=False)
        st, obj, _ = srv.json("PUT", "/workspace/settings", {"WORKSPACE_UI_TITLE": "x"})
        self.assertEqual((st, obj), (403, {"error": {"code": "forbidden", "message": "development mode required"}, "need": "development"}))
        self.assertEqual(srv.json("GET", "/workspace/settings")[0], 200)
        self.assertEqual(slurp(self.env_path), SETTINGS_ENV)

    def test_product(self):
        data = auth_data_dir()  # 제품은 신분 확인이 늘 켜짐: 관리자 토큰으로
        hdrs = {"Authorization": "Bearer " + AUTH_USERS_TOKEN[data]}
        srv = self.start(auth_env(data, WORKSPACE_PRODUCT="1"), data=data)
        st, obj, _ = srv.json("PUT", "/workspace/settings", {"WORKSPACE_UI_TITLE": "x"}, headers=hdrs)
        self.assertEqual((st, obj), (403, {"error": {"code": "forbidden", "message": "settings are locked in product"}}))
        st, obj, _ = srv.json("GET", "/workspace/settings", headers=hdrs)
        self.assertEqual((st, obj["product"]), (200, True))
        self.assertEqual(slurp(self.env_path), SETTINGS_ENV)

    def test_roles(self):
        data = auth_data_dir()
        srv = self.start(auth_env(data), data=data)
        viewer = Session(srv)
        viewer.login("v1", PASSWORDS["v1"])
        self.assertEqual(viewer.json("GET", "/api/board/workspace/settings")[0], 200)
        self.assertEqual(viewer.json("PUT", "/api/board/workspace/settings", {"WORKSPACE_UI_TITLE": "x"})[0], 403)
        self.assertEqual(srv.json("GET", "/workspace/settings")[0], 401)
        maint = Session(srv)
        maint.login("m1", PASSWORDS["m1"])
        self.assertEqual(maint.json("PUT", "/api/board/workspace/settings", {"WORKSPACE_UI_TITLE": "x"})[0], 200)


class MediaAuth(unittest.TestCase):
    """영상 로그인 판정(docs/media-auth.md): MediaMTX authMethod http가 부르는 보드 안 포트 POST /api/auth/media,
    nginx auth_request가 부르는 GET /api/auth/check"""

    def media(self, port, **body):
        req = dict({"user": "", "password": "", "token": "", "ip": "10.0.0.5", "action": "read", "path": "cam",
                    "protocol": "rtsp", "id": None, "query": ""}, **body)
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        try:
            c.request("POST", "/api/auth/media", body=json.dumps(req).encode(), headers={"Content-Type": "application/json"})
            r = c.getresponse()
            r.read()
            return r.status
        finally:
            c.close()

    def test_media_port(self):
        data = auth_data_dir()
        mport = free_port()
        srv = Server(dict(auth_env(data), WORKSPACE_MEDIA_AUTH_PORT=str(mport)), name="mediaauth")
        self.addCleanup(srv.stop)
        tok = AUTH_USERS_TOKEN[data]  # m1(maintainer)
        ah = {"Authorization": "Bearer " + tok}
        self.assertNotIn("gateway", srv.json("GET", "/health?detail=1")[1])
        self.assertEqual(srv.json("GET", "/health?detail=1", headers=ah)[1]["gateway"]["media_auth_port"], mport)
        self.assertEqual(self.media(mport, ip="127.0.0.1", action="publish"), 200)  # 보드 안 송출
        self.assertEqual(self.media(mport), 401)                                     # 자격 없음 → 물음
        self.assertEqual(self.media(mport, token=tok), 200)                          # Bearer·?token=
        self.assertEqual(self.media(mport, user="any", password=tok, protocol="srt"), 200)  # 비밀번호 자리에 토큰
        self.assertEqual(self.media(mport, user="any", password=tok, protocol="rtsp"), 200)  # 평문 RTSP 도 토큰은 허용
        self.assertEqual(self.media(mport, user="v1", password=PASSWORDS["v1"], protocol="rtsp"), 401)  # 평문 RTSP: 계정 비밀번호 거절
        self.assertEqual(self.media(mport, user="v1", password=PASSWORDS["v1"], protocol="hls"), 401)   # 평문 HLS: 계정 비밀번호 거절
        self.assertEqual(self.media(mport, user="v1", password=PASSWORDS["v1"], protocol="webrtc"), 200)  # WebRTC: 계정 이름+비밀번호
        self.assertEqual(self.media(mport, action="playback", token=tok), 200)
        self.assertEqual(self.media(mport, action="publish", token=tok), 403)        # 바깥 송출은 늘 거절
        self.assertEqual(self.media(mport, action="api", ip="10.0.0.5"), 403)
        self.assertEqual(self.media(mport, user="v1", password="wrong", ip="10.0.0.7", protocol="webrtc"), 401)
        # 틀리면 주소·계정마다 셈(로그인과 같은 5번 제한): 주소 잠금, 그리고 주소를 바꿔도 같은 계정 잠금
        for i in range(5):
            self.media(mport, token="bad-%d" % i, ip="10.0.0.9")
        self.assertEqual(self.media(mport, token=tok, ip="10.0.0.9"), 401)
        self.assertEqual(self.media(mport, token=tok, ip="10.0.0.8"), 200)
        for i in range(5):
            self.media(mport, user="o1", password="bad-%d" % i, ip="10.2.0.%d" % (i + 1), protocol="webrtc")
        self.assertEqual(self.media(mport, user="o1", password=PASSWORDS["o1"], ip="10.2.0.99", protocol="webrtc"), 401)
        # 본문이 이상하면 거절, 다른 경로는 없음
        c = http.client.HTTPConnection("127.0.0.1", mport, timeout=5)
        c.request("POST", "/api/auth/media", body=b"[1]")
        self.assertEqual(c.getresponse().status, 403)
        c.close()
        c = http.client.HTTPConnection("127.0.0.1", mport, timeout=5)
        c.request("GET", "/workers")
        self.assertEqual(c.getresponse().status, 404)
        c.close()
        # 화면 쪽 포트에는 /api/auth/media가 없음(보드 안 포트에서만)
        self.assertNotEqual(srv.request("POST", "/api/auth/media", {"ip": "127.0.0.1"})[0], 200)
        # MediaMTX 설정(docs/media-auth.md 1장): 로그인을 켰을 때만 authMethod http. 옛 파일(두 줄 없음)에는 덧붙임
        yml = os.path.join(data, "config", "mediamtx.yml")
        with open(yml, "w") as f:
            f.write("# 현장 주석\nlogLevel: info\nrtsp: true\n")
        srv2 = Server(dict(auth_env(data), WORKSPACE_MEDIA_AUTH_PORT=str(free_port())), name="mediaauth2")
        m2 = srv2.json("GET", "/health?detail=1", headers=ah)[1]["gateway"]["media_auth_port"]
        text = open(yml).read()
        self.assertIn("\nauthMethod: http\n", text)
        self.assertIn("\nauthHTTPAddress: http://127.0.0.1:%d/api/auth/media\n" % m2, text)
        self.assertTrue(text.startswith("# 현장 주석\nlogLevel: info\nrtsp: true\n"))
        self.assertEqual(self.media(m2, ip="10.1.1.1"), 401)
        srv2.stop()
        # 로그인 없음(워크스페이스·로그인 안 넣은 제품): 바깥도 모두 허락, MediaMTX는 게이트웨이에 묻지 않음
        srv3 = Server(dict(auth_env(data), WORKSPACE_AUTH="off", WORKSPACE_MEDIA_AUTH_PORT=str(free_port())), name="mediaauth3")
        self.addCleanup(srv3.stop)
        m3 = srv3.json("GET", "/health?detail=1")[1]["gateway"]["media_auth_port"]
        self.assertEqual(self.media(m3, ip="10.1.1.1"), 200)
        self.assertEqual(self.media(m3, ip="10.1.1.1", action="publish"), 200)  # 꺼짐은 예전과 같음
        self.assertIn("\nauthMethod: internal\n", open(yml).read())
        self.assertNotIn("authMethod: http", open(yml).read())

    def test_check(self):
        data = auth_data_dir()
        srv = Server(auth_env(data), name="authcheck")
        self.addCleanup(srv.stop)
        st, _, body = srv.request("GET", "/api/auth/check")
        self.assertEqual((st, body), (401, b""))
        self.assertEqual(srv.request("GET", "/api/auth/check", headers={"Authorization": "Bearer nope"})[0], 401)
        self.assertEqual(srv.request("GET", "/api/auth/check", headers={"Authorization": "Bearer " + AUTH_USERS_TOKEN[data]})[0], 204)
        s = Session(srv)
        s.login("v1", PASSWORDS["v1"])
        st, _, body = srv.request("GET", "/api/board/auth/check", headers=s.headers())
        self.assertEqual((st, body), (204, b""))
        self.assertEqual(srv.request("POST", "/api/auth/check")[0], 405)
        self.assertEqual(T["srv"].request("GET", "/api/auth/check")[0], 204)  # 로그인 꺼짐: 늘


if __name__ == "__main__":
    unittest.main()
