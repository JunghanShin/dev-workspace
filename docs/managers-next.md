# 매니저 위에 더한 기능

매니저 6개 위에 더한 기능과 각 설계서. 설계는 각 항목이 들어가는 곳의 설계서에 따로 둔다(이 문서는 목록과 상태만). 새 동작은 모두 규칙·계약 표시가 없으면 꺼짐.

| # | 일 | 들어가는 곳 | 설계서 | 상태 |
|---|---|---|---|---|
| 1 | 명령 임대(끊기면 안전 상태) | 계약 + libworker | `docs/command-lease.md` | 구현, 장치 워커 표시는 프로젝트 몫 |
| 2 | 외부 연동 워커를 mission으로 | mission-manager, process-manager, libworker | `managers/mission/external-link.md` | 구현, 보드는 외부 연동 워커가 생기면 |
| 3 | 우선순위(누가 이기나) | mission-manager | `managers/mission/priority.md` | 구현, 기본 설정 비어 있음 |
| 4 | 명령 조건(모드 전환 허가) | mission-manager | `managers/mission/conditions.md` | 구현, 기본 설정 비어 있음 |
| 5 | fault 조건 조합·단계 대응 | fault-manager | `managers/fault/escalate.md` | 구현 |
| 6 | 받은 칸 실행 중 검사 | libworker | `docs/input-check.md` | 구현 |
| 7 | 워크스페이스 화면(건강 띠, 개요 탭) | `ui/web` | `ui/system-panel.md` | 구현, 보드 확인 |
| 8 | HTTPS 인증서 | 설치, nginx, 게이트웨이 | `docs/https.md` | 구현, 제품 켬·워크스페이스 꺼짐 |

명령 검사는 `enforce`가 기본(`docs/command-path.md` 5장). 이 순서로 만든 이유는 `docs/decisions.md`.
