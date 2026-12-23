"""실행 대조용 Python 부르기 기록(dev/map). PYTHONPATH 에 이 폴더를 넣고 DWMAP_TRACE=<폴더> 로 돌린다.
저장소(DWMAP_ROOT, 기본 /src) 안 코드의 (부른 함수, 불린 함수) 짝을 프로세스별 파일에 한 번씩 남긴다.
줄 모양: <부른 파일>\t<부른 첫 줄>\t<부른 이름>\t<불린 파일>\t<불린 첫 줄>\t<불린 이름>\t<d|v>
d = 바로 위 프레임이 저장소 코드, v = 표준 라이브러리 등 밖을 거쳐 불림(콜백·unittest 실행기)"""
import os
import sys
import threading

_D = os.environ.get("DWMAP_TRACE")
_ROOT = os.environ.get("DWMAP_ROOT", "/src").rstrip("/") + "/"
# DWMAP_COPIES=1: 저장소(_ROOT) 밖에서 도는 우리 코드 사본(작업 사본·시험이 임시 폴더에 복사한 스크립트)도 절대 경로로 남긴다.
# 표준 라이브러리·설치된 패키지·이 기록기는 뺀다. 저장소 경로로 되돌리는 것은 대조 쪽(trace_cmp._rel, 꼬리 맞추기)
_COPIES = os.environ.get("DWMAP_COPIES") == "1"
_SKIP = tuple({os.path.realpath(p) + "/" for p in (sys.prefix, sys.base_prefix, sys.exec_prefix)} |
              {"/usr/lib/", "/usr/local/lib/", os.path.dirname(os.path.abspath(__file__)) + "/"})
_ours_cache = {}


def _ours(fn):
    r = _ours_cache.get(fn)
    if r is None:
        if fn.startswith(_ROOT):
            r = fn[len(_ROOT):]
        elif _COPIES and fn.startswith("/") and not fn.startswith(_SKIP) and "/site-packages/" not in fn \
                and "/dist-packages/" not in fn:
            r = fn
        else:
            r = ""
        _ours_cache[fn] = r
    return r


# 두 길로 들어와도 한 번만 건다: PYTHONPATH(이 폴더) 와, 시험이 PYTHONPATH 를 덮어 띄우는 자식(manager/test_manager_api 의
# 워커)까지 잡으려고 컨테이너에 까는 .pth(linux/func_all.sh) 가 이 파일을 실행하는 길
if _D and not getattr(sys, "_dwmap_rec", False):
    sys._dwmap_rec = True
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
        if not _ours(co.co_filename):
            return
        back = frame.f_back
        via = "d" if back is not None and _ours(back.f_code.co_filename) else "v"
        while back is not None and not _ours(back.f_code.co_filename):
            back = back.f_back  # 표준 라이브러리를 거쳐 불린 것(콜백)은 저장소 쪽 부른 자리로
        bc = back.f_code if back is not None else None
        key = (bc, co, via)
        if key in _seen:
            return
        with _lock:
            if key in _seen:
                return
            _seen.add(key)
            a = (_ours(bc.co_filename), bc.co_firstlineno, bc.co_name) if bc else ("-", 0, "-")
            _out().write("%s\t%d\t%s\t%s\t%d\t%s\t%s\n" % (a + (_ours(co.co_filename), co.co_firstlineno, co.co_name, via)))

    sys.setprofile(_prof)
    threading.setprofile(_prof)
