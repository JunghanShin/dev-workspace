# 리눅스 컨테이너 준비(맥에서): bash dev/map/linux/setup.sh <출력 폴더>
# 리포를 /src 에 읽기 전용으로, 출력 폴더를 /out 에 붙이고 빌드·해석 도구를 깐다.
set -e
OUT=${1:?출력 폴더}; REPO=$(cd "$(dirname "$0")/../../.." && pwd)
mkdir -p "$OUT"; cp "$(dirname "$0")"/*.sh "$OUT"/
docker rm -f dwmap >/dev/null 2>&1 || true  # 이전 컨테이너가 없으면 지울 것도 없음
docker run -d --name dwmap -v "$REPO":/src:ro -v "$OUT":/out ubuntu:22.04 sleep infinity
docker exec dwmap bash -c 'export DEBIAN_FRONTEND=noninteractive; apt-get update -qq && apt-get install -y -qq g++ cmake make python3 clang libclang-14-dev python3-clang-14 binutils git file procps nginx openssl nodejs node-acorn >/out/apt.log 2>&1; useradd -m tester || true  # 이미 있으면 그대로'
# 다음: docker exec dwmap bash /out/build_all.sh  (일반 빌드, compile_commands)
#       docker exec dwmap bash /out/ibuild_all.sh (계측 빌드)
#       docker exec dwmap su tester -c 'bash /out/trace_all.sh'  (시험 돌려 기록, root 아닌 사용자)
#       docker exec dwmap python3 /src/dev/map/trace_cmp.py symbolize /out/trace
#       docker exec dwmap bash -c 'cd /src && python3 dev/map/cpp_ast.py /out/build/*/ -o /out/cpp_graph.json'  (C++ 연결도)
#       docker exec dwmap bash -c 'cd /src && git -c safe.directory=* ls-files "*.js" | grep -v -e third_party -e ^dev/map/ > /out/js_files.txt;
#                                  node dev/map/js_ast.js /src /out/js_files.txt > /out/js_graph.json'  (JS 연결도, acorn)
#   맥에서: 두 JSON 을 docs/audit/ 로 옮기고 python3 dev/map/ws_map.py graph
#           실행 기록이 바뀌면 python3 dev/map/ws_map.py observed <출력 폴더>/trace 로 관찰 선 장부를 다시 쓴다
#   통로 실행: docker exec dwmap su tester -c 'bash /src/dev/map/linux/chan_all.sh'  → ws_map.py chantrace <출력 폴더>/chan
#   화면 실행: docker exec dwmap bash /src/dev/map/linux/ui_run.sh (끝 주석대로 띄우고 돌림) → ws_map.py jstrace <기록 JSON>
