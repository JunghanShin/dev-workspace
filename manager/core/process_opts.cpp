#include "process_opts.hpp"

#include <optional>
#include <vector>

namespace pm {

namespace {
Json jget(const Json& obj, const std::string& key) {
    if (!obj.is_object()) return Json();
    auto it = obj.find(key);
    return it == obj.end() ? Json() : *it;
}
}  // namespace

// type "process": {"nice": -20..19, "cpu": [번호...], "rt_time_ms": 0..60000}. 잘못된 값은 무시.
// rt_time_ms 기본 1000(실시간 스레드가 1 s 넘게 막히지 않고 돌면 그 워커만 끝난다 — 보드 전체를 잡지 않게), 0 = 끔
constexpr long long kDefaultRtTimeMs = 1000;
constexpr long long kDefaultPids = 1024;  // 프로세스·스레드 수 상한 기본(폭주한 fork·스레드가 보드를 잡지 않게, C8)
// 격리·상한: "memory_mb"(1..1048576), "cpu_pct"(1..6400), "pids"(16..1048576). memory·cpu 는 기본 없음
// (GPU 워커는 메모리를 크게 잡는다 — 워커 전체는 시작 셸이 보드 RAM 85 % 로 묶는다), pids 기본 1024
static void cgroup_options(const Json& t, SpawnSpec& spec, Json& proc) {
    spec.pids_max = kDefaultPids;
    const Json p = jget(t, "process");
    if (!p.is_object()) return;
    auto num = [&](const char* k, long long lo, long long hi) -> std::optional<long long> {
        const Json v = jget(p, k);
        if (v.is_number_integer() && v.get<long long>() >= lo && v.get<long long>() <= hi) return v.get<long long>();
        return std::nullopt;
    };
    if (auto v = num("memory_mb", 1, 1048576)) { spec.memory_max_bytes = *v * 1024 * 1024; proc["memory_mb"] = *v; }
    if (auto v = num("cpu_pct", 1, 6400)) { spec.cpu_pct = static_cast<int>(*v); proc["cpu_pct"] = *v; }
    if (auto v = num("pids", 16, 1048576)) { spec.pids_max = *v; proc["pids"] = *v; }
}

static void process_options(const Json& t, std::optional<int>& nice, std::vector<int>& cpus, long long& rt_time_us, bool& rt_set) {
    rt_time_us = kDefaultRtTimeMs * 1000;
    rt_set = false;
    const Json p = jget(t, "process");
    if (!p.is_object()) return;
    const Json rt = jget(p, "rt_time_ms");
    if (rt.is_number_integer() && rt.get<long long>() >= 0 && rt.get<long long>() <= 60000) {
        rt_time_us = rt.get<long long>() * 1000;
        rt_set = true;
    }
    const Json n = jget(p, "nice"), c = jget(p, "cpu");
    if (n.is_number_integer() && n.get<long long>() >= -20 && n.get<long long>() <= 19) nice = static_cast<int>(n.get<long long>());
    if (c.is_array() && !c.empty()) {
        std::vector<int> v;
        for (const auto& x : c) {
            if (!x.is_number_integer() || x.get<long long>() < 0) return;
            v.push_back(static_cast<int>(x.get<long long>()));
        }
        cpus = v;
    }
}

Json spawn_options(const Json& t, const std::string& worker_id, SpawnSpec& spec) {
    bool rt_set = false;
    process_options(t, spec.nice, spec.cpus, spec.rt_time_us, rt_set);
    Json proc = Json::object();
    if (spec.nice) proc["nice"] = *spec.nice;
    if (!spec.cpus.empty()) proc["cpu"] = spec.cpus;
    if (rt_set) proc["rt_time_ms"] = spec.rt_time_us / 1000;
    spec.cgroup = worker_id;
    cgroup_options(t, spec, proc);
    return proc.empty() ? Json(nullptr) : proc;
}

}  // namespace pm
