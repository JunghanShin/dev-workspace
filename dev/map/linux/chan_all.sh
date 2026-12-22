# 통로 실행 기록: 일반 빌드(/out/build)로 시험을 돌리며 LD_PRELOAD 기록기(chan_hook.so)·Python 환경 변수 기록을 붙인다.
# 일반 사용자(tester)로: docker exec dwmap su tester -c 'bash /out/chan_all.sh'
B=/out/build; C=/out/chan; R=/out/results-chan; rm -rf $C $R; mkdir -p $C $R; chmod 777 $C $R
gcc -shared -fPIC -O1 -o /out/chan_hook.so /src/dev/map/trace/chan_hook.c -ldl
N=/out/names; rm -rf $N; mkdir -p $N
ln -s $B/workers__template-ON $N/_template-ON; ln -s $B/workers_replay $N/replay-ON
for m in config fault mission payload record status; do ln -s $B/managers_$m $N/manager-$m; done
export DWMAP_CHAN=$C LD_PRELOAD=/out/chan_hook.so PYTHONPATH=/src/dev/map/trace/chanpy PYTHONDONTWRITEBYTECODE=1 \
       BASH_ENV=/src/dev/map/trace/chansh/bash_env.sh
for b in manager gateway monitor managers_config managers_fault managers_mission managers_payload managers_record managers_status workers_replay workers__template-ON workers__template-OFF libworker libframebus tpl_libvideo; do
  (cd $B/$b && timeout 1500 ctest --timeout 120 --output-on-failure >$R/ctest-$b.log 2>&1); echo "ctest $b rc=$? $(grep -E 'tests passed|tests failed' $R/ctest-$b.log | tail -1)"
done
py() { n=$1; d=$2; shift 2; (cd $d && timeout 1500 env "$@" >$R/py-$n.log 2>&1); echo "py $n rc=$? $(grep -E '^(Ran|OK|FAILED)' $R/py-$n.log | tr '\n' ' ')"; }
W=$B/workers__template-ON/example-worker
py test_schema /src/manager python3 -m unittest test_schema
py manager_api /src/manager MANAGER_BIN=$B/manager/process-manager python3 -m unittest test_manager_api
py manager_accept /src/manager MANAGER_BIN=$B/manager/process-manager python3 -m unittest test_manager_accept
py rest_accept /src/rest REST_BIN=$B/gateway/gateway python3 -m unittest test_rest_accept
py nginx_front /src/rest REST_BIN=$B/gateway/gateway python3 -m unittest test_nginx_front
py test_comm /src/workers/_template/python WORKER_BIN=$W python3 -m unittest test_comm
py io_output /src WORKSPACE_CHECK_OUT=$N python3 -m unittest dev/test_io_output.py
py record_compare /src/managers/record RECORD_BIN=$B/managers_record/record-manager python3 -m unittest test_compare
ls $C | wc -l
