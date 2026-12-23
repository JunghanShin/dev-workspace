# 컨테이너 안(root 로 부르면 빌드는 root, 시험은 tester): 줄 단위 실행 기록(gcov) — 함수 기록이 못 보는 줄
# (throw 식·몸이 lock_guard 한 줄인 함수·표준 함수만 부르는 줄)이 돌았는지 본다.
#   bash /src/dev/map/linux/cov_run.sh   → /out/cov/lines.json  {"파일": [돈 줄, ...]}  (저장소 기준 경로)
# trace_cmp 는 기록 폴더에 lines.json 이 있으면 '그 자리 줄이 돌았나'에 함께 쓴다.
set -u
OUT=/out/cov; mkdir -p $OUT; chmod 777 $OUT
id tester >/dev/null 2>&1 || useradd -m tester
FL="--coverage -O0 -fno-inline"
for t in manager gateway monitor managers/config managers/fault managers/mission managers/payload managers/record managers/status workers/replay "workers/_template ON" "workers/_template/lib/libworker" "workers/_template/lib/libframebus" "workers/_template/lib/libvideo"; do
  set -- $t; n=$(echo $1|tr / _)${2:+-$2}; b=$OUT/$n; opt=""; [ -n "${2:-}" ] && opt="-DWORKER_WORKSPACE=$2"
  s=$(date +%s)
  if cmake -S /src/$1 -B $b -DCMAKE_BUILD_TYPE=Debug $opt -DCMAKE_C_FLAGS="$FL" -DCMAKE_CXX_FLAGS="$FL" \
        -DCMAKE_EXE_LINKER_FLAGS=--coverage -DCMAKE_SHARED_LINKER_FLAGS=--coverage >$b.cfg.log 2>&1 &&
     cmake --build $b -j8 >$b.build.log 2>&1; then r=OK; else r=FAIL; fi
  chmod -R a+rwX $b
  # 시험은 일반 사용자로(root 면 nginx 일꾼·권한 시험이 다르게 돈다), 걸리는 시험은 시간 넘김으로 끊는다
  su tester -c "cd $b && ctest --timeout 120 -j4 >$b.ctest.log 2>&1"
  echo "$n build=$r $(tail -n 3 $b.ctest.log | grep -o '[0-9]*% tests passed.*' ) $(( $(date +%s)-s ))s"
done
bash /src/dev/map/linux/cov_lines.sh
