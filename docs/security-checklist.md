# 보안 점검표 — ASVS 4.0 L1 + 장비 항목 (아키텍처 기준 S19)

로그인·세션 팩이 붙은 제품(로그인을 넣은 제품 묶음)에 적용한다. 워크스페이스(개발)는 로그인이 없어 대상이 아니다.
각 줄의 **근거**는 그 항목을 지키는 시험 이름이다 — `dev/test_workers.py` `Traceability` 가 이 표의 시험 이름이 코드에 있는지 본다.
판정: ✅ 지킴(시험) · ◐ 일부 · — 해당 없음(이유).

| ASVS | 항목 | 판정 | 근거(시험) · 이유 |
|---|---|---|---|
| V2.1.1 | 비밀번호 최소 길이 | ◐ | 첫 계정은 무작위 24자(install.sh). 사용자 명령 `user add`·`passwd` 는 8자 이상(users_cli.cpp) — ASVS 는 12자 |
| V2.2.1 | 무차별 대입 막기 | ✅ | `test_rate_limit`, `test_limiter` |
| V2.4.1 | 비밀번호 저장(느린 해시·소금) | ✅ | `test_password_hash` (PBKDF2-SHA256 20만 회, 같은 시간 비교) |
| V2.5 | 계정 복구 | — | 보드 장비: 복구는 root 가 명령으로(`gateway user passwd`). 온라인 복구 경로 없음 |
| V3.2.1 | 로그인하면 새 세션 ID | ✅ | `test_sessions` |
| V3.3.1 | 로그아웃하면 세션 폐기 | ✅ | `test_login_logout`, `test_sessions` |
| V3.3.2 | 쉼·절대 만료 | ✅ | `test_sessions` (쉼 12 h · 절대 7 d) |
| V3.4.1~3 | 쿠키 Secure·HttpOnly·SameSite | ✅ | `test_login_logout` (HTTPS 로 오면 Secure) |
| V4.1.1 | 서버에서 권한 검사 | ✅ | `test_role_matrix`, `test_roles` |
| V4.2.2 | 교차 사이트 요청 위조 막기 | ✅ | `test_cross_origin_writes`, `test_write_origin` |
| V5.1.3 | 입력 검사(형식·범위) | ✅ | `command_args_checked`(libworker, 계약 스키마), `test_body_variants` |
| V7.1.1 | 로그에 비밀값 없음 | ✅ | `test_no_secrets_in_repo`, 명령 기록은 본문·쿼리를 넣지 않음(`redact_query`) |
| V8.3.1 | 민감한 값은 본문·머리로(주소에 안 넣음) | ◐ | 토큰은 `Authorization` 머리. 스트림(SSE)은 브라우저 한계로 쿠키 |
| V9.1.1 | 바깥 연결은 TLS | ✅ | `test_product_is_https_by_default`, `test_redirect_and_local_exempt` |
| V9.1.2 | HSTS | ✅ | `test_user_certificate_adds_hsts_everywhere` (사용자 인증서일 때, 자체 서명에는 안 붙임) |
| V10.3.2 | 갱신 묶음 무결성(서명) | ✅ | `test_changed_byte_is_refused_even_with_new_sums`, `test_bundle_re_signed_by_another_key_is_refused`, `test_unsigned_bundle_is_refused` |
| V12 | 파일 받기 | — | 파일을 받는 입구 없음 |
| V13.1.3 | API 에 비밀번호·키를 주소로 받지 않음 | ✅ | 로그인은 본문 JSON, 토큰은 머리 |
| V14.2.1 | 의존성 판 고정 | ◐ | 사본 라이브러리 판 고정·MediaMTX sha256. pip·Actions 판 고정·SBOM 은 아직 |
| V14.4 | 보안 머리 | ◐ | HSTS. CSP·frame-ancestors 는 아직 |
| 장비 | 입구 표와 설정 대조 | ✅ | `test_ports_match_the_table`, `test_mediamtx_extras_stay_off` |
| 장비 | 명령 보호(누가 보냈나) | ✅ | `guard_table`(libworker) |
| 장비 | 위험 명령 확인 | ✅ | `test_confirm_needs_the_mark` |
| 장비 | 같은 명령 한 번만 | ✅ | `host_request_once`, `test_request_id_reaches_the_worker` |
| 장비 | 하드웨어 워치독 | ◐ | `SystemdWatchdog`(컨테이너). 보드 실측 전 |
