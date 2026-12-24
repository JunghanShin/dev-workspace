// libworker 단위 시험: BoundedQueue, ThreadWatch, WorkerThread(스레드 이름·우선순위), Publisher, 스트림 한 줄, Host·Module,
// 입력·출력 단계, Mutex, 기본 안전망(설정·상태), 명령 소켓(나중에 답하는 명령, 연결 시간 제한)
#include <dirent.h>
#include <fcntl.h>
#include <poll.h>
#include <sys/socket.h>
#include <sys/un.h>
#include <sys/wait.h>
#include <sys/stat.h>
#include <unistd.h>

#include <cstdlib>
#include <cstring>
#include <new>

#include <atomic>
#include <condition_variable>
#include <csignal>
#include <mutex>
#include <chrono>
#include <cstdio>
#include <functional>
#include <string>
#include <thread>
#include <vector>

#include <pthread.h>

#include "schema.hpp"
#include "input_check.hpp"
#include "command_server.hpp"
#include "worker/backoff.hpp"
#include "worker/client.hpp"
#include "worker/logline.hpp"
#include "worker/invariant.hpp"
#include "worker/fs.hpp"
#include "worker/guard.hpp"
#include "worker/inputs.hpp"
#include "worker/manager_link.hpp"
#include "worker/split_merge.hpp"
#include "worker/workspace.hpp"
#include "worker/host.hpp"
#include "worker/mutex.hpp"
#include "worker/stage.hpp"
#include "worker/stream.hpp"
#include "worker/peer.hpp"
#include "worker/publisher.hpp"
#include "worker/queue.hpp"
#include "worker/thread.hpp"

using namespace std::chrono_literals;

// 이 스레드가 한 힙 할당 수(실시간 경로 할당 0 시험 — 아키텍처 기준 R2). 모든 operator new 가 여기를 지난다
static thread_local uint64_t t_allocs = 0;
void* operator new(std::size_t n) {
    ++t_allocs;
    if (void* p = std::malloc(n ? n : 1)) return p;
    throw std::bad_alloc();
}
void* operator new[](std::size_t n) { return operator new(n); }
void operator delete(void* p) noexcept { std::free(p); }
void operator delete[](void* p) noexcept { std::free(p); }
void operator delete(void* p, std::size_t) noexcept { std::free(p); }
void operator delete[](void* p, std::size_t) noexcept { std::free(p); }
using worker::BoundedQueue;
using worker::Overflow;
using worker::ThreadWatch;
using worker::WorkerThread;

