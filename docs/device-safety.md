# 장치 안전 — 위험 목록·안전 상태·운용 범위 (아키텍처 기준 F1·F4)

장치를 움직이거나 상태를 바꾸는 명령은 계약(`io/<역할>.json`)에 그 성격을 적고, 플랫폼이 그 표시대로 막고·되돌린다.
새 장치 워커를 넣으면 아래 표에 한 줄을 더한다(계약과 이 표가 함께 바뀐다).

## 1. 플랫폼이 지키는 것

| 장치 | 무엇이 | 언제 | 잰 값·시험 |
|---|---|---|---|
| 임대(`lease_ms`) | 움직이는 명령은 임대를 건다. 보낸 곳이 갱신을 멈추면 워커 호스트가 계약의 `safe_state` 명령을 부른다 | 갱신이 `lease_ms` 넘게 없을 때 | 템플릿 시험: 갱신 멈춤 → `safe_state` 295–380 ms(`lease_ms` 300) |
| 워커 끝남 | Manager 가 죽으면 워커가 SIGTERM(PDEATHSIG)을 받아 정리(`safe_state`)로 | Manager SIGKILL | 1 s 안(`test_manager_sigkill_stops_workers_fast`) |
| 워커 멈춤 | 스레드가 멈추면 워치독보다 먼저 `safe_state` 뒤 exit 4, Manager 가 늘어나는 간격으로 다시 | `thread_stall_sec`(기본 2 s) | libworker 안전망 시험 |
| 보드 멈춤 | Manager 가 건강할 때만 systemd 워치독을 먹이고, systemd 가 보드 하드웨어 워치독을 먹인다 | 60 s 끊김 | `SystemdWatchdog`(컨테이너). **보드 실측 전** |
| 확인 | 계약 `confirm` 명령은 화면이 묻고, 게이트웨이도 `"confirmed": true` 없으면 428 | 위험 명령마다 | `test_confirm_needs_the_mark` |
| 같은 명령 한 번 | 답을 못 받고 다시 누른 같은 명령은 한 번만 실행 | 504·망 오류 뒤 재시도 | `host_request_once` |
| 불변식(C13) | 안에서 지켜야 할 것이 깨지면 이어가지 않고 CRITICAL 한 줄 + 종료 코드 70(`worker/invariant.hpp`), 관리자가 다시 띄운다. Manager: 워커 pid 가 겹치거나 1 이거나, 떠 있다는 워커에 프로세스가 없음(틀린 표로 신호를 보내지 않게). 게이트웨이: 로그인을 켰는데 권한 없이 지나간 요청(판정과 따로 다시 봄) | 루프마다·요청마다 | `invariant_catches_a_wrong_pid_table`·`test_passed_without_right`·`invariant_exits_70` |
| 폭주 | 실시간 루프 폭주(RLIMIT_RTTIME)·메모리·프로세스 수(cgroup)는 그 워커만 끝난다 | 상한 넘김 | `test_realtime_budget`·`test_cgroup_limits`·`dev/cgroup-check.sh` |

## 2. 워커별 위험 목록

| 워커(역할) | 위험 명령 | 성격 | `lease_ms` | `confirm` | `safe_state` |
|---|---|---|---|---|---|
| 템플릿 `example` | `source.boost` | 출력을 잠깐 키움(움직이는 명령의 본보기) | 300 | — | `source.normal` |
| 템플릿 `example` | `source.reset` | 셈을 지움(되돌릴 수 없음) | — | `confirm.source.reset` | — |
| `replay` | 녹화·재생(파일만) | 장치를 움직이지 않음 | — | — | — |
| 매니저 | 장치 명령 없음(mission 은 넘기기만, fault 대응은 규칙의 `do`) | — | — | — | — |

## 3. 기본 이상 규칙과 운용 범위

fault-manager 기본 프리셋(`managers/fault/presets/default.json`)에 장비와 상관없는 규칙을 둔다. 장치마다의 규칙·대응(`do`)은
제품 프로필이 더한다. 대응이 오르내리면 `max_actions`(기본 3)/`window_s`(600 s)에서 멈추고 사람이 확인한다.

| 규칙 | 조건 | 심각도 | 운용 범위 |
|---|---|---|---|
| `system_fault` | 시스템 건강 `fault` | critical | 시스템이 `ok`·`degraded` 안 |
| `worker_fault` | 어느 워커든 건강 `fault` 5 s | error | 워커가 `ok` |
| `board_hot` | 시스템 모니터 `temp_max_c` > 85 ℃ 10 s | warning | 보드 온도 85 ℃ 아래(Jetson 감속 전) |
| `status_lost`(내장) | status 주제 3 s 끊김 | warning | status-manager 가 1 s 마다 냄 |
