# 통로 실행 기록(dev/map) — 셸 쪽 환경 변수 읽기. BASH_ENV 로 붙인다(bash 가 스크립트를 돌릴 때만 읽음, sh·대화형은 아님).
#   DWMAP_CHAN=<폴더> BASH_ENV=<이 파일>
# 명령마다(DEBUG trap) 펼치기 전 글($BASH_COMMAND)에서 $X·${X…} 를 찾아, 그 이름이 내보낸(export) 변수면 기록한다.
# 줄 모양은 chan_hook.c 와 같다(env get NAME). 파일 이름 k-<pid>-sh:<스크립트>.txt
if [[ -n "${DWMAP_CHAN:-}" && -z "${__dw_on:-}" ]]; then
  __dw_on=1
  __dw_f="$DWMAP_CHAN/k-$$-sh:${0##*/}.txt"
  declare -A __dw_seen=()
  # =~ 는 쓰지 않는다: 스크립트가 쓰는 BASH_REMATCH 를 덮어쓴다(apply.sh 가 그래서 깨졌음). 글자 패턴만
  __dw_t() {
    local c="$1" n
    while [[ $c == *'$'* ]]; do
      c="${c#*\$}"
      c="${c#\{}"
      n="${c%%[!A-Za-z0-9_]*}"
      [[ -z $n || $n == [0-9]* ]] && continue
      [[ -n "${__dw_seen[$n]:-}" ]] && continue
      if [[ -v $n && "${!n@a}" == *x* ]]; then
        __dw_seen[$n]=1
        printf 'env\tget\t%s\n' "$n" >> "$__dw_f"
      fi
    done
  }
  set -o functrace
  trap '__dw_t "$BASH_COMMAND"' DEBUG
fi
