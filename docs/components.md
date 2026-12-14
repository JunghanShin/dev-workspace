# 선택 부품 (component)

| 항목 | 내용 |
|---|---|
| 대상 | 플랫폼이 제공하지만 모든 장비에 필요하지는 않은 공용 부품(예: 미디어 서버) |
| 상태 | 구현(design.md 12장) |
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
    "files": ["install/install_mediamtx.sh", "install/mediamtx", "install/config/mediamtx.yml", "install/systemd/workspace-mediamtx.service"],
    "check": [{"unit": "workspace-mediamtx.service"}, {"unit": "mediamtx.service"}, {"command": "mediamtx"}],
    "license": "MIT"
  },
  "media_relay": {
    "install": "install/install_media_relay.sh",
    "files": ["install/install_media_relay.sh"],
    "check": [{"command": "ffmpeg"}],
    "license": "LGPL-2.1-or-later"
  }
}
```

- `install`: 설치 스크립트(다시 실행해도 같은 결과, 이미 있으면 건너뜀, `--uninstall`). ffmpeg는 `install_mediamtx.sh`에서 떼어 `media_relay`로
- `files`: 제품 묶음에 넣을 경로(깃에 올린 파일만 — 개발 보드에서 풀어 둔 실행 파일은 넣지 않음)
- `check`: **설치돼 있나**(하나라도 맞으면 있음) — `unit`(systemd 단위 파일이 있음) 또는 `command`(PATH에 있음). 살아 있나(active)는 보지 않는다: 부팅 때 두 서비스의 시작 순서에 걸리지 않게, 그리고 미디어 서버는 `Restart=always`로 스스로 다시 뜬다. 밖에서 깐 MediaMTX(`mediamtx.service`·PATH)도 있음으로 본다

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
| 모으기(`build_product.py`) | `product.json` `workers`의 type들에서 `needs`를 합친다 → 그 부품의 `files`만 묶음에 넣는다(`components.json`은 늘). `COMPONENTS`·`MANIFEST.json` `components`에 목록, SBOM에는 넣은 부품만 |
| 점검 | 선언한 부품이 `components.json`에 없으면 빨간 줄(빌드 못 함) |
| 설치(`install.sh`) | 묶음의 `COMPONENTS`(이름·설치 스크립트, 빌드가 씀)대로 부른다. 미디어 서버 실행 파일은 `MEDIA_HOME=/opt/workspace-media`(제품 판 폴더가 아니라 함께 쓰는 자리 — 갱신·되돌리기에 흔들리지 않게), 이미 서비스가 있으면 건너뜀(`MEDIA_KEEP_UNIT=1`) |
| 지우기(`--uninstall`) | 부품은 다른 제품이 쓰고 있으면 남긴다(`/opt/*/current/COMPONENTS`). 아무도 안 쓰면 `install --uninstall`: 미디어 서버는 서비스 파일·`MEDIA_HOME`을 지우고, ffmpeg는 OS 패키지라 남긴다 |

같은 보드의 제품 여럿은 `media`를 하나로 함께 쓴다(지금 규칙 그대로).

## 7. 실행할 때 확인 (Manager)

- 워커를 띄우기 전에 그 type의 `needs`를 `check`로 본다
- Manager가 시작할 때 type마다 한 번 본다(기본 탑재의 `requires` 도구와 같은 자리). 하나라도 없으면 `actual=disabled`, `last_error` = `needs_missing: <이름>`(모르는 이름은 `unknown component: <이름>`), `start`는 `conflict`. 화면·상태에 그대로 보인다. 자동 시작도 같다(다시 띄우기를 반복하지 않음)
- 부품을 나중에 깔았으면 워크스페이스를 다시 시작한다. Manager가 부품을 띄우지는 않는다(부품은 systemd 서비스)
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
