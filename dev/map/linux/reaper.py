"""컨테이너 1번 프로세스 대신 고아를 거두는 감싸개(dev/map 실행 판).

`docker run … sleep infinity` 컨테이너는 1번이 좀비를 거두지 않는다. 그래서 끝난 셸이 좀비로 남고
`kill -0 <pid>` 가 여전히 성공해 '아직 산다'로 읽힌다(e2e 의 가짜 systemctl `is-active` → 고장 행렬 F09 가
'service shell did not exit' 로 실패). 장비의 systemd·init 은 거두므로 저장소 결함이 아니다.

    python3 reaper.py <명령> [인자…]   → 명령의 종료 코드
자식 거두미(PR_SET_CHILD_SUBREAPER)로 서서 명령 아래에서 고아가 된 프로세스를 모두 거둔다.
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
    while True:
        try:
            pid, status = os.wait()
        except ChildProcessError:
            break
        if pid == main_pid:
            rc = os.waitstatus_to_exitcode(status)
            # 남은 자식(서비스로 띄운 것)은 계속 거둔다 — 더 없으면 끝
    return 0 if rc is None else (rc if rc >= 0 else 128 - rc)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
