"""깨진 답 흉내(아키텍처 기준 Q7): 매니저마다 가짜 process-manager 를 붙여 **깨진 답·사건**을 계속 보낸다. Linux, 표준 라이브러리만.

가짜가 보내는 것(번갈아):
  - 요청의 답: ok 인데 data 없음 · data 가 수 · data 가 수 섞인 목록 · JSON 아님 · 반만 보내고 끊음 · 답 없이 끊음
  - 구독 사건: data 없음 · data 가 수·글·목록 · 칸 형이 다른 객체 · JSON 아님 · 모르는 사건
매니저는 그 동안 죽지 않고(get_status 에 답함) SIGTERM 에 0 으로 끝나야 한다.
보지 않는 것: 느린 답·매달림(시간 상한은 libworker 시험과 각 매니저 test_worker 가 본다).

    WORKSPACE_CHECK_OUT=/tmp/workspace-check/<저장소> python3 -m unittest dev/test_broken_replies.py -v   (dev/check.sh가 부른다)

빌드가 없으면 그 매니저는 건너뛴다.
"""
import glob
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

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import io_contract as ic  # noqa: E402
import test_io_output as tio  # noqa: E402

ww = tio.ww

REPLIES = [
    b'{"ok":true}\n',
    b'{"ok":true,"data":7}\n',
    b'{"ok":true,"data":[7,"x",{"id":7}]}\n',
    b'{"ok":true,"data":{"provides":7,"connections":7,"commanders":"x","config":7,"preset":7}}\n',
    b'not json\n',
    b'{"ok":tr',  # 반만 보내고 끊음
    b'',          # 답 없이 끊음
    b'[]\n',
    b'{"ok":"yes","data":null}\n',
]
EVENTS = [
    b'{"event":"worker_status"}\n',
    b'{"event":"worker_status","data":7}\n',
    b'{"event":"worker_status","data":"x"}\n',
    b'{"event":"worker_status","data":[1]}\n',
    b'{"event":"worker_status","data":{"id":7,"metrics":3,"integration":"x","actual_state":5,"libworker":9}}\n',
    b'{"event":"worker_status","data":{"id":"cam1","metrics":{"a":"x"},"integration":{"faults":7,"record":7,"payload":7}}}\n',
    b'{"event":"manager_status"}\n',
    b'{"event":"manager_status","data":"x"}\n',
    b'{"event":"manager_status","data":{"access_mode":7}}\n',
    b'{"event":"worker_removed"}\n',
    b'{"event":"worker_removed","data":[]}\n',
    b'{"event":"worker_removed","data":{"id":7}}\n',
    b'{"event":7}\n',
    b'{"event":"never_heard_of"}\n',
    b'7\n',
    b'not json\n',
]


class BrokenPm:
    """깨진 답만 하는 가짜 process-manager"""

    def __init__(self, path):
        self.path, self.stop, self.n, self.subs, self.lock = path, False, 0, 0, threading.Lock()
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.bind(path)
        self.sock.listen(32)
        self.sock.settimeout(0.1)
        self.th = threading.Thread(target=self.accept, daemon=True)
        self.th.start()

    def accept(self):
        while not self.stop:
            try:
                c, _ = self.sock.accept()
            except OSError:
                continue
            threading.Thread(target=self.serve, args=(c,), daemon=True).start()

    def serve(self, c):
        try:
            c.settimeout(2)
            buf = b""
            while b"\n" not in buf:
                chunk = c.recv(65536)
                if not chunk:
                    return
                buf += chunk
            try:
                op = json.loads(buf.split(b"\n", 1)[0]).get("op")
            except (ValueError, AttributeError):
                op = None
            if op == "subscribe":
                with self.lock:
                    self.subs += 1
                c.sendall(b'{"ok":true}\n')
                i = 0
                while not self.stop:
                    c.sendall(EVENTS[i % len(EVENTS)])
                    i += 1
                    if i % len(EVENTS) == 0:
                        time.sleep(0.05)
            else:
                with self.lock:
                    self.n += 1
                    r = REPLIES[self.n % len(REPLIES)]
                if r:
                    c.sendall(r)
        except OSError:
            pass
        finally:
            c.close()

    def close(self):
        self.stop = True
        self.th.join(2)
        self.sock.close()


