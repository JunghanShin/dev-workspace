#include "fault/module.hpp"

#include <poll.h>
#include <unistd.h>

#include <chrono>
#include <ctime>
#include <set>
#include <stdexcept>

#include "worker/config.hpp"
#include "worker/clock.hpp"

namespace fault {

namespace {

using worker::mono_ns;  // 시계는 worker/clock.hpp 하나
using worker::unix_s;

}  // namespace

void Module::configure(const worker::Json& config) {
    worker::check_keys(config, {"rules", "policy"});
    try {
        // 운용 쪽 규칙(design.md 4.2): {"id", "off": true}는 워커 선언 규칙 끄기, 같은 id의 규칙은 워커 선언을 덮어씀
        Json rules = config.contains("rules") ? Json::parse(config["rules"].dump()) : Json();
        off_.clear();
        if (rules.is_array()) {
            Json keep = Json::array();
            for (const auto& r : rules) {
                if (r.is_object() && r.contains("off")) {
                    if (!r["off"].is_boolean() || !r.contains("id") || !r["id"].is_string() || r.size() != 2)
                        throw std::invalid_argument("fault.rules: an \"off\" item is {\"id\": \"<type>.<id>\", \"off\": true}");
                    if (r["off"].get<bool>()) off_.insert(r["id"].get<std::string>());
                    continue;
                }
                keep.push_back(r);
            }
            rules = keep;
        }
        rules_ = parse_rules(rules);
        policy_ = parse_policy(config.contains("policy") ? Json::parse(config["policy"].dump()) : Json());
    } catch (const std::invalid_argument& e) {
        throw worker::ConfigError(e.what());
    }
}

// 워커 등록부(Manager 워커 상태 "integration", design.md 4.2) + 운용 쪽 규칙 → 엔진. 틀린 워커 선언은 그 워커만 빼고 알림
void Module::rebuild_rules() {
    std::vector<Rule> all;
    std::set<std::string> mine;
    for (const auto& r : rules_) mine.insert(r.id);
    std::map<std::string, std::string> groups;
    declared_ = 0;
    for (const auto& [id, integ] : registry_) {
        if (integ.contains("group") && integ["group"].is_string()) groups[id] = integ["group"].get<std::string>();
        if (!integ.contains("faults") || !integ["faults"].is_array() || integ["faults"].empty()) continue;
        try {
            for (auto& r : parse_rules(integ["faults"])) {
                if (off_.count(r.id) || mine.count(r.id)) continue;  // 운용 쪽이 끄거나 덮어씀
                r.owner = id;
                all.push_back(std::move(r));
                ++declared_;
            }
            bad_.erase(id);
        } catch (const std::invalid_argument& e) {
            if (bad_[id] != e.what())
                event({{"severity", "warning"}, {"code", "fault_rules_skipped"}, {"text", id + ": declared fault rules skipped: " + e.what()},
                       {"detail", {{"worker", id}, {"error", e.what()}}}});
            bad_[id] = e.what();
        }
    }
    for (const auto& r : rules_) all.push_back(r);
    engine_->set_rules(std::move(all));
    engine_->set_groups(std::move(groups));
    dirty_ = true;
}

void Module::start(worker::Host& host) {
    host_ = &host;
    engine_ = std::make_unique<Engine>(rules_);
    engine_->set_policy(policy_);
    engine_->set_system(Json(), mono_ns());  // 아직 status를 모름(3 s 안에 안 오면 status_lost)
    worker::Publisher::Options po;
    po.thread_name = "fault.pub";
    pub_ = std::make_unique<worker::Publisher>(host.watch(), po);
    std::string error;
    if (!pub_->open(host.stream_socket(), &error)) throw std::runtime_error("stream: " + error);
    worker::ManagerSubscription::Options mo;
    mo.topics = {"workers", "manager"};
    mo.thread_name = "fault.pm";
    pm_ = std::make_unique<worker::ManagerSubscription>(host.watch(), mo);
    pm_->start();
    if (const worker::InputAddress* in = host.uses("system")) {
        worker::Subscriber::Options so;
        so.thread_name = "fault.sys";
        so.queue = 16;
        so.socket = in->stream;
        sys_ = std::make_unique<worker::Subscriber>(host.watch(), in->worker, so);
        sys_->start();
    }
    if (const worker::InputAddress* in = host.uses("mission")) {
        worker::CommandClient::Options co;
        co.thread_name = "fault.cmd";
        co.queue = 16;
        co.timeout_ms = 3000;
        co.socket = in->command;
        mission_ = std::make_unique<worker::CommandClient>(host.watch(), in->worker, co);
        mission_->start();
    }
    many_ = std::make_unique<worker::ManyInputs>("", host.id());
    sync_subs();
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
        it = subs_.erase(it);
    }
    for (const auto& id : want) {
        if (subs_.count(id)) continue;
        worker::Subscriber::Options o;
        o.thread_name = ("fs." + id).substr(0, 15);
        o.queue = 64;
        auto sub = std::make_unique<worker::Subscriber>(host_->watch(), id, o);
        sub->start();
        subs_[id] = std::move(sub);
    }
}

