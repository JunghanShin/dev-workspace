# 컨테이너 안: /src(읽기 전용) → /out/build/<이름>. compile_commands 를 남긴다
cd /src
mkdir -p /out/build
for t in manager gateway monitor managers/config managers/fault managers/mission managers/payload managers/record managers/status workers/replay "workers/_template ON" "workers/_template OFF"; do
  set -- $t; n=$(echo $1|tr / _)${2:+-$2}; b=/out/build/$n; opt=""; [ -n "$2" ] && opt="-DWORKER_WORKSPACE=$2"
  s=$(date +%s)
  if cmake -S $1 -B $b -DCMAKE_BUILD_TYPE=Debug $opt -DCMAKE_EXPORT_COMPILE_COMMANDS=ON >$b.cfg.log 2>&1 && cmake --build $b -j8 >$b.build.log 2>&1; then r=OK; else r=FAIL; fi
  echo "$n $r $(( $(date +%s)-s ))s"
done
# 틀 라이브러리 단독(단위 시험 TU 가 여기서만 생김)
for x in "libworker workers/_template/lib/libworker" "libframebus workers/_template/lib/libframebus" "tpl_libvideo workers/_template/lib/libvideo"; do
  set -- $x; b=/out/build/$1
  cmake -S $2 -B $b -DCMAKE_BUILD_TYPE=Debug -DCMAKE_EXPORT_COMPILE_COMMANDS=ON >$b.cfg.log 2>&1 && cmake --build $b -j8 >$b.build.log 2>&1 && echo "$1 OK" || echo "$1 FAIL"
done
