// 몰림 방지(아키텍처 기준 D6): 같은 열쇠로 이미 하는 일이 있으면 새로 하지 않고 그 결과를 함께 받는다.
// 게이트웨이 캐시(gw.mgr)가 낡았을 때 화면 여럿이 1초마다 묻는 GET /workers·/system 이 Manager 에 한꺼번에 몰리지 않게.
//   SingleFlight<Json> sf;  Json r = sf.run(compact(req), [&] { return mgr.call(req); });   예외도 함께 받는다
// 잠금은 표(열쇠 → 하는 중인 일)만 지킨다. 일(fn)은 잠금 밖에서 처음 온 스레드가 한다.
// 함께 받는 쪽의 기다림에도 상한(max_wait_s): 넘으면 기다리지 않고 자기가 한다(fn 자신의 상한이 있으니 끝난다).
#pragma once

#include <chrono>
#include <condition_variable>
#include <exception>
#include <functional>
#include <map>
#include <memory>
#include <mutex>
#include <string>

namespace gw {

template <class V>
class SingleFlight {
public:
    explicit SingleFlight(double max_wait_s = 10.0) : max_wait_(max_wait_s) {}

    V run(const std::string& key, const std::function<V()>& fn) {
        std::shared_ptr<Call> c;
        bool leader = false;
        {
            std::lock_guard<std::mutex> lock(mu_);
            auto it = calls_.find(key);
            if (it == calls_.end()) {
                c = std::make_shared<Call>();
                calls_[key] = c;
                leader = true;
            } else {
                c = it->second;
                ++shared_;
            }
        }
        if (!leader) {
            std::unique_lock<std::mutex> lock(mu_);
            if (cv_.wait_for(lock, std::chrono::duration<double>(max_wait_), [&] { return c->done; })) {
                if (c->error) std::rethrow_exception(c->error);
                return c->value;
            }
            lock.unlock();
            return fn();  // 앞선 일이 너무 오래: 혼자 한다
        }
        try {
            c->value = fn();
        } catch (...) {
            c->error = std::current_exception();
        }
        {
            std::lock_guard<std::mutex> lock(mu_);
            c->done = true;
            calls_.erase(key);
        }
        cv_.notify_all();
        if (c->error) std::rethrow_exception(c->error);
        return c->value;
    }
    unsigned long long shared() const {  // 함께 받은 횟수(health 상세)
        std::lock_guard<std::mutex> lock(mu_);
        return shared_;
    }

private:
    struct Call {
        bool done = false;
        V value{};
        std::exception_ptr error;
    };
    const double max_wait_;
    mutable std::mutex mu_;
    std::condition_variable cv_;
    std::map<std::string, std::shared_ptr<Call>> calls_;
    unsigned long long shared_ = 0;
};

}  // namespace gw