void Module::add_pollfds(std::vector<pollfd>& fds) {
    if (pm_) fds.push_back({pm_->wake_fd(), POLLIN, 0});
    if (sys_) fds.push_back({sys_->wake_fd(), POLLIN, 0});
    if (mission_) fds.push_back({mission_->wake_fd(), POLLIN, 0});
    for (const auto& [id, s] : subs_) fds.push_back({s->wake_fd(), POLLIN, 0});
}

void Module::on_poll(const std::vector<pollfd>& fds, worker::TimePoint now) {
    (void)fds;
    drain();
    publish(now);
}

void Module::drain() {
    if (!engine_) return;
    const int64_t now = mono_ns();
    while (auto ev = pm_ ? pm_->next() : std::nullopt) try {
        if (ev->kind != worker::ManagerSubscription::Event::Line) continue;
        const std::string e = ev->msg.value("event", "");
        if (e == "worker_status" && ev->msg.contains("data")) {
            const auto& d = ev->msg["data"];
            const std::string id = d.value("id", "");
            if (d.contains("metrics")) engine_->set_metrics(id, Json::parse(d["metrics"].dump()));
            // 등록부의 연동(등록 때 정해져 바뀌는 일은 드묾): 바뀌었을 때만 규칙을 다시 짬
            const Json integ = d.contains("integration") && d["integration"].is_object() ? Json::parse(d["integration"].dump()) : Json();
            auto it = registry_.find(id);
            if (integ.is_null() ? it != registry_.end() : (it == registry_.end() || it->second != integ)) {
                if (integ.is_null()) registry_.erase(id);
                else registry_[id] = integ;
                rebuild_rules();
            }
        } else if (e == "worker_removed" && ev->msg.contains("data")) {
            const std::string id = ev->msg["data"].value("id", "");
            engine_->remove_worker(id);
            if (registry_.erase(id)) rebuild_rules();
        } else if (e == "manager_status" && ev->msg.contains("data") && ev->msg["data"].contains("access_mode")) {
            access_mode_ = ev->msg["data"].value("access_mode", "operation");
        }
    } catch (const nlohmann::json::exception& e) {
        pm_->malformed(e);  // 안쪽 칸의 형이 다른 사건은 버린다(세고 로그 한 줄) — 깨진 사건이 매니저를 죽이지 않게
    }
    while (auto u = sys_ ? sys_->next() : std::nullopt) {
        if (u->down) engine_->set_system(Json(), now);
        else if (u->topics.contains("system")) engine_->set_system(Json::parse(u->topics["system"].dump()), now);
    }
    for (auto& [id, sub] : subs_)
        while (auto u = sub->next())
            if (!u->down)
                for (const auto& e : u->events) engine_->on_event(id, Json::parse(e.dump()), now);
    while (auto rep = mission_ ? mission_->next() : std::nullopt) {
        auto it = sent_.find(rep->id);
        if (it == sent_.end()) continue;
        const bool ok = rep->response.is_object() && rep->response.value("ok", false);
        const Json err = ok ? Json() : Json::parse(rep->response.value("error", worker::Json()).dump());
        engine_->action_result(it->second.first, it->second.second, ok, err);
        if (!ok) {
            ++action_failed_;
            event({{"severity", "warning"}, {"code", "fault_action_failed"},
                   {"text", it->second.first + ": action failed"}, {"detail", {{"fault", it->second.first}, {"error", err}}}});
        }
        sent_.erase(it);
        dirty_ = true;
    }
}

