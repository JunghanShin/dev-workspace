# libworker: C/C++ 워커 공통 뼈대

워크스페이스 워커 계약(`design.md` 6.6, 9장)을 지키는 데 필요한 부분만 모은 정적 라이브러리. **워크스페이스에 의존하지 않는다.** heartbeat를 받는 곳(연동: Manager, 단독: systemd `NOTIFY_SOCKET`)과 소켓 기본 자리 말고는 같은 코드로 돈다.

**워커에 붙는 쪽이 볼 통신 규칙은 [`PROTOCOL.md`](PROTOCOL.md) 하나**(실행·소켓 경로·명령·스트림·오류·heartbeat·정의와 버전·클라이언트).

| 헤더 | 내용 |
|---|---|
| `worker/workspace.hpp` | **워크스페이스 연동(③층)이 닿는 유일한 곳**: Manager heartbeat(`Notifier`), 소켓 기본 경로(`default_command_socket`/`default_stream_socket`), `workspace_data_dir`, `WORKSPACE_WORKER_ID`. 빌드 옵션 `WORKER_WORKSPACE`(기본 ON: `src/workspace/workspace.cpp`, OFF: `src/standalone.cpp` — heartbeat는 systemd `NOTIFY_SOCKET`이 있을 때만 `READY=1`·`WATCHDOG=1`, 소켓은 `$XDG_RUNTIME_DIR`·`/tmp`) |
| `worker/host.hpp` | **호스트와 모듈**(모듈은 `host()`로 붙은 호스트를 앎, `thread_stall_default`)(design.md 6.6.3): `Host`가 실행 인자·설정(모듈 칸 나눠 주기)·워치독·스레드 감시·heartbeat·명령 소켓(배달, `get_status` 모으기)·종료를 맡고, `Module`(이름, `configure`, `reconfigure`(바로 적용, SIGHUP → `reload_file`), `start`, `add_pollfds`/`on_poll`/`on_timer`/`next_wakeup`, `handle`, `status`, `metrics`, `failed`, `stop`)을 붙인다. `Metrics`(지표 접두어), `alias`(예전 명령 이름), `legacy_keys`(예전 설정), `call_module`(모듈 시험), `libworker_version()`(READY의 `libworker=`, 버전은 CMakeLists `project(... VERSION)`). **기본 안전망**(항상 켜짐, design.md 6.6.9 ②): 모든 진입점 예외 잡기(명령은 오류 응답, `on_timer`·`on_poll` 연달아 3번이면 exit 4, `worker::Fatal`은 바로), 루프 시간 지표 `host_loop_ms`, 멈춘 스레드가 이어지면 워치독보다 먼저 `safe_state()` 뒤 exit 4, `get_status`의 `runtime`. 호스트 키 `stages`, `loop_budget_ms` |
| `worker/config.hpp` | 설정 파일 읽기(`{"id", "config_version", "config"}`, id 없으면 `WORKSPACE_WORKER_ID` → 파일 이름), 키·타입 검사, 명령 소켓 기본 경로 |
| (안쪽) `src/command_server.hpp`·`src/input_check.hpp`·`src/schema.hpp` | 명령 소켓 서버(9.6)·입력 대조·스키마 검사 — 호스트가 쓰는 안쪽 헤더. 워커 코드는 `host.hpp`·`peer.hpp` 로 쓴다(0.25.0부터 공개 자리에 없음) |
| `worker/client.hpp` | 소켓 클라이언트: `send_command`(명령 소켓, CLI·시험용), `send_request`(JSON 한 줄 요청·응답), `manager_call`(워커 선언 `"manager_api": true`인 워커만: Manager API, 환경 변수 `WORKSPACE_MANAGER_SOCKET`. 아니면 `no_manager_api`, design.md 6.5) |
| `worker/peer.hpp` | **워커 간 통신**(design.md 6.6.7): `Subscriber`(상대 스트림 구독, 끊기면 다시 붙음, `next()` → `Update{down, kf, topics, events}`), `CommandClient`(상대 명령 소켓으로 비동기 요청, `send()` → 번호, `next()` → `Reply`). 둘 다 이름 있는 스레드 + 큐, `wake_fd()`를 `add_pollfds`에. 큰 데이터는 libframebus `Consumer` |
| `worker/runtime.hpp` | heartbeat(`WORKSPACE_NOTIFY_SOCKET`), 자체 워치독(커널 타이머), SIGTERM·SIGINT 정지 요청 |
| `worker/child.hpp` | 자식 프로세스(ffmpeg 등) 띄우기·끝내기 |
| 가짜 장치 모드(`host.hpp`) | 설정 맨 위 `"sim": {"cmd": "@EXEC_DIR@/<이름>-sim ..."}`(또는 `{}`): 호스트가 가짜 장치 프로그램을 모듈보다 먼저 자식으로 띄우고 죽으면 2 s 뒤 다시, 끝날 때 정리. READY `sim=1`, `get_status`의 `sim`, `Host::sim()`. `exec_dir()`·`expand_exec_dir()`(실행 파일 폴더, `@EXEC_DIR@`) (design.md 6.6.8) |
| `worker/stage.hpp` | **제공 도구: 입력·출력 단계**(design.md 6.6.9 ③): `host.input<T>(이름, 읽기, 처리)`, `host.output<T>(이름, 쓰기)`. 스레드 + 큐 + 대기 상한 + 멈춤 감지 + 지표(`<단계>_q`, `_q_max`, `_lag_ms`, `_drops`, `_errors`)를 한 번에, 읽기·쓰기 예외는 세고 계속, 처리 예외는 그 항목만 버림, 처리 시간 예산. 설정 `stages`로 크기·넘칠 때·대기 상한·우선순위·CPU. `worker::Fatal` |
| `worker/mutex.hpp` | 제공 도구: 우선순위 상속 잠금 `worker::Mutex`(실시간 스레드와 같이 쓰는 잠금). 커널이 PI futex를 지원하지 않으면(ENOTSUP, Jetson QEMU 시험 등) 보통 잠금으로 물러남, `priority_inherit()`로 확인 |
| `worker/queue.hpp` | 스레드 사이 큐 `BoundedQueue<T>`: 용량 제한, 넘칠 때 정책(`DropOldest`/`Reject`/`DropNewest`), push는 막히지 않음, `pop_for`(시간 제한) 또는 `wake_fd()`를 `poll()`에 넣어 대기, `close()`, 통계 |
| `worker/thread.hpp` | `WorkerThread`(이름 있는 스레드. 이름은 운영체제 스레드 이름으로도 붙음(15자, 규칙 `<모듈>.<역할>`), 정지 요청, `beat()`, 예외 → `failed()`), `ThreadWatch`(스레드 멈춤 감지, `all_alive()`일 때만 워치독 갱신. 실행 중 언제 등록해도 안전, 할 일을 다 하고 끝난 스레드는 검사에서 빠짐). 제공 도구: `ThreadOptions`(실시간·nice·CPU 고정)를 `set_options` 또는 `apply_thread_options`로. 권한이 없으면 경고하고 보통으로 계속, `info()`에 적용 결과 |
| `third_party/nlohmann/json.hpp` | JSON (v3.11.3, MIT) |
| `tools/run-workers.sh` | 워커 여러 개를 워크스페이스 없이 함께 띄우고 함께 내리는 셸 |
| `tools/worker-cli.cpp` | 공용 CLI `worker-cli`: 어느 워커에나 `status`, `call <명령> 키=값`, `watch [주제]`(PROTOCOL.md 8). 단독 빌드면 `bin/`에 설치 |
| `tools/standalone/` | 단독 설치: `install-standalone.sh <워커 폴더> [--dest DIR]`(기본 지금 폴더에 `<이름>/`: `bin/`·`config.json`·`io/`·`<이름>.service`·`run.sh`), `worker.service.in`(Type=notify, WatchdogSec, Restart=on-failure) |