static int failures = 0;
#define CHECK(cond)                                                     \
    do {                                                                \
        if (!(cond)) {                                                  \
            std::printf("FAIL %s:%d: %s\n", __FILE__, __LINE__, #cond); \
            ++failures;                                                 \
        }                                                               \
    } while (0)

static bool readable(int fd, int timeout_ms) {
    pollfd p{fd, POLLIN, 0};
    return ::poll(&p, 1, timeout_ms) > 0 && (p.revents & POLLIN);
}

static void queue_drop_oldest() {
    BoundedQueue<int> q(3, Overflow::DropOldest);
    for (int i = 1; i <= 5; ++i) CHECK(q.push(i));
    auto s = q.stats();
    CHECK(s.size == 3);
    CHECK(s.dropped == 2);
    CHECK(s.high_water == 3);
    CHECK(q.try_pop().value() == 3);  // 1, 2는 버려짐
    CHECK(q.try_pop().value() == 4);
    CHECK(q.try_pop().value() == 5);
    CHECK(!q.try_pop());
}

static void queue_reject() {
    BoundedQueue<int> q(2, Overflow::Reject);
    CHECK(q.push(1));
    CHECK(q.push(2));
    CHECK(!q.push(3));  // 잃으면 안 되는 것: 넣지 않고 실패를 알림
    CHECK(q.stats().dropped == 1);
    CHECK(q.try_pop().value() == 1);
    CHECK(q.push(3));
}

static void queue_wake_fd() {
    BoundedQueue<int> q(8, Overflow::Reject);
    CHECK(!readable(q.wake_fd(), 0));
    q.push(7);
    q.push(8);
    CHECK(readable(q.wake_fd(), 0));  // 비어 있지 않으면 poll이 깨어남
    std::vector<int> out;
    CHECK(q.drain(out) == 2);
    CHECK(out.size() == 2 && out[0] == 7 && out[1] == 8);
    CHECK(!readable(q.wake_fd(), 0));  // 다 꺼내면 다시 조용함
    q.push(9);
    CHECK(q.try_pop().value() == 9);
    CHECK(!readable(q.wake_fd(), 0));
}

static void queue_partial_drain() {
    BoundedQueue<int> q(8, Overflow::Reject);
    for (int i = 0; i < 5; ++i) q.push(i);
    std::vector<int> out;
    CHECK(q.drain(out, 2) == 2);
    CHECK(readable(q.wake_fd(), 0));  // 남은 것이 있으면 계속 깨어 있음
    CHECK(q.drain(out) == 3);
    CHECK(!readable(q.wake_fd(), 0));
}

static void queue_close() {
    BoundedQueue<int> q(4, Overflow::Reject);
    q.push(1);
    q.close();
    CHECK(!q.push(2));
    CHECK(q.pop_for(10ms).value() == 1);  // 남은 것은 꺼낼 수 있음
    auto t0 = std::chrono::steady_clock::now();
    CHECK(!q.pop_for(1000ms));            // 닫히고 비었으면 기다리지 않음
    CHECK(std::chrono::steady_clock::now() - t0 < 200ms);
    CHECK(readable(q.wake_fd(), 0));      // 닫히면 계속 깨어 있음(소비자가 정지를 알아챔)
}

static void queue_threads() {
    // 생산자 2 + 소비자 1, 순서·개수 확인(생산자별 순서 유지)
    BoundedQueue<int> q(64, Overflow::Reject);
    constexpr int kEach = 20000;
    std::atomic<int> rejected{0};
    auto producer = [&](int base) {
        for (int i = 0; i < kEach; ++i) {
            while (!q.push(base + i)) {
                ++rejected;
                std::this_thread::yield();
            }
        }
    };
    std::thread a(producer, 0), b(producer, 1000000);
    int got = 0, last_a = -1, last_b = 999999;
    bool ordered = true;
    while (got < 2 * kEach) {
        auto v = q.pop_for(1000ms);
        if (!v) break;
        if (*v < 1000000) { ordered &= *v > last_a; last_a = *v; }
        else { ordered &= *v > last_b; last_b = *v; }
        ++got;
    }
    a.join();
    b.join();
    CHECK(got == 2 * kEach);
    CHECK(ordered);
}

static void watch_and_threads() {
    ThreadWatch watch(150ms);
    std::atomic<bool> stall{false};
    WorkerThread healthy("healthy", watch, [](WorkerThread& t) {
        while (!t.stopping()) {
            std::this_thread::sleep_for(10ms);
            t.beat();
        }
    });
    WorkerThread stuck("stuck", watch, [&](WorkerThread& t) {
        while (!t.stopping()) {
            if (!stall.load()) t.beat();
            std::this_thread::sleep_for(10ms);
        }
    });
    WorkerThread boom("boom", watch, [](WorkerThread&) { throw std::runtime_error("device gone"); });
    healthy.start();
    stuck.start();
    boom.start();
    std::this_thread::sleep_for(60ms);
    std::string stalled;
    CHECK(watch.all_alive(ThreadWatch::Clock::now(), &stalled));
    CHECK(boom.failed() && boom.error() == "device gone" && !boom.running());

    stall.store(true);  // stuck이 beat를 멈춤
    std::this_thread::sleep_for(250ms);
    stalled.clear();
    CHECK(!watch.all_alive(ThreadWatch::Clock::now(), &stalled));
    CHECK(stalled == "stuck");
    auto ages = watch.ages_ms(ThreadWatch::Clock::now());
    CHECK(ages.contains("healthy") && ages["healthy"].get<int64_t>() < 100);
    CHECK(ages.contains("stuck") && ages["stuck"].get<int64_t>() >= 150);
    CHECK(!ages.contains("boom"));  // 실패로 끝난 스레드는 멈춤 검사에서 빠짐(Core가 failed()로 판단)

    healthy.request_stop();
    healthy.join();
    stuck.request_stop();
    stuck.join();
    CHECK(watch.all_alive(ThreadWatch::Clock::now()));  // 정상 종료한 스레드는 멈춤으로 보지 않음

    // 버리기: 밖의 호출 안에서 막힌 스레드(beat 못 함) → abandon() 뒤로는 멈춤으로 보지 않고, join은 기다리지 않음
    std::atomic<bool> release{false};
    auto blocked = std::make_unique<WorkerThread>("blocked", watch, [&](WorkerThread&) {
        while (!release.load()) std::this_thread::sleep_for(5ms);  // 정지 요청도 안 보는 "끊을 수 없는 호출"
    });
    blocked->start();
    std::this_thread::sleep_for(250ms);
    CHECK(!watch.all_alive(ThreadWatch::Clock::now()));
    blocked->abandon();
    CHECK(blocked->abandoned() && watch.all_alive(ThreadWatch::Clock::now()));
    blocked->join();  // 바로 돌아옴
    release.store(true);  // 나중에 돌아온 본문은 살아 있는 객체를 만짐(버린 객체는 지우지 않는다는 약속)
    for (int i = 0; i < 100 && blocked->running(); ++i) std::this_thread::sleep_for(5ms);
    CHECK(!blocked->running());
}

static int connect_unix(const std::string& path) {
    const int fd = socket(AF_UNIX, SOCK_STREAM, 0);
    sockaddr_un a{};
    a.sun_family = AF_UNIX;
    std::strncpy(a.sun_path, path.c_str(), sizeof(a.sun_path) - 1);
    if (connect(fd, reinterpret_cast<sockaddr*>(&a), sizeof a) != 0) {
        ::close(fd);
        return -1;
    }
    return fd;
}

// 줄 하나 받기(시간 제한)
static std::string read_line(int fd, std::string& buf, int timeout_ms) {
    const auto end = std::chrono::steady_clock::now() + std::chrono::milliseconds(timeout_ms);
    for (;;) {
        const size_t nl = buf.find('\n');
        if (nl != std::string::npos) {
            std::string line = buf.substr(0, nl);
            buf.erase(0, nl + 1);
            return line;
        }
        const auto left = std::chrono::duration_cast<std::chrono::milliseconds>(end - std::chrono::steady_clock::now());
        if (left.count() <= 0 || !readable(fd, static_cast<int>(left.count()))) return "";
        char tmp[4096];
        const ssize_t n = ::recv(fd, tmp, sizeof tmp, 0);
        if (n <= 0) return "";
        buf.append(tmp, static_cast<size_t>(n));
    }
}

static bool wait_until(const std::function<bool()>& f, int timeout_ms) {
    const auto end = std::chrono::steady_clock::now() + std::chrono::milliseconds(timeout_ms);
    while (std::chrono::steady_clock::now() < end) {
        if (f()) return true;
        std::this_thread::sleep_for(5ms);
    }
    return f();
}

static void publisher_fanout_and_slow() {
    ThreadWatch watch(2000ms);
    worker::Publisher::Options opt;
    opt.max_backlog = 64 * 1024;
    worker::Publisher pub(watch, opt);
    const std::string path = "/tmp/libworker_test_pub_" + std::to_string(::getpid()) + ".sock";
    std::string err;
    CHECK(pub.open(path, &err));

    pub.publish("{\"lost\":1}");  // 구독자가 없으면 버린다
    CHECK(!pub.keyframe_requested());

    const int a = connect_unix(path);
    const int b = connect_unix(path);  // 읽지 않는 느린 구독자
    CHECK(a >= 0 && b >= 0);
    CHECK(wait_until([&] { return pub.subscribers() == 2; }, 1000));
    CHECK(pub.keyframe_requested());
    CHECK(!pub.keyframe_requested());  // 한 번만

    pub.publish("{\"n\":1}");
    pub.publish("{\"n\":2}");
    std::string buf;
    CHECK(read_line(a, buf, 1000) == "{\"n\":1}");
    CHECK(read_line(a, buf, 1000) == "{\"n\":2}");

    // b는 읽지 않는다 → 소켓 버퍼 + backlog를 넘기면 끊긴다. a는 계속 받는다
    const std::string big(1000, 'x');
    auto worst = std::chrono::steady_clock::duration::zero();  // 생산자 지연(기준 B7): 느린 구독자가 publish 를 묶지 않는다
    for (int i = 0; i < 2000; ++i) {
        const auto t0 = std::chrono::steady_clock::now();
        pub.publish("{\"pad\":\"" + big + "\"}");
        worst = std::max(worst, std::chrono::steady_clock::now() - t0);
        if (i % 50 == 0) {
            // a는 따라 읽는다
            while (readable(a, 0)) {
                char tmp[65536];
                if (::recv(a, tmp, sizeof tmp, 0) <= 0) break;
            }
            std::this_thread::sleep_for(1ms);
        }
    }
    CHECK(worst < 20ms);  // 값 표(docs/state-locks.md): publish 한 번 20 ms 안(보통 수 µs, TSan 여유)
    CHECK(wait_until([&] { return pub.dropped_subscribers() == 1; }, 2000));
    CHECK(wait_until([&] { return pub.subscribers() == 1; }, 1000));

    ::close(a);
    CHECK(wait_until([&] { return pub.subscribers() == 0; }, 1000));
    ::close(b);
    pub.close();
    CHECK(::access(path.c_str(), F_OK) != 0);  // 닫으면 소켓 파일 정리
}


// ---- 호스트·모듈 ----------------------------------------------------------------------------

namespace {
struct Echo : worker::Module {
    std::string n;
    int calls = 0;
    explicit Echo(std::string name) : n(std::move(name)) {}
    std::string name() const override { return n; }
    bool handle(const std::string& cmd, const worker::Json& args, worker::Reply reply) override {
        if (cmd != "echo") return false;
        ++calls;
        reply(worker::ok_reply({{"module", n}, {"args", args}}));
        return true;
    }
    worker::Json status() const override { return {{"calls", calls}}; }
    void metrics(worker::Metrics& m) const override { m.set("calls", calls); m.set(n + "_link", 1); m.set("fps", 29.96, 1); }
};
}  // namespace

// 응답을 바로 안 주는 모듈(장치 일이 끝날 때 답함)
struct Later : worker::Module {
    int calls = 0;
    worker::Reply held;
    std::string name() const override { return "slow"; }
    bool handle(const std::string& cmd, const worker::Json&, worker::Reply reply) override {
        if (cmd != "format") return false;
        ++calls;
        held = std::move(reply);
        return true;
    }
    worker::Json status() const override { return {{"calls", calls}}; }
};

// 같은 요청 한 번만(request_id, 기준 I5): 다시 보내도 모듈은 한 번만 불린다
static void host_request_once() {
    worker::Host host("test");
    auto& a = host.add<Echo>("alpha");
    auto& slow = host.add<Later>();
    worker::Json r;
    auto call = [&](const std::string& line) { r = nullptr; host.dispatch(line, [&r](const worker::Json& j) { r = j; }); return r; };
    CHECK(call(R"({"cmd":"alpha.echo","request_id":"r1","args":{"x":1}})")["ok"] == true);
    auto again = call(R"({"cmd":"alpha.echo","request_id":"r1","args":{"x":1}})");
    CHECK(again["ok"] == true && again["replayed"] == true && again["data"]["args"]["x"] == 1);
    CHECK(a.calls == 1);
    CHECK(call(R"({"cmd":"alpha.echo","request_id":"r2"})")["ok"] == true && a.calls == 2);   // 다른 id 는 새 요청
    CHECK(call(R"({"cmd":"alpha.echo"})")["ok"] == true && a.calls == 3);                     // id 없으면 예전대로
    CHECK(call(R"({"cmd":"slow.format","request_id":"r1"})")["error"]["code"] == "conflict"); // 같은 id 다른 명령
    CHECK(call(R"({"cmd":"alpha.echo","request_id":""})")["error"]["code"] == "bad_request");
    // 아직 도는 중: 두 번째는 in_progress, 모듈은 한 번. 끝난 뒤에는 기억한 응답
    CHECK(call(R"({"cmd":"slow.format","request_id":"f1"})").is_null());
    CHECK(call(R"({"cmd":"slow.format","request_id":"f1"})")["error"]["code"] == "in_progress");
    CHECK(slow.calls == 1);
    slow.held(worker::ok_reply({{"formatted", true}}));
    auto done = call(R"({"cmd":"slow.format","request_id":"f1"})");
    CHECK(done["ok"] == true && done["replayed"] == true && done["data"]["formatted"] == true && slow.calls == 1);
}

static void host_dispatch() {
    worker::Host host("test");
    auto& a = host.add<Echo>("alpha");
    host.add<Echo>("beta");
    host.alias("old_echo", "beta.echo");
    worker::Json r;
    auto call = [&](const std::string& line) { host.dispatch(line, [&r](const worker::Json& j) { r = j; }); return r; };
    CHECK(call(R"({"cmd":"alpha.echo","args":{"x":1}})")["data"]["module"] == "alpha");
    CHECK(call(R"({"cmd":"old_echo"})")["data"]["module"] == "beta");
    CHECK(call(R"({"cmd":"echo"})")["ok"] == false);            // 모듈이 둘이면 앞부분이 있어야 함
    CHECK(call(R"({"cmd":"alpha.nope"})")["error"]["code"] == "bad_request");
    CHECK(call(R"({"cmd":"gamma.echo"})")["ok"] == false);
    CHECK(call("not json")["ok"] == false);
    const auto st = call(R"({"cmd":"get_status"})");
    CHECK(st["ok"] == true && st["data"]["alpha"]["calls"] == 1 && st["data"]["beta"]["calls"] == 1);
    CHECK(a.calls == 1);
    // 지표: 모듈 이름을 앞에 붙이고, 이미 붙어 있으면 그대로
    const std::string m = host.metrics();
    CHECK(m.find("alpha_calls=1") != std::string::npos);
    CHECK(m.find("alpha_link=1") != std::string::npos && m.find("alpha_alpha_link") == std::string::npos);
    CHECK(m.find("beta_fps=30.0") != std::string::npos);

    worker::Host one("test1");
    one.add<Echo>("solo");
    one.dispatch(R"({"cmd":"echo"})", [&r](const worker::Json& j) { r = j; });
    CHECK(r["data"]["module"] == "solo");  // 모듈이 하나면 앞부분 없이
    CHECK(worker::call_module(a, "echo")["ok"] == true);
    // 모듈은 붙은 호스트를 안다(configure에서 워커 id 등)
    struct Peek : Echo {
        Peek() : Echo("peek") {}
        worker::Host* h() const { return host(); }
    };
    auto& pk = host.add<Peek>();
    CHECK(pk.h() == &host);
    CHECK(Peek().h() == nullptr);  // 호스트 없이 만든 모듈
    CHECK(worker::default_socket("w", "frames").find("w") != std::string::npos);
}

static void host_legacy_config() {
    struct Cfg : worker::Module {
        worker::Json got;
        std::string name() const override { return "fc"; }
        void configure(const worker::Json& c) override { got = c; }
    };
    char tmpl[] = "/tmp/hostcfgXXXXXX";
    const std::string dir = mkdtemp(tmpl);
    const std::string path = dir + "/w.json";
    std::FILE* f = std::fopen(path.c_str(), "w");
    std::fputs(R"({"id":"t","config":{"listen":"a:1","fc":{"sysid":2,"listen":"b:2"},"watchdog_sec":5}})", f);
    std::fclose(f);
    worker::Host host("test");
    auto& m = host.add<Cfg>();
    host.legacy_keys("fc", {"listen", "sysid"});
    std::string err;
    CHECK(host.configure_file(path, &err));
    CHECK(m.got["listen"] == "b:2" && m.got["sysid"] == 2);  // 칸에 있는 값이 이김, 맨 위 listen은 옮겨져 사라짐
    CHECK(host.watchdog_sec() == 5);
    worker::Host strict("test");
    strict.add<Cfg>();
    CHECK(!strict.configure_file(path, &err) && err.find("listen") != std::string::npos);  // 예전 키 등록 없으면 오류
    std::remove(path.c_str());
    ::rmdir(dir.c_str());
}

// 가짜 장치 모드(설정 맨 위 "sim"): 읽기, @EXEC_DIR@ 바꾸기, 상태 표시, 잘못된 형식은 설정 오류
static void host_sim_config() {
    char tmpl[] = "/tmp/hostsimXXXXXX";
    const std::string dir = mkdtemp(tmpl);
    auto write = [&](const char* text) {
        const std::string path = dir + "/w.json";
        std::FILE* f = std::fopen(path.c_str(), "w");
        std::fputs(text, f);
        std::fclose(f);
        return path;
    };
    std::string err;
    worker::Host plain("test");
    CHECK(plain.configure_file(write(R"({"id":"t","config":{}})"), &err) && !plain.sim());
    CHECK(!plain.status().contains("sim"));
    worker::Host host("test");
    CHECK(host.configure_file(write(R"({"id":"t","config":{"sim":{"cmd":"@EXEC_DIR@/fake-dev --port 1"}}})"), &err));
    CHECK(host.sim());
    const worker::Json s = host.status();
    CHECK(s.contains("sim") && s["sim"]["cmd"].size() == 3);
    CHECK(s["sim"]["cmd"][0] == worker::exec_dir() + "/fake-dev" && s["sim"]["cmd"][2] == "1");
    CHECK(worker::expand_exec_dir("a@EXEC_DIR@b") == "a" + worker::exec_dir() + "b");
    worker::Host bymark("test");
    CHECK(bymark.configure_file(write(R"({"id":"t","config":{"sim":{}}})"), &err) && bymark.sim());  // 설정으로만 가짜 장치
    worker::Host bad("test");
    CHECK(!bad.configure_file(write(R"({"id":"t","config":{"sim":{"cmd":5}}})"), &err));
    CHECK(!bad.configure_file(write(R"({"id":"t","config":{"sim":{"x":1}}})"), &err));
    std::remove((dir + "/w.json").c_str());
    ::rmdir(dir.c_str());
}

static void thread_names() {
    ThreadWatch watch(1000ms);
    std::string seen;
    WorkerThread t("mod.role-long-name", watch, [&](WorkerThread& self) {
        char buf[32] = {};
        pthread_getname_np(pthread_self(), buf, sizeof buf);
        seen = buf;
        while (!self.stopping()) { self.beat(); std::this_thread::sleep_for(5ms); }
    });
    t.start();
    std::this_thread::sleep_for(30ms);
    t.request_stop();
    t.join();
    CHECK(seen == "mod.role-long-n");  // 운영체제 한도 15자
}
// 워커 간: 상대 발행을 구독(끊기면 down, 다시 붙음), 없는 상대에게 비동기 명령은 connect 오류로 응답
static void peer_subscriber_and_command() {
    ThreadWatch watch(2000ms);
    const std::string path = "/tmp/libworker_test_peer_" + std::to_string(::getpid()) + ".sock";
    worker::Subscriber::Options so;
    so.socket = path;
    so.retry_sec = 0.2;
    so.thread_name = "t.sub";
    worker::Subscriber sub(watch, "peer", so);
    sub.start();
    CHECK(!sub.connected());  // 상대가 아직 없다: 기다린다
    {
        worker::Publisher pub(watch);
        std::string err;
        CHECK(pub.open(path, &err));
        CHECK(wait_until([&] { return sub.connected() && pub.subscribers() == 1; }, 3000));
        pub.publish("{\"seq\":1,\"kf\":true,\"topics\":{\"a\":{\"v\":1}},\"events\":[]}");
        std::optional<worker::Subscriber::Update> u;
        CHECK(wait_until([&] { u = sub.next(); return u.has_value(); }, 2000));
        CHECK(u && u->kf && u->topics["a"]["v"] == 1);
        pub.close();
    }
    CHECK(wait_until([&] { return !sub.connected(); }, 3000));
    std::optional<worker::Subscriber::Update> d;
    CHECK(wait_until([&] { d = sub.next(); return d && d->down; }, 2000));
    sub.stop();

    worker::CommandClient::Options co;
    co.socket = path + ".none";
    co.thread_name = "t.cmd";
    worker::CommandClient cmd(watch, "peer", co);
    cmd.start();
    const uint64_t id = cmd.send("x.ping");
    CHECK(id == 1);
    std::optional<worker::CommandClient::Reply> r;
    CHECK(wait_until([&] { r = cmd.next(); return r.has_value(); }, 3000));
    CHECK(r && r->id == 1 && r->response["error"]["code"] == "connect" && !cmd.reachable());
    cmd.stop();
}


static void queue_drop_newest() {
    BoundedQueue<int> q(2, Overflow::DropNewest);
    CHECK(q.push(1) && q.push(2));
    CHECK(q.push(3));  // 넣은 쪽은 성공으로 보고 새것만 버림
    CHECK(q.try_pop() == 1 && q.try_pop() == 2 && !q.try_pop());
    CHECK(q.stats().dropped == 1);
}

// 등록과 beat가 동시에 일어나도 안전(스레드를 실행 중에 더 만드는 워커). TSan 빌드에서 경합이 없어야 한다
static void watch_dynamic_registration() {
    ThreadWatch watch(1000ms);
    std::vector<std::unique_ptr<WorkerThread>> ts;
    for (int i = 0; i < 20; ++i) {
        ts.push_back(std::make_unique<WorkerThread>("t" + std::to_string(i), watch, [](WorkerThread& t) {
            while (!t.stopping()) {
                t.beat();
                std::this_thread::sleep_for(1ms);
            }
        }));
        ts.back()->start();
    }
    CHECK(watch.all_alive(ThreadWatch::Clock::now()));
    // 할 일을 다 하고 끝난 스레드는 멈춤으로 보지 않는다
    WorkerThread once("once", watch, [](WorkerThread&) {});
    once.start();
    once.join();
    std::this_thread::sleep_for(20ms);
    CHECK(!watch.ages_ms(ThreadWatch::Clock::now()).contains("once"));
    for (auto& t : ts) t->request_stop();
    ts.clear();
}

// 기준 R3: 스레드 우선순위·CPU 는 기동 때 적용하고 상태에 요청(requested)·실제(applied 또는 error)가 함께 보인다 — 실제 CPU 는 sched_getcpu 로 본다.
// 스레드까지만: 설정에서 읽는 것은 아래 stage_options_parse, 프로세스 단위(Manager 가 띄울 때의 nice·CPU)의 실제 적용은 여기서 안 본다
static void thread_options() {
    ThreadWatch watch(1000ms);
    worker::ThreadOptions o;
    o.nice = 5;          // 올리는 것(낮은 우선순위)은 권한 없이 됨
    o.cpus = {0};
    std::atomic<int> got_cpu{-1};
    WorkerThread t("opt", watch, [&](WorkerThread& th) {
        got_cpu.store(sched_getcpu());
        while (!th.stopping()) std::this_thread::sleep_for(5ms);
    });
    t.set_options(o);
    t.start();
    CHECK(wait_until([&] { return got_cpu.load() >= 0; }, 2000));
    std::this_thread::sleep_for(20ms);
    auto info = t.info();
    CHECK(info["requested"]["nice"] == 5 && info["requested"]["cpu"][0] == 0);
    CHECK(info["applied"] == true && got_cpu.load() == 0);
    t.request_stop();
    t.join();
    // 실시간: 권한이 없으면(보통 계정) 적용 실패로 보고하고 스레드는 계속 돈다
    worker::ThreadOptions rt;
    rt.priority = "realtime";
    rt.rt_priority = 10;
    std::atomic<bool> ran{false};
    WorkerThread r("rt", watch, [&](WorkerThread& th) {
        ran.store(true);
        while (!th.stopping()) std::this_thread::sleep_for(5ms);
    });
    r.set_options(rt);
    r.start();
    CHECK(wait_until([&] { return ran.load(); }, 2000));
    std::this_thread::sleep_for(20ms);
    auto ri = r.info();
    CHECK(ri["requested"]["priority"] == "realtime" && !r.failed());
    CHECK(ri["applied"] == true || ri.contains("error"));
    r.request_stop();
    r.join();
}

static void mutex_pi() {
    worker::Mutex m;
    int counter = 0;
    std::vector<std::thread> ts;
    for (int i = 0; i < 4; ++i)
        ts.emplace_back([&] {
            for (int k = 0; k < 1000; ++k) {
                std::lock_guard<worker::Mutex> lock(m);
                ++counter;
            }
        });
    for (auto& t : ts) t.join();
    CHECK(counter == 4000);
    CHECK(m.try_lock());
    m.unlock();
}

static void stage_options_parse() {
    worker::StageOptions base;
    auto o = worker::parse_stage_options(worker::Json::parse(R"({"queue":8,"overflow":"reject","wait_ms":20,"priority":"realtime","rt_priority":40,"cpu":[1,2]})"),
                                         "m.rx", base);
    CHECK(o.queue == 8 && o.overflow == Overflow::Reject && o.wait_ms == 20 && o.thread.priority == "realtime" &&
          o.thread.rt_priority == 40 && o.thread.cpus.size() == 2);
    bool threw = false;
    try {
        worker::parse_stage_options(worker::Json::parse(R"({"overflow":"sometimes"})"), "m.rx", base);
    } catch (const worker::ConfigError&) {
        threw = true;
    }
    CHECK(threw);
    threw = false;
    try {
        worker::parse_stage_options(worker::Json::parse(R"({"queue_size":8})"), "m.rx", base);
    } catch (const worker::ConfigError&) {
        threw = true;
    }
    CHECK(threw);
}

static void input_stage() {
    ThreadWatch watch(1000ms);
    worker::StageOptions o;
    o.queue = 4;
    o.wait_ms = 10;
    std::atomic<int> produced{0};
    std::atomic<bool> burst{false};
    int handled = 0, bad_seen = 0;
    worker::Input<int> in("m.rx", o, watch,
        [&](worker::Input<int>::Context& ctx) {
            if (burst.exchange(false))
                for (int i = 0; i < 10; ++i) ctx.push(100 + i);  // 큐 4개: 오래된 것 버림
            const int n = produced.load();
            if (n < 5) {
                ctx.push(n);
                produced.store(n + 1);
            }
            if (n == 5) {
                produced.store(6);
                throw std::runtime_error("device glitch");  // 세고 계속
            }
            std::this_thread::sleep_for(std::chrono::milliseconds(ctx.wait_ms()));
        },
        [&](int& v) {
            if (v == 3) {
                ++bad_seen;
                throw std::runtime_error("bad item");  // 그 항목만 버림
            }
            ++handled;
        });
    CHECK(wait_until([&] { in.process(worker::Stage::Clock::now() + 50ms); return handled == 4 && bad_seen == 1; }, 3000));
    CHECK(wait_until([&] { return in.status()["errors"].get<uint64_t>() >= 2; }, 2000));  // read 1 + handle 1
    burst.store(true);
    CHECK(wait_until([&] { return in.status()["dropped"].get<uint64_t>() >= 6; }, 2000));
    const std::string m = in.metrics();
    CHECK(m.find("m_rx_q=") != std::string::npos && m.find("m_rx_drops=") != std::string::npos &&
          m.find("m_rx_lag_ms=") != std::string::npos && m.find("m_rx_errors=") != std::string::npos);
    CHECK(watch.all_alive(ThreadWatch::Clock::now()));
    in.stop();
    std::string why;
    CHECK(!in.failed(&why));
    // 주입된 멈춤: beat가 끊겨 멈춤으로 보이고, 풀리면 다시 살아남
    ThreadWatch fast(100ms);
    worker::Input<int> p("m.p", o, fast, [](worker::Input<int>::Context& ctx) { std::this_thread::sleep_for(std::chrono::milliseconds(ctx.wait_ms())); },
                         [](int&) {});
    p.fault_pause(400);
    CHECK(wait_until([&] { return !fast.all_alive(ThreadWatch::Clock::now()); }, 1000));
    CHECK(wait_until([&] { return fast.all_alive(ThreadWatch::Clock::now()); }, 2000));
    p.stop();
}

static void input_budget() {
    ThreadWatch watch(1000ms);
    worker::StageOptions o;
    o.queue = 1000;
    std::atomic<bool> done{false};
    worker::Input<int> in("m.in", o, watch,
        [&](worker::Input<int>::Context& ctx) {
            if (!done.exchange(true))
                for (int i = 0; i < 200; ++i) ctx.push(i);
            std::this_thread::sleep_for(5ms);
        },
        [&](int&) { std::this_thread::sleep_for(1ms); });  // 항목마다 1 ms
    CHECK(wait_until([&] { return in.status()["size"].get<size_t>() == 200; }, 2000));
    const auto t0 = worker::Stage::Clock::now();
    const bool more = in.process(t0 + 20ms);  // 예산 20 ms
    const auto spent = worker::Stage::Clock::now() - t0;
    CHECK(more && spent < 60ms);  // 예산에서 멈추고 남은 것을 알림
    in.stop();
}

static void output_stage() {
    ThreadWatch watch(1000ms);
    std::vector<int> written;
    std::mutex wm;
    std::atomic<bool> block{false};
    worker::Output<int> out("m.tx", worker::Host::output_defaults(), watch, [&](const int& v) {
        while (block.load()) std::this_thread::sleep_for(1ms);
        if (v == 7) throw std::runtime_error("write failed");  // 세고 계속
        std::lock_guard<std::mutex> lock(wm);
        written.push_back(v);
    });
    for (int i = 0; i < 10; ++i) CHECK(out.push(i));
    CHECK(wait_until([&] { std::lock_guard<std::mutex> lock(wm); return written.size() == 9; }, 2000));
    CHECK(out.status()["errors"] == 1 && out.status()["overflow"] == "reject");
    block.store(true);
    std::this_thread::sleep_for(20ms);
    int accepted = 0;
    for (int i = 0; i < 400; ++i) accepted += out.push(i) ? 1 : 0;
    CHECK(accepted <= 257 && out.status()["dropped"].get<uint64_t>() > 0);  // 출력 기본 256, 가득 차면 거절
    block.store(false);
    out.stop();
}

static void host_stage_config_and_runtime() {
    struct Cfg : worker::Module {
        std::string name() const override { return "m"; }
    };
    char tmpl[] = "/tmp/hoststageXXXXXX";
    const std::string dir = mkdtemp(tmpl);
    const std::string path = dir + "/w.json";
    auto write = [&](const char* txt) {
        std::FILE* f = std::fopen(path.c_str(), "w");
        std::fputs(txt, f);
        std::fclose(f);
    };
    std::string err;
    write(R"({"id":"t","config":{"stages":{"m.rx":{"queue":8,"priority":"realtime"}},"loop_budget_ms":20}})");
    worker::Host ok("test");
    ok.add<Cfg>();
    CHECK(ok.configure_file(path, &err));
    write(R"({"id":"t","config":{"stages":{"m.rx":{"overflow":"never"}}}})");
    worker::Host bad("test");
    bad.add<Cfg>();
    CHECK(!bad.configure_file(path, &err) && err.find("overflow") != std::string::npos);
    write(R"({"id":"t","config":{"loop_budget_ms":0}})");
    worker::Host bad2("test");
    bad2.add<Cfg>();
    CHECK(!bad2.configure_file(path, &err) && err.find("loop_budget_ms") != std::string::npos);
    // 상태에 runtime(루프·안전망), 장애 주입 명령은 꺼져 있으면 모르는 명령
    worker::Json r;
    ok.dispatch(R"({"cmd":"get_status"})", [&r](const worker::Json& j) { r = j; });
    CHECK(r["data"]["runtime"]["loop"]["budget_ms"] == 20 && r["data"]["runtime"]["errors"] == 0);
    ok.dispatch(R"({"cmd":"__fault","args":{"kind":"throw"}})", [&r](const worker::Json& j) { r = j; });
    CHECK(r["ok"] == false);
    std::remove(path.c_str());
    ::rmdir(dir.c_str());
}

// 명령 처리 중 예외: 그 명령에 오류로 응답하고, 셈(워커는 계속)
static void host_handle_exception() {
    struct Thrower : worker::Module {
        std::string name() const override { return "x"; }
        bool handle(const std::string& cmd, const worker::Json&, worker::Reply reply) override {
            if (cmd == "boom") throw std::runtime_error("oops");
            reply(worker::ok_reply());
            return true;
        }
    };
    worker::Host host("test");
    host.add<Thrower>();
    worker::Json r;
    host.dispatch(R"({"cmd":"boom"})", [&r](const worker::Json& j) { r = j; });
    CHECK(r["error"]["code"] == "internal");
    host.dispatch(R"({"cmd":"ok"})", [&r](const worker::Json& j) { r = j; });
    CHECK(r["ok"] == true);
    host.dispatch(R"({"cmd":"get_status"})", [&r](const worker::Json& j) { r = j; });
    CHECK(r["data"]["runtime"]["errors"] == 1 && r["data"]["runtime"]["warnings"].size() == 1);
}

// 명령 소켓: 요청을 받은 연결은 2 s가 지나도 끊지 않고 응답을 기다린다(0.9.1). 요청 없는 연결은 2 s에 끊고,
// 받은 뒤 60 s 안에 응답이 없으면 internal 오류로 답한다. 시각은 on_timer에 넘기는 값으로 흉내 낸다(기다리지 않음)
static void command_server_timeouts() {
    const std::string path = "/tmp/test_cmdsrv_" + std::to_string(getpid()) + ".sock";
    std::vector<int> got;  // 요청을 받은 연결(답하지 않고 둔다)
    worker::CommandServer srv([&](int conn, const std::string&) { got.push_back(conn); });
    std::string err;
    CHECK(srv.open(path, &err));
    auto connect_client = [&]() {
        const int fd = ::socket(AF_UNIX, SOCK_STREAM, 0);
        sockaddr_un a{};
        a.sun_family = AF_UNIX;
        std::strncpy(a.sun_path, path.c_str(), sizeof(a.sun_path) - 1);
        CHECK(::connect(fd, reinterpret_cast<sockaddr*>(&a), sizeof a) == 0);
        return fd;
    };
    auto pump = [&]() {  // 서버 쪽 poll 한 바퀴씩 몇 번(accept, 읽기)
        for (int i = 0; i < 5; ++i) {
            std::vector<pollfd> fds;
            srv.add_pollfds(fds);
            ::poll(fds.data(), fds.size(), 20);
            srv.on_poll(fds);
        }
    };
    auto read_line = [](int fd) {
        std::string out;
        char b[512];
        while (readable(fd, 200)) {
            const ssize_t n = ::recv(fd, b, sizeof b, 0);
            if (n <= 0) break;
            out.append(b, static_cast<size_t>(n));
        }
        return out;
    };
    const auto t0 = worker::CommandServer::Clock::now();

    // 1) 요청을 받은 연결: 3 s 뒤에도 살아 있고, 나중에 보낸 응답이 도착한다
    const int a = connect_client();
    CHECK(::send(a, "{\"cmd\":\"slow\"}\n", 15, 0) == 15);
    pump();
    CHECK(got.size() == 1);
    srv.on_timer(t0 + 3s);
    if (!got.empty()) srv.reply(got[0], R"({"ok":true,"data":{"late":true}})");
    CHECK(read_line(a).find("\"late\":true") != std::string::npos);
    ::close(a);

    // 2) 요청 없이 머무는 연결: 2 s 넘으면 끊김(받는 쪽은 아무것도 못 받고 닫힘)
    const int b = connect_client();
    pump();
    srv.on_timer(t0 + 3s);
    CHECK(read_line(b).empty());
    char c1;
    CHECK(::recv(b, &c1, 1, MSG_DONTWAIT) == 0);  // 닫힘
    ::close(b);

    // 3) 요청을 받았는데 모듈이 끝내 답하지 않음: 60 s 넘으면 internal 오류로 답하고 닫음
    const int c = connect_client();
    CHECK(::send(c, "{\"cmd\":\"lost\"}\n", 15, 0) == 15);
    pump();
    CHECK(got.size() == 2);
    srv.on_timer(worker::CommandServer::Clock::now() + 30s);  // 아직
    CHECK(!readable(c, 50));
    srv.on_timer(worker::CommandServer::Clock::now() + 61s);
    CHECK(read_line(c).find("\"internal\"") != std::string::npos);
    if (got.size() == 2) srv.reply(got[1], R"({"ok":true})");  // 이미 닫힌 연결: 아무 일도 없음
    ::close(c);
    srv.close();
}

// ---- 명령하는 곳 검사(워크스페이스 docs/command-path.md 5장 ②) ----

static void write_text(const std::string& path, const std::string& text) {
    const std::string tmp = path + ".tmp";
    FILE* f = std::fopen(tmp.c_str(), "w");
    std::fputs(text.c_str(), f);
    std::fclose(f);
    std::rename(tmp.c_str(), path.c_str());  // 새 파일: 바뀐 시각이 달라져 다시 읽힘
}

static std::string read_all(const std::string& path) {
    std::string out;
    if (FILE* f = std::fopen(path.c_str(), "r")) {
        char buf[256];
        size_t n;
        while ((n = std::fread(buf, 1, sizeof buf, f)) > 0) out.append(buf, n);
        std::fclose(f);
    }
    return out;
}

// 원자 쓰기(A7·D4): 내용·권한, 임시 파일이 남지 않음, 덮어쓰기, 없는 폴더는 이유와 함께 실패
static void atomic_write_file() {
    char dir[] = "/tmp/lw-fs-XXXXXX";
    CHECK(mkdtemp(dir) != nullptr);
    const std::string path = std::string(dir) + "/a.json";
    std::string err;
    CHECK(worker::write_file_atomic(path, "{\"v\": 1}", 0640, &err));
    CHECK(read_all(path) == "{\"v\": 1}");
    struct stat st {};
    CHECK(::stat(path.c_str(), &st) == 0 && (st.st_mode & 0777) == 0640);
    CHECK(worker::write_file_atomic(path, "second", 0600, &err) && read_all(path) == "second");
    int entries = 0;
    if (DIR* d = opendir(dir)) {
        while (dirent* e = readdir(d))
            if (std::strcmp(e->d_name, ".") != 0 && std::strcmp(e->d_name, "..") != 0) ++entries;
        closedir(d);
    }
    CHECK(entries == 1);  // a.json 하나(.a.json.tmp.<pid> 없음)
    CHECK(!worker::write_file_atomic(std::string(dir) + "/no/such/b.json", "x", 0600, &err) && !err.empty());
    std::remove(path.c_str());
    rmdir(dir);
}

// 다시 붙는 간격(B12): 두 배씩 상한까지, 지터 ±20 %, reset 이면 처음으로
static void backoff_grows_with_jitter() {
    worker::Backoff b(1.0, 5.0);
    const double want[] = {1, 2, 4, 5, 5};
    for (double w : want) {
        const double d = b.next();
        CHECK(d >= w * 0.8 - 1e-9 && d <= w * 1.2 + 1e-9);
    }
    b.reset();
    CHECK(b.current() == 1.0);
    bool differs = false;  // 지터: 같은 간격이라도 값이 다르다
    worker::Backoff c(1.0, 1.0);
    const double first = c.next();
    for (int i = 0; i < 20; ++i) differs |= c.next() != first;
    CHECK(differs);
}

// 바깥 의존 흉내(기준 Q7): 명령 상대가 없음·깨진 응답·끊김·일부 응답 뒤 매달림·느림일 때 send_command 는 상한 안에 오류로 돌아온다
static void client_dependency_faults() {
    const std::string path = "/tmp/test_faults_" + std::to_string(getpid()) + ".sock";
    std::remove(path.c_str());
    auto t0 = std::chrono::steady_clock::now();
    auto elapsed_ms = [&] { return std::chrono::duration_cast<std::chrono::milliseconds>(std::chrono::steady_clock::now() - t0).count(); };
    // 없음: 소켓 파일이 없다
    auto r = worker::send_command(path, "x.get", nlohmann::json::object(), 300ms);
    CHECK(!r.value("ok", true) && r["error"]["code"] == "connect");
    const int lfd = ::socket(AF_UNIX, SOCK_STREAM, 0);
    sockaddr_un a{};
    a.sun_family = AF_UNIX;
    std::strncpy(a.sun_path, path.c_str(), sizeof(a.sun_path) - 1);
    CHECK(::bind(lfd, reinterpret_cast<sockaddr*>(&a), sizeof a) == 0 && ::listen(lfd, 8) == 0);
    std::atomic<int> mode{0};  // 0 깨진 줄, 1 끊김, 2 일부 뒤 매달림, 3 느림
    std::atomic<bool> stop{false};
    std::thread srv([&] {
        while (!stop) {
            pollfd p{lfd, POLLIN, 0};
            if (::poll(&p, 1, 50) <= 0) continue;
            const int c = ::accept(lfd, nullptr, nullptr);
            if (c < 0) continue;
            char buf[512];
            (void)!::read(c, buf, sizeof buf);
            switch (mode.load()) {
                case 0: (void)!::write(c, "not json\n", 9); break;
                case 1: break;
                case 2: (void)!::write(c, "{\"ok\": tr", 9); std::this_thread::sleep_for(800ms); break;
                case 3: std::this_thread::sleep_for(800ms); (void)!::write(c, "{\"ok\": true}\n", 13); break;
            }
            ::close(c);
        }
    });
    mode = 0;
    r = worker::send_command(path, "x.get", nlohmann::json::object(), 300ms);
    CHECK(!r.value("ok", true) && r["error"]["code"] == "bad_reply");
    mode = 1;
    r = worker::send_command(path, "x.get", nlohmann::json::object(), 300ms);
    CHECK(!r.value("ok", true));
    for (int m : {2, 3}) {
        mode = m;
        t0 = std::chrono::steady_clock::now();
        r = worker::send_command(path, "x.get", nlohmann::json::object(), 300ms);
        CHECK(!r.value("ok", true) && r["error"]["code"] == "timeout");
        CHECK(elapsed_ms() < 700);  // 일부 온 줄·느린 상대를 상한 넘게 기다리지 않는다
    }
    stop = true;
    srv.join();
    ::close(lfd);
    std::remove(path.c_str());
}

// 로그 한 줄(기준 O1): 초당 200줄 예산 — 넘친 것은 버리고 다음 줄 앞에 버린 수, JSON 글 이스케이프
// 불변식이 깨지면(기준 C13) CRITICAL 한 줄과 종료 코드 70 — 관리자가 다시 띄운다
static void invariant_exits_70() {
    char path[] = "/tmp/lw-inv-XXXXXX";
    const int fd = mkstemp(path);
    CHECK(fd >= 0);
    const pid_t pid = fork();
    if (pid == 0) {
        dup2(fd, 2);
        worker::invariant_broken("t", "two owners of one thing");
    }
    int st = 0;
    waitpid(pid, &st, 0);
    CHECK(WIFEXITED(st) && WEXITSTATUS(st) == worker::kExitInvariant);
    const std::string text = read_all(path);
    CHECK(text.find("CRITICAL t: invariant broken: two owners of one thing") != std::string::npos);
    close(fd);
    std::remove(path);
}

static void log_budget_and_escape() {
    CHECK(worker::log_json_escape("a\"b\\c\nd\x01") == "a\\\"b\\\\c\\nd\\u0001");
    char path[] = "/tmp/lw-log-XXXXXX";
    const int fd = mkstemp(path);
    CHECK(fd >= 0);
    const int saved = dup(2);
    dup2(fd, 2);
    // 초 경계에 걸리지 않게 새 초가 막 시작될 때
    timeval tv{};
    gettimeofday(&tv, nullptr);
    std::this_thread::sleep_for(std::chrono::microseconds(1000000 - tv.tv_usec + 20000));
    for (int i = 0; i < 250; ++i) worker::write_log_line("t", "INFO", "flood");
    std::this_thread::sleep_for(1100ms);
    worker::write_log_line("t", "INFO", "after");
    fflush(stderr);
    dup2(saved, 2);
    close(saved);
    const std::string text = read_all(path);
    size_t flood = 0, pos = 0;
    while ((pos = text.find("flood", pos)) != std::string::npos) { ++flood; pos += 5; }
    CHECK(flood == static_cast<size_t>(worker::kLogBudget));
    CHECK(text.find("log budget: dropped 50 lines") != std::string::npos);
    CHECK(text.find("after") != std::string::npos);
    close(fd);
    std::remove(path);
}

// 마감(R1): deadline_ms 를 정한 단계는 들어와서 처리될 때까지 늦은 항목을 센다(<단계>_misses, status misses)
static void stage_deadline_misses() {
    ThreadWatch watch(1000ms);
    worker::StageOptions o;
    o.queue = 64;
    o.wait_ms = 5;
    o.deadline_ms = 20;
    std::atomic<int> n{0};
    worker::Input<int> in("m.dl", o, watch, [&](worker::Input<int>::Context& ctx) {
        if (n.load() < 5) ctx.push(n++);
        std::this_thread::sleep_for(5ms);
    }, [](int&) {});
    CHECK(wait_until([&] { return n.load() >= 5; }, 2000));
    std::this_thread::sleep_for(60ms);              // 처리를 늦춘다: 다섯 다 마감(20 ms) 넘김
    in.process(worker::Stage::Clock::now() + 50ms);
    const std::string m = in.metrics();
    CHECK(m.find("m_dl_misses=5") != std::string::npos);
    CHECK(in.status()["misses"] == 5 && in.status()["deadline_ms"] == 20);
    in.stop();
    bool threw = false;
    try {
        worker::parse_stage_options(nlohmann::json{{"deadline_ms", -1}}, "x", worker::StageOptions{});
    } catch (const std::exception&) {
        threw = true;
    }
    CHECK(threw);
}

static void guard_table() {
    char dir[] = "/tmp/lw-guard-XXXXXX";
    CHECK(mkdtemp(dir) != nullptr);
    const std::string path = std::string(dir) + "/peers.json";
    const int me = static_cast<int>(getpid());
    const int pg = static_cast<int>(getpgid(0));
    // 단독 실행: 보지 않음
    {
        worker::CommandGuard g("w1", "");
        auto d = g.check(me, "alpha.echo", "screen");
        CHECK(d.run && !d.violation && d.from == "screen" && !d.read);
        CHECK(g.check(me, "get_status", "").read);
    }
    worker::CommandGuard g("w1", path);
    // 표가 아직 없음: 누가 보냈는지 가릴 수 없으니 쓰기는 거절, 읽기는 통과
    auto d = g.check(me, "alpha.echo", "");
    CHECK(!d.run && d.violation && d.reason == "no peers table yet");
    CHECK(g.check(me, "get_status", "").run);
    // 이 프로세스 = 게이트웨이(믿는 곳): 적힌 from을 씀, "*"
    write_text(path, R"({"guard": "warn", "peers": {"gateway": {"pid": )" + std::to_string(me) +
                         R"(, "trusted_from": true}}, "workers": {"w1": {"read": ["get_status", "x.get"],
                         "allow": {"gateway": "*", "ext": ["alpha.echo"]}}}})");
    d = g.check(me, "beta.echo", "remote:ops-ui");
    CHECK(d.run && !d.violation && d.from == "remote:ops-ui");
    CHECK(g.check(me, "beta.echo", "").from == "gateway");
    // 이 프로세스 그룹 = 연동 워커 ext(믿지 않는 곳): 적힌 from은 무시, 역할 명령만
    write_text(path, R"({"guard": "warn", "peers": {"gateway": {"pid": 1}, "ext": {"pgid": )" + std::to_string(pg) +
                         R"(}}, "workers": {"w1": {"read": ["get_status", "x.get"], "allow": {"gateway": "*", "ext": ["alpha.echo"]}}}})");
    d = g.check(me, "alpha.echo", "screen");
    CHECK(d.run && !d.violation && d.from == "ext");
    d = g.check(me, "beta.echo", "screen");
    CHECK(d.run && d.violation && d.from == "ext" && g.mode() == "warn");  // warn: 실행하고 기록
    d = g.check(me, "x.get", "");
    CHECK(d.run && d.read && !d.violation);  // 읽기는 늘
    write_text(path, R"({"guard": "enforce", "peers": {"ext": {"pgid": )" + std::to_string(pg) +
                         R"(}}, "workers": {"w1": {"read": ["get_status"], "allow": {"gateway": "*", "ext": ["alpha.echo"]}}}})");
    CHECK(!g.check(me, "beta.echo", "").run);
    CHECK(g.check(me, "alpha.echo", "").run);
    // 모르는 프로세스: enforce면 거절
    write_text(path, R"({"guard": "enforce", "peers": {}, "workers": {"w1": {"allow": {"gateway": "*"}}}})");
    d = g.check(me, "alpha.echo", "screen");
    CHECK(!d.run && d.violation && d.from == "unknown:" + std::to_string(me));
    CHECK(g.check(me, "get_status", "").run);
    // off: 보지 않음(읽기 표만)
    write_text(path, R"({"guard": "off", "peers": {}, "workers": {}})");
    CHECK(g.check(me, "alpha.echo", "").run && !g.check(me, "alpha.echo", "").violation);
    // guard 칸이 없거나 모르는 값: enforce(막는 쪽)
    write_text(path, R"({"peers": {}, "workers": {"w1": {"allow": {"gateway": "*"}}}})");
    CHECK(g.mode() == "enforce" || !g.check(me, "alpha.echo", "").run);
    CHECK(!g.check(me, "alpha.echo", "").run && g.mode() == "enforce");
    write_text(path, R"({"guard": "strict", "peers": {}, "workers": {"w1": {"allow": {"gateway": "*"}}}})");
    CHECK(!g.check(me, "alpha.echo", "").run && g.mode() == "enforce");
    write_text(path, R"({"guard": "off", "peers": {}, "workers": {}})");
    CHECK(g.check(me, "alpha.echo", "").run);
    // 같은 시각·같은 크기로 바꿔도(시각 틱 안 두 번 쓰기) 새 파일이면 다시 읽는다
    {
        const timespec fixed[2] = {{1700000000, 0}, {1700000000, 0}};
        write_text(path, R"({"guard": "off",     "peers": {}, "workers": {}})");
        utimensat(AT_FDCWD, path.c_str(), fixed, 0);
        CHECK(g.check(me, "alpha.echo", "").run);
        write_text(path, R"({"guard": "enforce", "peers": {}, "workers": {}})");
        utimensat(AT_FDCWD, path.c_str(), fixed, 0);
        CHECK(!g.check(me, "alpha.echo", "").run && g.mode() == "enforce");
        write_text(path, R"({"guard": "off", "peers": {}, "workers": {}})");
        CHECK(g.check(me, "alpha.echo", "").run);
    }
    // 깨진 파일: 직전 표(off) 그대로
    write_text(path, "{broken");
    CHECK(g.mode() == "off" || g.check(me, "alpha.echo", "").run);
    std::remove(path.c_str());
    rmdir(dir);
}

