"""함수 실행 기록(dev/map) 11차 — Python 워커 틀(workers/_template/python/workspace_worker.py)의 안 지나던 갈래를 직접 지난다:
워크스페이스 밖 스트림·데이터 버스 기본 소켓 자리(_runtime_dir_socket), 명령 서버가 붙었다 아무 말 없이 끊은 손님·1 s 넘게
말 없는 손님을 내림(CommandServer._drop), 끊긴 구독자에게 밀린 것을 보내다 실패(Publisher._flush → _drop),
데이터 버스 소비자: latest 에서 밀린 프레임 반납(_send_release)·생산자가 끊음(close). 생산자는 판이 흉내(SEQPACKET + memfd).
  python3 /src/dev/map/linux/pyworker_probe11.py"""
import os
import shutil
import socket
import struct
import sys
import tempfile
import threading
import time

sys.path.insert(0, "/src/workers/_template/python")
import workspace_worker as ww  # noqa: E402

d = tempfile.mkdtemp(prefix="pyprobe11-")
try:
    os.environ.pop("WORKSPACE_DATA", None)
    print("stream socket:", os.path.basename(ww.default_stream_socket("probe")), "frames socket:",
          os.path.basename(ww.default_socket("probe", "frames")))
    # 명령 서버: 붙었다 바로 끊는 손님(받기 b"") + 1 s 넘게 말 없는 손님(시간 넘김)
    srv = ww.CommandServer(os.path.join(d, "c.sock"), lambda cmd, args: ww.ok_reply({}))
    srv.open()
    a = socket.socket(socket.AF_UNIX)
    a.connect(srv.path)
    b = socket.socket(socket.AF_UNIX)
    b.connect(srv.path)
    srv.serve(0.1)
    a.close()
    end = time.time() + 1.6
    while time.time() < end:
        srv.serve(0.1)
    print("command server conns after drop:", len(srv._conns))
    b.close()
    srv.close()
    # 발행: 구독자가 밀린 채 끊음 → 다음 펌프에서 보내기 실패 → 내림
    pub = ww.Publisher(os.path.join(d, "s.sock"), max_backlog=1 << 24)
    pub.open()
    c = socket.socket(socket.AF_UNIX)
    c.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4096)
    c.connect(pub.path)
    pub.pump()
    for _ in range(300):
        pub.publish({"pad": "x" * 1000})
    c.close()
    for _ in range(20):
        pub.publish({"pad": "y"})
        pub.pump()
    print("publisher subscribers after peer closed:", len(pub._subs))
    pub.close()
    # 데이터 버스: 가짜 생산자
    MAGIC, VER, FRAME = 0x53554246, 1, 1
    HELLO = struct.Struct("<7I16s")
    MSG = struct.Struct("<IiQqII")
    path = os.path.join(d, "probe.frames.sock")
    ls = socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET)
    ls.bind(path)
    ls.listen(1)
    releases = []

    def producer():
        s, _ = ls.accept()
        fd = os.memfd_create("probe11")
        os.ftruncate(fd, 4 * 64)
        s.sendmsg([HELLO.pack(MAGIC, VER, 4, 64, 8, 8, 8, b"GRAY8")],
                  [(socket.SOL_SOCKET, socket.SCM_RIGHTS, struct.pack("i", fd))])
        os.close(fd)
        for k in range(3):  # 한꺼번에 셋 → latest 는 앞 것을 반납
            s.send(MSG.pack(FRAME, k, k + 1, 0, 16, 0))
        s.settimeout(2)
        try:
            for _ in range(2):
                releases.append(MSG.unpack(s.recv(MSG.size))[0])
        except OSError:
            pass
        time.sleep(0.3)
        s.close()  # 끊음 → 소비자 next 가 DISCONNECTED
    t = threading.Thread(target=producer, daemon=True)
    t.start()
    fb = ww.FramebusConsumer(path, "latest")
    print("framebus connect:", fb.connect())
    got = []
    end = time.time() + 4
    while time.time() < end:
        f = fb.next(200)
        if f is ww.FramebusConsumer.DISCONNECTED:
            got.append("disconnected")
            break
        if f is not None:
            got.append(f.frame_id)
            fb.release(f)
    t.join(3)
    print("framebus frames:", got, "release msgs:", releases, "skipped:", fb.skipped)
finally:
    shutil.rmtree(d, ignore_errors=True)
