"""함수 실행 기록(dev/map) — Python 워커 틀(workers/_template/python/workspace_worker.py)의 안 지나던 길을 직접 부른다:
잘못된 명령줄(load_config 의 arg_error), 워크스페이스 밖 기본 소켓 자리(_runtime_dir_socket), 명령 서버의 fileno(select 에
넣을 때), 데이터 버스 소비자의 connected(붙기 전), 읽지 않는 구독자가 밀려 끊기는 발행(Publisher._drop).
매니저 아래 진짜 워커로는 이 길들이 안 나온다(시험·판은 늘 맞는 인자·WORKSPACE_DATA·읽는 구독자). cli_run.sh 가 부른다"""
import os
import shutil
import socket
import sys
import tempfile

sys.path.insert(0, "/src/workers/_template/python")
import workspace_worker as ww  # noqa: E402

d = tempfile.mkdtemp(prefix="pyprobe-")
try:
    try:
        ww.load_config(argv=["--bogus"])
    except ww.ConfigError as e:
        print("arg_error:", str(e)[:80])
    os.environ.pop("WORKSPACE_DATA", None)
    print("default socket:", ww.default_command_socket("probe"))
    srv = ww.CommandServer(os.path.join(d, "c.sock"), lambda cmd, args: ww.ok_reply({}))
    srv.open()
    print("fileno ok:", srv.fileno() >= 0)
    srv.close()
    print("framebus connected before connect:", ww.FramebusConsumer(os.path.join(d, "none.frames.sock")).connected())
    pub = ww.Publisher(os.path.join(d, "s.sock"), max_backlog=4096)
    pub.open()
    c = socket.socket(socket.AF_UNIX)
    c.connect(pub.path)
    pub.pump()
    for _ in range(4000):  # 구독자가 읽지 않는다 → 커널 버퍼가 차고 밀린 바이트가 max_backlog 를 넘으면 끊긴다
        pub.publish({"pad": "x" * 1000})
    print("dropped subscribers:", pub.dropped_subscribers)
    c.close()
    pub.close()
finally:
    shutil.rmtree(d, ignore_errors=True)