static void host_guard_and_last_command() {
    char dir[] = "/tmp/lw-hostguard-XXXXXX";
    CHECK(mkdtemp(dir) != nullptr);
    const std::string cfg = std::string(dir) + "/w1.json", peers = std::string(dir) + "/peers.json";
    write_text(cfg, R"({"id": "w1", "config_version": 1, "config": {}})");
    worker::Host host("test");
    host.add<Echo>("alpha");
    host.add<Echo>("beta");
    std::string err;
    CHECK(host.configure_file(cfg, &err));
    worker::Json r;
    auto call = [&](const std::string& line, int pid) { host.dispatch(line, [&r](const worker::Json& j) { r = j; }, pid); return r; };
    // 검사 없음(단독): 마지막 명령에 보낸 곳·결과
    CHECK(call(R"({"cmd":"alpha.echo","from":"screen"})", 0)["ok"] == true);
    auto st = call(R"({"cmd":"get_status"})", 0)["data"];
    CHECK(st["last_command"]["cmd"] == "alpha.echo" && st["last_command"]["from"] == "screen" && st["last_command"]["ok"] == true);
    CHECK(st["last_command"]["t_mono_ns"].is_number_integer());
    call(R"({"cmd":"alpha.nope"})", 0);
    st = call(R"({"cmd":"get_status"})", 0)["data"];
    CHECK(st["last_command"]["cmd"] == "alpha.nope" && st["last_command"]["ok"] == false && st["last_command"]["from"].is_null());
    // enforce: 허용 목록 밖은 forbidden, 마지막 명령에 남지 않음
    write_text(peers, R"({"guard": "enforce", "peers": {}, "workers": {"w1": {"read": ["get_status"], "allow": {"gateway": "*"}}}})");
    host.set_peers_file(peers);
    r = call(R"({"cmd":"beta.echo"})", static_cast<int>(getpid()));
    CHECK(r["ok"] == false && r["error"]["code"] == "forbidden");
    st = call(R"({"cmd":"get_status"})", static_cast<int>(getpid()))["data"];
    CHECK(st["last_command"]["cmd"] == "alpha.nope");
    // origin(0.14): 믿는 곳(명령 입구 매니저)이면 from은 그 곳, origin은 봉투 것. 믿지 않는 곳의 origin은 버림
    const std::string me = std::to_string(getpid());
    write_text(peers, R"({"guard": "enforce", "peers": {"mission-manager": {"pid": )" + me + R"(, "trusted_from": true}},
                         "workers": {"w1": {"read": ["get_status"], "allow": {"gateway": "*", "mission-manager": "*"}}}})");
    host.set_peers_file(peers);
    CHECK(call(R"({"cmd":"alpha.echo","origin":"screen"})", static_cast<int>(getpid()))["ok"] == true);
    st = call(R"({"cmd":"get_status"})", static_cast<int>(getpid()))["data"];
    CHECK(st["last_command"]["from"] == "mission-manager" && st["last_command"]["origin"] == "screen");
    write_text(peers, R"({"guard": "warn", "peers": {"ext": {"pid": )" + me + R"(}},
                         "workers": {"w1": {"read": ["get_status"], "allow": {"gateway": "*", "ext": "*"}}}})");
    host.set_peers_file(peers);
    call(R"({"cmd":"alpha.echo","origin":"forged","from":"screen"})", static_cast<int>(getpid()));
    st = call(R"({"cmd":"get_status"})", static_cast<int>(getpid()))["data"];
    CHECK(st["last_command"]["from"] == "ext" && !st["last_command"].contains("origin"));
    std::remove(cfg.c_str());
    std::remove(peers.c_str());
    rmdir(dir);
}

