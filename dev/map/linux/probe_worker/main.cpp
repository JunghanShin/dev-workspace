// 탐침 워커(dev/map): 기본 구현만 쓰는 모듈 plain 과, 출력 단계·두 인자 생성자를 쓰는 모듈 probe.
// 지표(Module::metrics·Output::metrics)는 heartbeat 에만 실리므로 NOTIFY_SOCKET 을 주고 띄운다(linux/round10_run.sh).
#include <memory>

#include "worker/host.hpp"
#include "worker/peer.hpp"
#include "worker/stage.hpp"

namespace {

struct Plain : worker::Module {  // name() 말고는 아무것도 덮어쓰지 않는다
    std::string name() const override { return "plain"; }
};

struct Probe : worker::Module {
    std::string name() const override { return "probe"; }
    void start(worker::Host& host) override {
        sub_ = std::make_unique<worker::Subscriber>(host.watch(), "dwmap-nobody");
        cmd_ = std::make_unique<worker::CommandClient>(host.watch(), "dwmap-nobody");
        sub_->start();
        cmd_->start();
        tx_ = &host.output<int>("probe.tx", [](const int&) {});
    }
    void on_timer(worker::TimePoint) override { tx_->push(1); }
    void stop() override {
        sub_.reset();
        cmd_.reset();
    }

private:
    std::unique_ptr<worker::Subscriber> sub_;
    std::unique_ptr<worker::CommandClient> cmd_;
    worker::Output<int>* tx_ = nullptr;
};

}  // namespace

int main(int argc, char** argv) {
    worker::Host host("probe-worker");
    host.add<Plain>();
    host.add<Probe>();
    return host.run(argc, argv);
}
