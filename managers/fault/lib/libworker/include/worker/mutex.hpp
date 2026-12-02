// 우선순위 상속 잠금 (제공 도구, design.md 6.6.9 ③).
//
// 기본은 잠금 없이 큐로 주고받는다(6.6.1). 잠금이 꼭 필요하고, 실시간 스레드와 보통 스레드가 같은 잠금을 쓰면
// std::mutex 대신 이것을 쓴다: 보통 스레드가 잠금을 쥔 동안 실시간 스레드가 기다리면 쥔 스레드의 우선순위를
// 잠시 올려 중간 우선순위 스레드에 밀리지 않게 한다(우선순위 뒤집힘 방지). std::lock_guard·unique_lock과 같이 쓴다.
//
// 규칙: 잠금 안에서 기다리거나 입출력하지 않는다, 짧게, 순서를 고정한다, 중첩하지 않는다.
//
// 커널이 우선순위 상속 잠금(PI futex)을 지원하지 않으면(ENOTSUP: Jetson QEMU 시험의 qemu-user 등) 보통 잠금으로
// 물러난다. 실제 보드(Linux)는 지원하므로 상속이 켜진다. priority_inherit()로 확인.
#pragma once

#include <pthread.h>

#include <cerrno>

#include <system_error>

namespace worker {

class Mutex {
public:
    Mutex() {
        pthread_mutexattr_t a;
        pthread_mutexattr_init(&a);
        pthread_mutexattr_setprotocol(&a, PTHREAD_PRIO_INHERIT);
        int r = pthread_mutex_init(&m_, &a);
        pthread_mutexattr_destroy(&a);
        if (r == ENOTSUP) {  // PI futex 없음 → 보통 잠금
            pi_ = false;
            r = pthread_mutex_init(&m_, nullptr);
        }
        if (r != 0) throw std::system_error(r, std::generic_category(), "pthread_mutex_init");
    }
    ~Mutex() { pthread_mutex_destroy(&m_); }
    Mutex(const Mutex&) = delete;
    Mutex& operator=(const Mutex&) = delete;

    void lock() {
        if (const int r = pthread_mutex_lock(&m_); r != 0) throw std::system_error(r, std::generic_category(), "mutex lock");
    }
    bool try_lock() { return pthread_mutex_trylock(&m_) == 0; }
    void unlock() { pthread_mutex_unlock(&m_); }
    bool priority_inherit() const { return pi_; }  // false = 커널이 지원 안 해 보통 잠금

private:
    pthread_mutex_t m_;
    bool pi_ = true;
};

}  // namespace worker
