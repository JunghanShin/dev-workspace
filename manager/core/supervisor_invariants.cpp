// Supervisor 불변식(아키텍처 기준 C13, supervisor.hpp broken_invariant). App 이 루프마다 보고 깨졌으면 끝낸다.
#include <map>
#include <string>

#include "supervisor.hpp"

namespace pm {

std::string Supervisor::broken_invariant() const {
    std::map<int, std::string> owner;
    for (const auto& w : workers_) {
        if (w->pid < 0 || w->pid == 1)
            return w->id + " has pid " + std::to_string(w->pid) + " (its process group would be the whole board)";
        if (w->pid > 0) {
            const auto [it, fresh] = owner.emplace(w->pid, w->id);
            if (!fresh) return "workers " + it->second + " and " + w->id + " share pid " + std::to_string(w->pid);
        }
        if ((w->actual == "starting" || w->actual == "running") && !w->has_proc())
            return w->id + " is " + w->actual + " without a process";
    }
    return "";
}

}  // namespace pm
