// 스레드 사이 큐 (워커 구조 기준: 스레드는 큐로만 잇는다. design.md 6.6.1).
//
// - 용량 제한. 넘칠 때 정책을 정한다: DropOldest(텔레메트리처럼 최신이 중요) / Reject(명령처럼 잃으면 안 됨, 넣은 쪽이 실패를 앎)
//   / DropNewest(넣은 쪽이 몰라도 되는 새것을 버림)
// - push는 절대 막히지 않는다(생산자는 기다리지 않는다)
// - 소비자는 pop_for(시간 제한)로 기다리거나, poll()에 wake_fd()를 넣어 다른 fd와 함께 기다린다
// - close() 후에는 push가 실패하고, 남은 것을 다 꺼내면 pop이 비어 있음을 돌려준다(정지용)
// - 통계: 현재 크기, 최대 크기, 넣은·꺼낸·버린 수(지표로 보고)
//
// 실시간 경로(아키텍처 기준 R2): 입력·출력 단계에서 한쪽은 실시간 스레드, 다른 쪽은 호스트 루프(보통 스레드)다.
// - 할당 없음: 칸은 만들 때 용량만큼 미리 잡은 고리(ring)다. push·pop 은 칸에 옮겨 넣고 꺼낼 뿐 힙을 쓰지 않는다
//   (T 자체가 힙을 쓰면 그건 T 의 몫 — 실시간 경로에는 고정 크기 T 를 넣는다)
// - 잠금은 우선순위 상속(worker::Mutex)이고 임계 구역은 칸 하나 옮기기뿐이다. 조건 변수는 쓰지 않는다
//   (std::condition_variable 은 std::mutex 만 받고, _any 는 안쪽에 보통 잠금을 하나 더 쥔다)
// - 깨우기는 eventfd 하나: 비어 있다가 처음 들어올 때와 close() 때만 쓴다(장치·파일 입출력 아님, 막히지 않음)
#pragma once

#include <poll.h>
#include <sys/eventfd.h>
#include <unistd.h>

#include <cerrno>
#include <chrono>
#include <cstdint>
#include <mutex>
#include <optional>
#include <stdexcept>
#include <system_error>
#include <vector>

#include "worker/mutex.hpp"

namespace worker {

enum class Overflow { DropOldest, Reject, DropNewest };

template <class T>
class BoundedQueue {
public:
    struct Stats {
        size_t size = 0;
        size_t high_water = 0;  // 지금까지 가장 많이 쌓인 수
        uint64_t pushed = 0;
        uint64_t popped = 0;
        uint64_t dropped = 0;   // 넘쳐서 버리거나 거절한 수
    };

    BoundedQueue(size_t capacity, Overflow policy) : capacity_(capacity), policy_(policy) {
        if (capacity_ == 0) throw std::invalid_argument("queue capacity must be > 0");
        slots_.resize(capacity_);  // 여기서 한 번만 할당한다
        efd_ = ::eventfd(0, EFD_NONBLOCK | EFD_CLOEXEC);
        if (efd_ < 0) throw std::system_error(errno, std::generic_category(), "eventfd");
    }
    ~BoundedQueue() { ::close(efd_); }
    BoundedQueue(const BoundedQueue&) = delete;
    BoundedQueue& operator=(const BoundedQueue&) = delete;

    // 막히지 않는다. DropOldest: 가득 차면 가장 오래된 것을 버리고 넣는다(true).
    // Reject: 가득 차면 넣지 않고 false. DropNewest: 가득 차면 넣지 않고 true(버린 수만 셈). close() 뒤에는 false.
    bool push(T item) {
        bool was_empty = false;
        {
            std::lock_guard<Mutex> lock(mu_);
            if (closed_) return false;
            if (count_ == capacity_) {
                ++stats_.dropped;
                if (policy_ == Overflow::Reject) return false;
                if (policy_ == Overflow::DropNewest) return true;
                slots_[head_] = std::move(item);  // 가장 오래된 칸에 덮어쓰고 머리를 한 칸 민다(덮은 칸이 맨 뒤가 된다)
                head_ = next(head_);
                ++stats_.pushed;
                return true;  // 가득 차 있었으니 이미 깨어 있다
            }
            was_empty = count_ == 0;
            slots_[index(count_)] = std::move(item);
            ++count_;
            ++stats_.pushed;
            if (count_ > stats_.high_water) stats_.high_water = count_;
        }
        if (was_empty) signal();
        return true;
    }

