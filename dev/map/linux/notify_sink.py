"""실행 대조(dev/map): systemd 알림 소켓 흉내. 받은 첫 WATCHDOG 줄을 표준 출력에 한 줄 쓰고 n 초 뒤 끝낸다.
    python3 notify_sink.py <소켓 경로> <초>"""
import socket, sys, time

path, secs = sys.argv[1], float(sys.argv[2])
s = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
s.bind(path)
s.settimeout(0.5)
end, shown = time.time() + secs, False
while time.time() < end:
    try:
        m = s.recv(65536).decode("utf-8", "replace")
    except socket.timeout:
        continue
    if m.startswith("WATCHDOG=1") and not shown:
        print(m[:300], flush=True)
        shown = True
