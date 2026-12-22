"""실행 대조용 Python 부르기 기록(dev/map). PYTHONPATH 에 이 폴더를 넣고 DWMAP_TRACE=<폴더> 로 돌린다.
저장소(DWMAP_ROOT, 기본 /src) 안 코드의 (부른 함수, 불린 함수) 짝을 프로세스별 파일에 한 번씩 남긴다.
줄 모양: <부른 파일>\t<부른 첫 줄>\t<부른 이름>\t<불린 파일>\t<불린 첫 줄>\t<불린 이름>\t<d|v>
d = 바로 위 프레임이 저장소 코드, v = 표준 라이브러리 등 밖을 거쳐 불림(콜백·unittest 실행기)"""
import os
import sys
import threading

_D = os.environ.get("DWMAP_TRACE")
_ROOT = os.environ.get("DWMAP_ROOT", "/src").rstrip("/") + "/"
if _D:
    _seen = set()
    _lock = threading.Lock()
    _fh = None

    def _out():
        global _fh
        if _fh is None:
            _fh = open(os.path.join(_D, "p-%d-%s.txt" % (os.getpid(), os.path.basename(sys.argv[0] or "py"))), "a", buffering=1)
        return _fh

    def _prof(frame, event, arg):
        if event != "call":
            return
        co = frame.f_code
        if not co.co_filename.startswith(_ROOT):
            return
        back = frame.f_back
        via = "d" if back is not None and back.f_code.co_filename.startswith(_ROOT) else "v"
        while back is not None and not back.f_code.co_filename.startswith(_ROOT):
            back = back.f_back  # 표준 라이브러리를 거쳐 불린 것(콜백)은 저장소 쪽 부른 자리로
        bc = back.f_code if back is not None else None
        key = (bc, co, via)
        if key in _seen:
            return
        with _lock:
            if key in _seen:
                return
            _seen.add(key)
            a = (bc.co_filename[len(_ROOT):], bc.co_firstlineno, bc.co_name) if bc else ("-", 0, "-")
            _out().write("%s\t%d\t%s\t%s\t%d\t%s\t%s\n" % (a + (co.co_filename[len(_ROOT):], co.co_firstlineno, co.co_name, via)))

    sys.setprofile(_prof)
    threading.setprofile(_prof)