void Module::event(const Json& e) {
    Json full = e;
    full["seq"] = ++ev_seq_;
    full["t_mono_ns"] = mono_ns();
    full["t_unix"] = unix_s();
    full["source"] = "fault-manager.fault";
    pending_events_.push_back(full);
    if (pending_events_.size() > 64) pending_events_.erase(pending_events_.begin());
    dirty_ = true;
}

void Module::evaluate() {
    ++ticks_;
    auto out = engine_->tick(mono_ns(), !development());
    for (const auto& e : out.events) {
        if (e.value("code", "") == "fault_raised") ++raised_;
        if (e.value("code", "") == "fault_escalated") ++escalated_;
        event(e);
    }
    for (const auto& s : out.sends) send_action(s);
}

// 대응 하나를 mission에 mission.send로(자동 대응·fault.run_action이 같이 씀). 결과는 drain에서 이상에 붙임
void Module::send_action(const Engine::Send& s) {
    ++actions_;
    uint64_t id = 0;
    if (mission_) id = mission_->send("mission.send", {{"target", s.action.target}, {"cmd", s.action.cmd}, {"args", s.action.args}});
    if (id == 0) {
        ++action_failed_;
        const Json err = {{"code", "unavailable"}, {"message", mission_ ? "command queue full" : "no mission input"}};
        engine_->action_result(s.fault, s.index, false, err);
        event({{"severity", "warning"}, {"code", "fault_action_failed"}, {"text", s.fault + ": action failed"},
               {"detail", {{"fault", s.fault}, {"error", err}}}});
        return;
    }
    sent_[id] = {s.fault, s.index};
    dirty_ = true;
}

bool Module::mission_up() const {
    if (!mission_ || !host_) return false;
    const worker::InputAddress* in = host_->uses("mission");
    return mission_->reachable() || (in && ::access(in->command.c_str(), F_OK) == 0);
}

void Module::on_timer(worker::TimePoint now) {
    // 입력 연결 알리기(지표 inputs_<입력>_link). mission은 명령 소켓이 있으면 붙은 것으로(명령은 요청마다 연결)
    if (host_) {
        if (host_->uses("system")) host_->input_link("system", sys_ && sys_->connected());
        if (host_->uses("mission")) host_->input_link("mission", mission_up());
    }
    if (now >= next_sync_) {
        sync_subs();
        next_sync_ = now + std::chrono::seconds(1);
    }
    drain();
    if (engine_ && now >= next_eval_) {
        evaluate();
        next_eval_ = now + std::chrono::milliseconds(200);
    }
    publish(now);
}

worker::TimePoint Module::next_wakeup(worker::TimePoint now) const { return now + std::chrono::milliseconds(100); }

void Module::publish(worker::TimePoint now) {
    if (!pub_ || !engine_) return;
    const bool due = now >= next_pub_;
    if (!due && !dirty_) return;
    if (!pub_->has_subscribers()) return;  // 이벤트는 쌓아 둠(처음 붙는 구독자에게)
    dirty_ = false;
    next_pub_ = now + std::chrono::seconds(1);
    const bool kf = pub_->keyframe_requested() || now >= next_kf_;
    if (kf) next_kf_ = now + std::chrono::seconds(5);
    Json topic = engine_->snapshot(mono_ns());
    topic["t_mono_ns"] = mono_ns();
    Json line = {{"seq", ++seq_}, {"kf", kf}, {"t", unix_s()}, {"topics", {{"fault", topic}}},
                 {"events", pending_events_}, {"events_next", 0}};
    pending_events_.clear();
    pub_->publish(line.dump());
}

