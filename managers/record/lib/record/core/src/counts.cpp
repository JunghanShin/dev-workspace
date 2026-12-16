#include "record/counts.hpp"

#include <fstream>
#include <iterator>

namespace record {

namespace {

std::string str(const Json& o, const char* k) {
    auto it = o.find(k);
    return it != o.end() && it->is_string() ? it->get<std::string>() : std::string();
}

// 워커 실패 사유(코드만): 하트비트 멈춤 → 신호 → 종료 코드
std::string failure_kind(const Json& r) {
    if (str(r, "last_error").rfind("stalled", 0) == 0) return "stalled";
    const std::string sig = str(r, "last_signal");
    if (!sig.empty()) return sig;
    auto it = r.find("last_exit_code");
    if (it != r.end() && it->is_number_integer()) return "exit_" + std::to_string(it->get<long long>());
    return "unknown";
}

void bump(Json& o, const std::string& k, int64_t n = 1) {
    auto it = o.find(k);
    if (it == o.end()) o[k] = n;
    else *it = it->get<int64_t>() + n;
}

// 셀 수도 있는 줄인지 글자만 보고(해석 전에). 기록 줄은 빈칸 없는 JSON(make_line)이라 이 글자가 없으면 셀 줄이 아니다.
// 보드 7일 기록 4 GB 중 이걸 지나는 줄은 1천 개 남짓 — 줄마다 JSON 을 해석하면 수 분, 거르면 수 초
bool might_count(std::string_view l) {
    constexpr std::string_view ev = R"("type":"event")", cmd = R"("type":"command")", wk = R"("type":"worker")",
                               bad = R"("ok":false)", exited = R"("actual_state":"exited")";
    if (l.find(ev) != std::string_view::npos) return true;
    if (l.find(cmd) != std::string_view::npos) return l.find(bad) != std::string_view::npos;
    return l.find(exited) != std::string_view::npos && l.find(wk) != std::string_view::npos;
}

Json empty_counts() {
    return Json{{"events", Json::object()}, {"command_errors", Json::object()}, {"worker_failures", Json::object()},
                {"lines", 0}};
}

}  // namespace

std::string count_chunk(const FindQuery& q, std::string_view data) {
    FindQuery tq = q;  // 시간 범위만
    tq.types = Json();
    tq.src = Json();
    tq.topic = Json();
    Json out = empty_counts();
    int64_t lines = 0;
    size_t pos = 0;
    while (pos < data.size()) {
        size_t nl = data.find('\n', pos);
        if (nl == std::string_view::npos) nl = data.size();
        const std::string_view raw = data.substr(pos, nl - pos);
        pos = nl + 1;
        if (!raw.empty()) ++lines;  // 본 줄(연 파일의 줄 전부. 시간 범위는 셀 줄에만 적용)
        if (!might_count(raw)) continue;  // 대부분(topic 줄)은 해석하지 않고 넘김
        std::string line(raw);
        if (!line.empty() && line.back() == '\r') line.pop_back();
        Json r;
        if (!find_match(tq, line, &r)) continue;
        const std::string type = str(r, "type");
        if (type == "event") {
            const Json v = r.contains("v") && r["v"].is_object() ? r["v"] : Json::object();
            const std::string code = str(v, "code");
            if (code.empty()) continue;
            std::string src = str(r, "src");
            Json& e = out["events"][src.empty() ? "?" : src];
            if (!e.contains(code)) e[code] = Json{{"severity", nullptr}, {"n", 0}};
            e[code]["n"] = e[code]["n"].get<int64_t>() + 1;
            if (!str(v, "severity").empty()) e[code]["severity"] = v["severity"];
        } else if (type == "command") {
            auto ok = r.find("ok");
            if (ok == r.end() || !ok->is_boolean() || ok->get<bool>()) continue;
            const Json err = r.contains("error") && r["error"].is_object() ? r["error"] : Json::object();
            const std::string code = str(err, "code");
            bump(out["command_errors"], code.empty() ? "unknown" : code);
        } else if (type == "worker") {
            auto ch = r.find("changed");
            if (ch == r.end() || !ch->is_boolean() || !ch->get<bool>() || str(r, "actual_state") != "exited") continue;
            const std::string id = str(r, "id");
            bump(out["worker_failures"][id.empty() ? "?" : id], failure_kind(r));
        }
    }
    out["lines"] = lines;
    return out.dump();
}

Json counts_merge(const std::vector<std::string>& parts, size_t files) {
    Json out = empty_counts();
    int64_t lines = 0;
    for (const auto& p : parts) {
        const Json c = Json::parse(p, nullptr, false);
        if (!c.is_object()) continue;
        lines += c.value("lines", int64_t{0});
        if (c.contains("events") && c["events"].is_object())
            for (auto s = c["events"].begin(); s != c["events"].end(); ++s)
                for (auto k = s->begin(); k != s->end(); ++k) {
                    Json& e = out["events"][s.key()];
                    if (!e.contains(k.key())) e[k.key()] = Json{{"severity", nullptr}, {"n", 0}};
                    e[k.key()]["n"] = e[k.key()]["n"].get<int64_t>() + (*k)["n"].get<int64_t>();
                    if (!(*k)["severity"].is_null()) e[k.key()]["severity"] = (*k)["severity"];
                }
        if (c.contains("command_errors") && c["command_errors"].is_object())
            for (auto k = c["command_errors"].begin(); k != c["command_errors"].end(); ++k)
                bump(out["command_errors"], k.key(), k->get<int64_t>());
        if (c.contains("worker_failures") && c["worker_failures"].is_object())
            for (auto w = c["worker_failures"].begin(); w != c["worker_failures"].end(); ++w)
                for (auto k = w->begin(); k != w->end(); ++k) bump(out["worker_failures"][w.key()], k.key(), k->get<int64_t>());
    }
    out["lines"] = lines;
    out["files"] = files;
    return out;
}

Json counts(const std::string& dir, const Json& qj, const std::string& boot) {
    const FindQuery q = parse_find(qj, boot);
    auto files = find_candidates(dir, q);
    find_prune(q, files);
    std::vector<std::string> parts;
    for (const auto& path : files) {
        std::ifstream f(path, std::ios::binary);
        if (!f) continue;
        const std::string data{std::istreambuf_iterator<char>(f), std::istreambuf_iterator<char>()};
        parts.push_back(count_chunk(q, data));
    }
    return counts_merge(parts, files.size());
}

}  // namespace record
