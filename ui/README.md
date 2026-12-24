# 화면 (ui/)

워크스페이스의 프론트엔드입니다. **보드 REST(:8080)가 `web/`을 그대로 제공**하므로 따로 실행할 화면 서버는 없습니다. 보드와 같은 망에 붙은 PC(랜선, USB-C, VPN 등)에서 브라우저로 `http://<보드 주소>:8080`을 엽니다. 망을 잇는 일은 워크스페이스 밖의 일입니다.

```text
브라우저 ──▶ 보드 REST :8080 ── 화면 파일(ui/web) + /api/board·/api/remote·/api/ui·/api/panels ──▶ Manager·워커
```

패널은 `/api/board`(REST 경로 그대로), `/api/remote`(보드 읽기: 로그·명령 이력 등, 게이트웨이 `gateway/src/reads.cpp`), `/api/ui`(제목·갱신 주기·영상 주소), `/api/panels`만 씁니다. 구현은 게이트웨이 `gateway/src/ui.cpp`.

- 화면 제목은 보드 `<데이터>/config/workspace.env`의 `WORKSPACE_UI_TITLE`, 영상 주소 틀은 `WORKSPACE_UI_MEDIA_URL`
- 신분 확인(C++ 게이트웨이, `docs/gateway.md` 3장): 셸이 먼저 `/api/auth/me`를 본다. 켜져 있고 세션이 없으면 패널 대신 로그인 창, 세션이 끝나면(401) 다시 로그인 창. 로그인은 워크스페이스에 없고 로그인을 넣은 제품에만 있다(`docs/modes.md`). 그때 머리에 사용자·역할(글자)과 로그아웃. 개발·제품·인증 꺼짐은 따로 보이지 않는다(아래 배지 원칙). 패널은 `state.auth`(`{auth, name, role, mode}`)를 받는다
- **건강 띠**(머리, `ui/system-panel.md` 4장): status-manager가 있으면 "시스템 정상·주의·고장"과 fault의 "이상 N". 누르면 패널 "시스템". 매니저 주제는 `web/system.js`가 매니저 스트림으로 받는다(늘 받는 것은 system·fault 둘). 화면의 스트림은 모두 `web/streams.js`가 연결 하나(`/api/board/streams?ids=…`, `docs/stream-mux.md`)로 묶는다
- 모드는 배포 형태가 정한다(워크스페이스 개발, 제품 운용, `docs/modes.md`). 화면에서 바꾸지 않는다

## 화면

왼쪽 목록(`ui/workspace-screen.md`). 묶음은 플랫폼이 정한 것뿐이다(워커가 새 묶음을 만들지 않음).

| 자리 | 항목 | 내용 |
|---|---|---|
| 맨 위 | 시스템 모니터(`board`) | sysmon(기본 탑재)(jtop처럼): 요약 숫자(CPU·GPU·메모리·최고 온도·전력·네트워크), CPU 코어별 막대, 자원 막대(GPU 클럭·메모리·SWAP·EMC·디스크·팬), 추이 그래프(실시간 3분 또는 지난 1·6·24시간, CSV 내려받기), 프로세스 목록(CPU 순), 시스템(전원 모드 이름·가동 시간), 전용 HW·온도·전력 레일, **전체 워커**(상태·자원·오류, libworker 버전, 상대 워커 "→ id", 시작·정지, 부팅 시 자동 시작) |
| 맨 위 | 워크스페이스(`workspace`) | 탭 여섯(아래). 주소 `#/workspace/<탭>` |
| 묶음 "페이로드" | 워커 패널 | 워커 폴더 `workspace/panel/`의 패널(장치 워커마다 전용, `panel.json` `group` `payload`) |
| 묶음 "페이로드" | 자동 화면(`auto`) | 자기 패널이 없는 워커마다 항목 하나. 워커 계약(`io/self.json`)대로 머리(상태·시작/정지·설정), 지표(단위·설명), `get_status` 모듈별 카드를 저절로 그린다 |
| 묶음 "개발 도구" | 워커 패널 | 개발할 때만 쓰는 워커 패널(`group` `dev`, 예: `replay` 녹화·재생). 제품 화면에 없음 |