def managers():
    return sorted(m for m in glob.glob(os.path.join(ic.ROOT, "managers", "*")) if os.path.exists(os.path.join(m, "CMakeLists.txt")))


def run_one(m, exe, listen_s=4.0):
    """돌려주는 것: (틀림 목록, 가짜가 받은 요청 수, 구독 수)"""
    errs = []
    io = ic.load_json(os.path.join(m, "io.json"))
    preset = ic.load_json(os.path.join(m, "presets", io.get("check", {}).get("preset", "default") + ".json"))
    tmp = tempfile.mkdtemp(prefix="broken-pm-")
    for d in ("run/cmd", "run/stream", "run/frames", "config"):
        os.makedirs(os.path.join(tmp, d))
    pm = BrokenPm(os.path.join(tmp, "pm.sock"))
    env = dict(os.environ, WORKSPACE_DATA=tmp, XDG_RUNTIME_DIR=tmp, WORKSPACE_ROOT=tmp, WORKSPACE_MANAGER_SOCKET=pm.path)
    env.pop("WORKSPACE_NOTIFY_SOCKET", None)
    wid = os.path.basename(m) + "-manager"
    cfg = os.path.join(tmp, wid + ".json")
    with open(cfg, "w") as f:
        json.dump({"id": wid, "config_version": 1, "config": preset["config"]}, f)
    log = open(os.path.join(tmp, "manager.log"), "w")
    proc = subprocess.Popen([exe, "--config", cfg], env=env, stdout=log, stderr=subprocess.STDOUT)
    old = {k: os.environ.get(k) for k in ("WORKSPACE_DATA", "XDG_RUNTIME_DIR")}
    os.environ.update(WORKSPACE_DATA=tmp, XDG_RUNTIME_DIR=tmp)
    try:
        sock = ww.default_command_socket(wid)
        if not tio.wait_for(lambda: ww.send_command(sock, "get_status").get("ok"), 10):
            errs.append("뜨지 않음(로그 %s)" % log.name)
            return errs, pm.n, pm.subs
        end = time.time() + listen_s
        while time.time() < end:
            if proc.poll() is not None:
                errs.append("깨진 답을 받다 죽음: 종료 코드 %s(로그 %s)" % (proc.returncode, log.name))
                return errs, pm.n, pm.subs
            time.sleep(0.1)
        if not ww.send_command(sock, "get_status").get("ok"):
            errs.append("get_status 에 답하지 않음(로그 %s)" % log.name)
    finally:
        for k, v in old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        if proc.poll() is None:
            proc.send_signal(signal.SIGTERM)
            try:
                rc = proc.wait(10)
                if rc != 0:
                    errs.append("SIGTERM 뒤 종료 코드 %s(로그 %s)" % (rc, log.name))
            except subprocess.TimeoutExpired:
                proc.kill()
                errs.append("SIGTERM 뒤 10 s 안에 안 끝남")
        log.close()
        pm.close()
        if not errs:
            shutil.rmtree(tmp, ignore_errors=True)
    return errs, pm.n, pm.subs


@unittest.skipUnless(sys.platform.startswith("linux"), "Linux only")
class BrokenReplies(unittest.TestCase):
    def test_managers_survive_broken_replies(self):
        ms = managers()
        self.assertTrue(ms)
        for m in ms:
            name = os.path.basename(m)
            exe = tio.find_exec(name, manager=True)
            with self.subTest(manager=name):
                if not exe:
                    print("\n%s: 빌드 없음, 건너뜀" % name)
                    continue
                errs, asked, subs = run_one(m, exe)
                self.assertEqual(errs, [], "%s-manager: %s" % (name, "; ".join(errs)))
                # 가짜에 실제로 닿았는지(안 닿았으면 아무것도 시험하지 않은 것)
                self.assertTrue(asked + subs > 0, "%s-manager 가 가짜 process-manager 에 한 번도 안 붙음" % name)


if __name__ == "__main__":
    unittest.main()