bool Module::handle(const std::string& cmd, const worker::Json& args, worker::Reply reply) {
    if (!engine_) return false;
    if (cmd == "list") {
        reply(worker::ok_reply(engine_->snapshot(mono_ns())));
        return true;
    }
    if (cmd == "ack") {
        const std::string id = args.is_object() ? args.value("id", "") : "";
        if (!engine_->ack(id)) {
            reply(worker::error_reply("bad_request", "no active fault " + id));
            return true;
        }
        dirty_ = true;
        reply(worker::ok_reply({{"id", id}, {"acked", true}}));
        return true;
    }
    if (cmd == "run_action") {  // 잡아 둔 대응 보내기(개발 모드만, docs/modes.md 3장)
        if (!development()) {
            reply(worker::error_reply("forbidden", "actions run automatically in operation"));
            return true;
        }
        if (!args.is_object() || !args.contains("id") || !args["id"].is_string()) {
            reply(worker::error_reply("bad_request", "args need \"id\" (fault id)"));
            return true;
        }
        const std::string id = args["id"].get<std::string>();
        size_t stage = 0;
        if (args.contains("stage")) {
            if (!args["stage"].is_number_integer() || args["stage"].get<long long>() < 0) {
                reply(worker::error_reply("bad_request", "stage must be an integer >= 0"));
                return true;
            }
            stage = args["stage"].get<size_t>();
        }
        if (!engine_->has_held(id, stage)) {
            reply(worker::error_reply("bad_request", "no held action for " + id + " stage " + std::to_string(stage)));
            return true;
        }
        if (!mission_up()) {  // 잡아 둔 것은 그대로(다시 붙으면 다시 실행)
            reply(worker::error_reply("unavailable", mission_ ? "mission not reachable" : "no mission input"));
            return true;
        }
        std::vector<Engine::Send> sends;
        engine_->run_held(id, stage, &sends);
        Json sent = Json::array();
        for (const auto& s : sends) {
            send_action(s);
            sent.push_back({{"target", s.action.target}, {"cmd", s.action.cmd}, {"args", s.action.args}});
        }
        dirty_ = true;
        reply(worker::ok_reply({{"id", id}, {"stage", stage}, {"sent", sent}}));
        return true;
    }
    return false;
}

worker::Json Module::status() const {
    Json skipped = Json::object();
    for (const auto& [id, why] : bad_) skipped[id] = why;
    return {{"rules", engine_ ? engine_->rules() : rules_.size()}, {"declared_rules", declared_}, {"profile_rules", rules_.size()},
            {"policy", policy_.size()}, {"rules_off", off_.size()}, {"declared_skipped", skipped}, {"active", engine_ ? engine_->active() : 0}, {"worst", engine_ ? engine_->worst() : "none"},
            {"access_mode", access_mode_}, {"mission_link", mission_ != nullptr}, {"status_link", sys_ && sys_->connected()},
            {"held_actions", engine_ ? engine_->held(mono_ns()) : Json::array()}};
}

void Module::metrics(worker::Metrics& m) const {
    m.set("active", static_cast<long long>(engine_ ? engine_->active() : 0));
    m.set("worst", engine_ ? severity_rank(engine_->worst()) : 0);
    m.set("raised", raised_);
    m.set("escalated", escalated_);
    m.set("actions", actions_);
    m.set("action_failed", action_failed_);
    m.set("held_actions", static_cast<long long>(engine_ ? engine_->held_count() : 0));
    m.set("pm_link", pm_ && pm_->connected());
}

bool Module::failed(std::string* why) const {
    for (const worker::WorkerThread* th : {pm_ ? &pm_->thread() : nullptr, pub_ ? &pub_->thread() : nullptr,
                                           sys_ ? &sys_->thread() : nullptr, mission_ ? &mission_->thread() : nullptr})
        if (th && th->failed()) {
            if (why) *why = th->name() + ": " + th->error();
            return true;
        }
    return false;
}

void Module::stop() {
    for (auto& [id, s] : subs_) s->stop();
    subs_.clear();
    for (auto* s : {sys_.get()})
        if (s) s->stop();
    sys_.reset();
    if (mission_) {
        mission_->stop();
        mission_.reset();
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

}  // namespace fault
