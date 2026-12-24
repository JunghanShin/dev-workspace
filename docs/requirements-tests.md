# 요구 ↔ 시험 (아키텍처 기준 Q8)

아키텍처 기준(8판)의 원칙 ID 마다 그것을 지키는 시험. `dev/test_workers.py` `Traceability` 가 두 방향으로 본다: 이 표의 시험 이름이 코드에 있는지
(시험 이름을 바꾸면 이 표도 같이), 그리고 `dev/test_workers.py` 의 검사가 설명에 적은 원칙마다 이 표에 줄이 있고 그 검사의 시험이 적혀 있는지
(검사를 더하면 이 표에도). 표에 없는 원칙은 이 저장소에 시험 짝이 없는 것이다. 보안 항목(로그인·세션·TLS)은 `docs/security-checklist.md`.

| ID | 요구 | 시험 |
|---|---|---|
| A1 | 코어는 바깥 층을 모른다 | `test_core_does_not_use_libworker`, `test_platform_core_includes_only_core` |
| A2 | 판단은 한 곳, 공용 부품은 한 벌 | `test_mode_decided_in_one_place`, `test_panels_do_not_patch_the_kit` |
| A6 | 코어 OS 헤더는 장부만 | `test_core_os_headers_are_ledgered` |
| A7·A11 | 사본은 원본과 같다 | `test_copies_match_template`, `test_partial_copies_match_template`, `test_third_party_copies_match`, `test_json_copies_match` |
| A10 | 확정 뒤 소스가 바뀌면 제품 빌드가 막는다 | `test_source_change_after_release_is_seen` |
| A17 | 매니저 목록을 손으로 적지 않는다(제품 빌드·화면) | `test_every_manager_is_listed`, `test_screen_does_not_list_managers` |
| A4 | 모듈은 다른 모듈의 구현을 모른다(포트는 계약 꾸러미) | `test_modules_know_only_ports` |
| A15 | 함께 바뀌는 것은 한곳에 | `test_multi_module_commits_do_not_grow`, `test_settings_keys_agree` |
| A18 | 포트의 실제·가짜가 같은 계약 | `store_port_contract_fake`, `test_store_contract`, `spawner_clock_contract_fake`, `test_spawner_clock_contract` |
| A19 | 파일 크기 래칫 | `test_sizes`, `test_long_functions_do_not_grow` |
| B4 | 설정 적용이 읽기를 막지 않는다 | `test_settings_apply_does_not_block_reads` |
| B5·B8 | 상한 없는 대기·감시 밖 스레드는 장부 | `test_raw_waits_are_ledgered`, `test_threads_are_watched_or_ledgered` |
| B6 | 큐는 상한 | `test_python_command_replies_are_bounded`, `queue_drop_oldest` |
| B10 | 고아 프로세스 없음 | `test_build_stops_when_the_gateway_dies` |
| B11 | 실행 단위 표 = 시작 셸 | `test_table_matches_start_shell` |
| B12 | 다시 붙기 늘림·차단기 | `backoff_grows_with_jitter`, `test_breaker`, `test_manager_breaker` |
| B13 | 남은 시간을 입구까지 | `test_if_match_carries_the_version`(게이트웨이 요청 모양), mission `test_mission`(deadline_ms) |
| B15 | 벽시계는 찍는 시각만 | `test_wall_clock_only_for_timestamps` |
| C1·C4 | 죽으면 늘어나는 간격으로 다시 | `test_gateway_comes_back_with_growing_delay` |
| C7·C8 | 실시간 예산·격리·자원 상한 | `test_realtime_budget`, `test_cgroup_limits`(실제 커널은 `dev/cgroup-check.sh`), `test_awk_does_not_multiply_for_the_shell` |
| C11 | 실패를 삼키면 이유 | `test_shell_or_true_has_a_reason`, `test_cpp_empty_catch_has_a_reason` |
| C12 | 대응 오르내림 상한 | `test_flapping_limit` |
| D2 | 두 화면이 서로 덮지 않는다 | `test_if_version_conflict`, `test_if_match` |
| D4·A7 | 원자 쓰기 fsync | `atomic_write_file`, `test_rename_sites_also_fsync` |
| F1 | 임대 만료 → 안전 상태 시간 | `test_worker.cpp` 임대 시험(lease → safe_state 295–380 ms) |
| F2 | 워치독 | `SystemdWatchdog` |
| F3 | 위험 명령 확인 | `test_confirm_needs_the_mark` |
| I1 | 출력이 정의와 같다(워커·매니저) | `test_workers`(dev/test_io_output.py), `test_board_panel_reads_contract_metrics`, `test_fault_rules_name_contract_metrics` |
| I2 | 정의를 바꾸면 판을 올린다 | `test_changed_definitions_bump_version` |
| I3·O2 | 요청 ID·오류 모양, 오류 코드마다 화면 글, 빌드 실패는 아이디 있는 글 | `test_request_id`, `test_body_limit`, `test_error_codes_have_screen_texts`, `test_copy_without_git_is_a_check_line`, `test_product_without_workers_has_no_workers_folder` |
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
| Q7 | 바깥 의존: 없음·깨짐·끊김·일부 응답·매달림 | `client_dependency_faults`, `test_manager_faults`, `test_transport_faults`, `test_data_is_checked_before_reading`, `test_managers_survive_broken_replies`(dev/test_broken_replies.py), `test_broken_replies`(config-manager test_worker) |
| A3 | 모듈 밖은 공개 입구만 쓴다 | `test_cmake_include_dirs_stay_home`, `test_no_internal_includes` |
| A5 | 의존은 순환하지 않고, 선언과 실제가 같다 | `test_code_uses_only_declared_inputs`, `test_command_graph_has_no_cycle` |
| A9 | 엔진과 규칙을 나눈다 | `test_device_values_are_not_constants` |
| A12 | 상태·데이터는 주인 모듈 하나만 직접 쓴다 | `test_data_files_have_one_owner` |
| A13 | 실린 코드는 쓰인다(C++ 공개 함수·셸 함수·Python 함수·화면 export·받는 사건·게이트웨이 주소) | `test_inline_bodies_and_overloads_are_seen`, `test_public_functions_are_called`, `test_shell_functions_are_called`, `test_python_functions_are_called`, `test_the_rule_sees_an_uncalled_python_function`, `test_exports_are_used_or_documented`, `test_handled_events_are_sent`, `test_every_route_has_a_request_in_the_accept_tests` |
| A14 | 작은 단위를 좁은 입구로 만들어 조합한다 | `test_ports_stay_narrow` |
| A16 | 의존은 더 안정적인 쪽으로만 향한다 | `test_dependencies_point_to_stability` |
| I7 | 사람이 쓰는 화면은 접근성 기준 | `test_buttons_come_from_the_kit`, `test_form_rows_label_their_inputs`, `test_icon_buttons_have_names` |
| O11 | 공급망 | `test_actions_pinned_by_commit`, `test_third_party_versions_agree` |
| Q8 | 요구사항 추적 | `test_listed_tests_exist` |
| S10 | 바깥으로 나가는 주소는 통제한다 | `test_no_outbound_client_in_platform`, `test_proxy_targets_are_fixed` |
| A8 | 연동 층을 꺼도 돈다 | `dev/check.sh`(워커마다 WORKER_WORKSPACE=OFF 빌드·ctest), `dev/standalone-check.sh` |
| R3 | 스레드 우선순위·CPU 는 설정에서, 요청·실제가 상태에(스레드까지) | `thread_options`, `stage_options_parse` |
| F4 | 위험 상태는 경고로(엔진까지), 위험 목록은 docs/device-safety.md | `test_metric_event_system`, `test_fault_rules_name_contract_metrics` |
| C2 | 목표·실제 상태, 흔들면 상한 안에 수렴 | `load_versions_runtime_temp`, `dev/e2e-product.sh`(5f 장애 행렬) |
| C3 | 살아 있음과 준비를 따로, 의존이 끊겨도 재시작 반복 아님 | `test_exit_reasons`, `workers/_template/test/test_worker.cpp` |
| C5 | 상대가 내려가도 살아서 기다리다 다시 붙는다 | `workers/_template/test/test_worker.cpp` |
| C6 | 종료 상한·정리 순서 | `test_stop_timeout_kills_group`, `test_managers`, `dev/standalone-check.sh` |
| S2 | 역할·명령 허락·제어 소유권을 요청마다 | `test_role_matrix`, `test_roles`, `test_access`, `test_hold`, `test_external` |
| S7 | 로그인 무차별 대입 방어 | `test_rate_limit`, `test_limiter` |
| S13 | 세션 수명·폐기 | `test_sessions`, `test_login_logout`, `test_users_file_reload` |
| O3 | 설정 구역·검사·적용 판 | `schema_sections`, `live_keys_sighup_ack_and_timeout` |
| O5 | 운영 형태에서 개발 전용 일이 막힌다 | `product_refuses_sim`, `test_product_mode`, `test_managers` |
| Q4 | 모의는 표시되고 운영 형태에서 거부 | `product_refuses_sim`, `test_product_mode`, `stalled_no_heartbeat_and_metrics` |
| U1 | 실패·거절이 종류·횟수로(기록에 남은 것까지) | `test_counts` |
| A20 | 장치 명령의 관문은 mission 하나 — 플랫폼 코드가 워커 명령 소켓에 보내는 자리는 장부뿐(소스에서 세는 것까지) | `test_command_senders_are_ledgered`, `test_managers_command_only_through_mission` |
| B1 | 실행 단위 표가 소스에서 읽히는 실행 단위(서비스 파일·시작 셸·매니저)를 덮고 수명·최대·소유자가 차 있다 | `test_fault_table_covers_the_known_units` |
| B9 | 통로(소켓 종류)마다 전달 보장·순서가 표에(표 대조까지) | `test_every_socket_kind_has_a_promise_row` |
| O6 | 워커·매니저·모니터는 libworker 호스트로 뜬다 | `test_every_main_runs_on_the_host` |
| O9 | 경보 규칙마다 문서 행(조건·심각도·운용 범위) | `test_default_rules_have_doc_rows` |
| O14 | 관리 명령 목록 = 설치 스크립트 옵션·게이트웨이 하위 명령, 묶음에 실림 | `test_table_matches_the_commands` |
| Q5 | 설계 점검 목록이 아홉 갈래를 다 묻는다 | `test_checklist_asks_every_topic` |
| Q6 | 설계 글에 날짜 없음(결정·기록·실측은 따로) | `test_design_docs_carry_no_dates` |
