// 종류별 횟수(design.md 2.5, 아키텍처 기준 U1). 따로 저장하지 않고 기록 파일을 훑어 센다 — 찾기와 같은 고르기·조각.
//   count_chunk(조각 하나 → 부분 횟수 JSON 글) → counts_merge(더하기). 줄 하나만 보고 세므로 조각 경계에 상관없다.
// 답: {"events": {src: {code: {"severity", "n"}}}, "command_errors": {code: n},
//      "worker_failures": {id: {"stalled" | 신호 이름 | "exit_<n>": n}}, "files": n, "lines": n}
// 사람 글(이벤트 내용·last_error 원문·명령 인자)은 내보내지 않는다
#pragma once

#include <string>
#include <string_view>
#include <vector>

#include "record/store.hpp"

namespace record {

// 조각(줄들) → 부분 횟수(JSON 글). q 는 시간 범위만 본다(types·src·topic·limit 는 쓰지 않음)
std::string count_chunk(const FindQuery& q, std::string_view data);
// 번호 순서 부분 횟수들 → 답. 심각도는 뒤(나중) 것
Json counts_merge(const std::vector<std::string>& parts, size_t files);
// 나누지 않고 차례로(시험·작은 폴더). 모듈은 분할·병합으로 같은 결과를 낸다
Json counts(const std::string& dir, const Json& q, const std::string& boot = boot_id());

}  // namespace record