// ---- 입력 주소(design.md 6.6.7.3·6.6.7.5) ----

static void inputs_resolve_and_host() {
    // 워커 id → 기본 소켓, 직접 준 경로는 그대로
    auto a = worker::resolve_input("up", {{"worker", "cam-a"}});
    CHECK(a.worker == "cam-a" && a.command == worker::default_command_socket("cam-a") &&
          a.stream == worker::default_stream_socket("cam-a") && a.data.at("frames") == worker::default_socket("cam-a", "frames"));
    auto b = worker::resolve_input("up", {{"command", "/x/c.sock"}, {"data", {{"raw", "/x/r.sock"}}}});
    CHECK(b.worker.empty() && b.command == "/x/c.sock" && b.stream.empty() && b.data.at("raw") == "/x/r.sock" && b.connected());
    CHECK(!worker::resolve_input("up", worker::Json::object()).connected());
    bool threw = false;
    try { worker::resolve_input("up", {{"wroker", "x"}}); } catch (const std::exception&) { threw = true; }
    CHECK(threw);
    threw = false;
    try { worker::resolve_input("up", {{"worker", "../x"}}); } catch (const std::exception&) { threw = true; }
    CHECK(threw);

    char dir[] = "/tmp/lw-inputs-XXXXXX";
    CHECK(mkdtemp(dir) != nullptr);
    const std::string cfg = std::string(dir) + "/w1.json", file = std::string(dir) + "/inputs.json";
    write_text(cfg, R"({"id": "w1", "config": {"inputs": {"up": {"worker": "from-config"}, "aux": {"stream": "/s.sock"}}}})");
    write_text(file, R"({"inputs": {"up": {"worker": "from-ws"}}})");
    setenv("WORKSPACE_INPUTS_FILE", file.c_str(), 1);
    worker::Host host("test");
    host.add<Echo>("alpha");
    std::string err;
    CHECK(host.configure_file(cfg, &err));
    unsetenv("WORKSPACE_INPUTS_FILE");
    // 워크스페이스 파일이 설정을 이긴다(같은 입력), 다른 입력은 설정 그대로
    CHECK(host.uses("up") && host.uses("up")->worker == "from-ws" && host.uses("up")->from == "workspace");
    CHECK(host.uses("aux") && host.uses("aux")->stream == "/s.sock" && host.uses("aux")->from == "config");
    CHECK(host.uses("none") == nullptr);
    host.input_link("up", true);
    const auto st = host.status();
    CHECK(st["inputs"]["up"]["link"] == true && st["inputs"]["up"]["worker"] == "from-ws");
    CHECK(st["inputs"]["aux"]["link"] == false && st["inputs"]["aux"]["worker"].is_null());
    // 깨진 워크스페이스 파일: 무시하고 설정만으로
    write_text(file, "{broken");
    setenv("WORKSPACE_INPUTS_FILE", file.c_str(), 1);
    worker::Host h2("test");
    h2.add<Echo>("alpha");
    CHECK(h2.configure_file(cfg, &err));
    unsetenv("WORKSPACE_INPUTS_FILE");
    CHECK(h2.uses("up") && h2.uses("up")->worker == "from-config");
    std::remove(cfg.c_str());
    std::remove(file.c_str());
    rmdir(dir);
}