**워크스페이스 탭**(`web/panels/workspace/tabs/<탭>.js`, 패널과 같은 `mount`·`update`·`unmount`. 탭은 `ui.panelHead({ tool: true, … })` 로 제목 없는 도구 줄만 그린다)

| 탭 | 내용 |
|---|---|
| 개요(`overview`) | 매니저 6개를 한눈에, **문제 있는 카드가 위로**(`ui/system-panel.md`). 머리 타일(건강·이상 수·명령 거절·기록), 상태(문제 있는 워커만, 나머지는 개수), 이상(확인 버튼, 잡아 둔 대응과 실행 버튼), 명령(큐·거절·운용이었으면 막힘), 명령 임대(열려 있을 때 5 s마다), 모듈(개수와 문제 있는 모듈만), 기록, 설정 버전 |
| 로그(`logs`) | 워커 로그·서비스 로그(필터, 자동 새로 읽기) |
| 명령 이력(`commands`) | 게이트웨이 명령 기록의 끝(`/records/commands`): 시각·사람·보낸 곳·대상·명령·결과·걸린 시간, "운용이었으면 막힘". 읽기 명령은 기록에 없음 |
| 워커 연결(`connections`) | 어느 워커가 어느 워커의 출력을 받나(그림: 실선 이어짐·빨간 점선 문제·회색 점선 프리셋, 꺼진 워커는 점선 상자), 입력마다 상대 고르기(저장 = `PUT /connections`), 명령하는 곳(commanders). 워크스페이스 design.md 6.6.7.4 |
| 설정(`settings`) | 워크스페이스 기능 설정을 기능별 폼으로(화면·명령·로그·보안). 칸 정의 `install/config/workspace-settings.json`, 저장 `PUT /workspace/settings`. "바로 적용"·"다시 시작하면 적용" 표시 |
| 관리(`manage`) | 제품 빌드(점검·진행·내려받기 모달, 전원 모드), 이 보드(프로필·커밋·폴더), 화면에서 바꾸지 않는 값(받는 주소·포트·토큰·화면 켬, 읽기 전용), 설정 파일 출처·화면 연결 상태(접어 둠) |

위 띠: 건강("정상"·"주의"·"이상", 누르면 개요), 이상 수, "개발"/"제품" 표시(`docs/modes.md`), 로그인.

## 영상과 지연 측정

- 영상은 보드 MediaMTX의 WebRTC. 주소 틀은 `WORKSPACE_UI_MEDIA_URL`, 비우면 자동: nginx 뒤면 화면과 같은 주소 `/media/{path}/`(HTTPS·SSH 터널 그대로, `docs/media-proxy.md`), 아니면 `http://{host}:8889/{path}`
- 주소를 바꾸려면 "영상 주소"를 펼쳐 고치고 적용(이 PC 브라우저에 저장). "기본값"은 `WORKSPACE_UI_MEDIA_URL`로 다시 만듭니다
- "영상" 스위치를 끄거나 다른 패널로 가면 영상 받기를 멈춥니다
- 지연 측정: "시각 표시"를 켜면 영상 왼쪽 아래에 보드 시각이 찍힙니다. 시청 PC 시계와 빼면 송출 지연. 보드·PC 시계는 NTP로 맞춥니다

## 패널 추가

패널 하나 = 폴더 하나. 워커의 패널은 **워커 폴더 `workers/<워커>/workspace/panel/`**(id는 `panel.json`의 `"id"`), 워커에 매이지 않은 공용 패널(시스템 모니터, 로그, 워크스페이스 등)은 `web/panels/<이름>/`. 다른 파일은 고치지 않는다. 폴더를 넣고 브라우저를 새로 고치면 왼쪽 목록에 붙는다.

`panel.json`

```json
{"title": "panel.thermal.title", "group": "payload", "order": 35, "icon": "camera", "worker_types": ["thermal"]}
```