## 워커 내부 구조 (병렬 파이프라인, design.md 6.6.1)

통신·장치·영상 워커는 RX 스레드 → rx 큐 → Core(상태 단일 소유) → tx 큐 → TX 스레드로 만든다.

```cpp
worker::ThreadWatch watch(std::chrono::milliseconds(1500));      // 이보다 오래 beat가 없으면 멈춘 것
worker::BoundedQueue<Message> rx_q(1024, worker::Overflow::DropOldest);
worker::BoundedQueue<Message> tx_q(256, worker::Overflow::Reject);

worker::WorkerThread rx("rx", watch, [&](worker::WorkerThread& t) {
    while (!t.stopping()) {
        if (auto m = link.receive(100ms)) rx_q.push(std::move(*m));  // 시간 제한 있는 대기
        t.beat();
    }
});
worker::WorkerThread tx("tx", watch, [&](worker::WorkerThread& t) {
    while (!t.stopping()) {
        if (auto m = tx_q.pop_for(100ms)) link.send(*m);
        t.beat();
    }
});
rx.start();
tx.start();

// Core: poll(rx_q.wake_fd(), 명령 소켓, 타이머) → rx_q.drain() → 상태·명령 처리
// 1초마다: if (watch.all_alive(now)) { worker::arm_watchdog(...); notify.send("WATCHDOG=1 ..."); }
```