// 매니저 도구(0.13): 여러 워커 입력 목록 읽기, process-manager 구독(가짜 소켓)
static void manager_link_tools() {
    char tmpl[] = "/tmp/lw-many-XXXXXX";
    const std::string dir = mkdtemp(tmpl);
    const std::string file = dir + "/in.json";
    auto write = [&](const std::string& text) {
        const std::string tmp = file + ".tmp";
        FILE* f = std::fopen(tmp.c_str(), "w");
        std::fputs(text.c_str(), f);
        std::fclose(f);
        std::rename(tmp.c_str(), file.c_str());
    };
    worker::ManyInputs many(file, "me");
    CHECK(!many.refresh() && many.workers("streams").empty());  // 파일 없음
    write(R"({"inputs": {}, "many": {"streams": [{"worker": "b"}, {"worker": "me"}, {"worker": "a"}]}})");
    CHECK(many.refresh());
    CHECK((many.workers("streams") == std::vector<std::string>{"a", "b"}));
    CHECK(!many.refresh());  // 그대로
    std::this_thread::sleep_for(std::chrono::milliseconds(20));
    write(R"({"many": {"streams": [{"worker": "a"}]}})");
    CHECK(many.refresh() && many.workers("streams").size() == 1);

    // 구독: 가짜 process-manager(첫 줄 ok, 그다음 줄들). 끊기면 Down
    const std::string sock = dir + "/pm.sock";
    const int lfd = socket(AF_UNIX, SOCK_STREAM, 0);
    sockaddr_un a{};
    a.sun_family = AF_UNIX;
    std::strncpy(a.sun_path, sock.c_str(), sizeof(a.sun_path) - 1);
    CHECK(bind(lfd, reinterpret_cast<sockaddr*>(&a), sizeof a) == 0 && listen(lfd, 2) == 0);
    worker::ThreadWatch watch(std::chrono::milliseconds(3000));
    worker::ManagerSubscription::Options o;
    o.socket = sock;
    o.retry_sec = 0.2;
    worker::ManagerSubscription sub(watch, o);
    sub.start();
    const int c = accept(lfd, nullptr, nullptr);
    char buf[512] = {0};
    CHECK(read(c, buf, sizeof buf - 1) > 0 && std::string(buf).find(R"("subscribe")") != std::string::npos);
    const std::string lines = R"({"ok":true})" "\n" R"({"event":"system","data":{"z":1,"a":2}})" "\n" "broken\n";
    CHECK(::write(c, lines.data(), lines.size()) == static_cast<ssize_t>(lines.size()));
    std::vector<worker::ManagerSubscription::Event> got;
    for (int i = 0; i < 50 && got.size() < 2; ++i) {
        while (auto e = sub.next()) got.push_back(*e);
        std::this_thread::sleep_for(std::chrono::milliseconds(20));
    }
    CHECK(got.size() == 2 && got[0].kind == worker::ManagerSubscription::Event::Connected);
    CHECK(got.size() == 2 && got[1].msg.dump() == R"({"event":"system","data":{"z":1,"a":2}})");  // 키 순서 그대로
    CHECK(sub.connected());
    // 겉모양이 다른 줄(객체 아님, event 가 글이 아님·없음, data 가 객체 아님)은 받는 쪽까지 오지 않는다 — 뒤의 정상 줄만 온다
    const std::string odd = "7\n[1]\n" R"({"data":{}})" "\n" R"({"event":7})" "\n" R"({"event":"x","data":7})" "\n"
                            R"({"event":"x","data":[1]})" "\n" R"({"event":"mark"})" "\n";
    CHECK(::write(c, odd.data(), odd.size()) == static_cast<ssize_t>(odd.size()));
    got.clear();
    for (int i = 0; i < 50 && got.empty(); ++i) {
        while (auto e = sub.next()) got.push_back(*e);
        std::this_thread::sleep_for(std::chrono::milliseconds(20));
    }
    CHECK(got.size() == 1 && got[0].msg.dump() == R"({"event":"mark"})");
    sub.malformed(std::runtime_error("type must be string, but is number"));  // 받는 쪽이 버린 사건: 세고 한 줄 남김(죽지 않음)
    close(c);
    bool down = false;
    for (int i = 0; i < 50 && !down; ++i) {
        while (auto e = sub.next()) down |= e->kind == worker::ManagerSubscription::Event::Down;
        std::this_thread::sleep_for(std::chrono::milliseconds(20));
    }
    CHECK(down);
    sub.stop();
    close(lfd);
    std::remove(file.c_str());
    std::remove(sock.c_str());
    rmdir(dir.c_str());
}


// 명령 임대(0.15, docs/command-lease.md): ok인 임대 명령만 기한, 갱신(같은 명령·lease.renew), 기한 지남 → safe_state가 모듈로·이벤트,
// safe_state가 오면 끝, 실패한 명령은 임대 없음, 표시 없는 명령은 그대로
namespace {
struct Mount : worker::Module {
    std::vector<std::string> got;
    std::string name() const override { return "mount"; }
    bool handle(const std::string& cmd, const worker::Json& args, worker::Reply reply) override {
        got.push_back(cmd);
        if (cmd == "rate" && args.value("fail", false)) {
            reply(worker::error_reply("unavailable", "device busy"));
            return true;
        }
        if (cmd == "rate" || cmd == "stop" || cmd == "angle") {
            reply(worker::ok_reply());
            return true;
        }
        return false;
    }
};
}  // namespace

