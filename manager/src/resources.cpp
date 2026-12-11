#include "resources.hpp"
#include "worker/clock.hpp"

#include <dirent.h>
#include <fcntl.h>
#include <sys/eventfd.h>
#include <sys/socket.h>
#include <sys/un.h>
#include <unistd.h>

#include <chrono>
#include <cmath>
#include <cstddef>
#include <cstdlib>
#include <cstring>
#include <thread>

#include "log.hpp"

namespace pm {

namespace {

double mono_now() { return worker::mono_s(); }  // worker/clock.hpp

bool read_small(const char* path, std::string& out) {
    const int fd = ::open(path, O_RDONLY | O_CLOEXEC);
    if (fd < 0) return false;
    char buf[1024];
    const ssize_t n = ::read(fd, buf, sizeof buf);
    ::close(fd);
    if (n <= 0) return false;
    out.assign(buf, static_cast<size_t>(n));
    return true;
}

double round1(double x) { return std::round(x * 10.0) / 10.0; }

struct Stat {
    int pgrp = 0;
    long long ticks = 0, rss = 0, threads = 0;
};

// /proc/<pid>/stat 한 줄. comm에 공백·괄호가 있을 수 있어 마지막 ')' 뒤부터 센다(그 뒤 첫 칸이 3번째 칸 state).
// 문자열 스트림을 쓰지 않고 칸을 건너뛰며 숫자만 읽는다(1초마다 여러 번 부르므로)
bool read_stat(int pid, Stat& st) {
    char path[64];
    std::snprintf(path, sizeof path, "/proc/%d/stat", pid);
    std::string data;
    if (!read_small(path, data)) return false;
    const size_t p = data.rfind(')');
    if (p == std::string::npos || p + 2 >= data.size()) return false;
    const char* s = data.c_str() + p + 2;
    long long f[22] = {};  // f[0] = 3번째 칸
    for (int i = 0; i < 22; ++i) {
        while (*s == ' ') ++s;
        if (!*s) return false;
        char* end = nullptr;
        f[i] = std::strtoll(s, &end, 10);
        if (end == s) {  // 숫자가 아닌 칸(state 글자): 건너뜀
            while (*s && *s != ' ') ++s;
        } else {
            s = end;
        }
    }
    st.pgrp = static_cast<int>(f[2]);  // 5: pgrp
    st.ticks = f[11] + f[12];          // 14 utime, 15 stime
    st.threads = f[17];                // 20 num_threads
    st.rss = f[21];                    // 24 rss
    return true;
}

}  // namespace

std::map<int, Json> ResourceSampler::sample(const std::vector<int>& pgids, double now) {
    static const long clk = ::sysconf(_SC_CLK_TCK);
    static const long page = ::sysconf(_SC_PAGESIZE);
    struct Acc {
        long long ticks = 0, rss = 0, procs = 0, threads = 0;
    };
    std::map<int, Acc> totals;
    for (int g : pgids) totals[g];
    std::map<int, Json> out;
    if (totals.empty()) {
        prev_.clear();
        members_.clear();
        return out;
    }
    // 빠진 그룹은 잊고, 새 그룹이 있으면 전체 훑기
    bool full = now - last_full_ >= kFullScanS;
    for (auto it = members_.begin(); it != members_.end();) it = totals.count(it->first) ? std::next(it) : members_.erase(it);
    for (const auto& kv : totals)
        if (!members_.count(kv.first)) full = true;

    Stat st;
    if (!full) {
        // 기억한 pid만 읽는다. 하나라도 사라졌거나 그룹을 옮겼으면 이번에 전체 훑기로 바꾼다
        for (auto& [g, pids] : members_) {
            Acc& a = totals[g];
            for (int pid : pids) {
                if (!read_stat(pid, st) || st.pgrp != g) {
                    full = true;
                    break;
                }
                a.ticks += st.ticks;
                a.rss += st.rss;
                a.procs += 1;
                a.threads += st.threads;
            }
            if (full) break;
        }
    }
    if (full) {
        for (auto& kv : totals) kv.second = Acc{};
        members_.clear();
        for (const auto& kv : totals) members_[kv.first];
        if (DIR* d = ::opendir("/proc")) {
            while (dirent* e = ::readdir(d)) {
                if (e->d_name[0] < '0' || e->d_name[0] > '9') continue;
                const int pid = std::atoi(e->d_name);
                if (!read_stat(pid, st)) continue;
                auto it = totals.find(st.pgrp);
                if (it == totals.end()) continue;
                it->second.ticks += st.ticks;
                it->second.rss += st.rss;
                it->second.procs += 1;
                it->second.threads += st.threads;
                members_[st.pgrp].push_back(pid);
            }
            ::closedir(d);
        }
        last_full_ = now;
        ++full_scans_;
    }
    std::map<int, std::pair<long long, double>> next;
    for (const auto& [g, a] : totals) {
        Json cpu = nullptr;
        auto pv = prev_.find(g);
        if (pv != prev_.end() && now > pv->second.second)
            cpu = round1(static_cast<double>(std::max(a.ticks - pv->second.first, 0LL)) / clk / (now - pv->second.second) * 100.0);
        next[g] = {a.ticks, now};
        Json u = Json::object();
        u["cpu_pct"] = cpu;
        u["rss_mb"] = round1(static_cast<double>(a.rss) * page / (1024.0 * 1024.0));
        u["procs"] = a.procs;
        u["threads"] = a.threads;
        out[g] = u;
    }
    prev_ = std::move(next);
    return out;
}

Resources::Resources(worker::ThreadWatch& watch)
    : watch_(watch), thread_("pm.res", watch, [this](worker::WorkerThread& t) { run(t); }) {
    efd_ = ::eventfd(0, EFD_NONBLOCK | EFD_CLOEXEC);
}

Resources::~Resources() {
    stop();
    if (efd_ >= 0) ::close(efd_);
}

void Resources::start() { thread_.start(); }

void Resources::stop() {
    thread_.request_stop();
    thread_.join();
}

void Resources::set_pgids(std::vector<int> pgids) {
    std::lock_guard<std::mutex> lock(mu_);
    pgids_ = std::move(pgids);
}

bool Resources::take(std::map<int, Json>& out) {
    uint64_t v;
    [[maybe_unused]] ssize_t n = ::read(efd_, &v, sizeof v);
    std::lock_guard<std::mutex> lock(mu_);
    if (!fresh_) return false;
    out = std::move(latest_);
    latest_.clear();
    fresh_ = false;
    return true;
}

void Resources::run(worker::WorkerThread& t) {
    ResourceSampler sampler;
    double next = mono_now();
    // 이 루프는 0.1 s마다 돈다. 한 바퀴 사이가 멈춤 상한을 넘었으면 프로세스 전체가 멈췄던 것(SIGSTOP·스케줄 굶김)이다.
    // 다른 스레드 beat만 보면, 풀리는 순간 그쪽이 먼저 beat해 놓칠 수 있다(경쟁). 시계는 CLOCK_MONOTONIC(절전 시간은 안 셈)
    const double stall_s = std::chrono::duration<double>(watch_.stall_after()).count();
    double prev = next;
    while (!t.stopping()) {
        const double now = mono_now();
        if (now - prev > stall_s) {
            PM_ERROR("process stalled for %.1fs; exiting", now - prev);
            ::_exit(4);
        }
        prev = now;
        t.beat();
        if (now < next) {
            // 짧게 나눠 자며 beat(멈춤 감지 3 s보다 훨씬 짧게)
            std::this_thread::sleep_for(std::chrono::milliseconds(std::min(100, static_cast<int>((next - now) * 1000) + 1)));
            continue;
        }
        next = now + 1.0;
        std::vector<int> pgids;
        {
            std::lock_guard<std::mutex> lock(mu_);
            pgids = pgids_;
        }
        auto got = sampler.sample(pgids, mono_now());
        {
            std::lock_guard<std::mutex> lock(mu_);
            latest_ = std::move(got);
            fresh_ = true;
        }
        const uint64_t one = 1;
        [[maybe_unused]] ssize_t n = ::write(efd_, &one, sizeof one);
        // 루프나 다른 스레드가 멈춤 상한(3 s)을 넘으면 기록하고 끝낸다 → 시작 셸이 워크스페이스를 내린다(6.3)
        std::string who;
        if (!watch_.all_alive(worker::ThreadWatch::Clock::now(), &who)) {
            PM_ERROR("thread stalled: %s; exiting", who.c_str());
            ::_exit(4);
        }
        // 다 살아 있을 때만 systemd 워치독을 먹인다 — 이 스레드가 멈추거나 위에서 끝나면 끊겨 systemd 가 서비스를 다시 띄운다
        if (!notify_.empty() && !systemd_notify(notify_, "WATCHDOG=1")) PM_WARN("systemd watchdog ping failed (%s)", notify_.c_str());
    }
}

bool systemd_notify(const std::string& socket_path, const std::string& msg) {
    if (socket_path.empty() || socket_path.size() >= sizeof(sockaddr_un::sun_path)) return false;
    const int fd = ::socket(AF_UNIX, SOCK_DGRAM | SOCK_CLOEXEC, 0);
    if (fd < 0) return false;
    sockaddr_un addr{};
    addr.sun_family = AF_UNIX;
    std::memcpy(addr.sun_path, socket_path.data(), socket_path.size());
    if (addr.sun_path[0] == '@') addr.sun_path[0] = '\0';  // 추상 소켓
    const socklen_t len = static_cast<socklen_t>(offsetof(sockaddr_un, sun_path) + socket_path.size());
    const bool ok = ::sendto(fd, msg.data(), msg.size(), MSG_NOSIGNAL, reinterpret_cast<sockaddr*>(&addr), len) ==
                    static_cast<ssize_t>(msg.size());
    ::close(fd);
    return ok;
}

}  // namespace pm
