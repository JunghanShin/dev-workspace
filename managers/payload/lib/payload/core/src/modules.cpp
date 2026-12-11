#include "payload/modules.hpp"

#include <fnmatch.h>

#include <set>
#include <stdexcept>

namespace payload {

namespace {
bool glob(const std::string& p, const std::string& s) { return fnmatch(p.c_str(), s.c_str(), 0) == 0; }
std::string str(const Json& o, const char* k) {
    auto it = o.find(k);
    return it != o.end() && it->is_string() ? it->get<std::string>() : std::string();
}
// 워커 등록부에서 온 묶음(Manager가 등록 때 읽어 정규화한 integration.group)
std::string declared_group(const Json& data) {
    auto it = data.find("integration");
    return it != data.end() && it->is_object() ? str(*it, "group") : std::string();
}
}  // namespace

Groups parse_groups(const Json& g) {
    Groups out;
    if (g.is_null()) return out;
    if (!g.is_object()) throw std::invalid_argument("payload.groups must be {\"<name>\": [\"<worker id glob>\", ...]}");
    for (auto it = g.begin(); it != g.end(); ++it) {
        if (it.key().empty()) throw std::invalid_argument("payload.groups: empty group name");
        if (!it->is_array()) throw std::invalid_argument("payload.groups." + it.key() + " must be a list");
        std::vector<std::string> globs;
        for (const auto& x : *it) {
            if (!x.is_string()) throw std::invalid_argument("payload.groups." + it.key() + " items must be strings");
            globs.push_back(x.get<std::string>());
        }
        out[it.key()] = globs;
    }
    return out;
}

void Modules::on_worker(const Json& data) {
    const std::string id = str(data, "id");
    if (id.empty()) return;
    workers_[id].data = data;
}

void Modules::on_removed(const std::string& id) { workers_.erase(id); }

void Modules::set_roles(const std::string& id, std::vector<std::string> roles) {
    auto it = workers_.find(id);
    if (it != workers_.end()) it->second.roles = std::move(roles);
}

void Modules::set_health(const Json& system) {
    health_ = system.is_object() && system.contains("workers") && system["workers"].is_object() ? system["workers"] : Json();
}

bool Modules::is_manager(const std::string& id) const {
    auto it = workers_.find(id);
    return it != workers_.end() && str(it->second.data, "kind") == "manager";
}

bool Modules::in_group(const std::string& name, const std::string& id, const Entry& e) const {
    if (declared_group(e.data) == name) return true;
    auto g = groups_.find(name);
    if (g == groups_.end()) return false;
    for (const auto& p : g->second)
        if (glob(p, id)) return true;
    return false;
}

std::vector<std::string> Modules::group_names() const {
    std::set<std::string> names;
    for (const auto& [name, globs] : groups_) names.insert(name);
    for (const auto& [id, e] : workers_)
        if (str(e.data, "kind") != "manager" && !declared_group(e.data).empty()) names.insert(declared_group(e.data));
    return {names.begin(), names.end()};
}

bool Modules::has_group(const std::string& name) const {
    if (groups_.count(name)) return true;
    for (const auto& [id, e] : workers_)
        if (str(e.data, "kind") != "manager" && declared_group(e.data) == name) return true;
    return false;
}

std::vector<std::string> Modules::members(const std::string& group) const {
    std::vector<std::string> out;
    for (const auto& [id, e] : workers_) {
        if (str(e.data, "kind") == "manager") continue;
        if (in_group(group, id, e)) out.push_back(id);
    }
    return out;
}

std::vector<std::string> Modules::ids() const {
    std::vector<std::string> out;
    for (const auto& [id, e] : workers_) out.push_back(id);
    return out;
}

size_t Modules::count() const {
    size_t n = 0;
    for (const auto& [id, e] : workers_) n += str(e.data, "kind") == "manager" ? 0 : 1;
    return n;
}

size_t Modules::running() const {
    size_t n = 0;
    for (const auto& [id, e] : workers_)
        if (str(e.data, "kind") != "manager" && str(e.data, "actual_state") == "running") ++n;
    return n;
}

Json Modules::snapshot() const {
    Json mods = Json::object();
    for (const auto& [id, e] : workers_) {
        if (str(e.data, "kind") == "manager") continue;
        Json m = Json::object();
        m["roles"] = e.roles;
        m["state"] = str(e.data, "actual_state");
        m["desired"] = str(e.data, "desired_state");
        m["autostart"] = e.data.value("autostart", false);
        const Json h = health_.is_object() && health_.contains(id) ? health_[id] : Json();
        m["health"] = h.is_object() ? h.value("health", Json()) : Json(nullptr);
        m["why"] = h.is_object() ? h.value("why", Json()) : Json(nullptr);
        Json gs = Json::array();
        for (const auto& name : group_names())
            if (in_group(name, id, e)) gs.push_back(name);
        m["groups"] = gs;
        mods[id] = m;
    }
    Json groups = Json::object();
    for (const auto& name : group_names()) groups[name] = members(name);
    return {{"modules", mods}, {"groups", groups}};
}

}  // namespace payload
