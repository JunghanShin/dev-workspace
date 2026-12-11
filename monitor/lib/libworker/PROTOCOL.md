# 워커 통신 규칙 (PROTOCOL)

워커 하나에 붙는 쪽(워크스페이스든 다른 프로그램이든)이 알아야 할 것은 이 파일 하나다. libworker가 모두 구현하고, 워커 폴더에 사본으로 들어 있어 워커 폴더만 받아도 함께 온다.
워크스페이스 design.md 9장(프로세스 계약)·6.6.7(워커 간 통신)의 워커 쪽 요약이다. 둘이 다르면 버그이고, 바꿀 때는 함께 바꾼다.

| 받는 쪽이 쓰는 것 | 이 파일 |
|---|---|
| 실행·설정·종료 | 1 |
| 소켓 경로 | 2 |
| 명령(요청/응답) | 3 |
| 스트림(발행 구독) | 4 |
| 오류 | 5 |
| 살아 있음 알림(heartbeat) | 6 |
| 무엇을 주고받는지(정의)와 버전 | 7 |
| 바로 쓸 클라이언트 | 8 |

## 1. 실행

```text
<워커 실행 파일> --config <설정 파일>
```

- 설정 파일: `{"id": "<워커 id>", "config_version": N, "config": {...}}`. `config` 칸은 워커마다 다르다(워커의 `workspace/worker-types.json` `config_schema`, 프리셋 `presets/*.json`). 틀리면 시작하지 않고 exit 1
- 가짜 장치 모드(장치 없이 시험): 설정에 `sim` 칸(프리셋 `sim`이 있는 워커는 그것을 쓰면 됨)
- `--io`: 입출력 정의(7)를 출력하고 끝냄

| exit code | 뜻 |
|---|---|
| 0 | 정상 종료(SIGTERM) |
| 1 | 설정·인자 오류 |
| 2 | 장치·SDK 초기화 실패(스스로 못 고침) |
| 3 | 소켓 등 워커 자체 자원 실패 |
| 4 | 내부 실패(스레드 멈춤·예외) |

| 신호 | 워커가 하는 일 |
|---|---|
| SIGTERM·SIGINT | 정리하고 exit 0 |
| SIGHUP | 설정 파일을 다시 읽어 바로 적용할 수 있는 칸(`live_keys`)만 반영 |
| SIGALRM | 자체 워치독 만료(처리 루프가 멈춤) → 커널 기본 동작으로 죽음 |

- 로그는 stdout/stderr 한 줄씩. 띄운 쪽이 파일로 돌린다
- 워커가 띄운 자식 프로세스는 워커의 프로세스 그룹에 남는다(그룹째 정리)

## 2. 소켓 경로

모두 Unix 소켓, 워커가 만든다(권한 0600, 같은 계정만). 설정 `command_socket`·`stream_socket`을 적으면 그 경로.

| 빌드 | 명령 | 스트림 | 다른 소켓(`<종류>`: 데이터 버스 등) |
|---|---|---|---|
| 단독(`-DWORKER_WORKSPACE=OFF`) | `$XDG_RUNTIME_DIR/<id>.sock` | `$XDG_RUNTIME_DIR/<id>.stream.sock` | `$XDG_RUNTIME_DIR/<id>.<종류>.sock` |
| 워크스페이스 연동(ON, `WORKSPACE_DATA` 있음) | `<데이터>/run/cmd/<id>.sock` | `<데이터>/run/stream/<id>.sock` | `<데이터>/run/<종류>/<id>.sock` |

`XDG_RUNTIME_DIR`이 없으면 `/tmp`. systemd 서비스에서는 `RuntimeDirectory=`로 정한 곳(`/run/<이름>`)을 `XDG_RUNTIME_DIR`로 주면 된다.

## 3. 명령 소켓

| 항목 | 규칙 |
|---|---|
| 종류 | `SOCK_STREAM` |
| 연결 | 명령 1건 = 연결 1개(보내고, 한 줄 받고, 닫음) |
| 메시지 | UTF-8 JSON 한 줄(`\n`으로 끝), 64 KiB 상한 |
| 시간 | 요청 한 줄을 2 s 안에 다 보내야 함. 응답은 장치를 기다려 늦을 수 있다(최대 60 s, 넘으면 `internal`). 보내는 쪽 기다림은 명령마다 정함(보통 2 s) |
| 응답 | 정확히 한 번 |

```json
{"cmd": "source.set_rate", "args": {"hz": 20}}
{"ok": true, "data": {"rate_hz": 20}}
{"ok": false, "error": {"code": "unavailable", "message": "device link down"}}
```

