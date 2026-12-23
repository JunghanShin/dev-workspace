# 통로 실행 기록(dev/map) — 셸 쪽 환경 변수 읽기. BASH_ENV 로 붙인다(bash 가 스크립트를 돌릴 때만 읽음, sh·대화형은 아님).
#   DWMAP_CHAN=<폴더> BASH_ENV=<이 파일>
# 명령마다(DEBUG trap) 펼치기 전 글($BASH_COMMAND)에서 $X·${X…} 를 찾아, 그 이름이 내보낸(export) 변수면 기록한다.
# 줄 모양은 chan_hook.c 와 같다(env get NAME). 파일 이름 k-<pid>-sh:<스크립트>.txt
# 내보내지 않은 대문자 이름인데 스크립트 글 어디에도 문장 머리의 'NAME=' 이 없으면 값이 글 밖(설정 파일을 . 로 읽음·printf -v "$k")에서
# 왔다: cfg get NAME 으로 따로 적는다(apply.sh 의 workspace.env 키, deploy-worker.sh 의 board.env 키). 같은 줄의 read … NAME 은 지역
# ([[ ]] 안 패턴은 extglob 이 늘 켜져 있다: +([!줄바꿈]) 로 한 줄 안만 본다)
if [[ -n "${DWMAP_CHAN:-}" && -z "${__dw_on:-}" ]]; then
  __dw_on=1
  __dw_f="$DWMAP_CHAN/k-$$-sh:${0##*/}.txt"
  declare -A __dw_seen=()
  __dw_src=-  # 스크립트 글: 첫 명령 때 읽음(BASH_ENV 를 읽는 동안의 $0 은 아직 bash 일 수 있다)
  # =~ 는 쓰지 않는다: 스크립트가 쓰는 BASH_REMATCH 를 덮어쓴다(apply.sh 가 그래서 깨졌음). 글자 패턴만
  # 글 안에 NAME= 대입이 있나: 문장 머리(줄 처음·; & | ( 뒤, export·local·declare·readonly·env·then·do·else 뒤)만 — 메시지 글
  # "${WORKSPACE_BOARD:?set WORKSPACE_BOARD=user@host}" 의 NAME= 은 대입이 아니다. read … NAME 의 이름은 지역.
  # 글을 처음 읽을 때 줄마다 한 번 낱말로 나눠 두 표(__dw_asgv·__dw_readv)를 만든다 — 명령마다 글 전체에 패턴을 대면
  # 이름 하나에 1~3 s 가 걸려(큰 시작 셸) 그 사이 끝난 자식을 trap 안에서 알림 처리해 wait -n 이 못 깨는 일이 났다
  declare -A __dw_asgv=() __dw_readv=()
  __dw_line() {
    local w x head=1 nh inread=0 prev=""
    local -a ws
    read -ra ws <<< "$1"
    for w in "${ws[@]}"; do
      x="$w"
      while [[ $x == \(* ]]; do x="${x#\(}"; done
      if (( inread )) && [[ $x != -* && $x == [A-Za-z_]*([A-Za-z0-9_]) ]]; then __dw_readv[$x]=1; fi
      [[ $x == read ]] && inread=1
      if (( head )) && [[ $x == [A-Za-z_]*([A-Za-z0-9_])=* ]]; then __dw_asgv[${x%%=*}]=1; fi
      nh=0
      if (( head )); then
        case "$x" in export|local|readonly|env|declare|then|do|else|'!') nh=1 ;; -*) [[ $prev == declare ]] && nh=1 ;; esac
      fi
      case "$x" in then|do|else) nh=1 ;; esac
      [[ $w == *[\;\&\|\(] || $w == '{' ]] && { nh=1; inread=0; }
      prev="$x"; head=$nh
    done
  }
  __dw_asg() { [[ -n "${__dw_asgv[$1]:-}" ]]; }
  # bash 가 스스로 값을 두는 이름(내보내지 않음) — 바깥 설정 값이 아니다
  declare -A __dw_special=([SECONDS]=1 [RANDOM]=1 [SRANDOM]=1 [LINENO]=1 [EPOCHSECONDS]=1 [EPOCHREALTIME]=1 [PPID]=1 [UID]=1
                           [EUID]=1 [OPTIND]=1 [OPTARG]=1 [OPTERR]=1 [PIPESTATUS]=1 [FUNCNAME]=1 [GROUPS]=1 [HOSTTYPE]=1
                           [OSTYPE]=1 [MACHTYPE]=1 [HISTCMD]=1 [REPLY]=1 [IFS]=1 [PS4]=1)
  __dw_t() {
    local c="$1" n
    # 셸 함수 실행 기록: 지금 명령이 도는 함수와 그것을 부른 쪽(맨 위는 main, . 로 읽힌 파일의 맨 위는 source) — 짝마다 한 번
    #   fn  call  <함수>  <부른 쪽>  <함수가 적힌 파일>  <부른 쪽이 적힌 파일>
    n="${FUNCNAME[1]:-}"
    if [[ -n $n && $n != main && $n != source && $n != __dw_* && -z "${__dw_seen[fn:$n:${FUNCNAME[2]:-}]:-}" ]]; then
      __dw_seen[fn:$n:${FUNCNAME[2]:-}]=1
      printf 'fn\tcall\t%s\t%s\t%s\t%s\n' "$n" "${FUNCNAME[2]:-main}" "${BASH_SOURCE[1]:-}" "${BASH_SOURCE[2]:-}" >> "$__dw_f"
    fi
    if [[ $__dw_src == - ]]; then
      __dw_src=""
      if [[ -f "$0" && -r "$0" ]]; then  # 주석 줄은 뺀다(# WORKSPACE_BOARD=user@host 같은 사용법 글은 대입이 아니다)
        local __l
        __dw_src=$'\n'
        while IFS= read -r __l || [[ -n $__l ]]; do
          [[ $__l == *([[:space:]])#* ]] && continue
          __dw_src+="$__l"$'\n'
          __dw_line "$__l"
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
    # awk 프로그램 글의 ENVIRON["NAME"]: awk 는 getenv 를 거치지 않아 기록기(LD_PRELOAD)가 못 본다
    local a="$c"
    while [[ $a == *ENVIRON\[* ]]; do
      a="${a#*ENVIRON\[}"
      a="${a#\\}"; a="${a#[\"\']}"
      n="${a%%[!A-Za-z0-9_]*}"
      [[ -n $n && -z "${__dw_seen[$n]:-}" && -v $n && "${!n@a}" == *x* ]] || continue
      __dw_seen[$n]=1
      printf 'env\tget\t%s\n' "$n" >> "$__dw_f"
    done
    while [[ $c == *'$'* ]]; do
      c="${c#*\$}"
      __dw_t_brace=0; [[ $c == \{* ]] && __dw_t_brace=1
      c="${c#\{}"
      n="${c%%[!A-Za-z0-9_]*}"
      [[ -z $n || $n == [0-9]* ]] && continue
      c="${c#"$n"}"
      [[ -n "${__dw_seen[$n]:-}" ]] && continue
      if [[ -v $n && "${!n@a}" == *x* ]]; then
        __dw_seen[$n]=1
        printf 'env\tget\t%s\n' "$n" >> "$__dw_f"
      elif [[ -v $n && $n == [A-Z]*[A-Z0-9_] && $n != BASH_* && -n $__dw_src && -z "${__dw_special[$n]:-}" ]]; then
        if [[ -z "${__dw_readv[$n]:-}" ]] && ! __dw_asg "$n"; then
          __dw_seen[$n]=1
          printf 'cfg\tget\t%s\n' "$n" >> "$__dw_f"
        fi
      elif [[ ! -v $n && $n == [A-Z]*[A-Z0-9_] && $n != BASH_* && $c == ?(:)[-=?]* && $__dw_t_brace == 1 ]]; then
        # 바깥 값을 기대하는 모양(${X:-기본} ${X-} ${X:=…} ${X:?…})인데 없음 — getenv 가 NULL 을 돌려준 것과 같다(chan_hook get_unset)
        __dw_seen[$n]=1
        printf 'env\tget_unset\t%s\n' "$n" >> "$__dw_f"
      fi
    done
  }
  set -o functrace
  trap '__dw_t "$BASH_COMMAND"' DEBUG
fi
