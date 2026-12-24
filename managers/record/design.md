# record-manager 설계서 (기본 탑재 매니저)

| 항목 | 내용 |
|---|---|
| 상태 | 확정(2026-11-24). 구현은 4장 순서대로 |
| 대상 | 정해진 주제·이벤트·명령을 같은 시간축으로 파일에 기록하고, 시간 범위로 찾는다 |
| 실행 파일 | `bin/record-manager`(C++, libworker 호스트 + 모듈 `record`). 소스 `src/`, `lib/record/` |
| 바탕 | `docs/managers.md`(매니저 공통 틀), design.md 6.9(기록), 공통 정의 `common.json`(이벤트·스트림·시각) |

매니저 공통 틀(`docs/managers.md`)을 따른다. 플랫폼 부품(`managers/record/`)이고, process-manager가 기본 탑재로 늘 띄운다.

**옛 `workspace-logger`와 같은 파일·같은 형식에 역할 주제·이벤트를 더해 쓴다.** 상주 Python이 없고(원칙 10), 기록이 한 곳·한 시간축이며, 죽으면 process-manager가 다시 켠다. 게이트웨이 `/history`는 그대로 파일을 읽는다.

## 1. 실행 구조

![record-manager 구조](structure.svg)

| 스레드 | 하는 일 | 큐(크기, 넘칠 때) |
|---|---|---|
| `record.pm` | process-manager 구독(`workers`, `manager`, `commands`), 끊기면 2 s마다 다시 붙음 | 256, 넘치면 오래된 것 버림 |
| `record.sub.<id>`(3단계) | 워커·매니저마다 스트림 구독(`many` 입력). 늘거나 줄면 목록만 다시 받음 | 상대마다 256, 넘치면 그 상대 것만 버림 |
| 코어(호스트 루프) | 거르기·솎기, 기록 줄 만들기, 찾기 요청 받기·답하기, 지표 | — |
| `record.write` | 파일에 쓰기: 줄마다 flush, 5 s마다 fsync, 파일 나누기, 오래된 것 지우기 | 4096, 넘치면 그 줄 버리고 `rec_drops` |
| `record.find0`..(분할·병합) | 찾기: 시간 범위 밖 파일은 빼고, 남은 파일을 조각(기본 4 MB)으로 나눠 처리 단위(기본 2, nice 10)가 맞는 줄을 모음 → 번호 순서로 합침(libworker `host.split`, 아키텍처 기준 B18) | 일 4개, 넘치면 `busy` |

- 코어는 파일을 만지지 않는다. 디스크가 느리거나 가득 차도 구독·코어는 계속 돈다
- 모든 스레드 ThreadWatch 감시(멈추면 기록하고 끝냄 → process-manager가 다시 켬)

## 2. 동작

### 2.1 무엇을 기록하나

| 종류(`type`) | 출처 | 언제 | 옛 logger와 |
|---|---|---|---|
| `worker` | process-manager `workers` | 상태가 바뀌면 바로, 아니면 실행 중 5 s·실행 중이 아니면 60 s(`retention.md`) | 간격만 다름 |
| `command` | process-manager `commands` | 올 때마다 | 같음 |
| `system` | process-manager `system` | 올 때마다 | 같음 |
| `logger` | 자기 자신 | 시작·끝·다시 붙음 | 같음(이름 그대로, `/history`가 읽음) |
| `topic` | 워커·매니저 스트림의 `topics` | 규칙의 간격마다 하나(솎기). `kf`(기준 상태)는 늘 | 새로 |
| `event` | 스트림의 `events` | 모두(솎지 않음). 기준 상태(kf)마다 다시 실려 오는 지난 이벤트는 뺌((보낸 곳, source)마다 마지막으로 남긴 것보다 `seq`가 크거나 `t_mono_ns`가 늦은 것만. 한 번에 난 이벤트는 시각이 같아 `seq`로 가림. 둘 다 보드에서 찾음) | 새로 |

