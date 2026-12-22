"""통로 실행 기록(dev/map) — Python 쪽 환경 변수 읽기. 소켓·exec·kill·open 은 LD_PRELOAD(chan_hook.so)가 잡는다.
PYTHONPATH 에 이 폴더를 넣고 DWMAP_CHAN=<폴더>. 줄 모양은 chan_hook.c 와 같다(env get NAME)."""
import os
import sys

_D = os.environ.get("DWMAP_CHAN")
if _D:
    _seen = set()
    _path = os.path.join(_D, "k-%d-py-%s.txt" % (os.getpid(), os.path.basename(sys.argv[0] or "py")))

    def _emit(kind, d, v):
        line = "%s\t%s\t%s\n" % (kind, d, v)
        if line in _seen:
            return
        _seen.add(line)
        try:
            with open(_path, "a") as fh:
                fh.write(line)
        except OSError:
            pass

    _Base = type(os.environ)

    class _Env(_Base):
        def __getitem__(self, k):
            try:
                v = _Base.__getitem__(self, k)
            except KeyError:
                _emit("env", "get_unset", k)
                raise
            _emit("env", "get", k)
            return v

        def get(self, k, default=None):
            _emit("env", "get" if _Base.__contains__(self, k) else "get_unset", k)
            return _Base.get(self, k, default)

        def __contains__(self, k):
            _emit("env", "get" if _Base.__contains__(self, k) else "get_unset", k)
            return _Base.__contains__(self, k)

    e = os.environ
    os.environ = _Env(e._data, e.encodekey, e.decodekey, e.encodevalue, e.decodevalue)
    # 신호: signal.signal(처리기·SIG_IGN·SIG_DFL 모두)·signal.alarm(SIGALRM 을 부름) → sig take 번호
    import signal as _signal
    _real_signal, _real_alarm = _signal.signal, _signal.alarm

    def _sig(n, h):
        _emit("sig", "take", int(n))
        return _real_signal(n, h)

    def _alarm(sec):
        _emit("sig", "take", int(_signal.SIGALRM))
        return _real_alarm(sec)
    _signal.signal, _signal.alarm = _sig, _alarm
    _real_getenv = os.getenv

    def _getenv(k, default=None):
        return os.environ.get(k, default)
    os.getenv = _getenv
