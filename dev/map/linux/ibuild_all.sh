# 계측 빌드: /out/ibuild/<이름>. 고리는 /out/cyg_hook.o
set -u
gcc -O1 -fPIC -c /src/dev/map/trace/cyg_hook.c -o /out/cyg_hook.o || exit 1
cd /src; mkdir -p /out/ibuild
FL="-finstrument-functions -finstrument-functions-exclude-file-list=/usr/include,/usr/lib,third_party"
for t in manager gateway monitor managers/config managers/fault managers/mission managers/payload managers/record managers/status workers/replay "workers/_template ON" "workers/_template OFF"; do
  set -- $t; n=$(echo $1|tr / _)${2:+-$2}; b=/out/ibuild/$n; opt=""; [ -n "${2:-}" ] && opt="-DWORKER_WORKSPACE=$2"
  if cmake -S $1 -B $b -DCMAKE_BUILD_TYPE=Debug $opt -DCMAKE_CXX_FLAGS="$FL" -DCMAKE_EXE_LINKER_FLAGS="/out/cyg_hook.o -ldl -rdynamic" >$b.cfg.log 2>&1 && cmake --build $b -j8 >$b.build.log 2>&1; then r=OK; else r=FAIL; fi
  echo "$n $r"
done
# libworker 단위 시험(틀 lib/libworker 를 따로 빌드할 때만 생김) — 1473~1475줄 시험이 멈춰서 ctest timeout 으로
b=/out/ibuild/libworker; cmake -S workers/_template/lib/libworker -B $b -DCMAKE_BUILD_TYPE=Debug -DCMAKE_CXX_FLAGS="$FL" -DCMAKE_EXE_LINKER_FLAGS="/out/cyg_hook.o -ldl -rdynamic" >$b.cfg.log 2>&1 && cmake --build $b -j8 >$b.build.log 2>&1 && echo "libworker OK" || echo "libworker FAIL"
b=/out/ibuild/libframebus; cmake -S workers/_template/lib/libframebus -B $b -DCMAKE_BUILD_TYPE=Debug -DCMAKE_CXX_FLAGS="$FL" -DCMAKE_EXE_LINKER_FLAGS="/out/cyg_hook.o -ldl -rdynamic" >$b.cfg.log 2>&1 && cmake --build $b -j8 >$b.build.log 2>&1 && echo "libframebus OK" || echo "libframebus FAIL"
for l in libvideo peer processor source; do b=/out/ibuild/tpl_$l; cmake -S workers/_template/lib/$l -B $b -DCMAKE_BUILD_TYPE=Debug -DCMAKE_CXX_FLAGS="$FL" -DCMAKE_EXE_LINKER_FLAGS="/out/cyg_hook.o -ldl -rdynamic" >$b.cfg.log 2>&1 && cmake --build $b -j8 >$b.build.log 2>&1 && echo "tpl_$l OK" || echo "tpl_$l FAIL"; done
