# 네트워크 경계 목록 (아키텍처 기준 A14)

조합의 입구는 함수·인터페이스(포트)가 기본이다. 네트워크(소켓·HTTP) 경계는 **따로 뜨는 프로세스 사이**거나 **바깥(화면·원격 도구·지상국)이 쓰는 곳**에만 둔다.

| 경계 | 모양 | 누가 쓰나 | 왜 네트워크인가 |
|---|---|---|---|
| 화면·원격 API (`/api/board/…`) | HTTPS(nginx) → 게이트웨이 Unix 소켓 | 브라우저·원격 도구 | 바깥 |
| Manager API (`manager.sock`·`manager-rest.sock`) | Unix 소켓, JSON 한 줄 | 게이트웨이·매니저·워커 | 따로 뜨는 프로세스(Manager 가 워커를 띄우고 감시) |
| 워커 명령 소켓 | Unix 소켓, JSON 한 줄 | mission-manager·게이트웨이·다른 워커 | 워커마다 따로 뜨는 프로세스(죽어도 서로 안 번짐) |
| 워커 주제(PUB) | Unix 소켓 스트림 | 매니저·게이트웨이 | 같음 |
| 데이터 버스(framebus) | 공유 메모리 + 알림 소켓 | 워커 사이 | 큰 데이터(제어면과 나눔, 기준 B2) |
| 영상(MediaMTX RTSP·WebRTC) | RTSP·WebRTC | 워커 → MediaMTX → 화면·원격 | 바깥·표준 영상 도구 |
| 지도 타일(`/maps/`) | nginx 프록시 | 화면 | 바깥 타일 서버(고정 목록, 기준 S10) |

프로세스 **안**의 조합은 포트(인터페이스)로: Manager `core/ports.hpp`(Clock·Spawner·Store·FileSystem), 게이트웨이 `core/pipeline.hpp`(Auth·Recorder),
libworker `Module`. 포트의 연산 수에 상한을 둔다(`dev/test_workers.py` `PortSize`) — 커지면 나눈다.
