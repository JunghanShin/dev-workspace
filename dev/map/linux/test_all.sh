# 컨테이너 안: 빌드 결과로 ctest + Python 시험(기준선, 계측 없음). 시험마다 timeout
B=/out/build; R=/out/results-${1:-base}; mkdir -p $R
export PYTHONDONTWRITEBYTECODE=1
for b in manager gateway monitor managers_config managers_fault managers_mission managers_payload managers_record managers_status workers_replay workers__template-ON workers__template-OFF; do
  (cd $B/$b && timeout 900 ctest --timeout 120 --output-on-failure >$R/ctest-$b.log 2>&1); echo "ctest $b rc=$? $(grep -E 'tests passed|tests failed' $R/ctest-$b.log | tail -1)"
done
py() { n=$1; d=$2; shift 2; (cd $d && timeout 1200 env "$@" >$R/py-$n.log 2>&1); echo "py $n rc=$? $(grep -E '^(Ran|OK|FAILED)' $R/py-$n.log | tr '\n' ' ')"; }
W=$B/workers__template-ON/example-worker
py test_schema /src/manager python3 -m unittest test_schema
py test_workers /src python3 -m unittest dev/test_workers.py
py manager_api /src/manager MANAGER_BIN=$B/manager/process-manager python3 -m unittest test_manager_api
py manager_accept /src/manager MANAGER_BIN=$B/manager/process-manager python3 -m unittest test_manager_accept
py rest_accept /src/rest REST_BIN=$B/gateway/gateway python3 -m unittest test_rest_accept
py nginx_front /src/rest REST_BIN=$B/gateway/gateway python3 -m unittest test_nginx_front
py test_comm /src/workers/_template/python WORKER_BIN=$W python3 -m unittest test_comm
py io_output /src WORKSPACE_CHECK_OUT=$B python3 -m unittest dev/test_io_output.py
py record_compare /src/managers/record python3 -m unittest test_compare
