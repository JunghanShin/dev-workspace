# 공유 상태와 잠금 표 (아키텍처 기준 B3)

**Manager**(process-manager)는 상태를 제어 루프 하나가 가진다 — 기다리는 일(구독 송신 `pm.pub`, 파일 쓰기 `pm.store`, 자원 측정 `pm.res`)은
스레드로 빼되 상태는 메시지로만 주고받는다(공유 가변 상태 없음). **게이트웨이**는 요청을 풀 스레드가 받아 아래 상태를 함께 쓴다 —
상태마다 잠금 하나, 잠금 안에서 I/O 를 하지 않는다(예외 하나: 설정 PUT 직렬화). 새 공유 상태를 더하면 이 표에 한 줄을 더한다.
움직임 검사: ThreadSanitizer(`dev/check.sh` — PR·태그마다, 게이트웨이·Manager·libworker).

| 상태 | 주인(바꾸는 흐름) | 지키는 것 | 잠금 안에서 |
|---|---|---|---|
| 세션 표 | 요청 스레드(로그인·로그아웃·만료) | `Sessions` 안 잠금 | 계산만 |
| 사용자 파일 사본 `db_` | 다시 읽는 요청 스레드 하나(`reload_mu_` try_lock) | `UsersFile::mu_` | 포인터 바꿔 끼우기만(읽기는 사본을 쥔다) |
| TOTP 쓴 칸 `otp_used_` | 로그인 요청 | `otp_mu_` | 비교·기록 |
| 인증 칸(켬·끔 바꿔 끼우기) `auth_slot_` | 설정 PUT | `auth_mu_` | shared_ptr 바꾸기 |
| 모드 `mode_` | gw.mgr(Manager 알림) | `mode_mu_` | 값 복사 |
| 명령 종류 표 `kinds_`·`mission_` | 요청 스레드(계약을 읽어 기억) | `kinds_mu_` | 표 읽기·쓰기(Manager 호출은 밖) |
| 설정 파일 읽기-고치기-쓰기 | 설정 PUT | `settings_mu_` | **파일 I/O·apply.sh**(PUT 만 기다림 — GET 은 안 쥠, 시험 `test_settings_apply_does_not_block_reads`) |
| nginx 적용 결과 `nginx_applied_` | 설정 PUT | `applied_mu_` | 값 복사 |
| Manager 캐시(워커·시스템 값) | gw.mgr 스레드 | `ManagerCache::mu_` | 값 복사 |
| 같은 읽기 함께 받기 표 | 요청 스레드 | `SingleFlight::mu_` | 표만(일은 밖) |
| 스트림 구독자·워커 위쪽 연결 | gw.up.<워커> 스레드·SSE 세션 | `Hub`/`Upstream` 잠금 | 계산·`offer`(막히지 않는 넣기)만 |
| 명령 기록 큐 | 요청 스레드가 넣고 gw.log 가 꺼냄 | `FileRecorder::mu_` | 큐만 |
| 제품 빌드 상태 | 빌드 감시 스레드 | `ProductBuild::mu_` | 상태 복사 |
| 차단기 | 요청 스레드 | `breaker_mu_` | 셈 |
| 동시 요청 수·거절 수·멈춤 | 요청 스레드 | atomic | — |

## 느린 소비자 — 생산자 지연 값 표 (기준 B7)

받는 쪽이 멈춰도 내는 쪽은 아래 값 안에서 계속 돈다. 받는 쪽은 상한을 넘기면 버려지거나(최신 값만) 끊긴다.

| 내는 쪽 → 받는 쪽 | 받는 쪽이 멈추면 | 내는 쪽 지연 값 | 시험 |
|---|---|---|---|
| 워커 주제 `Publisher` → 구독자 | 쌓임(`max_backlog`) 넘으면 그 구독자만 끊음 | `publish` 한 번 ≤ 20 ms(보통 수 µs) | `publisher_fanout_and_slow` |
| Manager 구독 → 매니저·게이트웨이 | `subscriber_timeout_s` 넘게 못 보내면 끊음 | 다른 API(`ping`) ≤ 0.5 s, 다른 구독자 간격 ≤ 1 s | `test_slow_subscriber_dropped` |
| 게이트웨이 허브 → 화면(SSE) | 구독자 큐 상한(최신 값만 남김) | 다른 구독자가 마지막 값을 1 s 안에 | `test_hub` |
| 실시간 단계 큐 → 처리 스레드 | 가장 오래된 칸을 덮음(할당 없음) | 넣기는 잠금 없이 상수 시간 | `queue_drop_oldest`·`realtime_path_allocates_nothing` |
