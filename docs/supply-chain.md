# 공급망 — 고정·구성 요소·취약점 장부 (아키텍처 기준 O11·O12·O13)

## 고정

| 무엇 | 어떻게 고정 | 바꿀 때 |
|---|---|---|
| C++ 바깥 라이브러리(nlohmann-json 3.11.3, cpp-httplib 0.66.0) | 저장소 사본(`third_party/`), 판은 `dev/build_product.py` `THIRD_PARTY` — 검사가 머리 파일의 판과 맞춘다 | 사본·`THIRD_PARTY`·이 표를 함께 |
| MediaMTX v1.21.3 | 압축 파일·실행 파일 sha256(`install/install_mediamtx.sh`) | 다시 시험하고 두 해시를 함께 |
| 제품 컴파일 도구(Nuitka 4.4, patchelf 0.19.3.0, ordered-set 4.1.0) | `pip install ==판`(`dev/build_product.py`) | 보드 빌드로 확인한 뒤 |
| GitHub Actions | 커밋 해시(`.github/workflows/check.yml`, 주석에 태그) | 해시와 태그 주석을 함께 |
| 플랫폼 실행 파일 | 확정본 `*/bin/BUILD` 의 sha256(시험한 바이트) | `dev/release-worker.sh` |
| nginx·cmake·g++ | 보드 OS 패키지(JetPack 6 = Ubuntu 22.04, nginx-light 1.18). CI 는 같은 갈래로 앞단 시험(`nginx-board`) | OS 판을 올릴 때 |

## 묶음마다 (O11·O12)

- `SBOM.json`(CycloneDX 1.5): 바깥 라이브러리·MediaMTX·nginx·실행 파일마다 sha256
- `MANIFEST.json` `binaries`: 실행 파일마다 넣은 바이트의 `sha256` 과 확정본의 `release_sha256`. 컴파일한 묶음은 심볼을 지워(strip)
  넣은 바이트가 다르다 — `strip --strip-unneeded <확정본>` 을 다시 하면 `sha256` 이 나온다. 설치는 서명한 `SHA256SUMS` 로 넣은 바이트를 확인
- `MANIFEST.json` `workers.<이름>`: 소스 커밋, `libworker`(워커가 든 사본 판), `io`(정의 이름 → 판). 보드에서 워커가 READY·`get_status`로 알리는 `libworker`와 같아야 한다(e2e 가 대조, 기준 U2). 기록 매니저의 시작 줄(`"type":"logger","event":"start"`)에도 `release`(설치한 판)가 붙어, 기록만 보고도 어느 판이 낸 것인지 안다
- 실행 중 판: `GET /health` 의 `release` = 설치한 판(`dev/e2e-product.sh` 가 확인)
- 같은 묶음을 모든 장비에: 장비 차이는 데이터 폴더 설정(`workspace.env`·프로필)으로만, 묶음 안 분기 없음

## 취약점 장부 (예외)

| 구성 요소 | 알려진 것 | 여기서 | 처리 |
|---|---|---|---|
| cpp-httplib 0.66.0 | 0.18.3 의 CVE-2025-0825(널 뒤 CRLF, 0.18.4 고침)·CVE-2025-53628·53629·46728(청크 본문 무한 할당, 0.23.0 고침)·머리 신뢰(CVE-2025-66570·66577)를 고친 판으로 올림(2026-12, 받은 파일은 GitHub 태그 v0.66.0 의 git 해시와 대조) | nginx 가 앞에서도 받는다 | 예외 없음 |
| nlohmann-json 3.11.3 | 알려진 것 없음(2026-12 확인) | — | — |
| MediaMTX v1.21.3 | 2026-12 확인 시 공개 경보 없음 | 보드 안(루프백·장비 망) | 판 올릴 때 다시 |