// 계약 인자 검사(기준 I4): 역할 명령은 io 정의의 args 스키마로 모듈 앞에서 거절한다(범위 밖 값이 장치에 가지 않게)
static void command_args_checked() {
    worker::Host host("test");
    auto& m = host.add<Mount>();
    host.load_leases(worker::Json::parse(R"({"mount": {"name": "mount", "commands": {
        "mount.angle": {"args": {"type": "object", "required": ["deg"],
                                 "properties": {"deg": {"type": "number", "minimum": -90, "maximum": 90}}}},
        "mount.stop": {}}}})"));
    worker::Json r;
    auto call = [&](const std::string& line) { host.dispatch(line, [&r](const worker::Json& j) { r = j; }); return r; };
    CHECK(call(R"({"cmd": "mount.angle", "args": {"deg": 30}})")["ok"] == true);
    auto bad = call(R"({"cmd": "mount.angle", "args": {"deg": 120}})");
    CHECK(bad["error"]["code"] == "bad_request" && bad["error"]["message"].get<std::string>().find("args.deg") != std::string::npos);
    CHECK(call(R"({"cmd": "mount.angle"})")["error"]["code"] == "bad_request");               // 필요한 칸 없음
    CHECK(call(R"({"cmd": "mount.angle", "args": {"deg": 1, "speed": 9}})")["ok"] == false);  // 계약에 없는 칸
    CHECK(call(R"({"cmd": "angle", "args": {"deg": 120}})")["error"]["code"] == "bad_request");  // 단일 모듈 단축 이름도 검사
    CHECK(call(R"({"cmd": "mount.stop", "args": {"anything": 1}})")["ok"] == true);           // args 스키마 없는 명령은 그대로
    CHECK(m.got == std::vector<std::string>({"angle", "stop"}));                               // 거절한 것은 모듈에 안 감
}

// 명령 하나가 워커를 죽이지 않는다(기준 C7·C13, 2026-12-17 점검: lease.renew {"role": 1} 이 abort 했다).
// 공통·자기 계약의 args 도 역할 명령처럼 모듈·호스트 앞에서 검사하고, 계약이 없어도 호스트가 타입을 보고, 그래도 새는 예외는 그 명령의 오류로
namespace {
struct Thrower : worker::Module {
    std::string name() const override { return "t"; }
    bool handle(const std::string& cmd, const worker::Json& args, worker::Reply reply) override {
        if (cmd == "after_reply") {
            reply(worker::ok_reply({{"once", true}}));
            throw std::runtime_error("boom after reply");
        }
        reply(worker::ok_reply({{"n", args.at("n").get<int>()}}));  // 없거나 타입이 틀리면 JSON 예외
        return true;
    }
};
}  // namespace

static void command_errors_do_not_kill() {
    worker::Host host("test");
    host.add<Thrower>();
    worker::Json r;
    auto call = [&](const std::string& line) {
        r = worker::Json();
        host.dispatch(line, [&r](const worker::Json& j) { r = j; });
        return r;
    };
    // 계약 없이: 호스트 자신의 타입 확인
    CHECK(call(R"({"cmd": "lease.renew", "args": {"role": 1}})")["error"]["message"] == "args.role must be a string");
    CHECK(call(R"({"cmd": "lease.renew", "args": {}})")["error"]["message"] == "args.role must be a string");
    // 모듈 안의 JSON 예외는 bad_request 로 답하고 워커는 계속
    auto mjson = call(R"({"cmd": "t.x", "args": {"n": "a"}})");
    CHECK(mjson["ok"] == false && mjson["error"]["code"] == "bad_request");
    CHECK(call(R"({"cmd": "t.x", "args": {"n": 3}})")["data"]["n"] == 3);
    // 모듈이 이미 reply 한 뒤 예외를 던져도 응답은 한 번만 나간다
    int reply_cnt = 0;
    host.dispatch(R"({"cmd": "t.after_reply"})", [&](const worker::Json& j) {
        ++reply_cnt;
        r = j;
    });
    CHECK(reply_cnt == 1 && r["ok"] == true);
    // 공통 계약(common.json 의 lease.renew args)을 실으면 모양 검사가 먼저 — 메시지가 invalid args
    host.load_arg_schemas(worker::Json::parse(R"({"common": {"commands": {"lease.renew":
        {"args": {"type": "object", "required": ["role"], "properties": {"role": {"type": "string"}}}}}}})"));
    auto bad = call(R"({"cmd": "lease.renew", "args": {"role": 1}})");
    CHECK(bad["error"]["code"] == "bad_request" && bad["error"]["message"].get<std::string>().find("invalid args") == 0);
    // request_id 가 붙은 쓰기도 오류로 끝나 in_progress 로 남지 않는다(같은 id 다시 → 기억한 오류)
    CHECK(call(R"({"cmd": "t.x", "args": {"n": "a"}, "request_id": "r1"})")["ok"] == false);
    auto again = call(R"({"cmd": "t.x", "args": {"n": "a"}, "request_id": "r1"})");
    CHECK(again["ok"] == false && again.value("replayed", false));
    // 호스트 단계에서 새는 예외(장애 주입 인자 타입): 안전망이 bad_request 로 — 없으면 이 시험 프로세스가 abort
    {
        char dir[] = "/tmp/lw-throw-XXXXXX";
        CHECK(mkdtemp(dir) != nullptr);
        const std::string cfg = std::string(dir) + "/w.json";
        write_text(cfg, R"({"id": "w1", "config_version": 1, "config": {}})");
        setenv("WORKER_FAULT_INJECTION", "1", 1);
        worker::Host h2("test");
        h2.add<Thrower>();
        std::string err;
        CHECK(h2.configure_file(cfg, &err));
        unsetenv("WORKER_FAULT_INJECTION");
        worker::Json r2;
        h2.dispatch(R"({"cmd": "__fault", "args": {"kind": 1}})", [&r2](const worker::Json& j) { r2 = j; });
        CHECK(r2["error"]["code"] == "bad_request" && r2["error"]["message"].get<std::string>().find("invalid args") == 0);
    }
    // 소켓 경로가 되는 워커 id 규칙
    CHECK(worker::valid_worker_id("siyi-0") && worker::valid_worker_id("a_b"));
    CHECK(!worker::valid_worker_id("") && !worker::valid_worker_id("../x") && !worker::valid_worker_id("-a") &&
          !worker::valid_worker_id("A") && !worker::valid_worker_id(std::string(65, 'a')));
}

static void command_lease() {
    char dir[] = "/tmp/lw-lease-XXXXXX";
    CHECK(mkdtemp(dir) != nullptr);
    const std::string cfg = std::string(dir) + "/w.json";
    write_text(cfg, R"({"id": "w1", "config_version": 1, "config": {}})");
    worker::Host host("test");
    auto& m = host.add<Mount>();
    std::string err;
    CHECK(host.configure_file(cfg, &err));
    host.load_leases(worker::Json::parse(R"({"mount": {"name": "mount", "safe_state": {"cmd": "mount.stop", "args": {}},
        "commands": {"mount.rate": {"lease_ms": 200}, "mount.angle": {}, "mount.stop": {}}}})"));
    worker::Json r;
    auto call = [&](const std::string& line) { host.dispatch(line, [&r](const worker::Json& j) { r = j; }); return r; };
    using Clock = std::chrono::steady_clock;
    CHECK(host.next_lease_deadline() == worker::TimePoint::max());
    call(R"({"cmd": "mount.angle"})");  // 표시 없음: 임대 없음
    CHECK(host.status()["leases"].empty());
    call(R"({"cmd": "mount.rate", "args": {"fail": true}})");  // 실패: 임대 없음
    CHECK(host.status()["leases"].empty());
    CHECK(call(R"({"cmd": "mount.rate", "origin": "screen"})")["ok"] == true);
    auto st = host.status();
    CHECK(st["leases"].contains("mount") && st["leases"]["mount"]["cmd"] == "mount.rate" && st["leases"]["mount"]["origin"] == "screen");
    const auto d1 = host.next_lease_deadline();
    CHECK(d1 != worker::TimePoint::max());
    // 기한 안: 아무것도 안 함
    host.lease_tick(Clock::now());
    CHECK(m.got.back() == "rate");
    // 갱신(lease.renew): 기한이 늘어남
    std::this_thread::sleep_for(std::chrono::milliseconds(20));
    CHECK(call(R"({"cmd": "lease.renew", "args": {"role": "mount"}})")["ok"] == true);
    CHECK(host.next_lease_deadline() > d1);
    CHECK(call(R"({"cmd": "lease.renew", "args": {"role": "nope"}})")["error"]["code"] == "bad_request");
    // 기한 지남 → safe_state가 모듈로, 이벤트, 임대 끝, last_command from lease
    host.lease_tick(Clock::now() + std::chrono::milliseconds(300));
    CHECK(m.got.back() == "stop");
    CHECK(host.status()["leases"].empty());
    CHECK(host.status()["last_command"]["from"] == "lease" && host.status()["last_command"]["ok"] == true);
    auto ev = host.take_events();
    CHECK(ev.size() == 1 && ev[0]["code"] == "lease_expired" && ev[0]["detail"]["role"] == "mount" && ev[0]["detail"]["origin"] == "screen");
    CHECK(ev.size() == 1 && ev[0]["source"] == "w1.host" && ev[0]["severity"] == "warning");
    CHECK(host.take_events().empty());
    // safe_state 명령이 오면(사람이 멈춤) 임대 끝, 그 뒤 기한이 지나도 다시 멈추지 않음
    call(R"({"cmd": "mount.rate"})");
    CHECK(!host.status()["leases"].empty());
    call(R"({"cmd": "mount.stop"})");
    CHECK(host.status()["leases"].empty());
    const size_t n = m.got.size();
    host.lease_tick(Clock::now() + std::chrono::seconds(1));
    CHECK(m.got.size() == n && host.take_events().empty());
    std::remove(cfg.c_str());
    rmdir(dir);
}


// 명령 입구로 감싸기(0.16, managers/mission/external-link.md): peers.json entry가 있으면 mission.send로 입구에,
// get_status·입구 자신·via_entry=false는 그대로, 기다리는 동안 맥박(느린 입구에도 stall 아님).
// 감싸기는 두 빌드가 같고 입구 소켓 자리만 다르다(worker/workspace.hpp): 연동은 <WORKSPACE_DATA>/run/cmd/<id>.sock,
// 단독(WORKER_WORKSPACE=OFF)은 $XDG_RUNTIME_DIR/<id>.sock — 가짜 입구를 이 빌드가 찾는 자리에 둔다
static void command_client_via_entry() {
    char tmpl[] = "/tmp/lw-entry-XXXXXX";
    CHECK(mkdtemp(tmpl) != nullptr);
    const std::string dir = tmpl;
    CHECK(mkdir((dir + "/run").c_str(), 0700) == 0 && mkdir((dir + "/run/cmd").c_str(), 0700) == 0);
    const std::string peers = dir + "/peers.json";
    write_text(peers, R"({"version": 1, "entry": {"id": "gate"}, "peers": {}, "workers": {}})");
    const bool ws = worker::workspace_build();
    const char* xdg_was = std::getenv("XDG_RUNTIME_DIR");
    const std::string xdg_saved = xdg_was ? xdg_was : "";
    if (ws)
        setenv("WORKSPACE_DATA", dir.c_str(), 1);
    else
        setenv("XDG_RUNTIME_DIR", dir.c_str(), 1);
    setenv("WORKSPACE_PEERS_FILE", peers.c_str(), 1);
    const std::string sock = ws ? dir + "/run/cmd/gate.sock" : dir + "/gate.sock";
    CHECK(worker::default_command_socket("gate") == sock);  // 입구로 가는 길이 이 가짜 입구다
    const int lfd = socket(AF_UNIX, SOCK_STREAM, 0);
    sockaddr_un a{};
    a.sun_family = AF_UNIX;
    std::strncpy(a.sun_path, sock.c_str(), sizeof(a.sun_path) - 1);
    CHECK(bind(lfd, reinterpret_cast<sockaddr*>(&a), sizeof a) == 0 && listen(lfd, 4) == 0);
    // 가짜 입구: 받은 요청을 data로 돌려줌(2.3 s 늦게: 기본 thread_stall 2 s보다 길게).
    // 아무도 붙지 않아도 끝나야 한다(아래 join): accept 에서 막히지 않고 srv_stop 을 보며 기다린다
    std::atomic<bool> srv_stop{false};
    std::thread srv([lfd, &srv_stop] {
        while (!srv_stop.load()) {
            pollfd p{lfd, POLLIN, 0};
            if (poll(&p, 1, 50) <= 0) continue;
            const int c = accept(lfd, nullptr, nullptr);
            if (c < 0) return;
            char buf[1024] = {0};
            const ssize_t n = read(c, buf, sizeof buf - 1);
            std::this_thread::sleep_for(std::chrono::milliseconds(2300));
            if (n > 0) {
                const std::string line =
                    worker::Json{{"ok", true}, {"data", worker::Json::parse(std::string(buf, n), nullptr, false)}}.dump() + "\n";
                CHECK(::write(c, line.data(), line.size()) == static_cast<ssize_t>(line.size()));
            }
            close(c);
            return;  // 요청 하나만
        }
    });
    worker::ThreadWatch watch(std::chrono::milliseconds(2000));
    worker::CommandClient::Options co;
    co.thread_name = "t.via";
    worker::CommandClient cmd(watch, "cam", co);
    cmd.start();
    CHECK(cmd.send("mount.rate", {{"hz", 2}}) == 1);
    std::optional<worker::CommandClient::Reply> r;
    bool stalled = false;
    for (int i = 0; i < 400 && !r; ++i) {
        r = cmd.next();
        stalled |= !watch.all_alive(worker::Clock::now());
        std::this_thread::sleep_for(std::chrono::milliseconds(10));
    }
    CHECK(r && r->response["ok"] == true);
    CHECK(r && r->response["data"]["cmd"] == "mission.send" && r->response["data"]["args"]["target"] == "cam");
    CHECK(r && r->response["data"]["args"]["cmd"] == "mount.rate" && r->response["data"]["args"]["args"]["hz"] == 2);
    CHECK(!stalled && cmd.sent_via_entry() == 1);
    // get_status는 대상으로 바로(대상 소켓이 없어 connect)
    CHECK(cmd.send("get_status") == 2);
    r.reset();
    CHECK(wait_until([&] { r = cmd.next(); return r.has_value(); }, 3000));
    CHECK(r && r->response["error"]["code"] == "connect" && cmd.sent_via_entry() == 1);
    cmd.stop();
    // 입구 자신에게, via_entry=false면 감싸지 않음(입구 소켓으로 바로 = 받은 그대로)
    worker::CommandClient::Options no;
    no.thread_name = "t.novia";
    no.via_entry = false;
    worker::CommandClient direct(watch, "cam", no);
    direct.start();
    direct.send("mount.rate");
    r.reset();
    CHECK(wait_until([&] { r = direct.next(); return r.has_value(); }, 3000));
    CHECK(r && r->response["error"]["code"] == "connect" && direct.sent_via_entry() == 0);
    direct.stop();
    srv_stop.store(true);
    srv.join();
    close(lfd);
    unsetenv("WORKSPACE_PEERS_FILE");
    if (ws)
        unsetenv("WORKSPACE_DATA");
    else if (xdg_was)
        setenv("XDG_RUNTIME_DIR", xdg_saved.c_str(), 1);
    else
        unsetenv("XDG_RUNTIME_DIR");
    std::remove(sock.c_str());
    std::remove(peers.c_str());
    rmdir((dir + "/run/cmd").c_str());
    rmdir((dir + "/run").c_str());
    rmdir(dir.c_str());
}

