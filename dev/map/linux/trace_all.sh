# 계측판으로 시험을 돌려 실행 기록(/out/trace)을 모은다. 시험마다 timeout
# 일반 사용자(tester)로 돌린다: root 면 nginx 일꾼(nobody)이 게이트웨이 소켓에 못 붙어 nginx_front 가 실패한다.
B=/out/ibuild; T=/out/trace; R=/out/results-trace; rm -rf $T $R; mkdir -p $T $R
N=/out/inames; rm -rf $N; mkdir -p $N
ln -s $B/workers__template-ON $N/_template-ON; ln -s $B/workers_replay $N/replay-ON
for m in config fault mission payload record status; do ln -s $B/managers_$m $N/manager-$m; done
export DWMAP_TRACE=$T DWMAP_ROOT=/src PYTHONPATH=/src/dev/map/trace/py PYTHONDONTWRITEBYTECODE=1
for b in manager gateway monitor managers_config managers_fault managers_mission managers_payload managers_record managers_status workers_replay workers__template-ON workers__template-OFF libworker libframebus tpl_libvideo; do
  (cd $B/$b && timeout 1500 ctest --timeout 120 --output-on-failure >$R/ctest-$b.log 2>&1); echo "ctest $b rc=$? $(grep -E 'tests passed|tests failed' $R/ctest-$b.log | tail -1)"
done
py() { n=$1; d=$2; shift 2; (cd $d && timeout 1500 env "$@" >$R/py-$n.log 2>&1); echo "py $n rc=$? $(grep -E '^(Ran|OK|FAILED)' $R/py-$n.log | tr '\n' ' ')"; }
W=$B/workers__template-ON/example-worker
py test_schema /src/manager python3 -m unittest test_schema
py test_workers /src python3 -m unittest dev/test_workers.py
py manager_api /src/manager MANAGER_BIN=$B/manager/process-manager python3 -m unittest test_manager_api
py manager_accept /src/manager MANAGER_BIN=$B/manager/process-manager python3 -m unittest test_manager_accept
py rest_accept /src/rest REST_BIN=$B/gateway/gateway python3 -m unittest test_rest_accept
py nginx_front /src/rest REST_BIN=$B/gateway/gateway python3 -m unittest test_nginx_front
py test_comm /src/workers/_template/python WORKER_BIN=$W python3 -m unittest test_comm
py io_output /src WORKSPACE_CHECK_OUT=$N python3 -m unittest dev/test_io_output.py
py record_compare /src/managers/record RECORD_BIN=$B/managers_record/record-manager python3 -m unittest test_compare
ls $T | wc -l
