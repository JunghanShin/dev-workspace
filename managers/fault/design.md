# fault-manager 설계서 (기본 탑재 매니저)

| 항목 | 내용 |
|---|---|
| 상태 | 구현. 단위·통합·process-manager 수락 시험(개발 모드 잡아 두기·`fault.run_action` 포함, `docs/modes.md`). 보드 확인: 떠 있음, 이상 없음(status_lost 없음), 시스템 ok, 입력 link true |
| 대상 | **이상 판단**: 규칙으로 이상을 올리고 내리며(심각도), 올릴 때 정해 둔 대응을 mission-manager에 요청한다 |
| 실행 파일 | `bin/fault-manager`(C++, libworker 호스트 + 모듈 `fault`). 소스 `src/`, `lib/fault/` |
| 바탕 | `docs/managers.md`(공통 틀, 요청 방향 fault → mission), `docs/layers.md` 4장(다른 매니저가 죽어도 이상 판단은 돎), 원칙 15(장치 자체 안전장치가 최후, 매니저는 시스템 수준 감독)·원칙 18(엔진은 코드, 규칙은 데이터) |

매니저 공통 틀을 따른다. status가 "지금 어떤가"(건강)를 보여 준다면, fault는 "무엇이 잘못됐고 무엇을 해야 하나"를 규칙으로 판단한다. 플랫폼은 장비를 모르므로 **기본 규칙은 없다**. 규칙(조건 → 심각도 → 대응)은 프로젝트가 데이터로 넣는다.

## 1. 실행 구조

![fault-manager 구조](structure.svg)

| 스레드 | 하는 일 | 큐(크기, 넘칠 때) |
|---|---|---|
| 코어(호스트 루프) | 규칙 판정(200 ms마다·입력이 오면), 이상 목록, 대응 요청, 주제·이벤트 | — |
| `fault.sys` | status-manager 주제 `system`(입력 `system`, 하나) | 16, 오래된 것 버림 |
| `fs.<id>` | 워커·매니저 스트림의 이벤트(`many`, 입력 `streams`) | 상대마다 64, 오래된 것 버림 |
| `fault.pm` | process-manager 구독: 워커 지표(heartbeat)·운용 모드 | 256, 오래된 것 버림 |
| `fault.cmd` | mission-manager에 `mission.send`(입력 `mission`, libworker `CommandClient`) | 16, 차면 그 대응은 실패로 기록 |
| `fault.pub` | 주제 `fault` | — |

## 2. 규칙(매니저 설정 = 규칙 데이터)

```json
{
  "rules": [
    {"id": "cam_lost", "when": {"health": {"worker": "cam*", "is": ["fault", "off"]}}, "for_s": 3,
     "severity": "error", "text": "카메라 끊김",
     "do": [{"target": "payload-manager", "cmd": "payload.power", "args": {"module": "cam1", "on": true}}]},
    {"id": "hot", "when": {"metric": {"worker": "system-monitor", "name": "temp_max_c", "above": 85}}, "for_s": 10,
     "severity": "warning"},
    {"id": "link_drop", "when": {"event": {"code": "link_down", "worker": "*"}}, "hold_s": 30, "severity": "warning"}
  ]
}
```

| 키 | 뜻 |
|---|---|
| `id` | 규칙 이름(이상 이름) |
| `when` | 조건 하나: `health`(워커 건강, status 주제), `metric`(heartbeat 지표 `above`·`below`), `event`(이벤트 code·워커 글롭), `system`(시스템 건강 `is`) |
| `for_s` | 조건이 이만큼 이어져야 올림(기본 0). 건강·지표·시스템 조건만 |
| `hold_s` | 이벤트 조건: 이벤트를 받으면 올리고 이만큼 지나면 내림(기본 10) |
| `max_actions`·`window_s` | 오르내림 상한(아키텍처 기준 C12): 같은 이상이 `window_s`(기본 600) 안에 `max_actions`(기본 3)번 대응을 보냈으면 그다음 올림부터 대응을 보내지 않고 이벤트 `fault_action_suppressed`(warning), 이상 칸 `suppressed: true`. 창이 지나도 그대로 — 사람이 `fault.ack` 해야 셈을 처음부터 다시. `max_actions: 0` 이면 상한 없음. 개발 모드(잡아 둠)는 세지 않는다 |
| `severity` | `warning` · `error` · `critical` |
| `text` | 사람이 읽는 말(없으면 규칙 id) |
| `do` | 올릴 때 한 번 할 대응 목록. 각각 `{"target", "cmd", "args"}` → mission-manager에 `mission.send`(워커에 직접 보내지 않음) |

- 워커 id 글롭에 맞는 워커가 여럿이면 워커마다 따로 판정한다(이상 이름 `<규칙 id>:<워커>`)
- 규칙은 설정 스키마로 검사(틀리면 매니저가 뜨지 않음, exit 1). 비우면 아무것도 판단하지 않는다(이상 목록만 빈 채로)
- **조건 조합(all·any)·단계 대응(stages):** `escalate.md`. 칸이 없으면 위와 같음