// 받은 칸 실행 중 검사(0.17, docs/input-check.md): 스키마 부분집합, 이름 자리, 표 만들기, observe 주기·셈·알림
static void input_check_runtime() {
    using worker::Json;
    std::vector<std::string> errs;
    const Json defs = Json::parse(R"({"pt": {"type": "object", "required": ["x"], "properties": {"x": {"type": "number"}}}})");
    const Json s = Json::parse(R"({"type": "object", "required": ["t_mono_ns", "mode"], "properties": {
        "t_mono_ns": {"type": "integer"}, "mode": {"type": "string", "enum": ["a", "b"]}, "v": {"type": "number", "minimum": 0, "maximum": 10},
        "p": {"$ref": "#/definitions/pt"}, "list": {"type": "array", "items": {"type": "integer"}}, "free": {"type": "object", "additionalProperties": true}}})");
    worker::validate_schema(Json::parse(R"({"t_mono_ns": 1, "mode": "a", "v": 3, "p": {"x": 1.5}, "list": [1, 2], "free": {"q": 1}})"), s, defs, "t", errs);
    CHECK(errs.empty());
    worker::validate_schema(Json::parse(R"({"t_mono_ns": 1.5, "mode": "c", "v": 11, "p": {}, "list": [1, "x"], "zzz": 1})"), s, defs, "t", errs, 10);
    CHECK(errs.size() == 6);  // 정수 아님, enum, 최대, p.x 필수, list[1], 정의에 없음
    errs.clear();
    worker::validate_schema(Json::parse(R"({"mode": "a"})"), s, defs, "t", errs);
    CHECK(errs.size() == 1 && errs[0] == "t.t_mono_ns: required");
    CHECK(worker::name_matches("stream_<송출>_fps", "stream_main_cam_fps") && !worker::name_matches("stream_<송출>_fps", "stream__fps"));
    CHECK(worker::name_matches("cam", "cam") && !worker::name_matches("cam", "cams"));
    // 표: 사본 스키마가 있는 주제만, many 입력은 건너뜀
    const Json bundle = Json::parse(R"({"uses": {
        "up": {"from": "example", "topics": ["source", "nosch"], "definition": {"topics": {"source": {"schema": {"type": "object", "required": ["seq"], "properties": {"seq": {"type": "integer"}}}}, "nosch": {"type": "object"}}}},
        "all": {"from": "*", "many": true, "topics": ["source"], "definition": null}}})");
    auto table = worker::input_check::table_from_bundle(bundle, {{"up", "src1"}, {"all", ""}});
    CHECK(table.size() == 1 && table["src1"].size() == 1 && table["src1"].count("source"));
    worker::input_check::set(table, 0.2);
    CHECK(worker::input_check::active());
    worker::input_check::observe("src1", Json::parse(R"({"source": {"seq": 1}})"));
    worker::input_check::observe("src1", Json::parse(R"({"source": {"seq": "bad"}})"));  // 주기 안: 검사 안 함
    worker::input_check::observe("other", Json::parse(R"({"source": {"seq": "bad"}})"));  // 표에 없는 상대
    auto st = worker::input_check::stats();
    CHECK(st["up"].checked == 1 && st["up"].bad == 0);
    std::this_thread::sleep_for(std::chrono::milliseconds(250));
    worker::input_check::observe("src1", Json::parse(R"({"source": {"seq": "bad"}, "x": 1})"));
    st = worker::input_check::stats();
    CHECK(st["up"].checked == 2 && st["up"].bad == 1 && st["up"].last_error.find("source.seq") == 0);
    auto mm = worker::input_check::take_mismatches();
    CHECK(mm.size() == 1 && mm[0]["input"] == "up" && mm[0]["topic"] == "source");
    std::this_thread::sleep_for(std::chrono::milliseconds(250));
    worker::input_check::observe("src1", Json::parse(R"({"source": {"seq": "bad"}})"));
    CHECK(worker::input_check::stats()["up"].bad == 2 && worker::input_check::take_mismatches().empty());  // 알림은 60 s에 한 번
    worker::input_check::clear();
    CHECK(!worker::input_check::active());
}

// 스트림 한 줄(0.19): 칸, 모듈 이벤트 먼저·호스트 이벤트 뒤, 호스트 큐는 한 번만, host 없음
static void stream_line_events() {
    worker::Host host("test");
    host.event("cam", "warning", "stream_down", "down");
    host.event("cam", "info", "stream_up", "up");
    const worker::Json own = worker::Json::array({{{"code", "own"}}});
    auto j = worker::Json::parse(worker::stream_line(&host, 7, true, {{"a", {{"t_mono_ns", 1}}}}, own));
    CHECK(j["seq"] == 7 && j["kf"] == true && j["t"].is_number() && j["t"].get<double>() > 1.7e9);
    CHECK(j["topics"]["a"]["t_mono_ns"] == 1 && j["events_next"] == 0);
    CHECK(j["events"].size() == 3 && j["events"][0]["code"] == "own");
    CHECK(j["events"].size() == 3 && j["events"][1]["code"] == "stream_down" && j["events"][2]["code"] == "stream_up");
    CHECK(host.take_events().empty());
    j = worker::Json::parse(worker::stream_line(&host, 8, false, worker::Json::object()));
    CHECK(j["seq"] == 8 && j["kf"] == false && j["topics"].is_object() && j["topics"].empty());
    CHECK(j["events"].is_array() && j["events"].empty());
    j = worker::Json::parse(worker::stream_line(nullptr, 9, false, {{"b", nullptr}}, own));
    CHECK(j["seq"] == 9 && j["topics"].contains("b") && j["topics"]["b"].is_null());
    CHECK(j["events"].size() == 1 && j["events"][0]["code"] == "own");
}

// 실시간 경로 할당 0(R2): 큐 push·pop·넘침·통계와 입력 단계의 읽기 스레드 한 바퀴·호스트 처리가 힙을 쓰지 않는다
static void realtime_path_allocates_nothing() {
    using Item = std::pair<int, std::chrono::steady_clock::time_point>;
    for (Overflow policy : {Overflow::DropOldest, Overflow::Reject, Overflow::DropNewest}) {
        BoundedQueue<Item> q(64, policy);
        std::vector<Item> out;
        out.reserve(64);
        const uint64_t before = t_allocs;
        for (int i = 0; i < 10000; ++i) {
            q.push({i, std::chrono::steady_clock::now()});
            if (i % 3 == 0) (void)q.try_pop();
            if (i % 500 == 0) {
                out.clear();
                q.drain(out, 64);
            }
            (void)q.stats();
        }
        (void)q.pop_for(0ms);
        CHECK(t_allocs - before == 0);
    }

    ThreadWatch watch(1000ms);
    worker::StageOptions o;
    o.queue = 16;
    o.wait_ms = 1;
    std::atomic<int> calls{0};
    std::atomic<uint64_t> at_warm{0}, at_end{0};
    std::atomic<bool> reached{false};
    worker::Input<int> in("m.rt", o, watch,
        [&](worker::Input<int>::Context& ctx) {
            const int n = ++calls;
            if (n == 20) at_warm.store(t_allocs);  // 스레드 시작·첫 바퀴의 할당은 뺀다
            if (n == 2000) {
                at_end.store(t_allocs);
                reached.store(true);
            }
            ctx.push(n);
            ctx.push(n);  // 넘침(DropOldest)도 지나게 한 번 더
        },
        [](int&) {});
    CHECK(wait_until([&] {
        in.process(worker::Stage::Clock::now() + 1ms);
        return calls.load() > 2000;
    }, 5000));
    in.stop();
    CHECK(reached.load() && at_end.load() - at_warm.load() == 0);  // 읽기 스레드 1980 바퀴에 할당 0
    // 호스트 쪽은 wait_until(std::function)이 할당하므로 아래에서 따로 잰다

    worker::Input<int> h("m.rh", o, watch, [](worker::Input<int>::Context& ctx) { ctx.push(1); std::this_thread::sleep_for(1ms); },
                         [](int&) {});
    std::this_thread::sleep_for(50ms);
    const uint64_t b = t_allocs;
    for (int i = 0; i < 200; ++i) {
        h.process(worker::Stage::Clock::now() + 1ms);
        std::this_thread::sleep_for(1ms);
    }
    CHECK(t_allocs - b == 0);  // 호스트 루프의 process(꺼내기·handle 부르기)도 할당 0
    h.stop();
}

// ---- 분할·병합(split_merge.hpp, 아키텍처 기준 B18) ------------------------------------------------

#if defined(__SANITIZE_THREAD__)
#define SM_TSAN 1
#elif defined(__has_feature)
#if __has_feature(thread_sanitizer)
#define SM_TSAN 1
#endif
#endif

static std::string sm_tmpdir() {
    char tmpl[] = "/tmp/lw_split_XXXXXX";
    return mkdtemp(tmpl);
}
static std::string sm_numbers(const std::string& path, int n) {
    std::string all;
    for (int i = 0; i < n; ++i) all += "line " + std::to_string(i) + " " + std::string(static_cast<size_t>(i % 37), 'x') + "\n";
    worker::write_file_atomic(path, all, 0600);
    return all;
}
// 끝날 때까지 기다리는 합치기(처리 단위 스레드에서 불림)
struct SmWait {
    std::mutex mu;
    std::condition_variable cv;
    bool got = false;
    worker::SplitResult res;
    std::function<void(worker::SplitResult&&)> fn() {
        return [this](worker::SplitResult&& r) {
            std::lock_guard<std::mutex> l(mu);
            res = std::move(r);
            got = true;
            cv.notify_all();
        };
    }
    bool wait(int ms = 20000) {
        std::unique_lock<std::mutex> l(mu);
        return cv.wait_for(l, std::chrono::milliseconds(ms), [&] { return got; });
    }
};
static std::string sm_join(const std::vector<std::string>& parts) {
    std::string s;
    for (const auto& p : parts) s += p;
    return s;
}

static void split_sha256_and_plan() {
    CHECK(worker::sha256_hex("") == "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855");
    CHECK(worker::sha256_hex("abc") == "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad");
    CHECK(worker::sha256_hex("abcdbcdecdefdefgefghfghighijhijkijkljklmklmnlmnomnopnopq") ==
          "248d6a61d20638b8e5c026930c3e6039a33ce45964ff2167f6ecedd419db06c1");
    const std::string dir = sm_tmpdir();
    const std::string all = sm_numbers(dir + "/a.txt", 500);
    worker::write_file_atomic(dir + "/b.txt", "no newline at end", 0600);
    worker::write_file_atomic(dir + "/empty.txt", "", 0600);
    auto chunks = worker::plan_chunks("j", {dir + "/a.txt", dir + "/missing", dir + "/empty.txt", dir + "/b.txt"}, 100);
    CHECK(chunks.size() > 10);
    uint64_t off = 0;
    std::string again;
    bool lines_whole = true;
    for (size_t i = 0; i < chunks.size(); ++i) {
        CHECK(chunks[i].index == i && chunks[i].job == "j");
        if (chunks[i].file != dir + "/a.txt") continue;
        CHECK(chunks[i].offset == off);
        off += chunks[i].length;
        const std::string part = all.substr(chunks[i].offset, chunks[i].length);
        if (part.empty() || part.back() != '\n') lines_whole = false;
        again += part;
    }
    CHECK(again == all && lines_whole);  // 조각을 이으면 원래 그대로, 줄 중간에서 안 끊음
    CHECK(chunks.back().file == dir + "/b.txt" && chunks.back().length == 17);

    worker::SplitOptions base;
    CHECK(base.thread.nice == 10);  // 기본: 실시간을 밀지 않게
    auto o = worker::parse_split_options(worker::Json::parse(R"({"units":3,"chunk_kb":64,"queue":2,"retries":1,"cpu":[0]})"), "m.x", base);
    CHECK(o.units == 3 && o.chunk_kb == 64 && o.queue == 2 && o.retries == 1 && o.thread.cpus.size() == 1 && o.thread.nice == 10);
    for (const char* bad : {R"({"units":0})", R"({"chunk_kb":0})", R"({"what":1})", R"({"queue":0})"}) {
        bool threw = false;
        try {
            worker::parse_split_options(worker::Json::parse(bad), "m.x", base);
        } catch (const worker::ConfigError&) {
            threw = true;
        }
        CHECK(threw);
    }
}