| 키 | 내용 |
|---|---|
| `title` | 목록·제목에 쓸 이름의 **언어팩 아이디**(`panel.<패널>.title`). 글은 패널 폴더 `lang/ko.json` |
| `group` | 왼쪽 목록 묶음 코드: 워커 패널은 `payload`(페이로드)·`dev`(개발 도구) 중 하나, 공용 패널은 쓰지 않음(맨 위). 보이는 이름은 언어팩 `shell.group.<코드>`. 점검 `dev/test_workers.py`. 밖의 값이면 화면은 `payload`에 넣고 콘솔에 경고 |
| `order` | 목록 순서(작을수록 위) |
| `worker_types` | 있으면 보드에 이 type의 워커가 있을 때마다 항목이 하나씩 생긴다(워커 패널). 없으면 항목 하나 |
| `icon` | 왼쪽 메뉴 아이콘. `web/kit.js`의 `ICONS` 이름(없으면 info) |

`panel.js`

```js
export default {
  mount(el, ctx) { /* el에 화면을 만든다. 워커 패널이면 ctx.workerId */ },
  update(state, ctx) { /* 갱신 주기마다. state.workers, state.byId, state.system */ },
  unmount(ctx) { /* 타이머 정리 등(선택) */ },
};
```

`ctx`가 주는 것:

| 이름 | 내용 |
|---|---|
| `api(method, path, body)` | 보드 REST 호출(예: `api("POST", "/workers/replay/start")`) |
| `mergeConfig(id, changes)` | 현재 설정에 바꾼 값만 합쳐 보냄. 값이 `null`이면 그 키를 지움(워커 기본값) |
| `remote(name, params)` | 보드 읽기(정해진 명령만). `worker_log`(id, lines), `commands`(lines), `service_log`(lines), `processes`(lines), `power_modes`, `metrics_history`(id, minutes, points, keys, csv: 보드 `logger/workspace_history.py`) |
| `act(label, fn)` | 명령 실행 + 성공·실패 알림 + 상태 다시 읽기 |
| `history(workerId)` | 최근 3분 지표 기록(그래프용) |
| `stream(id, hz, onLine)` | 워커 텔레메트리 스트림 구독(design.md 9.7) → 끊기 함수. mount에서 부르고 unmount에서 끊는다(빠뜨려도 셸이 패널을 내릴 때 끊음). `onLine(msg)`: 첫 줄 기준 상태(`kf`), 이후 바뀐 주제만, 끊기면 `{stream: "down"}`. 화면 하나에 연결 하나로 묶이므로(`web/streams.js`) `new EventSource(...)` 대신 이것을 쓴다(옛 길도 동작은 함) |
| `h`, `fmt`, `stateBadge`, `spark`, `toast` | 요소 만들기, 숫자 표시, 상태 표시, 작은 그래프, 알림 |
| `ui` | 공통 부품(`web/kit.js`). 아래 "패널 디자인 규칙" |

보드 파일을 새로 읽어야 하면 게이트웨이 `gateway/src/reads.cpp`에 읽기 경로를, `gateway/core/ui_rules.cpp`의 `remote_read_path()`에 이름을 하나 추가한다(정해진 읽기 전용만 유지).

## 패널 디자인 규칙

모든 패널은 같은 모양이어야 한다. 그래서 화면 요소는 **공통 부품(`web/kit.js`, 패널에서는 `ctx.ui`)으로만** 만들고, 스타일은 `web/shell.css`의 "공통 부품" 절에만 둔다. 패널 안에 색·글자 크기를 직접 쓰지 않는다. 새 모양이 필요하면 패널이 아니라 `kit.js`·`shell.css`에 부품을 추가한다.

