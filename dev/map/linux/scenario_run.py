"""통로 실행 기록(dev/map) — 시험이 프로세스 안에서만 부르던 사건을 실 워크스페이스에서 소켓을 건너게 만든다.

시험(managers/*/test/test_worker.cpp)은 매니저를 실제로 띄우지만 스트림을 받는 쪽이 없어 사건 이름이 소켓을 안 건넌다.
실 워크스페이스는 게이트웨이가 모든 스트림을 받으므로 상황만 만들면 된다. 저장소가 아니라 그 워크스페이스 사본·데이터만 바꾼다.

    python3 scenario_run.py <REST 주소> <데이터 폴더> [operation]

상황(사건 이름):
  payload  payload.power 끄기·켜기(module_power), 없는 모듈·매니저(module_power_failed 후보)
  config   config.snapshot → config.restore(config_restored), config.versions(build_mismatch: 사본 실행 파일 ≠ BUILD)
  fault    규칙: 늘 참인 지표 조건 + 없는 명령 대응 → fault_raised·fault_action_failed, 조건 거짓으로 → fault_cleared,
           운용이면 max_actions 1 → fault_action_suppressed
  mission  우선순위 잡음(command_held), 표에 없는 보낸 곳(command_forbidden), 조건 안 맞음(개발 command_would_block ·
           운용 command_blocked), 대상 SIGSTOP + 큐 1(command_busy·command_timeout)
"""
import json
import os
import signal
import subprocess
import sys
import threading
import time
import urllib.request

BASE, DATA = sys.argv[1], sys.argv[2]
MODE = sys.argv[3] if len(sys.argv) > 3 else "development"  # development | prep(운용 판 준비, 개발 모드) | operation
OPERATION = MODE == "operation"
LOG = []


# 로그인 켠 판: 화면 = 세션 쿠키(screen), 원격 = 토큰(remote:<토큰 이름>). 값은 그 판이 만든 파일에서만 읽고 찍지 않는다
def _secret(name):
    try:
        with open(os.path.join(DATA, name)) as fh:
            return fh.read().strip()
    except OSError:
        return ""


TOKEN, SESSION = _secret(".dwmap_tok"), ""


def login():
    global SESSION
    req = urllib.request.Request(BASE + "/api/auth/login", method="POST", headers={"Content-Type": "application/json"},
                                 data=json.dumps({"name": "dwmap", "password": _secret(".dwmap_pw")}).encode())
    with urllib.request.urlopen(req, timeout=30) as r:
        SESSION = r.headers["Set-Cookie"].split(";", 1)[0].split("=", 1)[1]
    LOG.append(("auth", "login", "ok" if SESSION else "no cookie"))
    # 인증 앱을 켠 계정에 비밀번호만: otp_required
    req = urllib.request.Request(BASE + "/api/auth/login", method="POST", headers={"Content-Type": "application/json"},
                                 data=json.dumps({"name": "dwmapotp", "password": _secret(".dwmap_pw2")}).encode())
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            LOG.append(("auth", "login-otp", r.status))
    except urllib.error.HTTPError as e:
        LOG.append(("auth", "login-otp", e.code, e.read()[:120]))


def rest(method, path, body=None, remote=False):
    h = {"Content-Type": "application/json"}
    if remote:  # 토큰으로 온 요청 = 원격(remote:<토큰 이름>) — 화면보다 낮은 우선순위
        h["Authorization"] = "Bearer " + TOKEN
    elif SESSION:
        h["Cookie"] = "workspace_session=" + SESSION
    req = urllib.request.Request(BASE + path, method=method, data=None if body is None else json.dumps(body).encode(), headers=h)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"null")


def cmd(wid, c, args=None, remote=False, **extra):
    """명령은 게이트웨이 → mission(보낸 곳 screen, 토큰이면 remote:…) — mission 소켓은 아는 프로세스만 받는다"""
    st, obj = rest("POST", "/workers/%s/command" % wid, dict({"cmd": c, "args": args or {}}, **extra), remote=remote)
    LOG.append((wid, c, "remote" if remote else "screen", st, json.dumps(obj, ensure_ascii=False)[:160]))
    return st, obj


def set_config(wid, cfg):
    if OPERATION:  # 운용은 설정 쓰기가 막힘 — prep 이 미리 넣어 둠
        return
    st, obj = rest("PUT", "/workers/%s/config" % wid, cfg)
    LOG.append((wid, "config", st, json.dumps(obj, ensure_ascii=False)[:120]))
    time.sleep(4)  # 다시 띄움·설정 반영


def pid_of(wid):
    st, obj = rest("GET", "/workers/%s" % wid)
    return (obj or {}).get("pid")


def payload():
    cmd("payload-manager", "payload.list")
    cmd("payload-manager", "payload.power", {"module": "replay", "on": False})
    time.sleep(3)
    cmd("payload-manager", "payload.power", {"module": "replay", "on": True})
    cmd("payload-manager", "payload.power", {"module": "nosuch-module", "on": True})
    cmd("payload-manager", "payload.power", {"module": "mission-manager", "on": False})
    cmd("payload-manager", "payload.power", {"module": "noexe", "on": True})  # 실행 파일 없음: process-manager 가 거부
    time.sleep(3)


