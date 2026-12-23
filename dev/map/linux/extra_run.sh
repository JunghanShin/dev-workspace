# 남은 통로 이름 실행 기록(dev/map): 실 워크스페이스·설치 판이 지나지 않은 설정 길 — nginx 설정 적용(HTTPS 켬·인증서 경로·
# 지도 끔/켬·리다이렉트), 보드 접속 설정(dev/board.env, 닿지 않는 보드로 거절 길), 제품 빌드 점검의 보드 칸.
# 컨테이너 dwmap 안 일반 계정으로, 저장소 사본(/tmp/wsx)에서. 기록은 /out/chan-extra, 결과 줄은 표준 출력.
#   docker exec -u tester dwmap bash /src/dev/map/linux/extra_run.sh
set -u
[[ "${DWMAP_MODE:-}" == func ]] && source /src/dev/map/linux/func_env.sh  # 판 안 빌드도 계측판으로(아래 통로 기록기 뒤에 한 번 더)
C=/out/chan-extra; X=/tmp/wsx
rm -rf $C $X /tmp/wsx-d1 /tmp/wsx-d2; mkdir -p $C
cp -a /src $X && cd $X || exit 2
git config --global --add safe.directory '*'
gcc -shared -fPIC -O1 -o /tmp/chx.so /src/dev/map/trace/chan_hook.c -ldl || exit 2
export DWMAP_CHAN=$C LD_PRELOAD=/tmp/chx.so PYTHONPATH=/src/dev/map/trace/chanpy PYTHONDONTWRITEBYTECODE=1 \
       BASH_ENV=/src/dev/map/trace/chansh/bash_env.sh
[[ "${DWMAP_MODE:-}" == func ]] && source /src/dev/map/linux/func_env.sh  # 함수 실행 기록 판
step() { n=$1; shift; timeout 300 "$@" >/tmp/wsx-$n.log 2>&1; echo "$n rc=$? $(tail -1 /tmp/wsx-$n.log | cut -c1-140)"; }

# 1) HTTPS 켬(인증서는 make-cert.sh 가 만듦)·HTTP→HTTPS 넘김·지도 끔
D1=/tmp/wsx-d1; mkdir -p $D1/config $D1/run
printf 'WORKSPACE_HTTPS=on\nWORKSPACE_HTTPS_PORT=18443\nWORKSPACE_HTTP_REDIRECT=on\nWORKSPACE_MAPS=off\nWORKSPACE_MAPS_ONLINE=off\nWORKSPACE_REST_PORT=18081\nWORKSPACE_REST_BIND=127.0.0.1\n' \
  > $D1/config/workspace.env
step apply_https bash gateway/nginx/apply.sh $D1 $X $D1/run/gateway.sock
# 2) 주어진 인증서 경로·지도 켬(온라인 타일)·로그인 켬
D2=/tmp/wsx-d2; mkdir -p $D2/config $D2/run $D2/maps
openssl req -x509 -newkey rsa:2048 -nodes -days 1 -subj /CN=dwmap -keyout $D2/k.pem -out $D2/c.pem >/dev/null 2>&1
printf 'WORKSPACE_HTTPS=on\nWORKSPACE_HTTPS_CERT=%s\nWORKSPACE_HTTPS_KEY=%s\nWORKSPACE_MAPS=on\nWORKSPACE_MAPS_ONLINE=on\nWORKSPACE_UI=%s\n' \
  $D2/c.pem $D2/k.pem $X/ui/web > $D2/config/workspace.env
step apply_cert env WORKSPACE_AUTH=on bash gateway/nginx/apply.sh $D2 $X $D2/run/gateway.sock
# 3) 보드 접속 설정(dev/board.env): 닿지 않는 보드(포트 1) → 접속 실패 길
printf 'WORKSPACE_BOARD=tester@127.0.0.1\nWORKSPACE_BOARD_PORT=1\nWORKSPACE_BOARD_DIR=~/dev-workspace\nWORKSPACE_BOARD_REST=18080\n' > dev/board.env
step deploy_nobuild bash dev/deploy-worker.sh --no-build replay
step deploy_revert bash dev/deploy-worker.sh --revert replay
# 4) 제품 빌드 점검: 보드 칸(board.env 의 WORKSPACE_BOARD)
mkdir -p install/profiles/dwmap && printf '{"name": "dwmap", "ui": true, "login": true, "power_mode": "keep"}\n' > install/profiles/dwmap/product.json
step build_check bash dev/build-product.sh dwmap --check
ls $C | wc -l
