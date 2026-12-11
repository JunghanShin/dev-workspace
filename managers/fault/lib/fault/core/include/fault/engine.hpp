// 이상 판단 엔진(managers/fault/design.md 2·3장). 시스템 호출·시계를 모른다(시각은 인자로).
//
//   규칙: 조건 하나(health | metric | event | system) → 심각도 → 대응(do: mission.send로 보낼 명령들)
//   올림: 조건이 for_s 넘게 이어짐(event는 받는 즉시, hold_s 지나면 내림). 올릴 때 대응 한 번
//   개발 모드(docs/modes.md 3장): 판정·단계는 같고 대응은 보내지 않고 잡아 둠(이상·단계마다 하나, run_held로 보냄, 내리면 지움)
//   워커 글롭에 여럿이 맞으면 워커마다 따로(이상 이름 "<규칙>:<워커>")
//   status가 3 s 넘게 끊기면 이상 status_lost(warning)를 스스로 올림
//   조합·단계(managers/fault/escalate.md): when {"all"|"any": [조건...]}(중첩, 시스템 전체로 한 번 판정, 이름 = 규칙 id),
//   stages [{after_s, severity, text?, do?}]: 올라간 뒤 after_s가 지나면 심각도를 올리고 그 단계 대응을 한 번
//   오르내림 상한(아키텍처 기준 C12): 같은 이상이 window_s 안에 max_actions 번 대응을 보냈으면 그다음 올림부터 대응을 멈춘다
//   (fault_action_suppressed 경고, 대응 칸 "suppressed"). 사람이 ack 해야 다시 보낸다. max_actions 0 = 상한 없음
//   운용 대응 표(policy, design.md 4.2): 올라가거나 단계가 오를 때 그 심각도·워커 묶음·규칙에 맞는 항목의 대응을 더한다
//   (같은 대응은 한 번). 무엇을 할지는 운용 쪽이 정하고 플랫폼 기본값은 비어 있음(알림만)
#pragma once

#include <cstdint>
#include <map>
#include <optional>
#include <set>
#include <string>
#include <vector>

#include "nlohmann/json.hpp"

namespace fault {

using Json = nlohmann::json;

struct Condition {
    enum Kind { Health, Metric, Event, System, All, Any } kind = Health;
    std::vector<Condition> children;  // All·Any
    int leaf = 0;                     // 조합 안 이벤트 조건 번호(규칙 안에서 1부터)
    std::string worker = "*";       // 워커 id 글롭(health·metric·event)
    std::set<std::string> is;       // health·system: 이 건강들 중 하나면 참
    std::string name;               // metric 이름
    std::optional<double> above, below;
    std::string code;               // event code(글롭)
};

struct Action {
    std::string target, cmd;
    Json args = Json::object();
};

struct Stage {
    double after_s = 0;  // 올라간 때부터
    std::string severity, text;  // text가 비면 그대로
    std::vector<Action> actions;
};

struct Rule {
    std::string id, severity = "warning", text;
    Condition when;
    double for_s = 0, hold_s = 10;
    int max_actions = 3;     // window_s 안에 대응을 보낸 올림 수 상한(0 = 없음)
    double window_s = 600;
    std::vector<Action> actions;
    std::vector<Stage> stages;  // after_s 오름차순, 심각도는 내려가지 않음
    bool combined() const { return when.kind == Condition::All || when.kind == Condition::Any; }
    std::string owner;  // 워커 선언 규칙이면 그 워커 id(조합 규칙도 운용 대응 표의 묶음을 찾게)
};

// 운용 대응 표 항목: 적은 거르개만 따짐(group·rule 글롭, severity 같음) → do
struct Policy {
    std::string group, severity, rule;
    std::vector<Action> actions;
};

// 설정 config["rules"] → 규칙(틀리면 std::invalid_argument)
std::vector<Rule> parse_rules(const Json& rules);
int severity_rank(const std::string& s);  // none 0, warning 1, error 2, critical 3
// 설정 config["policy"] → 운용 대응 표(틀리면 std::invalid_argument)
std::vector<Policy> parse_policy(const Json& policy);

class Engine {
public:
    explicit Engine(std::vector<Rule> rules = {}) : rules_(std::move(rules)) {}

