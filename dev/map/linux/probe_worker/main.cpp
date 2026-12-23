// 탐침 워커(dev/map): 기본 구현만 쓰는 모듈 plain 과, 출력 단계·두 인자 생성자를 쓰는 모듈 probe.
// 지표(Module::metrics·Output::metrics)는 heartbeat 에만 실리므로 NOTIFY_SOCKET 을 주고 띄운다(linux/round10_run.sh).
// 11차: 제품 워커가 그 갈래를 쓰지 않는 공개 도구의 실패 갈래를 판에서 지나게 하는 명령(linux/round11_solo.py)
//   probe.boom        출력 단계 쓰기 함수가 던짐 → 출력 스레드 실패 → Stage::failed
//   probe.split_empty 파일 없는 분할 작업 → 조각 없이 바로 끝(plan_next → deliver)
//   probe.split_fatal 조각 처리가 worker::Fatal → 처리 단위 스레드 실패 → SplitMerge::failed
#include <memory>

#include "worker/host.hpp"
#include "worker/peer.hpp"
#include "worker/split_merge.hpp"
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
        tx_ = &host.output<int>("probe.tx", [](const int& v) {
            if (v == 42) throw worker::Fatal("dwmap probe: writer failed on purpose");  // Fatal 만 스레드를 끝낸다(그 밖은 기록만)
        });
        split_ = &host.split("probe.split");
    }
    bool handle(const std::string& cmd, const worker::Json& args, worker::Reply reply) override {
        if (cmd == "boom") {
            tx_->push(42);
        } else if (cmd == "split_empty" || cmd == "split_fatal") {
            worker::SplitJob job;
            job.id = cmd;
            if (cmd == "split_fatal") job.files = {args.value("file", std::string("/etc/hostname"))};
            job.work = [](const worker::Chunk&, std::string_view) -> std::string { throw worker::Fatal("dwmap probe: chunk fatal"); };
            job.merge = [](worker::SplitResult&&) {};
            if (!split_->submit(std::move(job))) return reply(worker::error_reply("busy", "split busy")), true;
        } else {
            return false;
        }
        reply(worker::ok_reply(worker::Json::object()));
        return true;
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
    worker::SplitMerge* split_ = nullptr;
};

}  // namespace

int main(int argc, char** argv) {
    worker::Host host("probe-worker");
    host.add<Plain>();
    host.add<Probe>();
    return host.run(argc, argv);
}