- 공통 명령: `get_status`(상태 전체: 공통 칸 `id`·`config_version`·`threads`·`runtime`·`last_command` + 모듈별 칸), `lease.renew`(명령 임대 연장). 나머지는 워커 정의(7)에 있다
- 요청의 `from`은 보낸 곳 이름(선택). 워크스페이스 밖에서는 넣지 않아도 된다

## 4. 스트림 소켓

| 항목 | 규칙 |
|---|---|
| 종류 | `SOCK_STREAM`, 발행하는 워커만 연다 |
| 연결 | 붙으면 기준 상태(`kf: true`) 먼저, 그 뒤 바뀐 것. 구독자는 읽기만 |
| 메시지 | JSON 한 줄씩 |
| 느린 구독자 | 버퍼 상한을 넘으면 워커가 끊는다. 다시 붙으면 새 기준 상태 |

```json
{"seq": 12, "kf": false, "t": 1762911105.2, "topics": {"<주제>": {...}}, "events": [...], "events_next": 0}
```

`kf`면 상태·이벤트를 통째로 바꾸고, 아니면 온 주제만 바꾸고 이벤트는 붙인다. 주제 값(객체)마다 그 값을 모은 시각 `t_mono_ns`(워커 보드 CLOCK_MONOTONIC, ns)가 있다. 나머지 칸은 정의(7)에 있다.

## 5. 오류 code

| code | 뜻 |
|---|---|
| `bad_request` | 명령·인자가 틀림 |
| `unavailable` | 장치·상대 연결 없음 |
| `timeout` | 장치 응답 없음 |
| `busy` | 같은 동작이 진행 중 |
| `forbidden` | 설정상 금지(허용 목록 밖) |
| `internal` | 워커 내부 실패 |

## 6. 살아 있음 알림 (heartbeat)

`SOCK_DGRAM` 한 줄, non-blocking(실패해도 워커는 멈추지 않음). 처리 루프의 모든 스레드가 살아 있을 때만 1 s마다 보낸다.

| 빌드 | 받는 곳 | 형식 |
|---|---|---|
| 단독(OFF) | systemd `NOTIFY_SOCKET`(있을 때만) | sd_notify: `READY=1`(초기화 끝, 한 번), `WATCHDOG=1`(1 s마다). 서비스에서 `Type=notify`·`WatchdogSec=`를 쓸 수 있다 |
| 연동(ON) | `WORKSPACE_NOTIFY_SOCKET`(Manager) | `READY=1 id=<id> libworker=<버전>`, `WATCHDOG=1 id=<id> progress=N config_version=N <지표>=<값> …` |

## 7. 정의와 버전

**밖으로 나가는 것은 모두 정의에 있다.** 정의에 없는 칸은 내보내지 않고, 받는 쪽도 쓰지 않는다.

| 정의 | 파일(워커 폴더) | 담는 것 |
|---|---|---|
| 공통 | `lib/libworker/io/common.json` | `get_status` 겉모양, 공통 명령, 오류 code, 스트림 겉모양, 이벤트 형식 |
| 역할 | `io/<역할>.json` | 그 역할(카메라, 짐벌 …)이면 누구나 같은 명령·주제 |
| 워커 | `io/self.json` | 이 워커만의 상태 칸·지표·명령 |
| 목록 | `io.json` | 내보내는 역할(`provides`)·쓰는 정의(`uses`) |

명령마다 `args`·`reply`·`errors`가 JSON Schema 꼴로 있다. 실행 파일에도 들어 있다(`<실행 파일> --io`).
버전: 칸·명령·주제를 **더하면** 작은 버전(1.0 → 1.1), **빼거나 이름·형식을 바꾸면** 큰 버전(1.x → 2.0). 1.0에 맞춘 쪽은 1.x와 이어지고 2.0과는 안 이어진다.

## 8. 클라이언트

| 언어 | 쓰는 것 |
|---|---|
| 명령줄 | `worker-cli`(libworker `tools/worker-cli.cpp`, 단독 빌드면 실행 파일 옆에 설치). `worker-cli --worker <id> status`, `call <명령> 키=값 …`, `watch [주제 …]` |
| C++ | libworker `worker/client.hpp`: `worker::send_command(socket, cmd, args)` |
| Python | 워커 틀 `python/workspace_worker.py`(표준 라이브러리만, 한 파일): `send_command(path, cmd, args)`, `CommandClient`, `Subscriber`(스트림) |
| 그 밖 | 위 3·4대로 Unix 소켓에 JSON 한 줄 |
