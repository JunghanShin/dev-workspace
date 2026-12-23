# 통로 실행 기록(dev/map) — 8차 root 판: 특권 컨테이너(dwmap-r8, --privileged --cgroupns=private)에서 root 로만 되는 자리.
#   cgroup 격리 확인(dev/cgroup-check.sh — 저장소가 적은 돌리는 법 그대로), 공개 취약점 대조(dev/vuln_check.py — 막힌 프록시로
#   띄우기만: 부품 목록을 바깥으로 보내지 않는다), CI 의 게이트웨이 빌드 자리(/tmp/gw, .github/workflows/check.yml),
#   보드 팬(가짜 hwmon 을 /sys/class/hwmon 에 bind — 그 뒤 round8_run.sh 의 sysmon 이 fan_pct·fan_rpm 을 낸다).
#   docker exec dwmap-r8 bash /src/dev/map/linux/root_run.sh      → /out/chan-root, 결과 줄은 /out/root_run.log
set -u
[[ "${DWMAP_MODE:-}" == func ]] && source /src/dev/map/linux/func_env.sh  # 판 안 빌드도 계측판으로(아래 통로 기록기 뒤에 한 번 더)
C=/out/chan-root; LOG=/out/root_run.log
rm -rf "$C"; mkdir -p "$C"; chmod 777 "$C"; : > "$LOG"
gcc -shared -fPIC -O1 -o /tmp/chan_hook8.so /src/dev/map/trace/chan_hook.c -ldl
export DWMAP_CHAN=$C LD_PRELOAD=/tmp/chan_hook8.so PYTHONPATH=/src/dev/map/trace/chanpy PYTHONDONTWRITEBYTECODE=1 \
       BASH_ENV=/src/dev/map/trace/chansh/bash_env.sh
[[ "${DWMAP_MODE:-}" == func ]] && source /src/dev/map/linux/func_env.sh  # 함수 실행 기록 판
say() { echo "$*" | tee -a "$LOG"; }
rm -rf /root/cg && cp -a /src /root/cg && cd /root/cg || exit 2
(timeout 900 bash dev/cgroup-check.sh > /out/cgroup-check.log 2>&1; say "cgroup-check rc=$? $(tail -1 /out/cgroup-check.log | cut -c1-160)")
pkill -f "sleep 1000" 2>/dev/null; pkill -f "cgcheck-.*/process-manager" 2>/dev/null
(HTTPS_PROXY=http://127.0.0.1:9 https_proxy=http://127.0.0.1:9 timeout 120 python3 dev/vuln_check.py > /out/vuln_check.log 2>&1
 say "vuln_check rc=$? $(tail -1 /out/vuln_check.log | cut -c1-160)")
rm -rf /tmp/gw
(cmake -S gateway -B /tmp/gw -DCMAKE_BUILD_TYPE=Release > /out/ci_gw.log 2>&1 && timeout 900 cmake --build /tmp/gw -j"$(nproc)" >> /out/ci_gw.log 2>&1
 say "ci gateway build rc=$? $(ls -la /tmp/gw/gateway 2>/dev/null | cut -c1-80)")
# 가짜 팬: pwmfan(pwm1 128 → 50 %)·pwm_tach(rpm 2400)
unset LD_PRELOAD
H=/tmp/hwfake; rm -rf $H; mkdir -p $H/hwmon0 $H/hwmon1
echo pwmfan > $H/hwmon0/name; echo 128 > $H/hwmon0/pwm1
echo pwm_tach > $H/hwmon1/name; echo 2400 > $H/hwmon1/rpm
# 컨테이너 /sys/class 에는 hwmon 이 없다(sysfs 라 만들 수 없음): /sys/class 를 본뜬 폴더(각 갈래 안 링크는 실제 장치로)에
# hwmon 을 더해 /sys/class 위에 bind — 이 컨테이너 안에서만
mountpoint -q /sys/class && umount /sys/class 2>/dev/null
SC=/tmp/sysclass; rm -rf $SC; mkdir -p $SC
for e in /sys/class/*; do
  b=${e##*/}; mkdir -p $SC/$b
  for x in "$e"/*; do [[ -e "$x" ]] && ln -s "$(readlink -f "$x")" "$SC/$b/${x##*/}"; done
done
rm -rf $SC/hwmon && cp -a $H $SC/hwmon
mount --bind $SC /sys/class && say "hwmon fake: $(ls /sys/class/hwmon | tr '\n' ' ') $(cat /sys/class/hwmon/hwmon0/name)"
say "records: $(ls "$C" | wc -l)"
