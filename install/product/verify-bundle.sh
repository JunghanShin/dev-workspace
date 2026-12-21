#!/bin/bash
# 제품 묶음 확인(아키텍처 기준 S16): 서명 → 검사 합계. install.sh 가 설치 전에 부른다(혼자 불러 확인만 할 수도 있다).
#
#   verify-bundle.sh <묶음 폴더> <고정한 공개 키 파일>
#
# 묶음에는 SHA256SUMS·SHA256SUMS.sig(빌드의 ECDSA 서명)·release.pub(그 공개 키)이 있어야 한다.
#   고정한 키가 있으면(이 장비에 이미 설치한 적이 있으면) 그 키로만 확인한다 — 묶음의 release.pub 이 다르면 거절.
#     묶음을 바꾼 사람이 SHA256SUMS·서명·공개 키를 같이 바꿔도 장비에 있는 키는 바꾸지 못한다
#   고정한 키가 없으면(처음 설치) 묶음의 키로 확인하고, 그 키 지문을 알린다 — 설치가 그 키를 고정한다.
#     미리 아는 키로 시작하려면 install.sh --trust-key <파일>
# 결과: 0 = 통과(표준 출력 마지막 줄 "bundle: signed by <지문>"), 1 = 거절(표준 오류에 이유)
set -uo pipefail
dir="${1:?usage: verify-bundle.sh <bundle dir> <pinned public key>}"
pinned="${2:?usage: verify-bundle.sh <bundle dir> <pinned public key>}"
fail() { echo "bundle: $*" >&2; exit 1; }

for f in SHA256SUMS SHA256SUMS.sig release.pub; do
  [[ -f "$dir/$f" ]] || fail "unsigned bundle (no $f) — build it again with a signing key"
done
fingerprint() { openssl pkey -pubin -in "$1" -outform DER 2>/dev/null | sha256sum | cut -c1-16; }
key="$dir/release.pub"
if [[ -f "$pinned" ]]; then
  cmp -s "$pinned" "$dir/release.pub" \
    || fail "signed by a different key ($(fingerprint "$dir/release.pub")) than this device trusts ($(fingerprint "$pinned"))"
  key="$pinned"
else
  echo "bundle: first install on this device; trusting key $(fingerprint "$key")"
fi
openssl dgst -sha256 -verify "$key" -signature "$dir/SHA256SUMS.sig" "$dir/SHA256SUMS" >/dev/null 2>&1 \
  || fail "signature does not match SHA256SUMS (bundle changed after it was built)"
# 목록 밖 파일·심볼릭 링크 차단(기준 S16): 묶음 안의 모든 파일(SHA256SUMS·SHA256SUMS.sig 제외)이 서명 목록과 1:1 일치해야 한다
bad="$(find "$dir" ! -type d ! -type f -print -quit)"
[[ -z "$bad" ]] || fail "unsupported file or symlink in bundle: ${bad#"$dir/"}"
actual="$(cd "$dir" && find . -type f ! -path './SHA256SUMS' ! -path './SHA256SUMS.sig' | sed 's|^\./||' | LC_ALL=C sort)"
listed="$(awk '{ sub(/^[^ ]+  /, ""); print }' "$dir/SHA256SUMS" | LC_ALL=C sort)"
if [[ "$actual" != "$listed" ]]; then
  extra="$(comm -23 <(printf '%s\n' "$actual") <(printf '%s\n' "$listed") | head -1)"
  [[ -n "$extra" ]] && fail "unexpected file in bundle (not in SHA256SUMS): $extra"
  fail "bundle file list does not match SHA256SUMS"
fi
( cd "$dir" && sha256sum -c --quiet SHA256SUMS ) || fail "checksum mismatch: bundle is damaged"
echo "bundle: signed by $(fingerprint "$key")"
