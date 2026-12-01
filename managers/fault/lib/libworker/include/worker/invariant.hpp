// 불변식(아키텍처 기준 C13): 안에서 지켜야 할 것이 깨지면 이어가지 않는다 — CRITICAL 한 줄을 남기고 종료 코드 70 으로
// 끝낸다. 관리자(워커는 Manager, Manager 는 systemd, 게이트웨이는 시작 셸)가 늘어나는 간격으로 다시 띄운다.
// 바깥 의존 실패(Manager 응답 없음, 장치 끊김 — 기준 C5)는 여기가 아니다: 그쪽은 재시도·차단기·degraded 로.
//   if (!ok) worker::invariant_broken("workspace.manager", "workers a and b share pid 42");
// 헤더 하나라 게이트웨이·Manager 의 부분 사본에도 그대로(logline.hpp 와 함께).
#pragma once

#include <cstdlib>
#include <string>

#include "logline.hpp"

namespace worker {

constexpr int kExitInvariant = 70;  // EX_SOFTWARE

[[noreturn]] inline void invariant_broken(const char* logger, const std::string& what) {
    write_log_line(logger, "CRITICAL", ("invariant broken: " + what + "; exiting " + std::to_string(kExitInvariant)).c_str());
    std::_Exit(kExitInvariant);
}

}  // namespace worker