// 처리 단위 여럿 + 조각 실패(처리 단위가 조각 중간에 죽은 것과 같음) → 다시 해서 결과 조각 중복·누락 0
static void split_parallel_retry_exact() {
    const std::string dir = sm_tmpdir();
    const std::string a = sm_numbers(dir + "/a.txt", 20000), b = sm_numbers(dir + "/b.txt", 7000);
    ThreadWatch watch(std::chrono::milliseconds(10000));
    worker::SplitOptions o;
    o.units = 4;
    o.chunk_kb = 4;
    worker::SplitMerge sm("t.split", o, watch);
    std::vector<std::atomic<int>> seen(4096);
    SmWait w;
    worker::SplitJob job;
    job.id = "exact";
    job.files = {dir + "/a.txt", dir + "/b.txt"};
    job.work = [&](const worker::Chunk& c, std::string_view data) {
        if (c.index % 3 == 0 && seen[c.index].fetch_add(1) == 0) throw std::runtime_error("unit died mid-chunk");
        return std::string(data);
    };
    job.merge = w.fn();
    CHECK(sm.submit(std::move(job)));
    CHECK(w.wait());
    CHECK(w.res.ok && !w.res.cut && w.res.files == 2);
    CHECK(w.res.chunks > 20 && w.res.retries == (w.res.chunks + 2) / 3 && w.res.done == w.res.chunks);
    CHECK(sm_join(w.res.parts) == a + b);  // 번호 순서로 한 번 합침
    const std::string m = sm.metrics();
    CHECK(m.find("t_split_retries=") != std::string::npos && m.find("t_split_rejects=0") != std::string::npos);
    CHECK(sm.status()["threads"].size() == 4);
}

static void split_fail_cut_reject() {
    const std::string dir = sm_tmpdir();
    sm_numbers(dir + "/a.txt", 5000);
    ThreadWatch watch(std::chrono::milliseconds(10000));
    worker::SplitOptions o;
    o.units = 1;  // 순서대로 → 취소 수가 정해짐
    o.chunk_kb = 2;
    o.retries = 1;
    o.queue = 1;
    worker::SplitMerge sm("t.cut", o, watch);
    {  // 재시도를 넘으면 일 실패
        SmWait w;
        worker::SplitJob job;
        job.id = "fail";
        job.files = {dir + "/a.txt"};
        job.work = [](const worker::Chunk& c, std::string_view d) -> std::string {
            if (c.index == 2) throw std::runtime_error("always");
            return std::string(d);
        };
        job.merge = w.fn();
        CHECK(sm.submit(std::move(job)));
        CHECK(w.wait() && !w.res.ok && w.res.error.find("chunk 2") != std::string::npos && w.res.parts.empty());
    }
    {  // 충분하면 뒤 조각 취소
        SmWait w;
        std::atomic<int> calls{0};
        worker::SplitJob job;
        job.id = "cut";
        job.files = {dir + "/a.txt"};
        job.work = [&](const worker::Chunk&, std::string_view d) { ++calls; return std::string(d); };
        job.enough = [](size_t idx, const std::string&) { return idx == 2; };
        job.merge = w.fn();
        CHECK(sm.submit(std::move(job)));
        CHECK(w.wait() && w.res.ok && w.res.cut && w.res.parts.size() == 3);
        CHECK(w.res.cancelled == w.res.chunks - 3 && calls.load() == 3);
    }
    {  // 큐가 차면 거절(버리지 않음)
        std::atomic<bool> go{false}, in{false};
        SmWait w1, w2;
        worker::SplitJob slow;
        slow.id = "slow";
        slow.files = {dir + "/a.txt"};
        slow.work = [&](const worker::Chunk&, std::string_view) {
            in = true;
            while (!go) std::this_thread::sleep_for(std::chrono::milliseconds(2));
            return std::string();
        };
        slow.merge = w1.fn();
        CHECK(sm.submit(std::move(slow)));
        for (int i = 0; i < 500 && !in; ++i) std::this_thread::sleep_for(std::chrono::milliseconds(2));
        worker::SplitJob next;
        next.id = "next";
        next.files = {dir + "/a.txt"};
        next.work = [](const worker::Chunk&, std::string_view) { return std::string(); };
        next.merge = w2.fn();
        worker::SplitJob third = next;
        CHECK(sm.submit(std::move(next)));    // 기다리는 칸 1
        CHECK(!sm.submit(std::move(third)));  // 넘침 → 거절
        CHECK(sm.metrics().find("t_cut_rejects=1") != std::string::npos);
        go = true;
        CHECK(w1.wait() && w2.wait() && w1.res.ok && w2.res.ok);
    }
}

// 장부: 도중에 멈추고(워커가 죽은 것) 다시 돌리면 끝난 조각은 건너뛰고 결과는 그대로
static void split_ledger_resume() {
    const std::string dir = sm_tmpdir();
    const std::string a = sm_numbers(dir + "/a.txt", 20000);
    ThreadWatch watch(std::chrono::milliseconds(10000));
    worker::SplitOptions o;
    o.units = 2;
    o.chunk_kb = 4;
    o.ledger_dir = dir + "/ledger";
    auto make = [&](std::atomic<int>& calls, std::atomic<bool>* hold, SmWait& w) {
        worker::SplitJob job;
        job.id = "resume";
        job.files = {dir + "/a.txt"};
        job.ledger = true;
        job.work = [&calls, hold](const worker::Chunk& c, std::string_view d) {
            if (hold && c.index >= 6)
                while (hold->load()) std::this_thread::sleep_for(std::chrono::milliseconds(2));
            ++calls;
            return std::string(d);
        };
        job.merge = w.fn();
        return job;
    };
    size_t done_first = 0;
    {
        std::atomic<int> calls{0};
        std::atomic<bool> hold{true};
        SmWait w;
        worker::SplitMerge sm("t.led", o, watch);
        CHECK(sm.submit(make(calls, &hold, w)));
        for (int i = 0; i < 1000 && calls.load() < 6; ++i) std::this_thread::sleep_for(std::chrono::milliseconds(2));
        hold = false;  // 붙잡힌 단위를 풀고 바로 멈춤(남은 조각은 안 함)
        sm.stop();
        CHECK(w.wait() && !w.res.ok && w.res.error == "stopped");
        DIR* d = opendir((dir + "/ledger/resume").c_str());
        CHECK(d != nullptr);
        while (d)
            if (dirent* e = readdir(d)) {
                if (std::string(e->d_name).find(".done") != std::string::npos) ++done_first;
            } else {
                closedir(d);
                break;
            }
    }
    CHECK(done_first >= 6);
    std::atomic<int> calls{0};
    SmWait w;
    worker::SplitMerge sm2("t.led", o, watch);
    CHECK(sm2.submit(make(calls, nullptr, w)));
    CHECK(w.wait() && w.res.ok);
    CHECK(w.res.skipped == done_first && static_cast<size_t>(calls.load()) == w.res.chunks - done_first);
    CHECK(sm_join(w.res.parts) == a);

    // 입력이 바뀐 조각(해시가 다름)은 다시 처리
    sm_numbers(dir + "/a.txt", 20000);
    {
        std::string changed = a;
        changed[10] = 'Z';
        worker::write_file_atomic(dir + "/a.txt", changed, 0600);
        std::atomic<int> c2{0};
        SmWait w2;
        CHECK(sm2.submit(make(c2, nullptr, w2)));
        CHECK(w2.wait() && w2.res.ok && c2.load() == 1 && sm_join(w2.res.parts) == changed);
    }
}

#ifndef SM_TSAN
// 진짜로 죽임: 자식 프로세스가 일을 돌리다 SIGKILL → 다시 돌리면 끝난 조각 건너뜀, 중복·누락 0
static void split_ledger_after_sigkill() {
    const std::string dir = sm_tmpdir();
    const std::string a = sm_numbers(dir + "/a.txt", 30000);
    worker::SplitOptions o;
    o.units = 3;
    o.chunk_kb = 4;
    o.ledger_dir = dir + "/ledger";
    auto job_for = [&](std::atomic<int>& calls, bool die, SmWait& w) {
        worker::SplitJob job;
        job.id = "kill";
        job.files = {dir + "/a.txt"};
        job.ledger = true;
        job.work = [&calls, die](const worker::Chunk& c, std::string_view d) {
            if (die && c.index == 20) ::kill(::getpid(), SIGKILL);
            ++calls;
            return std::string(d);
        };
        job.merge = w.fn();
        return job;
    };
    const pid_t pid = fork();
    if (pid == 0) {
        ThreadWatch watch(std::chrono::milliseconds(10000));
        std::atomic<int> calls{0};
        SmWait w;
        worker::SplitMerge sm("t.kill", o, watch);
        sm.submit(job_for(calls, true, w));
        w.wait(10000);
        _exit(0);
    }
    int st = 0;
    waitpid(pid, &st, 0);
    CHECK(WIFSIGNALED(st) && WTERMSIG(st) == SIGKILL);
    ThreadWatch watch(std::chrono::milliseconds(10000));
    std::atomic<int> calls{0};
    SmWait w;
    worker::SplitMerge sm("t.kill", o, watch);
    CHECK(sm.submit(job_for(calls, false, w)));
    CHECK(w.wait() && w.res.ok && w.res.skipped >= 1);
    CHECK(static_cast<size_t>(calls.load()) + w.res.skipped == w.res.chunks);
    CHECK(sm_join(w.res.parts) == a);
}

// 처리 단위 1 → 4: 처리량이 는다(CPU를 쓰는 조각 일)
static void split_throughput_scales() {
    if (std::thread::hardware_concurrency() < 4) {
        std::printf("skip split_throughput_scales: fewer than 4 CPUs\n");
        return;
    }
    const std::string dir = sm_tmpdir();
    sm_numbers(dir + "/a.txt", 60000);
    auto run = [&](int units) {
        ThreadWatch watch(std::chrono::milliseconds(10000));
        worker::SplitOptions o;
        o.units = units;
        o.chunk_kb = 32;
        o.thread.nice = 0;
        worker::SplitMerge sm("t.speed", o, watch);
        SmWait w;
        worker::SplitJob job;
        job.id = "speed";
        job.files = {dir + "/a.txt"};
        job.work = [](const worker::Chunk&, std::string_view d) {
            std::string h(d);
            for (int i = 0; i < 60; ++i) h = worker::sha256_hex(h + std::string(d));
            return h;
        };
        job.merge = w.fn();
        const auto t0 = std::chrono::steady_clock::now();
        sm.submit(std::move(job));
        w.wait(60000);
        return std::chrono::duration<double>(std::chrono::steady_clock::now() - t0).count();
    };
    const double t1 = run(1), t4 = run(4);
    std::printf("split throughput: 1 unit %.3f s, 4 units %.3f s\n", t1, t4);
    CHECK(t4 < t1 * 0.75);
}
#endif

int main() {
    stream_line_events();
    input_check_runtime();
    command_client_via_entry();
    command_lease();
    manager_link_tools();
    inputs_resolve_and_host();
    guard_table();
    atomic_write_file();
    backoff_grows_with_jitter();
    client_dependency_faults();
    log_budget_and_escape();
    invariant_exits_70();
    stage_deadline_misses();
    host_request_once();
    command_args_checked();
    command_errors_do_not_kill();
    host_guard_and_last_command();
    queue_drop_oldest();
    queue_reject();
    queue_wake_fd();
    queue_partial_drain();
    queue_close();
    realtime_path_allocates_nothing();
    queue_threads();
    watch_and_threads();
    publisher_fanout_and_slow();
    host_dispatch();
    host_legacy_config();
    host_sim_config();
    thread_names();
    peer_subscriber_and_command();
    queue_drop_newest();
    watch_dynamic_registration();
    thread_options();
    mutex_pi();
    stage_options_parse();
    input_stage();
    input_budget();
    output_stage();
    host_stage_config_and_runtime();
    host_handle_exception();
    command_server_timeouts();
    split_sha256_and_plan();
    split_parallel_retry_exact();
    split_fail_cut_reject();
    split_ledger_resume();
#ifndef SM_TSAN
    split_ledger_after_sigkill();
    split_throughput_scales();
#endif
    if (failures) {
        std::printf("%d check(s) failed\n", failures);
        return 1;
    }
    std::printf("all libworker tests passed\n");
    return 0;
}