### 2.2 규칙(매니저 설정 = 규칙 데이터)

```json
{
  "topics": [
    {"match": "*", "interval_ms": 1000},
    {"match": "*.camera", "interval_ms": 200}
  ],
  "exclude": [],
  "interval_s": 5,
  "stopped_interval_s": 60,
  "max_file_mb": 64,
  "max_total_mb": 8192,
  "keep_days": 14,
  "min_free_mb": 4096,
  "fsync_s": 5
}
```

| 키 | 뜻 | 기본 |
|---|---|---|
| `topics[].match` | `<보낸 곳>.<주제>` 글롭(`*`). 위에서부터 처음 맞는 것 하나. 그 뒤에 워커가 선언한 기록 주기(등록부 `integration.record`, 워크스페이스 design.md 4.2)가 이어지고, `topics`를 적지 않았을 때만 기본값이 끝에 붙음(운용 쪽이 이김) | 없으면 (선언 →) `status-manager.*`·`payload-manager.*` 5 s, `*` 1 s(`retention.md`) |
| `topics[].interval_ms` | (보낸 곳, 주제)마다 이 간격에 하나. `0`이면 오는 대로 모두 | 1000 |
| `exclude` | 기록하지 않을 `<보낸 곳>.<주제>` 글롭 | 없음 |
| `interval_s`, `stopped_interval_s` | 워커 상태 줄 간격: 실행 중 · 실행 중이 아님(상태가 바뀌면 바로) | 5, 60 |
| `max_file_mb`, `max_total_mb` | 파일 하나·전체 상한, 넘으면 새 파일·오래된 것부터 지움 | 64, 8192 |
| `keep_days`, `min_free_mb` | 이보다 오래된 파일 지움 · 디스크 빈 곳이 이 아래면 오래된 것부터 지움(0 = 안 봄). 새 파일을 열 때와 10분마다 | 14, 4096 |
| `fsync_s` | 디스크에 확실히 쓰는 간격 | 5 |

- 환경 변수(`WORKSPACE_LOGGER_*`)는 읽지 않는다. 값은 이 설정 칸으로만 받는다(프로필 `managers/record` 프리셋)
- 규칙은 설정 스키마로 검사(design.md 6.10). 프로젝트는 프로필로 덮어쓴다

### 2.3 기록 줄

```json
{"t": "2026-11-24T10:00:00.123+09:00", "t_mono_ns": 123456789000, "type": "topic", "src": "cam1", "topic": "camera", "v": {}}
{"t": "...", "t_mono_ns": 123456790000, "type": "event", "src": "cam1", "v": {"severity": "warning", "code": "link_down"}}
```

- `t`: 사람이 읽는 시각(옛 logger와 같음). `t_mono_ns`: 같은 시간축(보드 CLOCK_MONOTONIC, 공통 정의). 주제 값에 `t_mono_ns`가 있으면 그것(잰 시각), 없으면 받은 시각
- 파일: `<데이터>/records/{처음 쓴 시각}_{boot_id 8자}.jsonl`(옛 logger와 같음). 같은 부팅이면 이어 씀

### 2.4 찾기

명령 `record.find`(읽기 명령):

```json
{"cmd": "record.find", "args": {"since_ns": 0, "until_ns": 0, "kinds": ["event"], "src": "cam1", "topic": "*", "limit": 1000}}
```

