#include <sys/stat.h>
#include <syslog.h>

#include <cstdio>
#include <cstdlib>
#include <fstream>
#include "mission/module.hpp"
#include "worker/workspace.hpp"

#include <algorithm>
#include <cstdint>

#include <poll.h>

#include <chrono>
#include <ctime>
#include <set>
#include <stdexcept>

#include "worker/client.hpp"
#include "worker/clock.hpp"
#include "worker/config.hpp"

namespace mission {

namespace {

constexpr int kWaitMs = 100;

using worker::mono_ns;  // 시계는 worker/clock.hpp 하나
using worker::unix_s;

}  // namespace

void Module::configure(const worker::Json& config) {
    worker::check_keys(config, {"queue", "command_timeout_ms", "total_timeout_ms", "idle_close_s", "priority", "conditions"});
    Settings s;
    int queue = static_cast<int>(s.queue);
    worker::read(config, "queue", queue);
    worker::read(config, "command_timeout_ms", s.command_timeout_ms);
    worker::read(config, "total_timeout_ms", s.total_timeout_ms);
    worker::read(config, "idle_close_s", s.idle_close_s);
    worker::require(queue >= 0 && queue <= 64, "mission.queue must be 0..64");
    worker::require(s.command_timeout_ms >= 100, "mission.command_timeout_ms must be >= 100");
    worker::require(s.total_timeout_ms >= s.command_timeout_ms, "mission.total_timeout_ms must be >= command_timeout_ms");
    worker::require(s.idle_close_s > 0, "mission.idle_close_s must be > 0");
    s.queue = static_cast<size_t>(queue);
    try {
        s.priority = priority_from_config(config.contains("priority") ? config["priority"] : Json());
        s.conditions = conditions_from_config(config.contains("conditions") ? config["conditions"] : Json());
    } catch (const worker::ConfigError&) {
        throw;
    } catch (const std::exception& e) {
        worker::require(false, e.what());
    }
    s_ = s;
}

void Module::start(worker::Host& host) {
    ::openlog("mission-manager", LOG_PID, LOG_USER);  // 감사 줄을 시스템 저널로(앱 계정은 지우지 못한다)
    if (const char* pf = std::getenv("WORKSPACE_PEERS_FILE"); pf && *pf) peers_file_ = pf;
    host_ = &host;
    disp_ = std::make_unique<Dispatcher>(s_.queue, static_cast<int64_t>(s_.total_timeout_ms) * 1000000);
    disp_->set_rules(s_.priority);
    worker::Publisher::Options po;
    po.thread_name = "mission.pub";
    pub_ = std::make_unique<worker::Publisher>(host.watch(), po);
    std::string error;
    if (!pub_->open(host.stream_socket(), &error)) throw std::runtime_error("stream: " + error);
    worker::ManagerSubscription::Options mo;
    mo.topics = {"workers", "manager"};  // manager: 모드(access_mode, 명령 조건·advisory, docs/modes.md). 빠뜨리면 모드를 몰라 운용처럼 막음
    mo.thread_name = "mission.pm";
    pm_ = std::make_unique<worker::ManagerSubscription>(host.watch(), mo);
    pm_->start();
    io_thread_ = std::make_unique<worker::WorkerThread>("mission.io", host.watch(), [this](worker::WorkerThread& t) { run_io(t); });
    io_thread_->start();
}

// 계약 읽기: 코어가 준 워커 목록마다 Manager API get_io(막힐 수 있어 코어 밖에서)
void Module::run_io(worker::WorkerThread& t) {
    while (!t.stopping()) {
        t.beat();
        auto want = io_want_.pop_for(std::chrono::milliseconds(kWaitMs));
        if (!want) continue;
        std::map<std::string, Contract> got;
        for (const auto& id : *want) {
            if (t.stopping()) break;
            t.beat();
            const Json r = worker::manager_call(Json{{"op", "get_io"}, {"id", id}}, std::chrono::milliseconds(1500));
            if (r.is_object() && r.value("ok", false) && r.contains("data")) got[id] = contract_from_io(r["data"]);
            else got[id] = Contract{};  // 계약 없음: 모든 명령이 self
        }
        io_got_.push(std::move(got));
    }
}

void Module::add_pollfds(std::vector<pollfd>& fds) {
    if (pm_) fds.push_back({pm_->wake_fd(), POLLIN, 0});
    fds.push_back({io_got_.wake_fd(), POLLIN, 0});
    for (const auto& [k, l] : lanes_)
        if (l.client) fds.push_back({l.client->wake_fd(), POLLIN, 0});
    for (const auto& [k, l] : fast_)
        if (l.client) fds.push_back({l.client->wake_fd(), POLLIN, 0});
}

void Module::on_poll(const std::vector<pollfd>& fds, worker::TimePoint now) {
    (void)fds;
    drain();
    publish(now, false);
}

void Module::drain() {
    while (auto ev = pm_ ? pm_->next() : std::nullopt) try {
        if (ev->kind != worker::ManagerSubscription::Event::Line) continue;
        const std::string e = ev->msg.value("event", "");
        if (e == "worker_status" && ev->msg.contains("data")) {
            const auto& d = ev->msg["data"];
            const std::string id = d.value("id", "");
            if (id.empty()) continue;
            if (!states_.count(id)) ids_changed_ = true;
            states_[id] = d.value("actual_state", "");
            world_.state[id] = states_[id];
            if (d.contains("metrics") && d["metrics"].is_object()) world_.metrics[id] = d["metrics"];
            else world_.metrics.erase(id);
        } else if (e == "manager_status" && ev->msg.contains("data") && ev->msg["data"].is_object()) {
            world_.mode = ev->msg["data"].value("access_mode", world_.mode);
        } else if (e == "worker_removed" && ev->msg.contains("data")) {
            const std::string id = ev->msg["data"].value("id", "");
            states_.erase(id);
            world_.state.erase(id);
            world_.metrics.erase(id);
            ids_changed_ = true;
        }
    } catch (const nlohmann::json::exception& e) {
        pm_->malformed(e);  // 안쪽 칸의 형이 다른 사건은 버린다(세고 로그 한 줄) — 깨진 사건이 매니저를 죽이지 않게
    }
    while (auto got = io_got_.try_pop())
        for (auto& [id, c] : *got) contracts_[id] = std::move(c);
    for (auto& [key, lane] : lanes_) {
        if (!lane.client) continue;
        while (auto rep = lane.client->next()) {
            if (rep->id != lane.client_id) continue;  // 지난 것(시간 초과 뒤 늦게 온 응답 등)
            const uint64_t rid = lane.request_id;
            lane.client_id = lane.request_id = 0;
            const Json resp = rep->response;
            const std::string code = resp.is_object() && resp.contains("error") ? resp["error"].value("code", "") : "";
            if (code == "timeout") {
                ++timeouts_;
                event("warning", "command_timeout", key + ": no answer", {{"lane", key}});
            }
            finish(rid, resp);
            dirty_ = true;
            if (auto next = disp_->done(key, mono_ns())) send_now(*next);
            flush_refused();
        }
    }
    for (auto& [target, lane] : fast_) {
        if (!lane.client) continue;
        while (auto rep = lane.client->next()) {
            auto it = lane.pending.find(rep->id);
            if (it == lane.pending.end()) continue;
            const uint64_t rid = it->second;
            lane.pending.erase(it);
            finish(rid, rep->response);
            dirty_ = true;
        }
    }
}

void Module::send_now(const Request& r) {
    Lane& lane = lanes_[r.key()];
    if (!lane.client) {
        worker::CommandClient::Options o;
        o.thread_name = ("mc." + r.key()).substr(0, 15);
        o.timeout_ms = s_.command_timeout_ms;
        o.queue = 2;
        o.via_entry = false;  // 입구 자신: 워커로 바로
        lane.client = std::make_unique<worker::CommandClient>(host_->watch(), r.target, o);
        lane.client->start();
    }
    lane.last_used = worker::Clock::now();
    Json envelope = Json::object();
    if (!r.origin.empty()) envelope["origin"] = r.origin;
    const uint64_t cid = lane.client->send(r.cmd, r.args, envelope);
    if (cid == 0) {  // 큐가 참(일어나지 않아야 함: 한 번에 하나)
        finish(r.id, worker::error_reply("busy", r.key() + ": command thread busy"));
        if (auto next = disp_->done(r.key(), mono_ns())) send_now(*next);
        return;
    }
    lane.client_id = cid;
    lane.request_id = r.id;
    ++sent_;
    dirty_ = true;
}

void Module::send_fast(const Request& r) {
    FastLane& lane = fast_[r.target];
    if (!lane.client) {
        worker::CommandClient::Options o;
        o.thread_name = ("mf." + r.target).substr(0, 15);
        o.timeout_ms = 1000;
        o.queue = 8;
        o.via_entry = false;
        lane.client = std::make_unique<worker::CommandClient>(host_->watch(), r.target, o);
        lane.client->start();
    }
    lane.last_used = worker::Clock::now();
    Json envelope = Json::object();
    if (!r.origin.empty()) envelope["origin"] = r.origin;
    const uint64_t cid = lane.client->send(r.cmd, r.args, envelope);
    if (cid == 0) {
        ++busy_;
        finish(r.id, worker::error_reply("busy", r.target + ": fast lane full"));
        return;
    }
    lane.pending[cid] = r.id;
    ++fast_sent_;
    dirty_ = true;
}

void Module::flush_refused() {
    if (!disp_) return;
    for (auto& [r, why] : disp_->refused()) {
        const bool pre = why.rfind("preempted", 0) == 0;
        ++(pre ? preempted_ : held_);
        event("warning", pre ? "command_preempted" : "command_held", r.key() + ": " + r.cmd + " from " + r.origin + " " + why,
              {{"lane", r.key()}, {"cmd", r.cmd}, {"origin", r.origin}});
        finish(r.id, worker::error_reply("busy", r.key() + ": " + why));
        dirty_ = true;
    }
}

void Module::refresh_access() {
    if (peers_file_.empty()) return;
    struct stat st{};
    if (::stat(peers_file_.c_str(), &st) != 0) return;
    const long long m = static_cast<long long>(st.st_mtim.tv_sec) * 1000000000LL + st.st_mtim.tv_nsec;
    if (m == peers_mtime_ns_) return;
    try {
        std::ifstream in(peers_file_);
        access_ = access_from_peers(Json::parse(in));
        peers_mtime_ns_ = m;
    } catch (const std::exception&) {
        // 쓰는 중이었을 수 있음: 다음 명령 때 다시(지난 표 그대로)
    }
}

void Module::finish(uint64_t request_id, const Json& response) {
    auto it = replies_.find(request_id);
    if (it == replies_.end()) return;
    it->second(response);
    replies_.erase(it);
    deadlines_.erase(request_id);
}

void Module::event(const std::string& severity, const std::string& code, const std::string& text, const Json& detail) {
    pending_events_.push_back({{"seq", ++ev_seq_}, {"t_mono_ns", mono_ns()}, {"t_unix", unix_s()},
                               {"source", "mission-manager.mission"}, {"severity", severity}, {"code", code},
                               {"text", text}, {"detail", detail}});
    if (pending_events_.size() > 64) pending_events_.erase(pending_events_.begin());
    dirty_ = true;
}

bool Module::handle(const std::string& cmd, const worker::Json& args, worker::Reply reply) {
    if (cmd == "get_queues") {
        reply(worker::ok_reply({{"queues", disp_ ? disp_->snapshot(mono_ns()) : Json::object()},
                                {"sent", sent_}, {"busy", busy_}, {"timeouts", timeouts_}}));
        return true;
    }
    if (cmd != "send") return false;
    if (!args.is_object() || !args.contains("target") || !args["target"].is_string() || !args.contains("cmd") ||
        !args["cmd"].is_string()) {
        reply(worker::error_reply("bad_request", "args must be {\"target\": \"<worker>\", \"cmd\": \"...\", \"args\": {...}}"));
        return true;
    }
    if (!worker::valid_worker_id(args["target"].get<std::string>())) {  // 대상 이름이 소켓 경로가 된다(기준 I4)
        reply(worker::error_reply("bad_request", "target must be a worker id (a-z 0-9 _ -, 1~64)"));
        return true;
    }
    // deadline_ms: 보낸 곳(게이트웨이)이 답을 기다리는 남은 시간. 그보다 늦은 답은 받을 곳이 없다(기준 B13)
    int64_t deadline_ms = 0;
    if (args.contains("deadline_ms")) {
        if (!args["deadline_ms"].is_number_integer() || args["deadline_ms"].get<int64_t>() < 1 ||
            args["deadline_ms"].get<int64_t>() > 600000) {
            reply(worker::error_reply("bad_request", "deadline_ms must be an integer 1..600000"));
            return true;
        }
        deadline_ms = args["deadline_ms"].get<int64_t>();
    }
    Request r;
    r.target = args["target"].get<std::string>();
    r.cmd = args["cmd"].get<std::string>();
    r.args = args.contains("args") && args["args"].is_object() ? args["args"] : Json::object();
    r.origin = host_ ? host_->current_from() : "";
    {  // 감사(기준 S6): 이 명령의 답(거절·시간 초과 포함)이 나갈 때 한 줄 — 시스템 저널과 워커 로그
        const auto t0 = std::chrono::steady_clock::now();
        reply = [inner = std::move(reply), origin = r.origin, target = r.target, cmd = r.cmd, t0](const Json& resp) {
            const double ms = std::chrono::duration<double, std::milli>(std::chrono::steady_clock::now() - t0).count();
            const std::string line = audit_line(origin, target, cmd, resp, ms);
            ::syslog(LOG_INFO, "%s", line.c_str());
            std::fprintf(stderr, "mission: %s\n", line.c_str());
            inner(resp);
        };
    }
    if (r.target == (host_ ? host_->id() : "")) {
        reply(worker::error_reply("bad_request", "mission cannot send to itself"));
        return true;
    }
    auto st = states_.find(r.target);
    if (st != states_.end() && st->second != "running") {
        ++unavailable_;
        reply(worker::error_reply("unavailable", r.target + " is not running (" + st->second + ")"));
        return true;
    }
    auto c = contracts_.find(r.target);
    const Contract* contract = c == contracts_.end() ? nullptr : &c->second;
    refresh_access();
    if (check_access(access_, r.origin, r.target, r.cmd, r.args, contract) == Verdict::Deny) {
        ++forbidden_;
        dirty_ = true;
        const auto now = worker::Clock::now();
        auto& last = denied_at_[r.origin + "\x1f" + r.target + "." + r.cmd];
        if (last == worker::TimePoint{} || now - last >= std::chrono::seconds(10)) {
            last = now;
            event("warning", "command_forbidden", r.origin + " may not send " + r.cmd + " to " + r.target,
                  {{"origin", r.origin}, {"target", r.target}, {"cmd", r.cmd}});
        }
        reply(worker::error_reply("forbidden", r.origin + " is not allowed to send " + r.cmd + " to " + r.target));
        return true;
    }
    r.role = role_of(contract, r.cmd);
    r.id = ++next_id_;
    r.enq_ns = mono_ns();
    if (deadline_ms > 0) r.deadline_ns = r.enq_ns + deadline_ms * 1000000;
    r.priority = s_.priority.priority_of(r.origin);
    if (fast_command(contract, r.cmd)) {  // 큐를 기다리지 않음(external-link.md 5장)
        replies_[r.id] = std::move(reply);
        if (r.deadline_ns) deadlines_[r.id] = r.deadline_ns;
        send_fast(r);
        return true;
    }
    if (auto why = check_conditions(s_.conditions, world_, r); why && world_.mode == "development") {
        // 워크스페이스(늘 개발, docs/modes.md): 막지 않고 보내되 응답에 advisory "운용이었으면 막힘"
        ++would_block_;
        dirty_ = true;
        event("notice", "command_would_block", r.target + " " + r.cmd + " from " + r.origin + ": " + *why,
              {{"target", r.target}, {"cmd", r.cmd}, {"origin", r.origin}, {"reason", *why}});
        std::string cond = why->rfind("condition ", 0) == 0 ? why->substr(10, why->find(':') - 10) : std::string();
        const Json adv = {{"code", "forbidden"}, {"message", *why}, {"condition", cond}};
        reply = [inner = std::move(reply), adv](const Json& resp) {
            Json out = resp;
            if (out.is_object()) out["advisory"] = adv;
            inner(out);
        };
    } else if (why) {  // 명령 조건(conditions.md): 운용(제품)이면 막음
        ++blocked_;
        dirty_ = true;
        event("warning", "command_blocked", r.target + " " + r.cmd + " from " + r.origin + ": " + *why,
              {{"target", r.target}, {"cmd", r.cmd}, {"origin", r.origin}, {"reason", *why}});
        reply(worker::error_reply("forbidden", *why));
        return true;
    }
    switch (disp_->submit(r)) {
    case Dispatcher::Admit::Held:
        ++held_;
        event("warning", "command_held", r.key() + ": " + r.cmd + " from " + r.origin + " refused (held)",
              {{"lane", r.key()}, {"cmd", r.cmd}, {"origin", r.origin}});
        reply(worker::error_reply("busy", r.key() + ": held by a higher priority sender"));
        return true;
    case Dispatcher::Admit::Busy:
        ++busy_;
        event("warning", "command_busy", r.key() + ": " + r.cmd + " from " + r.origin + " refused (queue full)",
              {{"lane", r.key()}, {"cmd", r.cmd}, {"origin", r.origin}});
        reply(worker::error_reply("busy", r.key() + ": " + std::to_string(s_.queue) + " commands waiting"));
        return true;
    case Dispatcher::Admit::Queued:
        replies_[r.id] = std::move(reply);
        if (r.deadline_ns) deadlines_[r.id] = r.deadline_ns;
        dirty_ = true;
        flush_refused();  // 밀려난 것이 있으면
        return true;
    case Dispatcher::Admit::Send:
        replies_[r.id] = std::move(reply);
        if (r.deadline_ns) deadlines_[r.id] = r.deadline_ns;
        send_now(r);
        return true;
    }
    return true;
}

void Module::on_timer(worker::TimePoint now) {
    drain();
    const int64_t now_ns = mono_ns();  // 큐 꺼내기와 아래 끝 넘김이 같은 시각을 본다(큐에 남은 채 답하지 않게)
    if (disp_)
        for (const auto& r : disp_->expire(now_ns)) {
            ++timeouts_;
            event("warning", "command_timeout", r.key() + ": " + r.cmd + " waited too long", {{"lane", r.key()}, {"cmd", r.cmd}});
            finish(r.id, worker::error_reply("timeout", r.key() + ": waited too long in queue"));
        }
    // 보낸 뒤 보낸 곳의 끝을 넘긴 것: 먼저 timeout 으로 답한다(대상의 답은 오면 버림 — 그 줄은 답이 올 때까지 바쁨)
    for (auto it = deadlines_.begin(); it != deadlines_.end();) {
        const uint64_t rid = it->first;
        if (now_ns <= it->second) {  // Dispatcher::expire 와 같은 비교(넘었으면 큐에서는 이미 빠졌다)
            ++it;
            continue;
        }
        it = deadlines_.erase(it);
        if (!replies_.count(rid)) continue;
        ++timeouts_;
        event("warning", "command_timeout", "no answer within the sender's time", {{"request", rid}});
        finish(rid, worker::error_reply("timeout", "no answer within the sender's time (deadline_ms)"));
    }
    // 쓰지 않는 명령 스레드 닫기
    for (auto it = lanes_.begin(); it != lanes_.end();) {
        if (it->second.client_id == 0 && disp_->idle(it->first) &&
            now - it->second.last_used > std::chrono::duration<double>(s_.idle_close_s)) {
            it->second.client->stop();
            it = lanes_.erase(it);
        } else {
            ++it;
        }
    }
    for (auto it = fast_.begin(); it != fast_.end();) {
        if (it->second.pending.empty() && now - it->second.last_used > std::chrono::duration<double>(s_.idle_close_s)) {
            it->second.client->stop();
            it = fast_.erase(it);
        } else {
            ++it;
        }
    }
    // 계약 다시 읽기: 워커가 늘거나 줄면 바로, 아니면 10 s마다
    if (ids_changed_ || now >= next_io_) {
        std::vector<std::string> ids;
        for (const auto& [id, s] : states_)
            if (!host_ || id != host_->id()) ids.push_back(id);
        if (!ids.empty() || ids_changed_) io_want_.push(std::move(ids));
        ids_changed_ = false;
        next_io_ = now + std::chrono::seconds(10);
    }
    publish(now, false);
}

worker::TimePoint Module::next_wakeup(worker::TimePoint now) const {
    auto wake = now + std::chrono::milliseconds(100);
    if (!deadlines_.empty()) {  // 보낸 곳의 끝에 맞춰 깨어 timeout 을 늦지 않게(가장 이른 것)
        int64_t first = INT64_MAX;
        for (const auto& [rid, at] : deadlines_) first = std::min(first, at);
        const auto left = std::chrono::nanoseconds(std::max<int64_t>(0, first - mono_ns()) + 1000000);
        wake = std::min(wake, now + std::chrono::duration_cast<worker::Clock::duration>(left));
    }
    return wake;
}

void Module::publish(worker::TimePoint now, bool force) {
    if (!pub_ || !disp_) return;
    const bool due = force || now >= next_pub_;
    if (!due && !dirty_) return;
    if (!pub_->has_subscribers()) return;  // 이벤트는 쌓아 둠(처음 붙는 구독자에게)
    dirty_ = false;
    next_pub_ = now + std::chrono::seconds(1);
    const bool kf = pub_->keyframe_requested() || now >= next_kf_;
    if (kf) next_kf_ = now + std::chrono::seconds(5);
    const Json topic = {{"t_mono_ns", mono_ns()}, {"queues", disp_->snapshot(mono_ns())}, {"sent", sent_}, {"busy", busy_},
                        {"timeouts", timeouts_}, {"unavailable", unavailable_}, {"forbidden", forbidden_},
                        {"preempted", preempted_}, {"held", held_}, {"blocked", blocked_}, {"would_block", would_block_}};
    Json line = {{"seq", ++seq_}, {"kf", kf}, {"t", unix_s()}, {"topics", {{"mission", topic}}},
                 {"events", pending_events_}, {"events_next", 0}};
    pending_events_.clear();
    pub_->publish(line.dump());
}

worker::Json Module::status() const {
    return {{"sent", sent_}, {"busy", busy_}, {"timeouts", timeouts_}, {"lanes", lanes_.size()},
            {"contracts", contracts_.size()}, {"pm_link", pm_ && pm_->connected()}};
}

void Module::metrics(worker::Metrics& m) const {
    m.set("sent", sent_);
    m.set("busy", busy_);
    m.set("timeouts", timeouts_);
    m.set("unavailable", unavailable_);
    m.set("forbidden", forbidden_);
    m.set("fast_sent", fast_sent_);
    m.set("preempted", preempted_);
    m.set("held", held_);
    m.set("blocked", blocked_);
    m.set("would_block", would_block_);
    m.set("queues", static_cast<long long>(lanes_.size()));
    m.set("waiting", static_cast<long long>(disp_ ? disp_->waiting() : 0));
    m.set("pm_link", pm_ && pm_->connected());
}

bool Module::failed(std::string* why) const {
    for (const worker::WorkerThread* th : {pm_ ? &pm_->thread() : nullptr, pub_ ? &pub_->thread() : nullptr, io_thread_.get()})
        if (th && th->failed()) {
            if (why) *why = th->name() + ": " + th->error();
            return true;
        }
    return false;
}

void Module::stop() {
    for (auto& [id, reply] : replies_) reply(worker::error_reply("unavailable", "mission-manager stopping"));
    replies_.clear();
    for (auto& [k, l] : lanes_)
        if (l.client) l.client->stop();
    lanes_.clear();
    for (auto& [k, l] : fast_)
        if (l.client) l.client->stop();
    fast_.clear();
    if (io_thread_) {
        io_thread_->request_stop();
        io_thread_->join();
        io_thread_.reset();
    }
    if (pm_) {
        pm_->stop();
        pm_.reset();
    }
    if (pub_) {
        pub_->close();
        pub_.reset();
    }
}

}  // namespace mission
