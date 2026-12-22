# 통로 실행 기록(dev/map) — 셸 쪽 환경 변수 읽기. BASH_ENV 로 붙인다(bash 가 스크립트를 돌릴 때만 읽음, sh·대화형은 아님).
#   DWMAP_CHAN=<폴더> BASH_ENV=<이 파일>
# 명령마다(DEBUG trap) 펼치기 전 글($BASH_COMMAND)에서 $X·${X…} 를 찾아, 그 이름이 내보낸(export) 변수면 기록한다.
# 줄 모양은 chan_hook.c 와 같다(env get NAME). 파일 이름 k-<pid>-sh:<스크립트>.txt
# 내보내지 않은 대문자 이름인데 스크립트 글 어디에도 'NAME=' 이 없으면 값이 글 밖(설정 파일을 . 로 읽음·printf -v "$k")에서
# 왔다: cfg get NAME 으로 따로 적는다(apply.sh 의 workspace.env 키, deploy-worker.sh 의 board.env 키). 같은 줄의 read … NAME 은 지역
# ([[ ]] 안 패턴은 extglob 이 늘 켜져 있다: +([!줄바꿈]) 로 한 줄 안만 본다)
if [[ -n "${DWMAP_CHAN:-}" && -z "${__dw_on:-}" ]]; then
  __dw_on=1
  __dw_f="$DWMAP_CHAN/k-$$-sh:${0##*/}.txt"
  declare -A __dw_seen=()
  __dw_src=-  # 스크립트 글: 첫 명령 때 읽음(BASH_ENV 를 읽는 동안의 $0 은 아직 bash 일 수 있다)
  # =~ 는 쓰지 않는다: 스크립트가 쓰는 BASH_REMATCH 를 덮어쓴다(apply.sh 가 그래서 깨졌음). 글자 패턴만
  __dw_t() {
    local c="$1" n
    if [[ $__dw_src == - ]]; then
      __dw_src=""
      if [[ -f "$0" && -r "$0" ]]; then  # 주석 줄은 뺀다(# WORKSPACE_BOARD=user@host 같은 사용법 글은 대입이 아니다)
        local __l
        while IFS= read -r __l || [[ -n $__l ]]; do
          [[ $__l == *([[:space:]])#* ]] || __dw_src+="$__l"$'\n'
        done < "$0"
      fi
    fi
    # trap '…' EXIT INT TERM → 그 신호 이름(EXIT 는 셸의 0번)
    if [[ $c == "trap "* && $c != *DEBUG* ]]; then
      local w
      for w in ${c##*[\'\"]}; do
        [[ $w == [A-Z]* && -z "${__dw_seen[sig$w]:-}" ]] || continue
        __dw_seen[sig$w]=1
        printf 'sig\ttake\t%s\n' "${w#SIG}" >> "$__dw_f"
      done
    fi
    while [[ $c == *'$'* ]]; do
      c="${c#*\$}"
      c="${c#\{}"
      n="${c%%[!A-Za-z0-9_]*}"
      [[ -z $n || $n == [0-9]* ]] && continue
      [[ -n "${__dw_seen[$n]:-}" ]] && continue
      if [[ -v $n && "${!n@a}" == *x* ]]; then
        __dw_seen[$n]=1
        printf 'env\tget\t%s\n' "$n" >> "$__dw_f"
      elif [[ -v $n && $n == [A-Z]*[A-Z0-9_] && $n != BASH_* && -n $__dw_src && $__dw_src != *"$n="* && $__dw_src != *read+([!$'\n'])" $n"* ]]; then
        __dw_seen[$n]=1
        printf 'cfg\tget\t%s\n' "$n" >> "$__dw_f"
      fi
    done
  }
  set -o functrace
  trap '__dw_t "$BASH_COMMAND"' DEBUG
fi
