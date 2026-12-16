# 공급망 — 고정·구성 요소·취약점 장부 (아키텍처 기준 O11·O12·O13)

## 고정

| 무엇 | 어떻게 고정 | 바꿀 때 | 지원 종료 |
|---|---|---|---|
| C++ 바깥 라이브러리(nlohmann-json 3.11.3, cpp-httplib 0.66.0) | 저장소 사본(`third_party/`), 판은 `dev/build_product.py` `THIRD_PARTY` — 검사가 머리 파일의 판과 맞춘다 | 사본·`THIRD_PARTY`·이 표를 함께 | 판별 지원 없음(최신 판만 고침) — 월 대조로 본다 |
| MediaMTX v1.21.3 | 압축 파일·실행 파일 sha256(`install/install_mediamtx.sh`) | 다시 시험하고 두 해시를 함께 | 판별 지원 없음 — 월 대조로 본다 |
| 제품 컴파일 도구(Nuitka 4.4, patchelf 0.19.3.0, ordered-set 4.1.0) | `pip install ==판`(`dev/build_product.py`) | 보드 빌드로 확인한 뒤 | 판별 지원 없음 — 월 대조로 본다 |
| GitHub Actions | 커밋 해시(`.github/workflows/check.yml`, 주석에 태그) | 해시와 태그 주석을 함께 | — (러너 ubuntu-24.04: 표준 지원 2029-05) |
| 플랫폼 실행 파일 | 확정본 `*/bin/BUILD` 의 sha256(시험한 바이트) | `dev/release-worker.sh` | — |
| nginx·cmake·g++ | 보드 OS 패키지(JetPack 6 = Ubuntu 22.04, nginx-light 1.18). CI 는 같은 갈래로 앞단 시험(`nginx-board`) | OS 판을 올릴 때 | Ubuntu 22.04 표준 지원 2027-05(ESM 2032-04). JetPack 6 은 6.1 뒤 유지 단계(CVE·PCN 고침만), NVIDIA 공식 종료일은 못 찾음(제3자 자료 2028 3분기) — 2027 상반기에 JetPack 7 이전을 정한다 |

## 묶음마다 (O11·O12)

- `SBOM.json`(CycloneDX 1.5): 바깥 라이브러리·MediaMTX·nginx·실행 파일마다 sha256
- `MANIFEST.json` `binaries`: 실행 파일마다 넣은 바이트의 `sha256` 과 확정본의 `release_sha256`. 컴파일한 묶음은 심볼을 지워(strip)
  넣은 바이트가 다르다 — `strip --strip-unneeded <확정본>` 을 다시 하면 `sha256` 이 나온다. 설치는 서명한 `SHA256SUMS` 로 넣은 바이트를 확인
- `MANIFEST.json` `workers.<이름>`: 소스 커밋, `libworker`(워커가 든 사본 판), `io`(정의 이름 → 판). 보드에서 워커가 READY·`get_status`로 알리는 `libworker`와 같아야 한다(e2e 가 대조, 기준 U2). 기록 매니저의 시작 줄(`"type":"logger","event":"start"`)에도 `release`(설치한 판)가 붙어, 기록만 보고도 어느 판이 낸 것인지 안다
- 실행 중 판: `GET /health` 의 `release` = 설치한 판(`dev/e2e-product.sh` 가 확인)
- 같은 묶음을 모든 장비에: 장비 차이는 데이터 폴더 설정(`workspace.env`·프로필)으로만, 묶음 안 분기 없음

## 정기 대조 (U8)

`dev/vuln_check.py`가 위 표의 고정 판(C++ 사본·MediaMTX = 저장소 태그, 컴파일 도구 = PyPI)을 공개 취약점 DB(OSV)와 대조한다.
CI `.github/workflows/supply-chain.yml`이 매달 1일과 손으로 돌린다. 판은 고정한 자리에서 읽어 여기 다시 적지 않는다.
- 걸린 취약점 id 가 아래 장부에 없으면 실패 → 판을 올리거나, 해당 없는 이유와 함께 장부에 적는다(적힌 id 는 받아들인 것으로 본다)
- 갈래마다 취약하다고 알려진 옛 판도 같이 묻는다. 그것이 안 걸리면 대조가 망가진 것이라 실패(OSV 는 잘못 물어도 "없음"이라 답한다)
- 워커가 끌고 오는 SDK·라이브러리는 각 워커 README 「바깥 의존」 표(틀 README 참고)에 적고, 워커를 고칠 때 같은 방법으로 본다

## 취약점 장부 (예외)

| 구성 요소 | 알려진 것 | 여기서 | 처리 |
|---|---|---|---|
| cpp-httplib 0.66.0 | 0.18.3 의 CVE-2025-0825(널 뒤 CRLF, 0.18.4 고침)·CVE-2025-53628·53629·46728(청크 본문 무한 할당, 0.23.0 고침)·머리 신뢰(CVE-2025-66570·66577)를 고친 판으로 올림(2026-12, 받은 파일은 GitHub 태그 v0.66.0 의 git 해시와 대조) | nginx 가 앞에서도 받는다 | 예외 없음 |
| nlohmann-json 3.11.3 | 알려진 것 없음(2026-12 확인) | — | — |
| MediaMTX v1.21.3 | CVE-2026-145670(제어 API 설정 응답에 자격 정보, 1.21.4 고침) · CVE-2026-144967(경로 끝 `/` 재지정의 열린 재지정, 1.22.0 고침, 낮음·사용자 클릭 필요) — 2026-12 월 대조(`dev/vuln_check.py`)로 발견 | 145670: 닿지 않음(`mediamtx.yml` `api: false`). 144967: 닿음(WebRTC :8889·HLS :8888 모든 인터페이스, `/media/` nginx 경유) | 받아들임(2026-12-16): 145670 해당 없음, 144967 은 1.22 이상으로 올릴 때까지 — 판 올림은 영상 경로 e2e·보드 확인과 함께 따로 |
