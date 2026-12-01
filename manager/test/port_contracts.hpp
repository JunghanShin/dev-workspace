// Spawner·Clock 포트 계약 시험(아키텍처 기준 A18): 실제(test_threads)와 가짜(test_core)에 같은 시험.
// 가짜가 실제와 다르게 굴면(없는 실행 파일을 띄운다고 하거나) core 시험이 거짓으로 통과한다.
//   spawner_contract(sp, check)   clock_contract(clock, check)
#pragma once

#include <functional>
#include <regex>
#include <string>

#include "ports.hpp"

#define PC_CHECK(c) check((c), #c)

inline void spawner_contract(pm::Spawner& sp, const std::function<void(bool, const char*)>& check) {
    // 없는 실행 파일: executable 이 거짓, spawn 은 -1 과 이유
    const std::string missing = "/no/such/dir/missing-worker";
    PC_CHECK(!sp.executable(missing));
    pm::SpawnSpec bad;
    bad.argv = {missing};
    bad.log_path = "/tmp/pm-contract-" + std::to_string(::getpid()) + ".log";
    std::string err;
    PC_CHECK(sp.spawn(bad, err) < 0);
    PC_CHECK(!err.empty());
    // 있는 실행 파일
    PC_CHECK(sp.executable("/bin/sh"));
}

inline void clock_contract(pm::Clock& clock, const std::function<void(bool, const char*)>& check) {
    const double a = clock.mono(), b = clock.mono();
    PC_CHECK(b >= a);  // 단조(뒤로 가지 않음)
    PC_CHECK(std::regex_match(clock.now_iso(), std::regex(R"(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d[+-]\d\d:\d\d)")));  // 지역 시각 + 오프셋
}

#undef PC_CHECK
