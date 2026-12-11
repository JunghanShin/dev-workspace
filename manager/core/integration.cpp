#include "integration.hpp"

#include "supervisor.hpp"

#include <regex>
#include <set>
#include <stdexcept>

namespace pm {

namespace {

struct Bad : std::runtime_error {
    using std::runtime_error::runtime_error;
};

const std::regex kName("^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$");

void only_keys(const Json& o, const std::set<std::string>& keys, const std::string& where) {
    for (auto it = o.begin(); it != o.end(); ++it)
        if (!keys.count(it.key())) throw Bad(where + ": unknown key " + it.key());
}

// 조건: 잎(health·metric·event)마다 worker = 이 워커. system(시스템 전체)과 worker 칸은 워커 선언에 둘 수 없다
Json scope_condition(const Json& c, const std::string& id, const std::string& where) {
    if (!c.is_object() || c.size() != 1) throw Bad(where + " must be an object with one of health, metric, event, all, any");
    const auto it = c.begin();
    const std::string k = it.key();
    Json out = Json::object();
    if (k == "all" || k == "any") {
        if (!it->is_array() || it->empty()) throw Bad(where + "." + k + " must be a non-empty list");
        Json list = Json::array();
        for (size_t i = 0; i < it->size(); ++i) list.push_back(scope_condition((*it)[i], id, where + "." + k + "[" + std::to_string(i) + "]"));
        out[k] = list;
        return out;
    }
    if (k == "system") throw Bad(where + ": system conditions belong to the operation profile (fault-manager rules), not a worker");
    if (k != "health" && k != "metric" && k != "event") throw Bad(where + ": unknown condition " + k);
    if (!it->is_object()) throw Bad(where + "." + k + " must be an object");
    if (it->contains("worker")) throw Bad(where + "." + k + ": leave out \"worker\" (a worker's rules apply to itself)");
    Json leaf = *it;
    leaf["worker"] = id;
    out[k] = leaf;
    return out;
}

// 대응: 자기에게만(target "self" → 워커 id). 다른 곳을 시키는 대응은 운용 쪽
Json scope_actions(const Json& acts, const std::string& id, const std::string& where) {
    if (!acts.is_array()) throw Bad(where + " must be a list");
    Json out = Json::array();
    for (size_t i = 0; i < acts.size(); ++i) {
        const Json& a = acts[i];
        const std::string w = where + "[" + std::to_string(i) + "]";
        if (!a.is_object()) throw Bad(w + " must be an object");
        if (!a.contains("target") || a["target"] != Json("self"))
            throw Bad(w + ".target must be \"self\" (actions on other workers belong to the operation profile)");
        Json x = a;
        x["target"] = id;
        out.push_back(x);
    }
    return out;
}

Json faults(const Json& list, const std::string& type, const std::string& id) {
    if (!list.is_array()) throw Bad("integration.faults must be a list");
    Json out = Json::array();
    std::set<std::string> seen;
    for (size_t i = 0; i < list.size(); ++i) {
        const Json& r = list[i];
        const std::string w = "integration.faults[" + std::to_string(i) + "]";
        if (!r.is_object()) throw Bad(w + " must be an object");
        if (!r.contains("id") || !r["id"].is_string() || !std::regex_match(r["id"].get<std::string>(), kName))
            throw Bad(w + ".id must be a name (letters, digits, _ . -)");
        const std::string rid = r["id"].get<std::string>();
        if (!seen.insert(rid).second) throw Bad(w + ".id " + rid + " repeats");
        if (!r.contains("when")) throw Bad(w + " needs \"when\"");
        Json x = r;
        x["id"] = type + "." + rid;
        x["when"] = scope_condition(r["when"], id, w + ".when");
        if (r.contains("do")) x["do"] = scope_actions(r["do"], id, w + ".do");
        if (r.contains("stages")) {
            if (!r["stages"].is_array()) throw Bad(w + ".stages must be a list");
            for (size_t s = 0; s < r["stages"].size(); ++s) {
                const Json& st = r["stages"][s];
                if (st.is_object() && st.contains("do"))
                    x["stages"][s]["do"] = scope_actions(st["do"], id, w + ".stages[" + std::to_string(s) + "].do");
            }
        }
        out.push_back(x);
    }
    return out;
}

Json record(const Json& r, const std::string& id) {
    if (!r.is_object()) throw Bad("integration.record must be an object");
    only_keys(r, {"topics"}, "integration.record");
    Json out = Json::array();
    if (!r.contains("topics")) return out;
    if (!r["topics"].is_array()) throw Bad("integration.record.topics must be a list [{\"topic\", \"interval_ms\"}]");
    for (size_t i = 0; i < r["topics"].size(); ++i) {
        const Json& t = r["topics"][i];
        const std::string w = "integration.record.topics[" + std::to_string(i) + "]";
        if (!t.is_object()) throw Bad(w + " must be an object");
        only_keys(t, {"topic", "interval_ms"}, w);
        if (!t.contains("topic") || !t["topic"].is_string() || t["topic"].get<std::string>().empty())
            throw Bad(w + ".topic must be a topic name (glob)");
        Json x = {{"match", id + "." + t["topic"].get<std::string>()}};
        if (t.contains("interval_ms")) {
            if (!t["interval_ms"].is_number() || t["interval_ms"].get<double>() < 0) throw Bad(w + ".interval_ms must be a number >= 0");
            x["interval_ms"] = t["interval_ms"];
        }
        out.push_back(x);
    }
    return out;
}

}  // namespace

Json normalize_integration(const Json& decl, const std::string& type, const std::string& worker_id, std::string* error) {
    if (error) error->clear();
    if (decl.is_null()) return nullptr;
    try {
        if (!decl.is_object()) throw Bad("integration must be an object");
        only_keys(decl, {"payload", "faults", "record"}, "integration");
        Json out = {{"group", nullptr}, {"faults", Json::array()}, {"record", Json::array()}};
        if (decl.contains("payload")) {
            const Json& p = decl["payload"];
            if (!p.is_object()) throw Bad("integration.payload must be an object");
            only_keys(p, {"group"}, "integration.payload");
            if (p.contains("group")) {
                if (!p["group"].is_string() || !std::regex_match(p["group"].get<std::string>(), kName))
                    throw Bad("integration.payload.group must be a name (letters, digits, _ . -)");
                out["group"] = p["group"];
            }
        }
        if (decl.contains("faults")) out["faults"] = faults(decl["faults"], type, worker_id);
        if (decl.contains("record")) out["record"] = record(decl["record"], worker_id);
        return out;
    } catch (const Bad& e) {
        if (error) *error = e.what();
        return nullptr;
    }
}

// 등록부 보기(op get_integration): 워커 id → 정규화한 연동, 틀린 선언 → 이유
Json Supervisor::get_integration() const {
    Json out = {{"workers", Json::object()}, {"errors", Json::object()}};
    for (const auto& w : workers_) {
        if (!w->integration.is_null()) out["workers"][w->id] = w->integration;
        if (!w->integration_error.is_null()) out["errors"][w->id] = w->integration_error;
    }
    return out;
}

}  // namespace pm