### 2.1 워커 선언 규칙과 운용 대응 표 (워크스페이스 design.md 4.2)

- **워커 선언 규칙:** 워크스페이스가 등록 때 읽은 워커의 `integration.faults`가 process-manager 워커 상태 `integration`으로 온다(이미 정규화됨: id `<type>.<id>`, 조건 `worker` = 그 워커, `self` → 그 워커). 바뀔 때만 규칙을 다시 짠다(올라간 이상 중 빠진 규칙의 것은 다음 판정에 내려감). 형식이 틀리면 그 워커의 선언만 빼고 이벤트 `fault_rules_skipped`, 상태 `declared_skipped`
- **운용 쪽 `rules`:** 지금 형식 + `{"id": "<type>.<id>", "off": true}`(선언 규칙 끄기). 같은 id의 규칙은 선언을 덮어쓴다(운용 쪽 > 워커 선언)
- **운용 대응 표 `policy`:** `[{"group", "severity", "rule", "do"}]` — 적은 거르개만 따짐(`group`: 워커 묶음 글롭(선언 `payload.group`), `severity`: 같음, `rule`: 규칙 id 글롭). 이상이 올라갈 때와 단계로 심각도가 오를 때 맞는 항목의 `do`를 규칙 `do`에 더한다(같은 대응은 한 번, 오르내림 상한·개발 모드 잡아 두기도 같이). **비면 알림만**(플랫폼 기본값 — 무엇을 할지는 운용 쪽)

```json
{"policy": [{"group": "flight", "severity": "critical", "do": [{"target": "<비행 제어 워커>", "cmd": "<귀환 명령>"}]}],
 "rules": [{"id": "camera_t.temp_high", "off": true}]}
```

## 3. 이상의 일생

| 단계 | 하는 일 |
|---|---|
| 올림 | 조건이 `for_s` 넘게 이어짐(이벤트는 받는 즉시) → 이상 목록에 넣고 이벤트 `fault_raised`(심각도 그대로), 대응 `do`를 한 번 |
| 내림 | 조건이 풀림(이벤트는 `hold_s` 지남) → 목록에서 빼고 이벤트 `fault_cleared`(info) |
| 확인 | `fault.ack {"id"}`: 사람이 봤다고 표시(목록에 `acked: true`). 확인해도 조건이 남아 있으면 이상은 그대로 |
| 대응 결과 | mission 답을 이상에 붙임(`actions: [{"cmd", "ok", "error"}]`), 실패면 이벤트 `fault_action_failed` |

- **대응은 운용 모드에서 저절로.** 개발 모드(워크스페이스)에서는 판정·단계·심각도는 같게 돌고, 대응은 보내지 않고 잡아 둔다(3.1). 장비 하나씩 시험할 때 자동 대응이 끼어들지 않게, 그러나 규칙은 보드에서 그대로 보이게(`docs/modes.md` 3장)
- **다시 하지 않음:** 같은 이상이 올라가 있는 동안 대응을 되풀이하지 않는다. 내렸다가 다시 올라가면 다시 한다
- **장치 자체 안전장치가 먼저:** fault는 시스템 수준 감독이다. 빠른 보호(전원, 통신 끊김 대응)는 장치가 스스로 한다(원칙 15)

### 3.1 개발 모드: 잡아 둔 대응 (`docs/modes.md` 3장)

| 항목 | 내용 |
|---|---|
| 잡아 둠 | 올림(`do`)·단계(`stages[].do`)마다 대응을 보내지 않고 목록에 남김. 단위 = 이상 + 단계(0 = 처음 `do`, n = `stages[n-1].do`), 칸 = 대응들·잡은 시각. `do`가 없는 단계는 잡을 것 없음 |
| 알림 | 잡을 때 한 번 이벤트 `fault_action_held`(notice, `detail {fault, rule, stage, actions}`). 이상의 `actions[]`에는 `held: true` |
| 보임 | 주제 `fault`·`fault.list`·get_status `fault` 칸의 `held_actions: [{"id", "stage", "actions": [{"target", "cmd", "args"}], "held_ns", "age_ms"}]`, 지표 `fault_held_actions`(지금 수) |
| 실행 | `fault.run_action {"id", "stage"?}`(stage 없으면 0): 자동 대응과 같은 길(`mission.send`)로 보내고 목록에서 뺌. 이상의 `actions[]`는 `manual: true`, 답은 자동과 같이 `ok`·`error`. 응답 `{"id", "stage", "sent": [...]}` |
| 오류 | 잡아 둔 것 없음·틀린 인자 `bad_request`, 운용 모드 `forbidden`("actions run automatically in operation"), mission 끊김 `unavailable`(잡아 둔 것은 그대로) |
| 지움 | 이상이 내려가면 잡아 둔 대응도 지움(다시 올라가면 다시 잡음) |
| 운용 | 지금처럼 바로 보냄. 잡아 두지 않음 |