- 답: `{"lines": [...], "more": true|false}`. `limit` 최대 5000, 그보다 많으면 `more`
- 지금 부팅 파일만 `t_mono_ns`로 찾는다(부팅이 바뀌면 시계가 0부터라). 지난 부팅은 `t`(사람 시각)로 `since`·`until`
- 내보내기(파일로 잘라 받기)는 없다
- 나눠 찾기(B18): ① 시간 범위(`since`·`until`, `since_ns`·`until_ns`)가 있으면 파일마다 첫·끝 줄만 읽어 범위 밖이 확실한 파일은 열지 않음(시계가 파일 중간에서 뒤로 튄 줄은 못 볼 수 있음 — 첫·끝 중 작은·큰 값으로 판단) ② 남은 파일을 줄 끝에서 조각으로 나눠 처리 단위들이 거름 ③ 번호(파일·조각) 순서로 이은 줄 수가 `limit`을 넘으면 뒤 조각은 취소하고 `more` ④ 답은 차례로 찾은 것과 같음. `files`는 연 파일 수
- 단위 수·조각 크기: 워커 설정 맨 위 `"split": {"record.find": {"units": 4, "chunk_kb": 4096}}`. 찾기는 장부를 쓰지 않음(짧은 조회)

### 2.5 종류별 횟수 (아키텍처 기준 U1, 2026-12-16 함께 정함)

명령 `record.counts`(읽기 명령). **따로 저장하지 않고 부를 때 기록 파일을 훑어 센다** — 새 저장 상태가 없고 기록과 숫자가 어긋나지 않는다. 그래서 보관 기간(`keep_days`, 기본 14일)까지만 센다.

```json
{"cmd": "record.counts", "args": {"since": "2026-12-09T00:00:00+09:00", "until": "..."}}   // 또는 since_ns·until_ns, 없으면 남은 기록 전부
→ {"events": {"<src>": {"<code>": {"severity": "warning", "n": 12}}},
   "command_errors": {"<error.code>": n},
   "worker_failures": {"<워커 id>": {"exit_2": n, "SIGSEGV": n, "stalled": n}},
   "files": n, "lines": n}   // lines: 연 파일에서 본 줄 수
```

| 무엇 | 세는 줄 | 나누는 것 |
|---|---|---|
| 이벤트 | `type: event` | 보낸 곳 · `code`(심각도는 마지막 것) |
| 명령 실패 | `type: command`, `ok: false` | `error.code`(`bad_request`·`timeout`…) |
| 워커 비정상 종료 | `type: worker`, `changed: true`, `actual_state: exited`(Manager 가 실패마다 한 번 이 상태로 바꿈) | `last_error` 가 `stalled` 로 시작하면 `stalled`, 아니면 `last_signal`(신호 이름), 아니면 `exit_<last_exit_code>`(PROTOCOL: 1 설정·2 장치·3 자원·4 내부) |

- 사람 글은 내보내지 않는다(code·신호 이름·종료 코드만). 이벤트 내용·명령 인자도 세지 않는다
- 찾기와 같은 분할·병합(`record.find` 처리 단위 공유): 조각마다 센 것을 더한다. 줄 하나만 보고 세므로 조각 경계에 상관없다
- 빠르게: 셀 수 있는 줄(`"type":"event"`, `"type":"command"`+`"ok":false`, `"type":"worker"`+`"actual_state":"exited"`)만 글자로 골라 해석한다. 보드 7일 기록 4 GB 중 1천 줄 남짓. 그래도 수 초 걸려 계약에 `"timeout_s": 30`(게이트웨이 기본 3 s 대신, `docs/command-path.md` 3장)
- 보는 곳: `dev/system-check.sh` 가 최근 7일을 표로(판정 없이 알림만). 화면(시스템 모니터)은 두지 않음. 지표 `record_finds` 는 찾기·세기를 함께 센다
- 하지 않음: 게이트웨이 앞단에서 거절된 요청(401·403·428)은 기록에 남지 않아 세지 않는다(게이트웨이 메모리 숫자 `requests.rejected` 그대로). 운영 쪽으로 올리기(위성)도 하지 않음 — 세는 것은 부를 때 기록 파일에서 나오므로 기록 폴더(`records/`)를 장비 밖으로 옮길 때(장비 회수 등) 같이 나간다. `install.sh --backup` 은 `config/`·`state/` 만 묶고 기록은 넣지 않는다(`docs/operations.md` 백업·복원)

## 3. 인터페이스 명세 (ICD)

