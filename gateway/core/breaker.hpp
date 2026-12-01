// 게이트웨이 → Manager 차단기(아키텍처 기준 B12). 시스템 호출·시계를 모른다(시각은 인자로).
//
// Manager 가 떠 있는데 답을 안 하면(멈춤) 요청마다 응답 상한(2 s)을 다 기다려 HTTP 스레드가 모두 묶인다.
// 연달아 threshold 번 응답 시간 초과면 open_s 동안 열어(바로 거절), 지나면 한 건만 보내 보고(반열림) 되면 닫는다.
// 연결 거절(소켓 없음)은 바로 끝나므로 세지 않는다.
#pragma once

namespace gw {

class Breaker {
public:
    explicit Breaker(int threshold = 3, double open_s = 5.0) : threshold_(threshold), open_s_(open_s) {}

    // 보내도 되나. false 면 바로 거절(retry_in 에 남은 초)
    bool allow(double now, double* retry_in = nullptr) {
        if (state_ == State::Closed) return true;
        if (state_ == State::Open && now >= opened_at_ + open_s_) {
            state_ = State::HalfOpen;  // 한 건만 시험
            trial_ = false;
        }
        if (state_ == State::HalfOpen && !trial_) {
            trial_ = true;
            return true;
        }
        if (retry_in) *retry_in = state_ == State::Open ? opened_at_ + open_s_ - now : 0.0;
        return false;
    }
    // 결과: ok(답 받음) · timed_out(응답 시간 초과). 그 밖의 실패(연결 거절 등)는 세지 않는다
    void result(bool ok, bool timed_out, double now) {
        if (ok) {
            state_ = State::Closed;
            fails_ = 0;
            return;
        }
        if (state_ == State::HalfOpen) {  // 시험한 한 건: 시간 초과면 다시 열고, 다른 실패(소켓 없음)면 닫는다(그건 바로 끝난다)
            if (timed_out) {
                open(now);
            } else {
                state_ = State::Closed;
                fails_ = 0;
            }
            return;
        }
        if (!timed_out) return;
        if (++fails_ >= threshold_) open(now);
    }
    bool open() const { return state_ != State::Closed; }

private:
    enum class State { Closed, Open, HalfOpen };
    void open(double now) {
        state_ = State::Open;
        opened_at_ = now;
        fails_ = 0;
    }
    int threshold_;
    double open_s_;
    State state_ = State::Closed;
    int fails_ = 0;
    double opened_at_ = 0;
    bool trial_ = false;
};

}  // namespace gw
