# 요구 ↔ 시험 (아키텍처 기준 Q8)

아키텍처 기준(5판)의 원칙 ID 마다 그것을 지키는 시험. `dev/test_workers.py` `Traceability` 가 이 표의 시험 이름이 코드에 있는지 본다
(시험 이름을 바꾸면 이 표도 같이). 보안 항목(로그인·세션·TLS)은 `docs/security-checklist.md`.

| ID | 요구 | 시험 |
|---|---|---|
| A1 | 코어는 바깥 층을 모른다 | `test_core_does_not_use_libworker`, `test_platform_core_includes_only_core` |
| A2 | 판단은 한 곳 | `test_mode_decided_in_one_place` |
| A6 | 코어 OS 헤더는 장부만 | `test_core_os_headers_are_ledgered` |
| A7·A11 | 사본은 원본과 같다 | `test_copies_match_template`, `test_partial_copies_match_template`, `test_third_party_copies_match` |
| A10 | 확정 뒤 소스가 바뀌면 제품 빌드가 막는다 | `test_source_change_after_release_is_seen` |
| A17 | 매니저 목록을 손으로 적지 않는다 | `test_every_manager_is_listed` |
| A4 | 모듈은 다른 모듈의 구현을 모른다(포트는 계약 꾸러미) | `test_modules_know_only_ports` |
| A15 | 함께 바뀌는 것은 한곳에 | `test_multi_module_commits_do_not_grow`, `test_settings_keys_agree` |
| A18 | 포트의 실제·가짜가 같은 계약 | `store_port_contract_fake`, `test_store_contract`, `spawner_clock_contract_fake`, `test_spawner_clock_contract` |
| A19 | 파일 크기 래칫 | `test_sizes` |
| B4 | 설정 적용이 읽기를 막지 않는다 | `test_settings_apply_does_not_block_reads` |
| B5·B8 | 상한 없는 대기·감시 밖 스레드는 장부 | `test_raw_waits_are_ledgered`, `test_threads_are_watched_or_ledgered` |
| B6 | 큐는 상한 | `test_python_command_replies_are_bounded`, `queue_drop_oldest` |
| B10 | 고아 프로세스 없음 | `test_build_stops_when_the_gateway_dies` |
| B11 | 실행 단위 표 = 시작 셸 | `test_table_matches_start_shell` |
| B12 | 다시 붙기 늘림·차단기 | `backoff_grows_with_jitter`, `test_breaker`, `test_manager_breaker` |
| B13 | 남은 시간을 입구까지 | `test_if_match_carries_the_version`(게이트웨이 요청 모양), mission `test_mission`(deadline_ms) |
| B15 | 벽시계는 찍는 시각만 | `test_wall_clock_only_for_timestamps` |
| C1·C4 | 죽으면 늘어나는 간격으로 다시 | `test_gateway_comes_back_with_growing_delay` |
| C7·C8 | 실시간 예산·격리·자원 상한 | `test_realtime_budget`, `test_cgroup_limits`(실제 커널은 `dev/cgroup-check.sh`) |
| C11 | 실패를 삼키면 이유 | `test_shell_or_true_has_a_reason`, `test_cpp_empty_catch_has_a_reason` |
| C12 | 대응 오르내림 상한 | `test_flapping_limit` |
| D2 | 두 화면이 서로 덮지 않는다 | `test_if_version_conflict`, `test_if_match` |
| D4·A7 | 원자 쓰기 fsync | `atomic_write_file`, `test_rename_sites_also_fsync` |
| F1 | 임대 만료 → 안전 상태 시간 | `test_worker.cpp` 임대 시험(lease → safe_state 295–380 ms) |
| F2 | 워치독 | `SystemdWatchdog` |
| F3 | 위험 명령 확인 | `test_confirm_needs_the_mark` |
| I1 | 출력이 정의와 같다(워커·매니저) | `test_workers`(dev/test_io_output.py) |
| I2 | 정의를 바꾸면 판을 올린다 | `test_changed_definitions_bump_version` |
| I3·O2 | 요청 ID·오류 모양 | `test_request_id`, `test_body_limit` |
| I4 | 명령 인자 검사 | `command_args_checked` |
| I5 | 같은 요청 한 번만 | `host_request_once`, `test_request_id_reaches_the_worker` |
| O7·S5 | 막는 쪽이 기본 | `guard_table` |
| R2 | 실시간 경로 할당 0·금지 호출 | `realtime_path_allocates_nothing`, `test_stage_queue_has_no_forbidden_calls` |
| S1·S8 | 입구 표 = 설정 | `test_ports_match_the_table`, `test_mediamtx_extras_stay_off` |
| S3 | 비밀값 없음 | `test_no_secrets_in_repo` |
| S4 | 교차 출처 쓰기 거절 | `test_cross_origin_writes`, `test_write_origin` |
| S12 | 제품 HTTPS 기본 | `test_product_is_https_by_default` |
| S16 | 갱신 묶음 서명 | `test_changed_byte_is_refused_even_with_new_sums` |
| I6 | 화면 글은 아이디, 로그는 영어 한 벌 | `test_no_hangul_in_screen_code`, `test_ids_and_packs_pair`, `test_worker_definition_texts_are_ids`, `test_runtime_texts_are_english` |
| O1 | 로그 형식·양 예산 | `log_budget_and_escape` |
| Q2 | 실기동 e2e(묶음 → 설치 → 시작 → HTTPS·로그인) | `dev/e2e-product.sh`(CI full) |
| Q7 | 바깥 의존: 없음·깨짐·끊김·일부 응답·매달림 | `client_dependency_faults`, `test_manager_faults`, `test_transport_faults` |