    // 규칙 바꾸기(워커 등록부가 바뀜). 빠진 규칙의 이상은 다음 tick 에 내려감
    void set_rules(std::vector<Rule> rules) { rules_ = std::move(rules); }
    void set_policy(std::vector<Policy> policy) { policy_ = std::move(policy); }
    void set_groups(std::map<std::string, std::string> groups) { groups_ = std::move(groups); }  // 워커 id → 묶음
    size_t rules() const { return rules_.size(); }

    // status 주제 system(null이면 끊김)
    void set_system(const Json& system, int64_t now_ns);
    void set_metrics(const std::string& worker, const Json& metrics);
    void remove_worker(const std::string& worker);
    void on_event(const std::string& src, const Json& event, int64_t now_ns);

    struct Send {
        std::string fault;  // 이상 이름
        size_t index;       // actions 칸 번호
        Action action;
    };
    struct Out {
        std::vector<Json> events;  // fault_raised·fault_escalated·fault_cleared·fault_action_held(공통 이벤트 형식의 code·severity·text·detail)
        std::vector<Send> sends;   // 지금 보낼 대응
    };
    // 판정. operation: 운용 모드면 대응을 보냄, 아니면 잡아 둠(held, 이벤트 fault_action_held)
    Out tick(int64_t now_ns, bool operation);
    // 잡아 둔 대응(이상 fault, 단계 stage: 0 = 처음 do, n = stages[n-1].do)을 꺼내 sends에 붙임. 없으면 false
    bool run_held(const std::string& fault, size_t stage, std::vector<Send>* sends);
    bool has_held(const std::string& fault, size_t stage) const;
    Json held(int64_t now_ns) const;  // [{"id", "stage", "actions": [{"target", "cmd", "args"}], "held_ns", "age_ms"}]
    size_t held_count() const;
    void action_result(const std::string& fault, size_t index, bool ok, const Json& error);
    bool ack(const std::string& fault);

    Json snapshot(int64_t now_ns) const;
    size_t active() const { return active_.size(); }
    std::string worst() const;

private:
    struct Active {
        std::string rule, worker, severity, text;
        int64_t since = 0;
        bool acked = false;
        bool suppressed = false;  // 오르내림 상한을 넘어 대응을 멈춤(ack 로 풂)
        size_t stage = 0;  // 0 = 처음, n = stages[n-1]까지 감
        Json actions = Json::array();
        struct Hold {
            int64_t at = 0;
            std::vector<std::pair<size_t, Action>> actions;  // (actions 칸 번호, 대응)
        };
        std::map<size_t, Hold> held;  // 단계 → 잡아 둔 대응(개발 모드)
    };
    enum class Tri { False, True, Unknown };
    void raise(const std::string& key, const Rule& r, const std::string& worker, int64_t now, bool operation, Out& out);
    void clear(const std::string& key, Out& out);
    void add_actions(Active& a, const std::string& key, const std::vector<Action>& acts, size_t stage, bool operation, int64_t now,
                     Out& out);
    void escalate(int64_t now, bool operation, Out& out);
    // 운용 대응 표에서 이 올림·단계에 맞는 대응(already 와 같은 것은 뺌)
    std::vector<Action> policy_actions(const Rule& r, const std::string& worker, const std::string& severity,
                                       const std::vector<Action>& already) const;
    Tri eval(const Rule& r, const Condition& c, int64_t now) const;
    void note_event(const Rule& r, const Condition& c, const std::string& src, const std::string& code, int64_t now);

    std::vector<Rule> rules_;
    std::vector<Policy> policy_;
    std::map<std::string, std::string> groups_;
    Json health_ = Json();           // system.workers
    std::string system_health_;
    bool status_link_ = false;
    int64_t status_lost_since_ = 0;  // 0이면 붙어 있음
    std::map<std::string, Json> metrics_;
    std::map<std::string, int64_t> event_at_;   // "<규칙>:<워커>" → 마지막 이벤트 시각
    std::map<std::string, std::map<std::string, int64_t>> leaf_event_at_;  // 조합: "<규칙>#<번호>" → 워커 → 마지막 이벤트
    std::map<std::string, int64_t> true_since_; // 조건이 참이 된 시각
    std::map<std::string, Active> active_;
    std::map<std::string, std::vector<int64_t>> action_at_;  // 이상 이름 → 대응을 보낸 올림 시각(창 안만)
    std::set<std::string> suppressed_;                       // 상한을 넘어 사람 확인을 기다리는 이상(내려가도 남는다)
};

}  // namespace fault