def config():
    cmd("config-manager", "config.versions")
    st, obj = cmd("config-manager", "config.snapshot", {"label": "dwmap"})
    time.sleep(2)
    st, obj = cmd("config-manager", "config.snapshots")
    snaps = ((obj or {}).get("data") or obj or {}).get("snapshots") or []
    if snaps:
        sid = snaps[-1].get("id") if isinstance(snaps[-1], dict) else snaps[-1]
        cmd("config-manager", "config.diff", {"id": sid})
        cmd("config-manager", "config.restore", {"id": sid}, confirmed=True)
    time.sleep(3)


FAULT_RULE = {"id": "dwmap_probe", "when": {"metric": {"worker": "example", "name": "source_rate_hz", "above": 50}},
              "severity": "warning", "text": "dwmap probe", "do": [{"target": "example", "cmd": "no.such_cmd"}],
              "stages": [{"after_s": 2, "severity": "error", "text": "dwmap probe still"}], "max_actions": 1, "window_s": 600}
MISSION_CFG = {"mission": {
    "queue": 1, "command_timeout_ms": 3000, "total_timeout_ms": 6000,
    "priority": {"origins": {"screen": 50, "remote:*": 20}, "roles": {"example": {"hold_ms": 4000}}},
    "conditions": [{"name": "dwmap-armed", "target": "example", "cmd": "source.boost",
                    "require": [{"worker": "example", "metric": "armed", "op": "==", "value": 1}]}]}}


def commanders():
    """autow 를 replay 의 명령하는 곳으로만 적는다 → autow 는 입구(mission.send)는 열리지만 example 로 가는 명령은 mission 이 거부(command_forbidden)"""
    st, view = rest("GET", "/connections")  # 답 = {path, connections: <파일 내용>, check, inputs …}
    view = (view or {}).get("data", view) if isinstance(view, dict) else {}
    cur = view.get("connections") if isinstance(view, dict) else None
    body = dict(cur if isinstance(cur, dict) else {}, commanders={"replay": ["autow"]})
    LOG.append(("connections", "commanders") + rest("PUT", "/connections", body))


def prep():
    """운용 판 준비(개발 모드): 고장 규칙·명령 규칙을 넣고, 운용으로 다시 띄울 때 저절로 켜지게"""
    set_config("fault-manager", {"fault": {"rules": [FAULT_RULE]}})
    set_config("mission-manager", MISSION_CFG)
    commanders()
    for w in ("example", "autow", "replay"):
        LOG.append((w, "autostart") + rest("PUT", "/workers/%s/autostart" % w, {"autostart": True}))


def fault():
    """내가 움직이는 지표(example source_rate_hz)로: 올리면 raised(+단계 escalated), 내리면 cleared, 다시 올리면
    운용에서 상한(max_actions 1) 넘어 suppressed. 대응은 없는 명령 → mission 이 거부(fault_action_failed, 운용이면 command_forbidden)"""
    set_config("fault-manager", {"fault": {"rules": [FAULT_RULE]}})
    for rnd in range(2):
        cmd("example", "source.set_rate", {"hz": 100})
        time.sleep(7)
        st, obj = cmd("fault-manager", "fault.list")
        for key in ((obj or {}).get("data") or obj or {}).get("active", {}):
            if not OPERATION:  # 개발: 잡아 둔 대응을 손으로 보냄(운용은 저절로)
                cmd("fault-manager", "fault.run_action", {"id": key}, confirmed=True)
            if rnd:
                cmd("fault-manager", "fault.ack", {"id": key})
        time.sleep(3)
        cmd("example", "source.set_rate", {"hz": 10})
        time.sleep(7)
    cmd("fault-manager", "fault.list")


def mission_cases():
    set_config("mission-manager", MISSION_CFG)
    cmd("example", "source.boost", {"hz": 60})                  # 조건 안 맞음: 개발 would_block(보냄 → 300 ms 임대가 갱신 없이 끝남: lease_expired) · 운용 blocked
    cmd("autow", "peer.set_rate", {"hz": 5})                     # autow → example: 운용 판은 사본 선언에서 그 명령을 뺐다 → forbidden
    cmd("example", "source.reset", confirmed=True)              # screen 이 example 역할을 4 s 잡음
    cmd("example", "source.normal", remote=True)                # 낮은 곳(remote:…): held
    time.sleep(5)
    pid = pid_of("example")
    if pid:  # 대상이 답을 안 하게: 하나는 보낸 채 기다림, 하나는 큐, 셋째는 busy, 큐의 것은 끝을 넘겨 timeout
        os.kill(pid, signal.SIGSTOP)
        ts = [threading.Thread(target=cmd, args=("example", "source.set_rate", {"hz": 7})) for _ in range(3)]
        for t in ts:
            t.start()
            time.sleep(0.3)
        for t in ts:
            t.join()
        os.kill(pid, signal.SIGCONT)
    time.sleep(3)


def main():
    if TOKEN:
        login()
    if MODE == "prep":
        prep()
        print("\n".join("\t".join(str(x) for x in row) for row in LOG))
        return
    if not OPERATION:
        commanders()
    for f in (payload, config, fault, mission_cases):
        try:
            f()
        except Exception as e:  # 한 상황이 틀려도 나머지는 돈다
            LOG.append((f.__name__, "error", repr(e)))
    set_config("mission-manager", {"mission": {}})
    set_config("fault-manager", {})
    for row in LOG:
        print("\t".join(str(x) for x in row))


if __name__ == "__main__":
    main()