| 무엇 | 내용 |
|---|---|
| 입력 | process-manager Manager API 구독(매니저 읽기 소켓 `manager-record-manager.sock`. 설정·환경 변수가 없을 때만 예전 `manager-logger.sock`, libworker `ManagerSubscription`). `io.json` `uses`: 모든 스트림(`many: true`, 정의는 가리지 않음: 내용은 해석하지 않고 그대로 기록) |
| 명령 | `record.find`·`record.counts`(읽기, `io/self.json` 1.2 에 선언 — REST 보기 권한으로 부름), `get_status` |
| 주제 | `record`: `{"file": "<지금 파일>", "lines": n, "bytes": n, "drops": n, "disk_free_mb": n}` 1 s |
| 이벤트 | `disk_low`(warning, 남은 공간 < 5%), `write_failed`(error), `pm_lost`(warning, process-manager 구독이 끊김) |
| 지표 | `record_lines`, `record_bytes`, `record_drops`, `record_files`, `record_write_errors`, `record_pm_link`, `record_disk_free_mb`, `record_finds`(모듈 접두어 `record_`) |

## 4. 구현과 확인

- 기록 줄 `worker`·`command`·`system`·`logger`는 옛 workspace-logger와 같은 모양(시각만 빼고 글자 그대로). `test_compare.py`가 저장한 정답 줄(`test/logger_expected.jsonl`)과 맞댄다. 단위·통합 시험·TSan
- 기본 탑재(`worker-types.json`, `kind: manager`, `stop_order: 2`), process-manager 수락 시험 `test_managers`. 게이트웨이 `/history` 그대로
- `topic`·`event` 줄: `io.json` `uses.streams`(`from: "*"`, `many`), 구독 스레드 `rs.<id>`, 규칙 `topics`·`exclude`. 단위·통합 시험(가짜 워커 스트림, 목록에서 빠지면 구독 끊음)
- 보드 확인: RSS 3.6 MB·스레드 4, 같은 파일에 이어 씀, 끌 때 `stop` 맨 끝(워커 → record), 주제 1 s 솎기, 이벤트 중복 없음, 데이터 폴더에 남은 `WORKSPACE_LOGGER_*`는 "ignored"만

## 5. 끝날 때

워크스페이스를 내릴 때 마지막까지 기록해야 한다. process-manager가 끌 때 순서를 **워커 → 다른 매니저 → record**로 한다. record는 끝나기 전에 쓰기 큐를 비우고 fsync한다.

## 6. 시험

| 무엇 | 어떻게 |
|---|---|
| 코어 | 단위 시험: 거르기·솎기·`kf`·이벤트 모두·줄 모양(가짜 시계·가짜 입력) |
| 쓰기 | 파일 나누기·지우기·느린 디스크(가짜 지연)·가득 참(버림 지표) |
| 옛 logger와 같음 | 저장한 정답 줄과 종류별 줄 비교(`test_compare.py`) |
| `/history` | 게이트웨이 수락 시험 그대로 |
| 찾기 | 범위·조건·`limit`·`more`, 찾는 동안 기록이 막히지 않음 |
| 동시성 | TSan |

## 7. 함께 정한 것 (2026-11-24)

| # | 항목 | 정한 것 |
|---|---|---|
| 1 | logger 흡수 | record-manager가 `workspace-logger`를 대신함(같은 파일·형식, Python 삭제) |
| 2 | 기본 기록 대상 | 모든 주제 1 s에 하나 + 이벤트·명령 모두 |
| 3 | 파일 형식 | jsonl 유지(지금 `/history`가 그대로 읽음). 내장 DB 등은 나중 |
| 4 | 찾기 | 명령 `record.find`(최대 5000줄). 내보내기는 없음 |
| 5 | 끝날 때 순서 | process-manager가 워커 → 다른 매니저 → record 순서로 끔 |
| 6 | 영상 | 기록하지 않음(지금처럼 replay 워커). record는 텔레메트리·이벤트만 |
