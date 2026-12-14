# 선택 부품 (component)

| 항목 | 내용 |
|---|---|
| 대상 | 플랫폼이 제공하지만 모든 장비에 필요하지는 않은 공용 부품(예: 미디어 서버) |
| 상태 | 설계(구현 전). 구현하면 이 줄과 design.md 12장을 고친다 |
| 바탕 | design.md 11.1(설치)·11.4(제품 빌드), `docs/local-ui-media.md`, `docs/decisions.md` 빌드 |

## 1. 원칙

- **개발은 전부, 제품은 필요한 것만.** 개발 설치는 들고 갈 수 있는 부품을 모두 깔아 그 자리에서 추가 설치 없이 개발한다. 제품 빌드는 그 제품에 든 워커가 쓰는 부품만 싣는다(쓰지 않는 프로세스·포트·패키지 없음)
- **필요는 워커가 선언한다.** 사람이 제품마다 부품을 고르지 않는다. 빠뜨림·군더더기는 선언에서만 생기게 해서 고칠 곳을 하나로 둔다
- **빈틈은 늦어도 시작 때 드러난다.** 선언한 부품이 없으면 Manager가 그 워커를 띄우지 않고 이유를 남긴다

## 2. 부품 두 종류

| 종류 | 예 | 개발 설치 | 제품 |
|---|---|---|---|
| 플랫폼 핵심 | 시작 셸, Manager, 게이트웨이, 매니저 6개, nginx(제품 설정 `ui`·HTTPS를 따름) | 늘 | 늘 |
| 선택 부품 | `media`, `media_relay` | 전부 | 든 워커의 `needs` 합 |

첫 범위의 선택 부품:

| 이름 | 무엇 | 서비스·포트 | 쓰는 쪽 |
|---|---|---|---|
| `media` | MediaMTX(로컬 미디어 서버: 워커 영상을 받아 화면·원격에 나눔) | `workspace-mediamtx.service`, 8554(RTSP)·8889(WebRTC) 등 `mediamtx.yml` 대로 | 영상을 내보내는 워커 |
| `media_relay` | ffmpeg(원격 미디어 서버로 중계) | 서비스 없음(apt 패키지) | 원격 중계를 쓰는 워커·설정 |

nginx는 워커가 아니라 제품 설정(`product.json` `ui`, HTTPS)에 달린 것이라 선택 부품에 넣지 않는다.

## 3. 부품 정의 — `install/components.json`

부품마다 한 항목. 설치·제품 빌드·Manager가 같은 파일을 읽는다.

```json
{
  "media": {
    "install": "install/install_mediamtx.sh",
    "files": ["install/mediamtx/", "install/config/mediamtx.yml"],
    "service": "workspace-mediamtx.service",
    "check": { "service_active": "workspace-mediamtx.service" },
    "license": "MIT"
  },
  "media_relay": {
    "install": "install/install_media_relay.sh",
    "check": { "command": "ffmpeg" },
    "license": "LGPL-2.1-or-later"
  }
}
```

- `install`: 설치 스크립트(다시 실행해도 같은 결과, 이미 있으면 건너뜀). 지금 `install_mediamtx.sh`가 하는 ffmpeg 설치는 `media_relay`로 나눈다
- `files`: 제품 묶음에 넣을 파일(실행 파일은 버전·sha256 고정, 지금처럼)
- `check`: 살아 있나 확인 방법 — `service_active`(systemd 단위가 active) 또는 `command`(실행 파일이 PATH에 있음)

## 4. 워커 선언 — `worker-types.json` `needs`

```json
"siyi_gimbal": { "needs": ["media"], "exec": [...], ... }
```

- 값은 부품 이름 목록. 없거나 빈 목록이면 필요 없음
- `components.json`에 없는 이름이면 Manager가 그 type을 등록하지 않는다(오타가 조용히 지나가지 않게, `integration` 검사와 같은 자리)
- 템플릿 예제는 빈 목록과 설명만 둔다

## 5. 개발 설치 (`install_workspace.sh`)

지금과 같다: `components.json`의 부품을 **모두** 설치한다. 하나가 실패해도 계속하고 끝에 알린다(영상 없는 장비도 워크스페이스는 돌아야 하므로).

## 6. 제품 빌드·설치

| 단계 | 내용 |
|---|---|
| 모으기(`build_product.py`) | `product.json` `workers`의 type들에서 `needs`를 합친다 → 그 부품의 `install`·`files`만 묶음에 넣는다. `MANIFEST.json`에 `components` 목록, SBOM에는 넣은 부품만 |
| 점검 | 선언한 부품이 `components.json`에 없으면 빨간 줄(빌드 못 함) |
| 설치(`install.sh`) | 묶음에 든 부품의 `install`을 부른다. 이미 보드에 있으면 건너뜀 |
| 지우기(`--uninstall`) | 부품은 다른 제품이 쓰고 있으면 남긴다(`/opt/*/current/MANIFEST.json`의 `components`를 봄). 아무도 안 쓰면 서비스 파일을 지운다 |

같은 보드의 제품 여럿은 `media`를 하나로 함께 쓴다(지금 규칙 그대로).

## 7. 실행할 때 확인 (Manager)

- 워커를 띄우기 전에 그 type의 `needs`를 `check`로 본다
- 하나라도 없으면 시작을 거절한다: 상태 `error`, 이유 `needs_missing: <이름>`. 화면·이벤트·fault에 그대로 보인다. 자동 시작도 같다(다시 띄우기를 반복하지 않음)
- 부품이 나중에 살아나면 사용자가(또는 운용 절차가) 다시 시작한다. Manager가 부품을 띄우지는 않는다(부품은 systemd 서비스)
- 개발 보드는 전부 깔려 있어 늘 통과한다

## 8. 단독 실행

`install-standalone.sh`는 `needs`를 읽어 "이 워커는 media가 필요합니다"라고 알리기만 한다. 설치는 그 프로그램의 몫이다.

## 9. 시험

| 시험 | 확인 |
|---|---|
| Manager 유닛 | 모르는 부품 이름 → type 등록 거절, 부품 없음 → 시작 거절·이유, 있음 → 시작 |
| 제품 시험(`dev/e2e-product.sh`) | ① `media`를 선언한 워커가 든 제품: MediaMTX 설치·서비스 active·워커 ready ② 선언한 워커가 없는 제품: MediaMTX 서비스·포트 없음 ③ 두 제품 나란히 → 하나 지워도 다른 제품의 `media` 남음 |
| 선언 빠뜨림 | 정적으로 찾기 어렵다. 제품 시험에서 그 제품의 워커를 실제로(가짜 장치) 띄워 ready·출력을 보는 것으로 잡는다 |

## 10. 옮기기

| 대상 | 할 일 |
|---|---|
| 플랫폼 | `components.json`, `install_media_relay.sh`(ffmpeg를 `install_mediamtx.sh`에서 떼어 냄), `install_workspace.sh`가 정의를 돌며 설치, `build_product.py`·`install.sh`, Manager `needs` 검사, 템플릿 예제 |
| 영상 워커 | `worker-types.json`에 `"needs": ["media"]`(원격 중계를 쓰면 `media_relay`도) |
