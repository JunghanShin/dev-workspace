# 입구 표 (아키텍처 기준 S1·S8)

보드에서 무엇이 어느 주소로 받는지 한 표. 새 입구를 열면 이 표에 먼저 적는다 — `dev/test_workers.py` `EntryPoints` 가
설정(`install/config/mediamtx.yml`, `install/config/workspace.env`, 게이트웨이 기본값)과 이 표를 맞댄다(표와 설정 중 한쪽만 바뀌면 실패).

| 포트 | 받는 곳 | 주소 | 무엇 | 보호 |
|---|---|---|---|---|
| `:8080` | nginx(없으면 게이트웨이 TCP) | `WORKSPACE_REST_BIND`(기본 0.0.0.0) | 화면·REST(HTTP). 제품은 HTTPS 로 308 | 제품: 로그인(빌드에서 고름)·교차 출처 쓰기 거절, 개발: 없음 |
| `:8443` | nginx | `WORKSPACE_REST_BIND` | 화면·REST(HTTPS, `docs/https.md`). 제품 기본 켬, 개발 끔 | 위와 같음 + TLS |
| `:8079` | 게이트웨이 | 127.0.0.1 | 영상 로그인 판정(MediaMTX → 게이트웨이, `docs/media-auth.md`). 0 이면 안 엶 | 보드 안만 |
| `:8554` | MediaMTX | 모든 망 | RTSP 받기(워커 송출) | 영상 로그인(켬이면) |
| `:8000` | MediaMTX | 모든 망 | RTP(UDP, RTSP 짝) | 위와 같음 |
| `:8001` | MediaMTX | 모든 망 | RTCP(UDP, RTSP 짝) | 위와 같음 |
| `:8890` | MediaMTX | 모든 망 | SRT 받기(UDP) | 위와 같음 |
| `:8889` | MediaMTX | 모든 망 | WebRTC 시청(HTTP) | 위와 같음 |
| `:8189` | MediaMTX | 모든 망 | WebRTC 미디어(UDP) | 위와 같음 |
| `:8888` | MediaMTX | 모든 망 | HLS 시청(예비) | 위와 같음 |

**닫아 둔 것:** MediaMTX `api`·`metrics`·`pprof`·`playback`·`rtmp`·`moq` 는 끔(검사가 본다). Manager·워커·매니저는
TCP 를 열지 않는다 — Unix 소켓(`<데이터>/run/`, 0600·0660)만.

**물리 입구(S8):** SSH(보드 OS 설정, 워크스페이스 밖), 시리얼·USB 장치(워커가 여는 장치 파일, 워커 설계서의 ICD). 방화벽(nftables)은
보드 설정이며 워크스페이스가 바꾸지 않는다 — 현장에서 위 표의 포트만 열면 된다.
