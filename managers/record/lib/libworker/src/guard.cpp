#include "worker/guard.hpp"

#include <sys/stat.h>
#include <unistd.h>

#include <fstream>

namespace worker {

using nlohmann::json;

CommandGuard::CommandGuard(std::string worker_id, std::string path) : id_(std::move(worker_id)), path_(std::move(path)) {}

void CommandGuard::reload() {
    struct stat st {};
    const long long m = ::stat(path_.c_str(), &st) == 0
                            ? static_cast<long long>(st.st_mtim.tv_sec) * 1000000000LL + st.st_mtim.tv_nsec
                            : 0;
    const unsigned long long ino = m ? static_cast<unsigned long long>(st.st_ino) : 0;
    const long long size = m ? static_cast<long long>(st.st_size) : -1;
    if (m == mtime_ns_ && ino == ino_ && size == size_) return;
    mtime_ns_ = m;
    ino_ = ino;
    size_ = size;
    if (m == 0) {  // 표가 아직 없음(process-manager가 곧 씀): 쓰기 명령은 거절(check)
        loaded_ = false;
        return;
    }
    json doc;
    try {
        std::ifstream in(path_);
        doc = json::parse(in);
    } catch (const std::exception&) {
        return;  // 깨졌다(쓰기는 임시 파일 → rename 이라 쓰는 중은 없다): 직전 표를 그대로(처음이면 쓰기 거절)
    }
    if (!doc.is_object()) return;
    std::map<std::string, Peer> peers;
    std::set<std::string> read;
    std::map<std::string, std::set<std::string>> allow;
    std::set<std::string> all;
    if (doc.contains("peers") && doc["peers"].is_object())
        for (const auto& [who, p] : doc["peers"].items()) {
            if (!p.is_object()) continue;
            Peer x;
            x.pid = p.value("pid", 0);
            x.pgid = p.value("pgid", 0);
            x.trusted_from = p.value("trusted_from", false);
            peers[who] = x;
        }
    const json w = doc.contains("workers") && doc["workers"].is_object() && doc["workers"].contains(id_)
                       ? doc["workers"][id_]
                       : json::object();
    if (w.contains("read") && w["read"].is_array())
        for (const auto& c : w["read"])
            if (c.is_string()) read.insert(c.get<std::string>());
    if (w.contains("allow") && w["allow"].is_object())
        for (const auto& [who, a] : w["allow"].items()) {
            if (a.is_string() && a.get<std::string>() == "*") all.insert(who);
            else if (a.is_array())
                for (const auto& c : a)
                    if (c.is_string()) allow[who].insert(c.get<std::string>());
        }
    guard_ = doc.value("guard", std::string("enforce"));
    if (guard_ != "off" && guard_ != "warn" && guard_ != "enforce") guard_ = "enforce";  // 모르는 값은 막는 쪽으로
    peers_ = std::move(peers);
    read_ = std::move(read);
    allow_ = std::move(allow);
    allow_all_ = std::move(all);
    loaded_ = true;
}

CommandGuard::Decision CommandGuard::check(int pid, const std::string& cmd, const std::string& claimed_from) {
    Decision d;
    if (path_.empty()) {  // 단독 실행: 보지 않음
        d.read = cmd == "get_status";
        d.from = claimed_from;
        return d;
    }
    reload();
    // 누구인가: pid가 같은 곳, 아니면 프로세스 그룹이 같은 곳
    std::string who;
    bool trusted = false;
    const int pgid = pid > 0 ? static_cast<int>(::getpgid(pid)) : -1;
    for (const auto& [name, p] : peers_)
        if ((p.pid > 0 && p.pid == pid) || (p.pgid > 0 && p.pgid == pgid)) {
            who = name;
            trusted = p.trusted_from;
            break;
        }
    d.trusted = trusted;
    if (who.empty()) d.from = "unknown:" + std::to_string(pid);
    else if (trusted) d.from = claimed_from.empty() ? who : claimed_from;
    else d.from = who;  // 믿지 않는 곳이 적은 from은 무시
    d.read = cmd == "get_status" || read_.count(cmd) > 0;
    if (d.read) return d;
    if (!loaded_) {  // 표가 없거나 못 읽음: 누가 보냈는지 가릴 수 없으니 쓰기는 거절(읽기는 위에서 통과)
        d.violation = true;
        d.reason = "no peers table yet";
        d.run = false;
        return d;
    }
    if (guard_ == "off") return d;
    const bool ok = !who.empty() && (allow_all_.count(who) || (allow_.count(who) && allow_.at(who).count(cmd)));
    if (ok) return d;
    d.violation = true;
    d.reason = who.empty() ? "unknown process (pid " + std::to_string(pid) + ")" : who + " is not allowed to send " + cmd;
    d.run = guard_ != "enforce";
    return d;
}

}  // namespace worker