**원칙**
- **위험한 명령 확인은 계약에**(`docs/command-confirm.md`): 명령 정의에 `"confirm": "<문구>"`를 적으면 셸이 보내기 전에 묻는다. 패널에서 `confirm()`을 따로 띄우지 않는다
- **워커 패널은 머리 + 탭 셋**(`ui/worker-panels.md`): **운용**(주 화면·운용 조작, 처음 탭), **상태**(장치·링크 상세 값·셈·이벤트, 보기만), **도구**(정비·시험·직접 보내기, `devOnly`라 제품 화면에 없음). `ui.panelTabs([{id, label, body, devOnly?}], {onChange})`, 탭은 주소 `?tab=`. 설정 칸은 본문에 두지 않고 설정 창(이 브라우저 값 포함). 영상은 운용 탭에서만 받는다
- 글자보다 아이콘: 버튼은 `iconButton`(이름은 `title`, 마우스를 올리면 보임). 글자가 꼭 필요한 동작(저장, 재시작 등)만 `label`
- 글자 단계로 위계: 로고 20, 화면 제목 22, 큰 숫자 26(`readout`)·24(`tile`), 대화창 제목 16, 본문·메뉴 14, 이름표·블록 제목 12, 메뉴 묶음·보조 11. 굵기는 제목·숫자·메뉴 항목만
- **색 규칙**(다크 팔레트): 틀(머리·메뉴·패널·대화창·입력)은 중립 검정~진회색(`--bg` #0d0d0d · `--panel` #141414 · `--panel-2`/`--input` #1a1a1a · `--box` #242424 상자·hex · `--elev` #2e2e2e, 선 `--line` #2a2a2a · `--line-2` #3a3a3a). 색은 강조(`--info`·`--primary` #3b82f6)와 상태(`--ok` #10b981 · `--warn` #fbbf24 · `--bad` #f87171)에만. 상태 배경·테두리는 그 색을 깐 것(`--*-bg` 16%, `--*-bd` 45%). hex는 `shell.css` 맨 위 `:root` 팔레트에만 쓰고, 나머지는 모두 변수로(그래프 선 색처럼 캔버스에 칠하는 값만 같은 팔레트 값을 JS에)
- **간격 규칙**(디자인 시스템 간격 값. 간격은 크기가 아니라 **관계 이름**으로 고른다 — 숫자로 고르면 값이 흩어진다)
  - 토큰(`shell.css`): `--sp-hair` 2(배지·알약 안쪽) · `--sp-tight` 4(아이콘↔글자, 라벨↔입력) · `--sp-snug` 8(같은 묶음: 머리 줄 요소, 버튼 묶음) · `--sp-item` 12(항목 사이: 양식 칸, hex 상자 안) · `--sp-block` 16(블록 사이: 카드 안쪽, 카드·영역 사이, 단락) · `--sp-section` 24(구역 사이: 두 열 본문) · `--sp-page` 32(페이지 여백). 이 밖의 값은 쓰지 않는다
  - 카드: 안쪽 block 16, 둥글기 12. 카드·영역 사이 block(나누는 막대 `.splitbar`도 16)
  - 머리 줄(`.toolbar`): 요소 사이 snug 8, 첫 굵은 글자(카드 제목, title 16)는 뒤로 snug 더(= block)
  - 컨트롤: 버튼·입력 높이 약 34(입력 안쪽 8·12, 둥글기 8), 아이콘 버튼 34. 양식 칸 사이 item 12
  - 단락(`.part`): 위아래 block + 가는 줄, 단락 제목(`.blk-t`)과 내용 snug, 단락 안 다음 묶음 block
  - 스크롤 영역(`.col-side` 등): 내용이 스크롤바에서 block 16(`scrollbar-gutter: stable`)
  - 표(목록) 칸 10·12. 작은 표(`.tag`)·배지는 알약, 안쪽 2·9, 11/600
  - 글자: 설명 caption 12, 본문 14, 카드·섹션 제목 title 16. 글자색 본문 `--text`(#e5e7eb), 보조·설명·단위 `--muted`(#9ca3af), `--faint`(#6b7280)는 장식(메뉴 묶음 이름, ⓘ)만. 흐리게(`.dim`)는 "비교"처럼 덜 중요한 것만
  - 패널 JS에 `style`로 간격·색·글자를 쓰지 않는다(레이아웃 구조만: grid 칼럼, 표 칸 폭, 창 크기로 잰 높이처럼 값에서 나오는 것): 필요한 모양은 `shell.css`에 부품 클래스로(아래 "CSS 부품"), 값은 토큰으로. 숨기기·보이기는 `style.display` 대신 `hidden`(`[hidden]`은 배지·버튼에도 먹음)
- 틀(상단 머리, 왼쪽 메뉴)도 같은 부품을 쓴다: 머리 상태는 `pill`(보드 연결), 메뉴 항목은 아이콘 + 이름(워커는 아래에 패널 이름) + 상태 점
- 상태는 색 배지로: `pill`(ok·warn·bad·info·idle), 워커 상태는 `workerPill`
- **배지 원칙:** 배지는 봐야 할 상태만 보인다. `info`(알릴 것: 시작 중·비행 모드 등)·`warn`(주의)·`bad`(이상)는 배지, `ok`(정상)·`idle`(평상)은 배지 모양이 없는 보통 글자. 패널 머리(`panelHead` 배지)와 위 띠에서는 `ok`·`idle`을 아예 숨긴다: 정상이면 아무것도 보이지 않고, 문제가 생기면 그때 나타난다(`shell.css`). 그래서 패널은 상태를 늘 같은 배지에 `set`하고 kind만 맞게 고르면 된다(정상 `ok`, 꺼져 있는 평상 `idle`, 끊김 `warn`/`bad`). 같은 뜻을 두 번 보이지 않는다(예: 위 띠 "보드 연결됨", 모든 칸 "바로 적용", 워크스페이스의 "개발"). "가상"(가짜 장치) 표시는 실기와 헷갈리지 않게 늘 보인다
- 스크롤을 만들지 않는다: 자주 쓰는 것만 화면에, 가끔 쓰는 설정·정비·정보·로그는 머리의 아이콘 → `dialog`(안은 `section`으로 나눔)
- 묶음에는 제목: 오른쪽 열은 `block("제목", ...)`, 본문 판은 `card("제목", ...)`
- 위험한 동작(재시작, 포맷, 설정 저장으로 장비 재시작)은 `confirm`으로 한 번 더 묻는다

**화면 점검표**(패널을 새로 만들거나 고친 뒤 하나씩 본다. 한 워커 패널을 사용자와 다듬으며 정한 것)
1. **설명 글을 늘어놓지 않는다**: 화면에는 제목과 값만. 칸·묶음·버튼 설명은 이름 옆 ⓘ 또는 버튼 `title`(마우스를 올리면). 한 문장이 넘는 안내 줄, 파일 경로, 사용법은 화면에 두지 않는다. 부품: `panelHead({ title, hint })`, `card({ title, hint }, …)`, `section({ title, hint })`(설정 창), `ui.infoDot(글)`(칸 이름 옆). `title`은 셸의 공용 툴팁(`web/tip.js`, 검은 바탕·회색 테두리·흰 글씨, 바로 마우스 오른쪽 아래에 뜨고 따라감)으로 보인다
2. **오류는 짧게, 가운데**: 워커가 꺼졌거나 못 읽으면 그 칸 가운데에 짧은 말 하나(`.empty.fill`, 예: "워커 꺼짐"). 게이트웨이·워커 오류 원문(영어 문장, 소켓 이름)을 화면에 그대로 붙이지 않는다. 원문이 필요한 오류는 알림(`toast`) 한 번 또는 그 글자의 `title`. 빈 표는 `table`에 `data-empty="받은 메시지 없음"`처럼 붙이면 줄이 없을 때 표 폭 가운데에 보인다. 값이 없는 카드는 비워 두지 말고 "값 없음"
3. **배지는 꼭 필요한 것만**: 다른 곳에 이미 보이는 뜻을 배지로 한 번 더 쓰지 않는다(배지 원칙)
4. **같은 급은 같은 모양**: 같은 급 카드는 제목 모양·크기·색이 같다(카드 제목 = 머리 줄 첫 굵은 글자). 영역 비율은 쓰임에 맞게(예: 보내기·기록 반씩 + 사이 막대로 조절)
5. **간격이 답답하지 않게**: 간격·색 규칙의 토큰만. 스크롤바·테두리에 내용이 붙지 않는다
6. **틀 밖으로 나가지 않는다**: 가로 스크롤 없음. 긴 이름의 고르기·입력은 틀 안에서 줄어든다(…)
7. **동작 하나에 알림 하나**: 결과 알림과 "완료" 알림을 겹쳐 띄우지 않는다
8. **이름은 짧게**: 프리셋·선택지·버튼 이름은 몇 글자, 자세한 뜻은 ⓘ
9. **글자가 보이게**: 설명·단위 글자도 보조색(`--muted`), 흐림(`--faint`)은 장식만

**배치**

| 패널 종류 | 배치 |
|---|---|
| 영상이 있는 장비(카메라, 짐벌) | `panelHead` + `.lay-media`: 왼쪽 `media`(16:9), 오른쪽 `.side` 한 열에 `block`들(맨 위는 제목 없는 큰 숫자 `readout` 3개) |
| 상태·목록(시스템 모니터, 이력) | `panelHead` + `tiles(tile...)` + `card(표 또는 kvList)` |
| 도구(로그) | `panelHead`의 actions에 선택·검색·아이콘 버튼, 본문은 내용 하나 |

**머리(`panelHead`)**: 제목(워커 id 또는 화면 이름), 배지(워커 상태, 연결 상태), 오른쪽에 아이콘 버튼. 워커 패널은 끝에 `workerControls`(시작/정지)를 두고 앞과 `.ph-sep`으로 나눈다. 자동 시작처럼 가끔 바꾸는 값은 머리가 아니라 설정 창에 둔다. **워커 설정 창은 `workerSettings`(자동 시작 + 워커 스키마로 만든 설정 폼, 워크스페이스 design.md 6.10) 하나를 쓰고, 패널이 설정 칸을 직접 만들지 않는다.** 이 브라우저에만 저장하는 값·정비 명령처럼 워커 설정이 아닌 묶음만 `before`/`after`로 붙인다. 설정 창을 여는 버튼은 `settingsButton(창, 제목)`으로 만든다.

**제품 모드**(제품 묶음의 보드 화면, 워크스페이스 design.md 11.4): 셸이 `/api/ui`의 `product`로 `setProduct`를 부르면 `workerControls`는 빈 칸, `workerSettings`는 열리지 않는 빈 창, `settingsButton`은 `null`(머리에서 빠지고 `.ph-sep`도 빠짐)이 된다. 패널은 따로 할 일이 없다: 위 부품만 쓰면 제품 화면에서 설정·시작/정지가 저절로 사라지고 장비 조작만 남는다. 진단·설정 패널(로그, 명령 이력, 워크스페이스)은 제품 묶음에 들어가지 않는다(워커에 딸린 패널 `worker_types`만 들어감).

**설정 창**: 맨 위 "워커"(자동 시작), 그다음 보기·설정 섹션(제목 + 한 줄 설명, 저장은 섹션 오른쪽 아래), 맨 아래 "정비"(재시작·포맷 등, `danger`). 자주 바꾸는 값(예: 버튼 감도)은 설정 창이 아니라 오른쪽 열 블록으로 꺼낸다.

**흐리게 막지 않는다**: 지금 못 하는 동작도 버튼을 흐리게 하지 말고, 이름표에 이유를 쓰고(예: "사진 (SD 카드 없음)") 주황 점으로 표시한다. 누르면 워커가 이유를 알려 준다. 장비 연결이 끊긴 동안의 조작 버튼만 예외.

**부품 목록**

| 부품 | 용도 |
|---|---|
| `icon(name)` | 아이콘. 이름은 `kit.js`의 `ICONS` |
| `iconButton({icon, title, onClick, kind, size, label})` | 버튼. `kind`: primary·danger·accent, `size`: lg(방향 버튼 등) |
| `holdButton({icon, title, onStart, onStop})` | 누르는 동안 동작 |
| `tapHoldButton({icon, title, onTap, onHoldStart, onHoldStop})` | 짧게 누르면 미세 조정, 길게 누르면 연속(방향·줌·초점 끝 버튼) |
| `pill(icon, text, kind)`, `workerPill(state)` | 상태 배지 |
| `readout(label, unit)`, `tile(label, unit)`, `tiles(...)` | 큰 숫자. `.set(value, digits)` |
| `slider({min, max, step, left, right, format, onChange})` | 값 슬라이더. 끄는 중에는 상태 갱신이 덮지 않음. `.set(value, max)` |
| `jog({left, right, onDir})` | 가운데로 돌아오는 슬라이더(위치를 모르는 연속 동작: 수동 초점 등) |
| `segmented([{value, icon, title}], onPick)` | 아이콘 묶음 선택. `.set(value)` |
| `dialog(title, ...)`, `section({title, hint, danger}, ...)`, `actions(...)` | 대화창(`.show()`, `.close()`, `.dispose()`는 unmount에서). 안은 섹션 판(제목·한 줄 설명·내용), 위험한 동작은 `danger`, 저장 등은 `actions`(오른쪽 정렬) |
| `toggleRow(label, hint, onChange)`, `autostartRow(ctx, id)` | 설정 창의 켜기·끄기 줄, 워커 자동 시작 줄 |
| `block(title, ...)`, `card(title, ...)` | 제목 달린 묶음(오른쪽 열 / 본문) |
| `kvList(rows)`, `formRows(rows)` | 키·값 목록(`.set(rows)`), 설정 폼 |
| `media({title})` | 16:9 영상 틀. `.setUrl()`, `.setMessage()`, `.onPoint = (xr, yr) => …`(클릭 위치 0~1), unmount에서 `.stop()` |
| `panelHead({title, badges, actions})` | 패널 머리 |
| `workerControls(ctx, id, {autostart})` | 시작/정지 버튼(목록 화면에서만 `autostart: true`로 자동 시작 버튼도). `update(state)`에서 `.update(worker)` |
| `workerSettings(ctx, id, {title, before, after})` | 워커 설정 창: 자동 시작 + 워커 스키마(`config_schema`)로 만든 설정 폼(바뀐 값 표시, 칸별 기본값으로, 되돌리기, 적용, 프리셋. `format: worker_id` 칸은 워커 id 목록을 고를 수 있음). `.show()` `.update(worker)` `.dispose()` |

**CSS 부품**(`shell.css` "공통 부품" 절, 패널 JS에서 `class`로 씀)

| 클래스 | 용도 |
|---|---|
| `.stack`(`.snug`) | 세로로 쌓은 카드·영역, 사이 block 16(`snug` 8). 비어 있는 `div`는 틈을 만들지 않음 |
| `.cols2`·`.cols3`·`.tiles`·`.charts`(`.sm`) | 카드·타일·그래프 줄, 사이 block |
| `.card-h` | 카드 제목(`.card2-t`) + 오른쪽 도구 한 줄 |
| `.mt-tight`·`.mt-snug`·`.mt-item`·`.mt-block` | 위 요소와의 관계 간격(붙은 설명 4 · 같은 묶음 8 · 다음 항목 12 · 다음 블록 16) |
| `.btnrow`(`.end`·`.center`·`.spread`), `.inl` | 버튼 줄(오른쪽·가운데 정렬, 이름+칸 묶음 사이 12), 아이콘+글자 묶음 |
| `td.num`·`th.num`, `td.wide`, `table.fixed`, `.nowrap`, `.scroll-x` | 숫자 칸(오른쪽·고정폭 숫자), 넓은 칸, 고정 칸 표, 줄바꿈 없음, 가로 스크롤 |
| `.scroll-list.fill-h` | 안에서 스크롤하는 목록(처음 높이, 패널이 남은 높이로 맞춤) |
| `input.in-xs`·`in-sm`·`in-num`·`in-md`·`in-text`·`in-grow`, `.sel-fit` | 입력 칸 폭(64·80·120·160·최대 420·남은 폭), 머리 줄에서 줄어드는 고르기 |
| `.hint`(`.warn`·`.bad`), `.err`, `.chart-v` | 설명(12, 보조색)·주의·이상 글, 그래프 값 |
| `pre.log`(`.short`·`.mid`), `dialog.dlg.narrow`, `.narrow`, `.login` | 로그 높이 30·40vh, 좁은 대화창, 도구 탭 폭 760, 로그인 창 |
| `.mapbox`·`.ovl`·`.ovl-mid`(`.hi`)·`.ovl-info`(`.ovl-row`·`.ovl-v`·`.ovl-sep`)·`.ovl-br`·`.glass` | 지도·영상 위에 띄우는 판: 틀, 덮개, 가운데 글, 오른쪽 위 정보 상자(이름·값), 오른쪽 아래 계기, 반투명 판 |
| `.fgrid`(`.fgrid-sec`·`.full`), `.contents` | 세 칸 양식(이름 · 입력 · 형식·단위), 묶음 제목 줄, 한 줄 전체, 칸 묶음 끼우기 |
| `.area`·`.fill`·`.full-h`, `.cols-ms`·`.cols-half`, `.tabs.flush` | 화면 아래 끝까지 채우는 영역과 그 안 스크롤 부분, 두 열(3:2·반반), 카드 안 탭 줄 |
| `tr.click`, `td.clip`, `.brk` | 누르는 표 줄, 줄여 보이는 칸(…), 긴 글자 끊기 |
| `.card2.editor`, `.runl`(`.now`·`-n`·`-m`·`-t`·`-why`) | 스크립트 편집기, 실행 보기 줄(번호·판정·글, 지금 줄, 실패 사유) |
| `.cross`, `.ahi.mini` | 영상 가운데 십자, 작은 자세 지시계 |
| `.lay-media.head`, `.ph-actions.end` | 제목 줄을 영상·오른쪽 열 칸에 맞춤 |
| `.col-main`·`.col-side`·`.part`·`.part-h`·`.hexbox`·`.tag`·`.band`·`.chipflow`·`.chipgrp`·`.splitbar`·`.empty.fill` | 두 열 본문·단락·hex 상자·작은 표·묶음 흐름·나누는 막대 |

예: `workers/replay/workspace/panel/panel.js`(워커 패널), `web/panels/board/panel.js`(상태), `web/panels/workspace/tabs/logs.js`(탭).

## 화면 글 — 언어팩 (아키텍처 기준 I6)

화면에 보이는 글(버튼·안내·오류·경고)은 코드에 쓰지 않고 아이디로 쓴다. 글은 한곳에:

| 어디 글 | 언어팩 |
|---|---|
| 셸·공통 부품(`shell.js`·`kit.js`·`system.js`·`streams.js`) | `ui/web/lang/<언어>.json` |
| 공용 패널(`panels/<패널>/`) | `panels/<패널>/lang/<언어>.json` |
| 워커 패널(`workers/<워커>/workspace/panel/`) | 그 폴더 `lang/<언어>.json` |

코드: `import { t as tr } from "/i18n.js";` → `tr("panel.board.012")`, 채울 값은 `tr("kit.050", lo, hi)`(팩 글의 `{0}`·`{1}`).
서버 오류는 `tr.code(err)`: 팩에 `err.<code>` 가 있으면 그 글, 없으면 서버 `message`(영어). 언어는 `localStorage`
`workspace.lang` → `<html lang>` → `ko`. 점검 `dev/test_workers.py` `I18n`: 코드에 한글 글이 없고, 코드가 쓰는 아이디와 팩 키가 짝.

| 글 종류 | 어디 | 모양 |
|---|---|---|
| 워커 설정 스키마(이름·도움말·선택지) | `workspace/worker-types.json` `config_schema`, 모듈 `lib/<모듈>/schema.json` | 경로 아이디 `cfg.<섹션>.<키>.label` 등, 글은 워커 팩 `workspace/lang/<언어>.json` — Manager 가 `get_schema` `texts` 로 함께 보낸다 |
| 설정 탭 | `install/config/workspace-settings.json` | `set.<키>.label`·`set.group<n>.title`, 글은 셸 팩 |
| 서버가 화면에 보내는 글 | 설정 검사 오류, 제품 빌드 진행·점검·오류 | `{id, args, message}` — `id` 는 셸 팩 `srv.*`, `message` 는 영어(로그·명령줄) |
| 서버 오류 코드 | 모든 API 오류 `{code, message}` | 화면은 `err.<code>` 글 + 서버 영어 설명(아이디가 아직 없는 글) |
| 로그·명령줄 | C++·셸·Python 도우미 | 영어 한 벌(검사 `test_runtime_texts_are_english`) |

**아직 아이디가 아닌 것:** 워커 입출력 정의(`io/*.json`)의 `description` — 계약 문서(개발자 글)이고, 자동 화면(`panels/auto`)이 그것을
그대로 보여 준다. 서버 API 오류 글은 코드별 팩 글 + 영어 설명(글 하나하나의 아이디는 설정 검사·빌드부터).
