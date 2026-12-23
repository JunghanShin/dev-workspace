"""컨테이너 1번 프로세스 대신 고아를 거두는 감싸개(dev/map 실행 판).

`docker run … sleep infinity` 컨테이너는 1번이 좀비를 거두지 않는다. 그래서 끝난 셸이 좀비로 남고
`kill -0 <pid>` 가 여전히 성공해 '아직 산다'로 읽힌다(e2e 의 가짜 systemctl `is-active` → 고장 행렬 F09 가
'service shell did not exit' 로 실패). 장비의 systemd·init 은 거두므로 저장소 결함이 아니다.

    python3 reaper.py <명령> [인자…]   → 명령의 종료 코드
자식 거두미(PR_SET_CHILD_SUBREAPER)로 서서 명령 아래에서 고아가 된 프로세스를 모두 거둔다.
명령이 끝난 뒤 남은 고아는 TERM(10 s) → KILL 로 내리고 거둔 다음 명령의 종료 코드로 끝난다.
"""
import ctypes
import os
import sys

PR_SET_CHILD_SUBREAPER = 36


def main(argv):
    if not argv:
        print("usage: reaper.py <command> [args...]", file=sys.stderr)
        return 2
    if ctypes.CDLL(None, use_errno=True).prctl(PR_SET_CHILD_SUBREAPER, 1, 0, 0, 0) != 0:
        print("reaper: prctl failed", file=sys.stderr)
        return 2
    main_pid = os.fork()
    if main_pid == 0:
        os.execvp(argv[0], argv)
    rc = None
    while rc is None:
        try:
            pid, status = os.wait()
        except ChildProcessError:
            break
        if pid == main_pid:
            rc = os.waitstatus_to_exitcode(status)
    # 명령이 끝났는데 남은 것(중간에 실패한 e2e 가 띄워 둔 서비스 등)은 이 아래로 넘어온 고아 — 내리고 거둔다.
    # 남겨 두면 다음 판의 pgrep·포트·고정 키를 흐린다(이 감싸개 아래 판은 깨끗한 장비를 전제한다)
    import signal
    import time
    for sig, wait_s in ((signal.SIGTERM, 10), (signal.SIGKILL, 5)):
        left = _children()
        if not left:
            break
        for p in left:
            try:
                os.kill(p, sig)
            except ProcessLookupError:
                pass
        t0 = time.time()
        while _children() and time.time() - t0 < wait_s:
            try:
                os.waitpid(-1, os.WNOHANG)
            except ChildProcessError:
                break
            time.sleep(0.1)
    while True:
        try:
            os.wait()
        except ChildProcessError:
            break
    return 0 if rc is None else (rc if rc >= 0 else 128 - rc)


def _children():
    me = os.getpid()
    out = []
    for d in os.listdir("/proc"):
        if d.isdigit():
            try:
                with open(f"/proc/{d}/stat") as fh:
                    st = fh.read().rsplit(")", 1)[1].split()
                if int(st[1]) == me and st[0] != "Z":
                    out.append(int(d))
            except (OSError, IndexError, ValueError):
                pass
    return out


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
