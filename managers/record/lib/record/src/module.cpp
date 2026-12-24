#include "record/module.hpp"

#include <poll.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/statvfs.h>
#include <sys/un.h>
#include <unistd.h>

#include <algorithm>
#include <cerrno>
#include <chrono>
#include <cstdlib>
#include <cstring>
#include <fstream>
#include <set>
#include <thread>

#include "worker/config.hpp"
#include "worker/manager_link.hpp"

namespace record {

namespace {

constexpr int kWaitMs = 100;      // 스레드 대기 상한(이보다 오래 막히지 않고 beat)

std::string env_or(const char* name, const std::string& def) {
    const char* v = std::getenv(name);
    return v && *v ? std::string(v) : def;
}

double mono_s() { return mono_ns() / 1e9; }

}  // namespace

Settings read_settings(const worker::Json& config) {
    Settings s;
    const std::string data = env_or("WORKSPACE_DATA", "");
    s.dir = data.empty() ? "records" : data + "/records";
    s.manager_socket = env_or("WORKSPACE_MANAGER_SOCKET", data.empty() ? "manager-logger.sock" : data + "/run/manager-logger.sock");
    worker::check_keys(config, {"dir", "manager_socket", "interval_s", "stopped_interval_s", "max_file_mb", "max_total_mb",
                                "keep_days", "min_free_mb", "fsync_s", "topics", "exclude"});
    worker::read(config, "dir", s.dir);
    worker::read(config, "manager_socket", s.manager_socket);
    worker::read(config, "interval_s", s.interval_s);
    worker::read(config, "stopped_interval_s", s.stopped_interval_s);
    worker::read(config, "keep_days", s.keep_days);
    worker::read(config, "min_free_mb", s.min_free_mb);
    worker::read(config, "max_file_mb", s.max_file_mb);
    worker::read(config, "max_total_mb", s.max_total_mb);
    worker::read(config, "fsync_s", s.fsync_s);
    if (config.contains("topics")) s.topics = Json::parse(config["topics"].dump());
    if (config.contains("exclude")) s.exclude = Json::parse(config["exclude"].dump());
    try {
        TopicRules check;
        check.configure(s.topics, s.exclude);
    } catch (const std::invalid_argument& e) {
        throw worker::ConfigError(e.what());
    }
    worker::require(!s.dir.empty(), "record.dir must not be empty");
    worker::require(s.interval_s > 0, "record.interval_s must be > 0");
    worker::require(s.stopped_interval_s > 0, "record.stopped_interval_s must be > 0");
    worker::require(s.keep_days >= 0 && s.min_free_mb >= 0, "record.keep_days and record.min_free_mb must be >= 0");
    worker::require(s.max_file_mb > 0 && s.max_total_mb >= s.max_file_mb, "record.max_total_mb must be >= max_file_mb > 0");
    worker::require(s.fsync_s >= 0, "record.fsync_s must be >= 0");
    return s;
}

Module::Module() = default;
Module::~Module() { stop(); }

void Module::configure(const worker::Json& config) {
    s_ = read_settings(config);
    rules_.configure(s_.topics, s_.exclude);
}

void Module::start(worker::Host& host) {
    host_ = &host;
    boot_ = boot_id();
    many_ = std::make_unique<worker::ManyInputs>("", host.id());
    platform_ = std::make_unique<PlatformRecorder>(s_.interval_s, s_.stopped_interval_s);
    file_ = std::make_unique<RecordFile>(s_.dir, static_cast<uint64_t>(s_.max_file_mb * 1048576),
                                         static_cast<uint64_t>(s_.max_total_mb * 1048576), s_.fsync_s, boot_);
    file_->set_retention(s_.keep_days * 86400, static_cast<uint64_t>(s_.min_free_mb * 1048576));  // 쓰는 스레드가 뜨기 전
    {
        std::lock_guard<std::mutex> lock(info_mu_);
        path_ = file_->path();
    }
    Json start = Json::object();
    start["type"] = "logger";
    start["event"] = "start";
    start["pid"] = static_cast<long long>(::getpid());
    // 이 기록을 낸 판(기준 U2): 제품은 설치한 판(workspace-start.sh 가 VERSION 을 넘김), 개발 워크스페이스는 없음
    if (const std::string rel = env_or("WORKSPACE_RELEASE", ""); !rel.empty()) start["release"] = rel;
    put(start);

    auto& watch = host.watch();
    write_thread_ = std::make_unique<worker::WorkerThread>("record.write", watch, [this](worker::WorkerThread& t) { run_write(t); });
    // 찾기: 분할·병합(아키텍처 기준 B18). 큰 기록 폴더를 처리 단위 여럿이 조각으로 나눠 훑음. 단위 수·조각 크기는 설정 "split"
    worker::SplitOptions fo;
    fo.units = 2;
    fo.chunk_kb = 4096;
    fo.queue = 4;  // 예전 찾기 큐와 같음(넘치면 busy)
    finder_ = &host.split("record.find", fo);
    worker::ManagerSubscription::Options po;
    po.socket = s_.manager_socket;
    po.topics = {"workers", "manager", "commands"};
    po.period_ms = static_cast<int>(s_.interval_s * 1000);
    po.retry_sec = 2.0;  // 예전 logger와 같음
    po.thread_name = "record.pm";
    pm_ = std::make_unique<worker::ManagerSubscription>(watch, po);
    write_thread_->start();
    pm_->start();
    sync_subs();
}

void Module::put(const Json& rec) { put(rec, mono_ns()); }

void Module::put(const Json& rec, int64_t t_mono_ns) {
    std::string line = make_line(rec, now_iso(), t_mono_ns);
    if (!write_q_.push(std::move(line))) drops_.fetch_add(1);
}

void Module::sync_subs() {
    if (!many_ || !host_ || !many_->refresh()) return;
    std::set<std::string> want;
    for (const auto& id : many_->workers("streams")) want.insert(id);
    for (auto it = subs_.begin(); it != subs_.end();) {
        if (want.count(it->first)) {
            ++it;
            continue;
        }
        it->second->stop();
        rules_.forget(it->first);
        it = subs_.erase(it);
    }
    for (const auto& id : want) {
        if (subs_.count(id)) continue;
        worker::Subscriber::Options o;
        o.thread_name = ("rs." + id).substr(0, 15);
        o.retry_sec = 1.0;
        auto sub = std::make_unique<worker::Subscriber>(host_->watch(), id, o);
        sub->start();
        subs_[id] = std::move(sub);
    }
}

void Module::on_timer(worker::TimePoint now) {
    (void)now;
    sync_subs();
}

void Module::add_pollfds(std::vector<pollfd>& fds) {
    if (pm_) fds.push_back({pm_->wake_fd(), POLLIN, 0});
    fds.push_back({found_q_.wake_fd(), POLLIN, 0});
    for (const auto& [id, sub] : subs_) fds.push_back({sub->wake_fd(), POLLIN, 0});
}

void Module::on_poll(const std::vector<pollfd>& fds, worker::TimePoint now) {
    (void)fds;
    (void)now;
    drain();
}

// 워커 등록부의 기록 주기(design.md 4.2): 워커 상태 integration.record. 바뀌었을 때만 규칙을 다시 짬
void Module::note_declared(const Json& msg) {
    const std::string ev = msg.value("event", "");
    if ((ev != "worker_status" && ev != "worker_removed") || !msg.contains("data") || !msg["data"].is_object()) return;
    const auto& d = msg["data"];
    const std::string id = d.value("id", "");
    if (id.empty()) return;
    Json rec;
    if (ev == "worker_status" && d.contains("integration") && d["integration"].is_object() && d["integration"].contains("record"))
        rec = Json::parse(d["integration"]["record"].dump());
    const bool has = rec.is_array() && !rec.empty();
    auto it = declared_.find(id);
    if (has ? (it != declared_.end() && it->second == rec) : it == declared_.end()) return;
    if (has) declared_[id] = rec;
    else declared_.erase(id);
    rules_.set_declared(declared_);
}

void Module::drain() {
    while (auto ev = pm_ ? pm_->next() : std::nullopt) try {
        switch (ev->kind) {
        case worker::ManagerSubscription::Event::Connected:
            pm_link_ = true;
            put(platform_->connected());
            break;
        case worker::ManagerSubscription::Event::Down:
            pm_link_ = false;
            for (const auto& r : platform_->disconnected(ev->reason)) put(r);
            break;
        case worker::ManagerSubscription::Event::Line:
            for (const auto& r : platform_->handle(ev->msg, mono_s())) put(r);
            note_declared(ev->msg);
            break;
        }
    } catch (const nlohmann::json::exception& e) {
        pm_->malformed(e);  // 안쪽 칸의 형이 다른 사건은 버린다(세고 로그 한 줄) — 깨진 사건이 매니저를 죽이지 않게
    }
    for (auto& [id, sub] : subs_) {
        while (auto u = sub->next()) {
            if (u->down) {
                rules_.forget(id);  // 다시 붙으면 kf부터 바로 남김
                continue;
            }
            const Json topics = Json::parse(u->topics.dump()), events = Json::parse(u->events.dump());
            for (auto& r : rules_.records(id, topics, events, u->kf, mono_ns())) {
                (r.rec["type"] == "event" ? events_ : topics_) += 1;
                put(r.rec, r.t_mono_ns);
            }
        }
    }
    while (auto res = found_q_.try_pop()) {
        auto it = pending_.find(res->id);
        if (it == pending_.end()) continue;
        if (res->result.contains("error")) it->second(worker::error_reply("failed", res->result["error"].get<std::string>()));
        else it->second(worker::ok_reply(worker::Json::parse(res->result.dump())));
        pending_.erase(it);
    }
}

bool Module::handle(const std::string& cmd, const worker::Json& args, worker::Reply reply) {
    if (cmd != "find" && cmd != "counts") return false;
    const bool count = cmd == "counts";  // 종류별 횟수(design.md 2.5): 같은 처리 단위로 훑고 조각마다 센 것을 더함
    const uint64_t id = next_find_++;
    const FindQuery q = parse_find(Json::parse(args.is_object() ? args.dump() : "{}"), boot_);
    worker::SplitJob job;
    job.id = (count ? "counts-" : "find-") + std::to_string(id);
    job.files = find_candidates(s_.dir, q);  // 이름만(readdir)
    job.select = [q](std::vector<std::string>& files) { find_prune(q, files); };  // 시간 범위 밖 파일은 열지 않음
    job.work = [q, count](const worker::Chunk&, std::string_view data) { return count ? count_chunk(q, data) : find_chunk(q, data); };
    job.enough = [count, limit = q.limit, n = int64_t{0}](size_t, const std::string& part) mutable {
        if (count) return false;  // 세기는 끝까지
        n += static_cast<int64_t>(std::count(part.begin(), part.end(), '\n'));
        return n > limit;  // limit을 넘으면 뒤 조각은 안 봄(more = true)
    };
    job.merge = [this, id, q, count](worker::SplitResult&& r) {
        finds_.fetch_add(1);
        Json out = !r.ok ? Json{{"error", r.error}} : count ? counts_merge(r.parts, r.files) : find_merge(q, r.parts, r.files);
        found_q_.push(FindResult{id, std::move(out)});
    };
    if (!finder_ || !finder_->submit(std::move(job))) {
        reply(worker::error_reply("busy", "too many find requests"));
        return true;
    }
    pending_[id] = std::move(reply);
    return true;
}

void Module::run_write(worker::WorkerThread& t) {
    double next_df = 0;
    auto write_one = [this](const std::string& line) {
        std::string err;
        if (file_->write(line, &err)) {
            lines_.fetch_add(1);
            bytes_.fetch_add(line.size());
        } else {
            write_errors_.fetch_add(1);
            drops_.fetch_add(1);
            std::lock_guard<std::mutex> lock(info_mu_);
            last_error_ = err;
        }
        std::lock_guard<std::mutex> lock(info_mu_);
        path_ = file_->path();
    };
    while (!t.stopping()) {
        t.beat();
        if (auto line = write_q_.pop_for(std::chrono::milliseconds(kWaitMs))) write_one(*line);
        const double now = mono_s();
        if (now >= next_df) {
            struct statvfs v {};
            if (::statvfs(s_.dir.c_str(), &v) == 0)
                disk_free_mb_ = static_cast<long long>(static_cast<double>(v.f_bavail) * v.f_frsize / 1048576);
            next_df = now + 1.0;
        }
    }
    while (auto line = write_q_.try_pop()) write_one(*line);  // 끝날 때 남은 줄을 모두 쓴다
    file_->close();
}

worker::Json Module::status() const {
    std::lock_guard<std::mutex> lock(info_mu_);
    return worker::Json{{"file", path_},           {"lines", lines_.load()}, {"bytes", bytes_.load()},
                        {"drops", drops_.load()},  {"pm_link", pm_link_.load()},
                        {"last_error", last_error_.empty() ? worker::Json() : worker::Json(last_error_)}};
}

void Module::metrics(worker::Metrics& m) const {
    m.set("lines", lines_.load());
    m.set("bytes", bytes_.load());
    m.set("drops", drops_.load());
    m.set("files", file_ ? file_->files_opened() : uint64_t{0});
    m.set("removed_size", file_ ? file_->removed_size() : uint64_t{0});  // 지운 파일(까닭별, retention.md)
    m.set("removed_age", file_ ? file_->removed_age() : uint64_t{0});
    m.set("removed_free", file_ ? file_->removed_free() : uint64_t{0});
    m.set("write_errors", write_errors_.load());
    m.set("pm_link", pm_link_.load());
    m.set("disk_free_mb", disk_free_mb_.load());
    m.set("finds", finds_.load());
    int up = 0;
    for (const auto& [id, sub] : subs_) up += sub->connected() ? 1 : 0;
    m.set("subs", static_cast<long long>(subs_.size()));
    m.set("subs_up", up);
    m.set("topics", topics_);
    m.set("events", events_);
}

bool Module::failed(std::string* why) const {
    if (pm_ && pm_->thread().failed()) {
        if (why) *why = pm_->thread().name() + ": " + pm_->thread().error();
        return true;
    }
    for (const auto* th : {write_thread_.get()}) {
        if (th && th->failed()) {
            if (why) *why = th->name() + ": " + th->error();
            return true;
        }
    }
    return false;
}

void Module::stop() {
    for (auto& [id, sub] : subs_) sub->stop();
    if (platform_) drain();  // 구독에서 이미 받은 것도 남긴다
    subs_.clear();
    if (pm_) {
        pm_->stop();
    }
    finder_ = nullptr;  // 호스트가 이미 멈춤
    if (write_thread_) {
        if (platform_) drain();  // 구독에서 이미 받은 것도 남긴다
        Json stop = Json::object();
        stop["type"] = "logger";
        stop["event"] = "stop";
        put(stop);
        write_thread_->request_stop();
        write_thread_->join();  // 남은 줄을 쓰고 닫는다
        write_thread_.reset();
    }
    for (auto& [id, reply] : pending_) reply(worker::error_reply("unavailable", "stopping"));
    pending_.clear();
}

}  // namespace record
