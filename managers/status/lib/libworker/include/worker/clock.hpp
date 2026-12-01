// 시계 도우미 하나(아키텍처 기준 A7·A14): 손 사본(매니저·Manager·게이트웨이·libvideo 마다 하나씩)을 여기로 모았다.
//   mono_ns()/mono_s()  단조 시계(steady_clock = CLOCK_MONOTONIC) — 기간·마감은 늘 이것(기준 B15)
//   unix_s()            벽시계 초 — 찍는 시각(이벤트 t_unix)에만
// 헤더 하나라 게이트웨이·Manager 의 부분 사본에도 그대로.
#pragma once

#include <chrono>
#include <cstdint>

namespace worker {

inline int64_t mono_ns() {
    return std::chrono::duration_cast<std::chrono::nanoseconds>(std::chrono::steady_clock::now().time_since_epoch()).count();
}
inline double mono_s() { return static_cast<double>(mono_ns()) / 1e9; }
inline double unix_s() { return std::chrono::duration<double>(std::chrono::system_clock::now().time_since_epoch()).count(); }

}  // namespace worker