## 다른 워커와 주고받기 (design.md 6.6.7)

```cpp
// 모듈 start(): 상대 id는 설정 칸(스키마 "format": "worker_id")에서
sub_ = std::make_unique<worker::Subscriber>(host.watch(), cfg_.peer, worker::Subscriber::Options{"peer.sub"});
cmd_ = std::make_unique<worker::CommandClient>(host.watch(), cfg_.peer, worker::CommandClient::Options{"peer.cmd"});
sub_->start();
cmd_->start();
// add_pollfds: fds.push_back({sub_->wake_fd(), POLLIN, 0}); fds.push_back({cmd_->wake_fd(), POLLIN, 0});
// on_poll:     while (auto u = sub_->next()) { if (!u->down) last_ = u->topics; }
//              while (auto r = cmd_->next()) { /* r->id로 대기 중 요청을 찾아 reply(r->response) */ }
// 보내기:      uint64_t id = cmd_->send("source.set_rate", {{"hz", 20}});   // 0이면 큐가 참
//              cmd_->send(cmd, args, {{"origin", "screen"}});   // 봉투에 칸 더하기(명령 입구 매니저)
```

상대가 없거나 다시 시작해도 살아서 다시 붙는다(`connected()`, `reachable()` → 지표 `<모듈>_link`). 본보기: 틀의 `lib/peer`.

## 매니저 도구 (`worker/manager_link.hpp`, 워크스페이스 docs/managers.md)

```cpp
// 여러 워커 입력(io.json uses "many": true): 입력 파일의 "many" 칸. 1 s쯤마다 refresh()
worker::ManyInputs many("", host.id());          // 경로를 비우면 WORKSPACE_INPUTS_FILE
if (many.refresh()) for (const auto& id : many.workers("streams")) { /* 구독 더하고 빼기 */ }
// process-manager 구독(Manager API subscribe). 끊기면 다시 붙음. 받은 줄은 키 순서를 지킨 JSON
worker::ManagerSubscription::Options o;          // socket을 비우면 WORKSPACE_MANAGER_SOCKET
o.topics = {"workers", "manager"};
pm_ = std::make_unique<worker::ManagerSubscription>(host.watch(), o);
pm_->start();
// add_pollfds: fds.push_back({pm_->wake_fd(), POLLIN, 0});
// on_poll:     while (auto e = pm_->next()) try { /* e->kind: Connected | Line(e->msg) | Down(e->reason) */ }
//              catch (const nlohmann::json::exception& x) { pm_->malformed(x); }   // 깨진 사건 하나는 버린다
```

깨진 줄 다루기(아키텍처 기준 Q7): JSON 이 아닌 줄과 겉모양이 다른 줄(객체가 아님, `event` 가 글이 아님, `data` 가 있는데 객체가 아님)은
구독이 걸러 `next()` 까지 오지 않는다. 안쪽 칸의 형이 다른 사건(예: `id` 가 수)은 받는 쪽이 사건 하나를 `try` 로 감싸 버리고
`malformed()` 를 부른다(세고, 처음과 그 뒤 1000번마다 로그 한 줄) — 깨진 사건이 이어져도 워커가 내려가지 않는다.

본보기: `managers/record`, `managers/status`.

## 명령 임대 (워크스페이스 docs/command-lease.md)

