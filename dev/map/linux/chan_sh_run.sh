# 통로 실행 기록(dev/map): #!/bin/sh(dash) 로 도는 시험 스크립트의 환경 변수 읽기 — 모니터 시험의 가짜 tegrastats(FAKE_DIR).
# dash 는 getenv 를 안 부르고 BASH_ENV 도 안 읽어 기록기 밖이라, 시험 컨테이너의 /bin/sh 를 bash 감싸개(trace/sh_as_bash.c)로 바꿔
# 돌리고 끝나면 되돌린다. 컨테이너 안 바꿈은 이것 하나. root 로:
#   docker exec <컨테이너> bash /src/dev/map/linux/chan_sh_run.sh [빌드 폴더(기본 /out/build)]
set -u
B=${1:-/out/build}; C=/out/chan-sh; R=/out/results-chan-sh
rm -rf $C $R; mkdir -p $C $R; chmod 777 $C $R
gcc -O1 -o /tmp/sh_as_bash /src/dev/map/trace/sh_as_bash.c || exit 2
gcc -shared -fPIC -O1 -o /tmp/chan_hook_sh.so /src/dev/map/trace/chan_hook.c -ldl || exit 2
[[ -e /bin/sh.dash ]] || cp -P /bin/sh /bin/sh.dash
restore() { ln -sfn "$(readlink /bin/sh.dash)" /bin/sh 2>/dev/null || cp -P /bin/sh.dash /bin/sh; }
trap restore EXIT
install -m 755 /tmp/sh_as_bash /bin/sh
su tester -c "cd $B/monitor && env DWMAP_CHAN=$C LD_PRELOAD=/tmp/chan_hook_sh.so BASH_ENV=/src/dev/map/trace/chansh/bash_env.sh \
    timeout 900 ctest --timeout 120 --output-on-failure" > $R/ctest-monitor.log 2>&1
echo "ctest monitor rc=$? $(grep -E 'tests passed|tests failed' $R/ctest-monitor.log | tail -1)"
restore; trap - EXIT
echo "/bin/sh -> $(readlink /bin/sh)"
grep -l FAKE_DIR $C/* 2>/dev/null | head -3