    // 하나 꺼낸다. 비어 있으면 timeout까지 기다린다. 시간이 지났거나 닫히고 비었으면 nullopt.
    std::optional<T> pop_for(std::chrono::milliseconds timeout) {
        const auto deadline = std::chrono::steady_clock::now() + timeout;
        for (;;) {
            {
                std::lock_guard<Mutex> lock(mu_);
                if (count_ > 0 || closed_) return take_locked();
                clear_signal_locked();  // 비었는데 남은 깨움이면 지운다(안 지우면 poll 이 바로 돌아와 바쁜 대기)
            }
            const auto left = std::chrono::duration_cast<std::chrono::milliseconds>(deadline - std::chrono::steady_clock::now());
            if (left.count() <= 0) return std::nullopt;
            pollfd p{efd_, POLLIN, 0};
            // 1 ms 아래로 남은 시간도 1 ms 기다린다(0 이면 바로 돌아와 바쁜 대기가 된다)
            ::poll(&p, 1, static_cast<int>(left.count()) + 1);
        }
    }

    std::optional<T> try_pop() {
        std::lock_guard<Mutex> lock(mu_);
        return take_locked();
    }

    // 최대 max개를 한 번에 꺼내 out 뒤에 붙인다. 꺼낸 수를 돌려준다(Core가 poll 깨어난 뒤 한꺼번에 처리)
    size_t drain(std::vector<T>& out, size_t max = SIZE_MAX) {
        std::lock_guard<Mutex> lock(mu_);
        size_t n = 0;
        while (count_ > 0 && n < max) {
            out.push_back(take_one_locked());
            ++n;
        }
        stats_.popped += n;
        if (count_ == 0) clear_signal_locked();  // 남은 것이 있으면 계속 깨어 있게
        return n;
    }

    // 정지: 기다리는 소비자를 깨운다. 이후 push는 실패한다
    void close() {
        {
            std::lock_guard<Mutex> lock(mu_);
            closed_ = true;
        }
        signal();
    }

    bool closed() const {
        std::lock_guard<Mutex> lock(mu_);
        return closed_;
    }

    // 비어 있지 않거나 닫혔을 때 읽기 가능해지는 fd. poll(POLLIN)에 넣는다. 꺼낼 때 자동으로 비워진다
    int wake_fd() const { return efd_; }

    Stats stats() const {
        std::lock_guard<Mutex> lock(mu_);
        Stats s = stats_;
        s.size = count_;
        return s;
    }

    size_t capacity() const { return capacity_; }

private:
    size_t next(size_t i) const { return i + 1 == capacity_ ? 0 : i + 1; }
    size_t index(size_t offset) const {
        const size_t i = head_ + offset;
        return i >= capacity_ ? i - capacity_ : i;
    }
    T take_one_locked() {
        std::optional<T>& slot = slots_[head_];
        T item = std::move(*slot);
        slot.reset();  // 옮기고 남은 껍데기를 지금 지운다(칸은 그대로 둔다)
        head_ = next(head_);
        --count_;
        return item;
    }
    std::optional<T> take_locked() {
        if (count_ == 0) {
            clear_signal_locked();
            return std::nullopt;
        }
        std::optional<T> item(take_one_locked());
        ++stats_.popped;
        if (count_ == 0) clear_signal_locked();
        return item;
    }
    void signal() {
        const uint64_t one = 1;
        [[maybe_unused]] ssize_t n = ::write(efd_, &one, sizeof one);
    }
    void clear_signal_locked() {
        if (closed_) return;  // 닫혔으면 계속 깨어 있게 둔다
        uint64_t v;
        [[maybe_unused]] ssize_t n = ::read(efd_, &v, sizeof v);
    }

    const size_t capacity_;
    const Overflow policy_;
    mutable Mutex mu_;
    std::vector<std::optional<T>> slots_;  // 고리: head_ 부터 count_ 칸
    size_t head_ = 0;
    size_t count_ = 0;
    Stats stats_;
    bool closed_ = false;
    int efd_ = -1;
};

}  // namespace worker
