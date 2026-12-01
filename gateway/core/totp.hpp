// 다중 인증 TOTP(아키텍처 기준 S14, RFC 6238): 정비 계정이 고를 수 있다(gateway user totp <이름>). 시스템 호출 없음 —
// 시각·무작위 바이트는 부르는 쪽이 넘긴다. HMAC-SHA1(RFC 2104·FIPS 180-4) — 인증 앱 기본값.
//   totp_code(key, unix_s)            6자리
//   totp_check(key, code, unix_s, last_step)  ±1 칸(30 s) 안이고 쓴 칸보다 뒤면 true, last_step 을 그 칸으로(같은 코드 두 번 거절)
#pragma once

#include <cstdint>
#include <string>

namespace gw {

std::string hmac_sha1(const std::string& key, const std::string& msg);  // 20바이트(이진)
std::string base32_encode(const std::string& bytes);                   // RFC 4648, '=' 없이
bool base32_decode(const std::string& text, std::string& out);         // 대소문자·공백 허용
std::string totp_code(const std::string& key, uint64_t unix_s, int digits = 6, int step_s = 30);
bool totp_check(const std::string& key, const std::string& code, uint64_t unix_s, uint64_t& last_step);
std::string totp_uri(const std::string& issuer, const std::string& user, const std::string& secret_b32);  // otpauth://

}  // namespace gw