역할 정의에 표시만 하면 호스트가 한다(모듈은 모름): 명령 `"lease_ms": 300`, 역할 `"safe_state": {"cmd": "<역할>.stop", "args": {}}`. 임대 명령이 ok로 끝나면 기한, 같은 명령·`lease.renew {"role"}`로 갱신, 기한이 지나면 호스트가 `safe_state` 명령을 모듈에 넣고 이벤트 `lease_expired`. 이벤트는 스트림 줄(`worker::stream_line`)에 실려 나간다. 본보기: 틀 `io/example.json`의 `source.boost`·`source.normal`.

## 명령 입구로 감싸기 (워크스페이스 managers/mission/external-link.md)

`CommandClient`는 허용 목록(`WORKSPACE_PEERS_FILE`)에 `entry`가 있고 상대가 입구가 아니면 명령을 `mission.send {"target", "cmd", "args"}`로 감싸 입구에 보낸다(`get_status`는 그대로). 응답은 대상 워커의 것이 그대로 온다. 모듈 코드는 바꾸지 않는다. 끄기: `Options::via_entry = false`(입구 자신), `Options::socket`을 직접 준 경우. 기다리는 동안 200 ms마다 맥박(`send_request(..., tick)`).

## 모듈 이벤트

모듈이 공통 이벤트를 내려면 `host()->event(name(), "warning", "<code>", "<글>", {detail})`(워커 루프 스레드에서만). source는 `<워커 id>.<모듈>`. 호스트 이벤트(임대 만료, 받은 칸 검사 등)와 같은 큐에 쌓이고, 스트림을 내는 모듈의 다음 줄(`worker::stream_line`, 아래)에 실려 나간다. 스트림을 내는 모듈이 없는 워커는 이벤트가 기록에 남지 않는다(큐 64개, 넘으면 오래된 것부터 버림). 쓰는 곳: libvideo `stream_down`·`stream_up`·`tap_down`·`tap_up`

## 스트림 한 줄 (`worker/stream.hpp`)

스트림을 내는 모듈은 줄을 손으로 만들지 않고 `worker::stream_line(host(), ++seq, kf, {{"<주제>", {...}}}, 자기_이벤트)`를 `Publisher::publish`에 넘긴다. 칸 `seq`·`kf`·`t`(unix 초)·`topics`·`events`·`events_next`(0), 모양은 `io/common.json` `stream` 그대로. `events` = 모듈 자기 이벤트 먼저, 그 뒤 호스트 이벤트 큐(`host()->take_events()`: 임대 만료, 받은 칸 검사, `host()->event`)를 비워 붙인다. 그래서 장치 워커가 이벤트를 빠뜨릴 수 없다. `host`가 `nullptr`이면 모듈 것만. 워커 루프 스레드에서만(모듈 `on_timer`·`on_poll`·`handle`). 본보기: 틀 `source` 모듈 `publish_stream`.

## 받은 칸 실행 중 검사 (워크스페이스 docs/input-check.md)

호스트가 시작할 때 계약 `uses` 사본의 주제 스키마로 표를 만들고, `Subscriber`가 받은 주제를 주제마다 1 s에 한 번 검사한다(막지 않음). `get_status` `input_check`, 지표 `inputs_<입력>_bad`, 이벤트 `input_mismatch`(60 s에 한 번, 스트림 줄로). 호스트 키 `input_check` `warn`(기본)·`off`, `input_check_period_s`. 스키마 검사 함수는 `worker/schema.hpp` `validate_schema`.

시험: 이 폴더에서 `jetson-build --test`(또는 `--native --test`).

명령 소켓 기본 경로(설정 `command_socket`이 없을 때): `$WORKSPACE_DATA/run/cmd/<id>.sock` → `$XDG_RUNTIME_DIR/<id>.sock` → `/tmp/<id>.sock`.

워커마다 자기 폴더 `lib/libworker/`에 이 폴더의 사본을 둔다(원본 틀: `workers/_template/lib/libworker`). 워커 폴더 `CMakeLists.txt`에서:

```cmake
add_subdirectory(lib/libworker)
target_link_libraries(my-worker PRIVATE worker)
```

사본은 그 워커의 것이라 워커 폴더 하나만 들고 나가도 빌드된다. 원본이 좋아졌을 때 가져올지는 워커마다 정한다(새 파일을 덮어쓰고 그 워커를 시험).