## 4. 내보내는 것 (ICD)

| 무엇 | 내용 |
|---|---|
| 주제 `fault` | `{"active": {"<이상>": {"rule", "worker", "severity", "text", "since_ns", "acked", "stage", "actions": [...], "suppressed"}}, "counts": {"warning", "error", "critical"}, "worst": "none\|warning\|error\|critical", "held_actions": [...]}`, 바뀌면 바로, 그대로면 1 s. 역할 정의 `fault` 1.3 |
| 이벤트 | `fault_raised`, `fault_escalated`, `fault_cleared`, `fault_action_failed`, `fault_action_held`(개발 모드), `fault_action_suppressed`(오르내림 상한) |
| 명령 | `fault.list`(읽기), `fault.ack {"id"}`(운용 조작), `fault.run_action {"id", "stage"?}`(개발 모드만, 3.1) |
| 지표 | `fault_active`, `fault_worst`(0 none … 3 critical), `fault_raised`, `fault_escalated`, `fault_actions`, `fault_action_failed`, `fault_held_actions` |
| 입력 | `system`(status, 하나), `streams`(`many`, 이벤트), `mission`(명령 보낼 곳, 하나), process-manager 구독 |

## 5. 다른 곳에서 바꾸는 것

| 곳 | 바꾸는 것 |
|---|---|
| process-manager | 매니저가 `io.json` `uses`에 역할 `mission`을 적으면, mission-manager의 허용 목록(`peers.json`)에 `mission.send`를 자동으로 연다(요청 방향 fault → mission은 플랫폼 규칙이라 사람이 `commanders`에 적지 않아도 되게) |
| mission-manager | 없음(fault의 요청도 다른 명령처럼 (대상, 역할) 큐로. `origin: fault-manager`) |

## 6. 끊겼을 때

| 상황 | 어떻게 |
|---|---|
| status가 없음·끊김 | 건강 조건은 판정하지 않고(올라간 이상은 그대로 둠), 이상 `status_lost`(warning)를 스스로 올림 |
| mission이 없음·끊김 | 대응은 실패로 기록(`fault_action_failed`), 이상 판단은 계속 |
| fault가 죽음 | process-manager가 다시 켬. 다시 뜨면 이상 목록은 비고 조건을 처음부터 봄(올라가 있던 이상은 조건이 남아 있으면 다시 올라감, 대응도 다시) |

## 7. 시험

| 무엇 | 어떻게 |
|---|---|
| 코어 | 단위 시험: 조건 종류별 올림·내림, `for_s`·`hold_s`(가짜 시계), 워커 글롭으로 여럿, 대응 한 번만, 오르내림 상한(넘으면 멈춤·ack 로 다시·개발 모드는 안 셈), 개발 모드에서 대응 잡아 둠·`run_held`로 꺼냄·내리면 지움, 규칙 검사 |
| 통합 | 가짜 status 주제·가짜 mission 명령 소켓 → 건강 fault 3 s → 이상 올림·`mission.send` 한 번, 풀리면 내림, 운용에서 `fault.run_action` → `forbidden`. 개발(가짜 process-manager `access_mode: development`): 이상·단계 그대로, 보냄 없음, `held_actions` 둘·이벤트 `fault_action_held` 둘 → `run_action`으로 하나 보냄·목록에서 빠짐, 없는 것 `bad_request`, 풀리면 남은 것 지움 |
| process-manager | 역할 `mission`을 쓰는 매니저가 mission의 `peers.json`에 `mission.send`로 들어감 |
| 동시성 | TSan |

## 8. 함께 정한 것 (2026-11-24)

| # | 항목 | 정한 것 |
|---|---|---|
| 1 | 기본 규칙 | 없음(플랫폼은 장비를 모름). 프로젝트가 규칙 데이터로 넣음 |
| 2 | 조건 종류 | 워커 건강, heartbeat 지표, 이벤트, 시스템 건강. 한 규칙에 조건 하나(조합은 `escalate.md`) |
| 3 | 대응 | `do`의 명령을 mission-manager에 `mission.send`로(워커에 직접 안 보냄), 올릴 때 한 번 |
| 4 | 개발 모드 | 대응은 건너뛰고 "할 뻔한 대응"만 남김. 이상 판단·목록은 그대로. → 2026-11-25 바꿈: 잡아 두고 `fault.run_action`으로 실행(3.1, `docs/modes.md`) |
| 5 | 확인(ack) | 사람이 봤다는 표시만. 조건이 남아 있으면 이상은 그대로 |
| 6 | mission 허용 | 역할 `mission`을 쓰는 매니저는 process-manager가 mission 허용 목록에 자동으로 넣음 |
| 7 | 하지 않는 것 | 격리(모듈을 자동으로 끄는 것은 `do`로 payload에 요청해서 함). 조건 조합·단계 대응은 `escalate.md`, 화면 표시는 `ui/system-panel.md` |
