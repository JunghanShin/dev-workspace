// Host 의 명령 임대·인자 정의(docs/command-lease.md, 기준 I4). host.cpp 가 크기 상한(A19)을 넘지 않게 나눈 것
#include <algorithm>
#include <chrono>
#include <cstdio>
#include <vector>

#include "worker/host.hpp"

namespace worker {

void Host::load_leases(const Json& provides) {
    lease_cmds_.clear();
    safe_states_.clear();
    arg_schemas_.clear();
    if (!provides.is_object()) return;
    for (auto it = provides.begin(); it != provides.end(); ++it) {
        const Json& def = *it;
        if (!def.is_object()) continue;
        bool any = false;
        if (def.contains("commands") && def["commands"].is_object())
            for (auto c = def["commands"].begin(); c != def["commands"].end(); ++c) {
                if (c->is_object() && c->contains("args") && (*c)["args"].is_object())  // 인자 검사(기준 I4)
                    arg_schemas_[c.key()] = {(*c)["args"], def.value("definitions", Json::object())};
                if (c->is_object() && c->contains("lease_ms") && (*c)["lease_ms"].is_number_integer()) {
                    lease_cmds_[c.key()] = {it.key(), (*c)["lease_ms"].get<int>()};
                    any = true;
                }
            }
        if (def.contains("safe_state") && def["safe_state"].is_object()) safe_states_[it.key()] = def["safe_state"];
        if (any && !safe_states_.count(it.key()))
            std::fprintf(stderr, "%s: warning: role %s has lease commands but no safe_state (lease expiry does nothing)\n",
                         program_.c_str(), it.key().c_str());
    }
}

void Host::load_arg_schemas(const Json& bundle) {
    std::vector<const Json*> parts;
    for (const char* k : {"common", "self"})
        if (bundle.contains(k) && bundle[k].is_object()) parts.push_back(&bundle[k]);
    if (bundle.contains("includes") && bundle["includes"].is_object())
        for (const auto& [path, inc] : bundle["includes"].items()) {
            (void)path;
            if (inc.is_object()) parts.push_back(&inc);
        }
    for (const Json* def : parts) {
        if (!def->contains("commands") || !(*def)["commands"].is_object()) continue;
        for (auto c = (*def)["commands"].begin(); c != (*def)["commands"].end(); ++c)
            if (c->is_object() && c->contains("args") && (*c)["args"].is_object() && !arg_schemas_.count(c.key()))
                arg_schemas_[c.key()] = {(*c)["args"], def->value("definitions", Json::object())};
    }
}

TimePoint Host::next_lease_deadline() const {
    TimePoint t = TimePoint::max();
    for (const auto& [role, l] : leases_) t = std::min(t, l.deadline);
    return t;
}

void Host::lease_tick(TimePoint now) {
    std::vector<std::pair<std::string, Lease>> expired;
    for (auto it = leases_.begin(); it != leases_.end();) {
        if (now >= it->second.deadline) {
            expired.push_back(*it);
            it = leases_.erase(it);
        } else {
            ++it;
        }
    }
    for (const auto& [role, l] : expired) {
        ++lease_expired_;
        const int64_t late = std::chrono::duration_cast<std::chrono::milliseconds>(now - l.deadline).count();
        auto ss = safe_states_.find(role);
        const std::string scmd = ss != safe_states_.end() ? ss->second.value("cmd", "") : "";
        std::fprintf(stderr, "%s: lease expired on %s (%s from %s), safe state: %s\n", program_.c_str(), role.c_str(), l.cmd.c_str(),
                     (l.origin.empty() ? l.from : l.origin).c_str(), scmd.empty() ? "(none)" : scmd.c_str());
        push_event("warning", "lease_expired", role + ": lease expired (" + l.cmd + "), " + (scmd.empty() ? "no safe state" : scmd),
                   {{"role", role}, {"cmd", l.cmd}, {"from", l.from}, {"origin", l.origin}, {"late_ms", late},
                    {"safe_state", scmd.empty() ? Json(nullptr) : Json(scmd)}});
        if (scmd.empty()) continue;
        const Json sargs = ss->second.contains("args") && ss->second["args"].is_object() ? ss->second["args"] : Json::object();
        const auto t = std::chrono::duration_cast<std::chrono::nanoseconds>(Clock::now().time_since_epoch()).count();
        last_command_ = {{"cmd", scmd}, {"from", "lease"}, {"t_mono_ns", t}, {"ok", nullptr}};
        current_from_ = "lease";
        route(scmd, sargs, [this, scmd, t](const Json& resp) {
            const bool ok = resp.is_object() && resp.value("ok", false);
            if (last_command_.is_object() && last_command_.value("t_mono_ns", int64_t(0)) == t) last_command_["ok"] = ok;
            if (!ok) std::fprintf(stderr, "%s: safe state %s failed: %s\n", program_.c_str(), scmd.c_str(), resp.dump().c_str());
        });
        current_from_.clear();
    }
}

}  // namespace worker
