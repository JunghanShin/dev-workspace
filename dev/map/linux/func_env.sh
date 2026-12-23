# 함수 실행 기록 판(dev/map): 판 스크립트가 통로 기록기를 건 바로 뒤에 `DWMAP_MODE=func` 이면 이것을 source 한다.
# 통로 기록기(LD_PRELOAD·BASH_ENV·chanpy)를 내리고, 그 판이 하는 cmake 빌드가 모두 계측판이 되게 CXXFLAGS·LDFLAGS 를
# 환경에 싣는다(cmake 는 처음 설정할 때 이 둘을 읽는다). C++ 은 trace/cyg_hook.c, Python 은 trace/py(사본까지, DWMAP_COPIES).
# 기록은 DWMAP_TRACE(기본 /out/trace9). 미리 빌드한 게이트웨이·매니저는 DWMAP_BUILD(=/out/ibuild 계측판)에서 쓴다.
unset LD_PRELOAD BASH_ENV DWMAP_CHAN
export DWMAP_TRACE=${DWMAP_TRACE:-/out/trace9}
mkdir -p "$DWMAP_TRACE" 2>/dev/null; chmod 777 "$DWMAP_TRACE" 2>/dev/null
[[ -f /out/cyg_hook_pic.o ]] || gcc -O1 -fPIC -c /src/dev/map/trace/cyg_hook.c -o /out/cyg_hook_pic.o
# 제품 빌드는 Release(-O2·-O3): 인라인·꼬리 부르기·같은 코드 접기가 부른 쪽을 바꿔 적는다(strip 이 py_int 에 인라인되면
# strip→is_ws 가 py_int→is_ws). 명시한 -f 는 -O 보다 이기므로 셋을 끈다 — 선은 맞고, 판의 동작 시간은 조금 느려진다
NOINL="-fno-inline -fno-partial-inlining -fno-optimize-sibling-calls -fno-ipa-icf"
export PYTHONPATH=/src/dev/map/trace/py DWMAP_COPIES=1 PYTHONDONTWRITEBYTECODE=1 \
       CXXFLAGS="-g -finstrument-functions -finstrument-functions-exclude-file-list=/usr/include,/usr/lib,third_party $NOINL" \
       LDFLAGS="/out/cyg_hook_pic.o -ldl -rdynamic"
