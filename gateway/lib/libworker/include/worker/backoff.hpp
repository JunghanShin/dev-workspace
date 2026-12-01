// 다시 붙는 간격(아키텍처 기준 B12): 지수로 늘리고(두 배, 상한까지) 지터 ±20 %. 붙으면 reset().
//
//   worker::Backoff b(1.0, 5.0);       // 1 s 부터 두 배씩 5 s 까지
//   for (;;) { if (connect()) { b.reset(); ... } else sleep(b.next()); }
//
// 지터: 같은 상대를 여럿이 함께 잃었다가(다시 시작) 같은 순간에 몰려 붙지 않게. 헤더 하나라 게이트웨이 부분 사본도 쓴다.
#pragma once

#include <unistd.h>

#include <algorithm>
#include <chrono>
#include <cstdint>
#include <random>

namespace worker {

class Backoff {
public:
    Backoff(double base_s, double max_s) : base_(base_s > 0 ? base_s : 0.1), max_(std::max(max_s, base_)), cur_(base_) {
        const auto t = static_cast<uint64_t>(std::chrono::steady_clock::now().time_since_epoch().count());
        rng_.seed(static_cast<std::minstd_rand::result_type>(t ^ (static_cast<uint64_t>(::getpid()) << 16) ^
                                                            reinterpret_cast<uintptr_t>(this)));
    }
    // 이번에 기다릴 초(지터 포함), 다음 간격은 두 배(상한까지)
    double next() {
        const double d = cur_ * std::uniform_real_distribution<double>(0.8, 1.2)(rng_);
        cur_ = std::min(cur_ * 2, max_);
        return d;
    }
    void reset() { cur_ = base_; }
    double current() const { return cur_; }  // 지터 없는 다음 간격(시험·상태용)

private:
    double base_, max_, cur_;
    std::minstd_rand rng_;
};

}  // namespace worker
