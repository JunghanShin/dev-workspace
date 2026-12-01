// Clock 포트의 실제 구현(단조 시계 + 지역 시각). 계약 시험이 가짜와 같은 시험을 돌린다(test/port_contracts.hpp)
#pragma once

#include <chrono>
#include <ctime>
#include <string>

#include "ports.hpp"

namespace pm {

class SteadyClock : public Clock {
public:
    double mono() override {
        return std::chrono::duration<double>(std::chrono::steady_clock::now().time_since_epoch()).count();
    }
    std::string now_iso() override {
        // 지역 시각 + 오프셋 "+09:00"(Python datetime.isoformat(timespec="seconds"))
        const time_t t = std::time(nullptr);
        tm lt{};
        localtime_r(&t, &lt);
        char buf[40];
        std::strftime(buf, sizeof buf, "%Y-%m-%dT%H:%M:%S%z", &lt);
        std::string s = buf;
        if (s.size() >= 5) s.insert(s.size() - 2, ":");
        return s;
    }
};

}  // namespace pm
