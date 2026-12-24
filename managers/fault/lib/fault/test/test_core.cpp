// fault 코어 단위 시험: 조건별 올림·내림, for_s·hold_s, 워커마다, 대응 한 번, 개발 모드 잡아 두기·run_held, status_lost, ack, 규칙 검사
#include <iostream>
#include <stdexcept>
#include <string>

#include "fault/engine.hpp"

using fault::Json;

static int failures = 0;
#define CHECK(cond)                                                            \
    do {                                                                       \
        if (!(cond)) {                                                         \
            std::cerr << __FILE__ << ":" << __LINE__ << ": FAIL " #cond "\n"; \
            ++failures;                                                        \
        }                                                                      \
    } while (0)

static const int64_t S = 1000000000;

static Json sys(const std::string& health, const std::string& cam1, const std::string& cam2 = "ok") {
    return {{"health", health}, {"workers", {{"cam1", {{"health", cam1}}}, {"cam2", {{"health", cam2}}}, {"x", {{"health", "fault"}}}}}};
}

static void test_health_rule() {
    fault::Engine e(fault::parse_rules(Json::parse(R"([
      {"id": "cam_lost", "when": {"health": {"worker": "cam*", "is": ["fault", "off"]}}, "for_s": 3, "severity": "error",
       "text": "camera lost", "do": [{"target": "payload-manager", "cmd": "payload.power", "args": {"module": "cam1", "on": true}}]}])")));
    e.set_system(sys("ok", "ok"), 0);
    CHECK(e.tick(0, true).events.empty());
    e.set_system(sys("degraded", "fault"), 1 * S);
    auto o = e.tick(1 * S, true);
    CHECK(o.events.empty() && e.active() == 0);  // 아직 3 s 안 됨
    o = e.tick(4 * S, true);
    CHECK(o.events.size() == 1 && o.events[0]["code"] == "fault_raised" && o.events[0]["severity"] == "error");
    CHECK(o.events[0]["detail"]["fault"] == "cam_lost:cam1" && o.events[0]["text"] == "camera lost (cam1)");
    CHECK(o.sends.size() == 1 && o.sends[0].action.cmd == "payload.power" && o.sends[0].fault == "cam_lost:cam1");
    CHECK(e.tick(5 * S, true).sends.empty());  // 올라가 있는 동안 다시 하지 않음
    e.action_result("cam_lost:cam1", 0, true, Json());
    auto snap = e.snapshot(5 * S);
    CHECK(snap["active"]["cam_lost:cam1"]["actions"][0]["ok"] == true && snap["worst"] == "error");
    CHECK(snap["counts"]["error"] == 1);
    CHECK(e.ack("cam_lost:cam1") && !e.ack("nope"));
    CHECK(e.snapshot(5 * S)["active"]["cam_lost:cam1"]["acked"] == true);
    e.set_system(sys("ok", "ok"), 6 * S);
    o = e.tick(6 * S, true);
    CHECK(o.events.size() == 1 && o.events[0]["code"] == "fault_cleared" && e.active() == 0);
    // 다시 올라가면 대응도 다시
    e.set_system(sys("degraded", "off"), 7 * S);
    e.tick(7 * S, true);
    CHECK(e.tick(10 * S, true).sends.size() == 1);
}

static void test_dev_mode_and_many() {
    fault::Engine e(fault::parse_rules(Json::parse(R"([
      {"id": "any", "when": {"health": {"worker": "cam*", "is": "fault"}}, "do": [{"target": "t", "cmd": "c"}]}])")));
    e.set_system(sys("degraded", "fault", "fault"), 0);
    auto o = e.tick(0, false);  // 개발 모드
    CHECK(o.events.size() == 4 && o.sends.empty());  // 워커마다 따로(raised·held 둘씩), 대응은 잡아 둠
    CHECK(e.snapshot(0)["active"]["any:cam2"]["actions"][0]["held"] == true);
    CHECK(e.held_count() == 2);
}

// 개발 모드 잡아 두기(docs/modes.md 3장): 이상·단계는 같게, 대응은 안 보내고 잡아 둠 → run_held로 보냄, 내리면 지움
static void test_held() {
    fault::Engine e(fault::parse_rules(Json::parse(R"([
      {"id": "cam", "when": {"health": {"worker": "cam1", "is": "fault"}}, "severity": "warning",
       "do": [{"target": "payload-manager", "cmd": "payload.restart", "args": {"module": "cam1"}},
              {"target": "payload-manager", "cmd": "payload.log"}],
       "stages": [{"after_s": 5, "severity": "error",
                   "do": [{"target": "payload-manager", "cmd": "payload.power", "args": {"module": "cam1", "on": false}}]},
                  {"after_s": 20, "severity": "critical"}]}])")));
    e.set_system(sys("degraded", "fault"), 0);
    auto o = e.tick(0, false);
    CHECK(o.sends.empty() && e.active() == 1 && e.worst() == "warning");
    CHECK(o.events.size() == 2 && o.events[0]["code"] == "fault_raised" && o.events[1]["code"] == "fault_action_held");
    CHECK(o.events[1]["severity"] == "notice" && o.events[1]["detail"]["fault"] == "cam:cam1" && o.events[1]["detail"]["stage"] == 0);
    CHECK(o.events[1]["detail"]["actions"].size() == 2 && o.events[1]["detail"]["actions"][0]["cmd"] == "payload.restart");
    CHECK(o.events[1]["detail"]["actions"][0]["args"]["module"] == "cam1");
    CHECK(e.tick(1 * S, false).events.empty());  // 잡아 둔 것을 다시 알리지 않음
    Json h = e.held(2 * S);
    CHECK(h.size() == 1 && h[0]["id"] == "cam:cam1" && h[0]["stage"] == 0 && h[0]["actions"].size() == 2 && h[0]["age_ms"] == 2000);
    CHECK(e.snapshot(2 * S)["held_actions"].size() == 1);
    // 단계는 그대로 오르고 그 단계 대응도 잡아 둠(단계 2는 do가 없어 잡을 것 없음)
    o = e.tick(5 * S, false);
    CHECK(o.sends.empty() && e.worst() == "error" && e.held_count() == 2);
    CHECK(o.events.size() == 2 && o.events[0]["code"] == "fault_escalated" && o.events[1]["code"] == "fault_action_held");
    CHECK(o.events[1]["detail"]["stage"] == 1);
    o = e.tick(20 * S, false);
    CHECK(o.events.size() == 1 && e.worst() == "critical" && e.held_count() == 2);
    // 보내기: 없는 것은 false, 있는 것은 sends(actions 칸 번호 그대로) + 목록에서 빠짐
    std::vector<fault::Engine::Send> sends;
    CHECK(!e.run_held("nope", 0, &sends) && !e.run_held("cam:cam1", 2, &sends) && sends.empty());
    CHECK(e.has_held("cam:cam1", 1) && !e.has_held("cam:cam1", 2));
    CHECK(e.run_held("cam:cam1", 1, &sends));
    CHECK(sends.size() == 1 && sends[0].action.cmd == "payload.power" && sends[0].index == 2 && sends[0].fault == "cam:cam1");
    CHECK(!e.run_held("cam:cam1", 1, &sends) && e.held_count() == 1);
    auto snap = e.snapshot(21 * S);
    CHECK(!snap["active"]["cam:cam1"]["actions"][2].contains("held") && snap["active"]["cam:cam1"]["actions"][2]["manual"] == true);
    CHECK(snap["active"]["cam:cam1"]["actions"][0]["held"] == true);
    e.action_result("cam:cam1", 2, true, Json());
    CHECK(e.snapshot(21 * S)["active"]["cam:cam1"]["actions"][2]["ok"] == true);
    // 내리면 잡아 둔 것도 지움
    e.set_system(sys("ok", "ok"), 22 * S);
    e.tick(22 * S, false);
    CHECK(e.active() == 0 && e.held_count() == 0 && e.held(22 * S).empty());
    // 운용: 바로 보내고 잡아 두지 않음
    e.set_system(sys("degraded", "fault"), 30 * S);
    o = e.tick(30 * S, true);
    CHECK(o.sends.size() == 2 && e.held_count() == 0 && o.events.size() == 1);
}

// 기준 F4 가운데 '위험 상태를 넣으면 경고가 선다'까지: 지표가 운용 범위를 넘으면(temp_max_c 90 > 85, 2 s) 규칙이 warning 으로 서고 돌아오면 내린다.
// 장치별 위험 목록·운용 범위 표(docs/device-safety.md)가 계약과 맞는지, 화면에 보이는지는 여기서 안 본다
static void test_metric_event_system() {
    fault::Engine e(fault::parse_rules(Json::parse(R"([
      {"id": "hot", "when": {"metric": {"worker": "sys*", "name": "temp_max_c", "above": 85}}, "for_s": 2, "severity": "warning"},
      {"id": "drop", "when": {"event": {"code": "link_*"}}, "hold_s": 5},
      {"id": "sysbad", "when": {"system": {"is": ["fault"]}}, "severity": "critical"}])")));
    e.set_system(sys("ok", "ok"), 0);
    e.set_metrics("sysmon", {{"temp_max_c", 90}});
    e.tick(0, true);
    CHECK(e.active() == 0);
    e.tick(2 * S, true);
    CHECK(e.active() == 1 && e.worst() == "warning");
    e.set_metrics("sysmon", {{"temp_max_c", 50}});
    e.tick(3 * S, true);
    CHECK(e.active() == 0);
    e.on_event("cam1", {{"code", "link_down"}}, 4 * S);
    e.on_event("cam1", {{"code", "other"}}, 4 * S);
    auto o = e.tick(4 * S, true);
    CHECK(o.events.size() == 1 && o.events[0]["detail"]["fault"] == "drop:cam1");
    e.tick(8 * S, true);
    CHECK(e.active() == 1);  // hold 5 s 안
    o = e.tick(10 * S, true);
    CHECK(o.events.size() == 1 && o.events[0]["code"] == "fault_cleared" && e.active() == 0);
    e.set_system(sys("fault", "ok"), 11 * S);
    e.tick(11 * S, true);
    CHECK(e.active() == 1 && e.worst() == "critical");
}

static void test_status_lost() {
    fault::Engine e(fault::parse_rules(Json::parse(R"([{"id": "h", "when": {"health": {"is": "fault"}}}])")));
    e.set_system(sys("degraded", "fault"), 0);
    e.tick(0, true);
    const size_t before = e.active();  // cam1·x fault
    CHECK(before == 2);
    e.set_system(Json(), 1 * S);  // 끊김: 건강 조건은 판정 못 함, 올라간 이상은 그대로
    e.tick(2 * S, true);
    CHECK(e.active() == 2);
    auto o = e.tick(4 * S + 1, true);  // 3 s 넘음
    CHECK(o.events.size() == 1 && o.events[0]["detail"]["fault"] == "status_lost" && e.active() == 3);
    e.set_system(sys("ok", "ok"), 5 * S);
    e.tick(5 * S, true);
    CHECK(e.active() == 1);  // status_lost·cam1 내림, x는 여전히 fault
}

static void test_rules() {
    auto bad = [](const char* text) {
        try {
            fault::parse_rules(Json::parse(text));
        } catch (const std::invalid_argument&) {
            return true;
        }
        return false;
    };
    CHECK(bad(R"({"id": "a"})"));
    CHECK(bad(R"([{"when": {"system": {"is": "ok"}}}])"));
    CHECK(bad(R"([{"id": "a", "when": {}}])"));
    CHECK(bad(R"([{"id": "a", "when": {"health": {"is": "x"}, "system": {"is": "y"}}}])"));
    CHECK(bad(R"([{"id": "a", "when": {"metric": {"name": "t"}}}])"));
    CHECK(bad(R"([{"id": "a", "when": {"system": {"is": "ok"}}, "severity": "panic"}])"));
    CHECK(bad(R"([{"id": "a", "when": {"system": {"is": "ok"}}, "do": [{"cmd": "x"}]}])"));
    CHECK(bad(R"([{"id": "a", "when": {"system": {"is": "ok"}}}, {"id": "a", "when": {"system": {"is": "ok"}}}])"));
    CHECK(bad(R"([{"id": "a", "when": {"event": {"code": "x"}}, "nope": 1}])"));
    CHECK(!bad(R"([{"id": "a", "when": {"event": {"code": "x", "worker": "c*"}}, "hold_s": 3, "severity": "critical", "text": "t",
                    "do": [{"target": "w", "cmd": "c", "args": {"k": 1}}]}])"));
    CHECK(fault::parse_rules(Json()).empty());
}


// 조합(all/any, 중첩): 시스템 전체로 한 번, 이름 = 규칙 id, status 없으면 모름(그대로 둠), 조합 안 이벤트는 hold_s
static void test_combined() {
    fault::Engine e(fault::parse_rules(Json::parse(R"([
      {"id": "both", "when": {"all": [{"health": {"worker": "cam*", "is": "fault"}},
                                      {"any": [{"metric": {"worker": "sys", "name": "temp", "above": 80}},
                                               {"event": {"code": "link_down"}}]}]},
       "for_s": 1, "hold_s": 5, "severity": "error"}])")));
    e.set_system(sys("degraded", "fault"), 0);
    e.set_metrics("sys", {{"temp", 50}});
    CHECK(e.tick(0, true).events.empty());                   // 건강만 참
    e.set_metrics("sys", {{"temp", 90}});
    CHECK(e.tick(1 * S, true).events.empty());               // 둘 다 참, for_s 1 s 기다림
    auto o = e.tick(2 * S, true);
    CHECK(o.events.size() == 1 && o.events[0]["detail"]["fault"] == "both" && e.active() == 1);
    CHECK(e.snapshot(2 * S)["active"]["both"]["worker"].is_null());
    e.set_system(Json(), 3 * S);                             // status 끊김: 모름 → 그대로
    o = e.tick(3 * S, true);
    CHECK(e.snapshot(3 * S)["active"].contains("both"));
    e.set_system(sys("degraded", "fault"), 4 * S);
    e.set_metrics("sys", {{"temp", 50}});
    o = e.tick(4 * S, true);
    CHECK(!e.snapshot(4 * S)["active"].contains("both"));   // any가 거짓 → 내림
    e.on_event("radio", {{"code", "link_down"}}, 4 * S);     // 이벤트로 any 참(5 s 유지)
    e.tick(4 * S, true);
    e.tick(5 * S, true);
    CHECK(e.snapshot(5 * S)["active"].contains("both"));
    e.tick(10 * S, true);                                    // hold_s 지남 → 내림
    CHECK(!e.snapshot(10 * S)["active"].contains("both"));
}

// 단계: after_s마다 심각도·대응을 올림(단계마다 한 번), 풀리면 끝, 다시 올라가면 처음부터, 개발 모드는 건너뜀
static void test_stages() {
    fault::Engine e(fault::parse_rules(Json::parse(R"([
      {"id": "cam", "when": {"health": {"worker": "cam1", "is": "fault"}}, "severity": "warning",
       "do": [{"target": "payload-manager", "cmd": "payload.restart", "args": {"module": "cam1"}}],
       "stages": [{"after_s": 5, "severity": "error", "text": "cam still lost",
                   "do": [{"target": "payload-manager", "cmd": "payload.power", "args": {"module": "cam1", "on": false}}]},
                  {"after_s": 20, "severity": "critical"}]}])")));
    e.set_system(sys("degraded", "fault"), 0);
    auto o = e.tick(0, true);
    CHECK(o.sends.size() == 1 && o.sends[0].action.cmd == "payload.restart" && o.sends[0].index == 0);
    CHECK(e.tick(4 * S, true).sends.empty());
    o = e.tick(5 * S, true);
    CHECK(o.sends.size() == 1 && o.sends[0].action.cmd == "payload.power" && o.sends[0].index == 1);
    CHECK(o.events.size() == 1 && o.events[0]["code"] == "fault_escalated" && o.events[0]["severity"] == "error");
    CHECK(o.events[0]["detail"]["stage"] == 1 && o.events[0]["text"] == "cam still lost (cam1)");
    auto snap = e.snapshot(5 * S);
    CHECK(snap["active"]["cam:cam1"]["stage"] == 1 && snap["active"]["cam:cam1"]["severity"] == "error" && snap["worst"] == "error");
    CHECK(snap["active"]["cam:cam1"]["actions"][1]["stage"] == 1);
    CHECK(e.tick(6 * S, true).sends.empty());              // 같은 단계는 다시 안 함
    o = e.tick(30 * S, true);
    CHECK(o.sends.empty() && o.events.size() == 1 && e.worst() == "critical");
    e.action_result("cam:cam1", 1, true, Json());
    CHECK(e.snapshot(30 * S)["active"]["cam:cam1"]["actions"][1]["ok"] == true);
    e.set_system(sys("ok", "ok"), 31 * S);
    o = e.tick(31 * S, true);
    CHECK(o.events.size() == 1 && o.events[0]["code"] == "fault_cleared" && e.active() == 0);
    // 다시: 처음 단계부터, 개발 모드면 건너뜀 표시
    e.set_system(sys("degraded", "fault"), 40 * S);
    e.tick(40 * S, false);
    o = e.tick(46 * S, false);
    CHECK(o.sends.empty() && e.snapshot(46 * S)["active"]["cam:cam1"]["stage"] == 1);
    CHECK(e.snapshot(46 * S)["active"]["cam:cam1"]["actions"][1]["held"] == true);
}

static void test_rules_v2() {
    auto bad = [](const char* text) {
        try {
            fault::parse_rules(Json::parse(text));
        } catch (const std::invalid_argument&) {
            return true;
        }
        return false;
    };
    CHECK(bad(R"([{"id": "a", "when": {"all": []}}])"));
    CHECK(bad(R"([{"id": "a", "when": {"any": [{"nope": {}}]}}])"));
    CHECK(bad(R"([{"id": "a", "when": {"all": [{"all": [{"all": [{"all": [{"all": [{"system": {"is": "ok"}}]}]}]}]}]}}])"));
    CHECK(bad(R"([{"id": "a", "when": {"system": {"is": "ok"}}, "stages": []}])"));
    CHECK(bad(R"([{"id": "a", "when": {"system": {"is": "ok"}}, "stages": [{"after_s": 0, "severity": "error"}]}])"));
    CHECK(bad(R"([{"id": "a", "when": {"system": {"is": "ok"}}, "stages": [{"after_s": 5, "severity": "error"}, {"after_s": 5, "severity": "error"}]}])"));
    CHECK(bad(R"([{"id": "a", "when": {"system": {"is": "ok"}}, "severity": "error", "stages": [{"after_s": 5, "severity": "warning"}]}])"));
    CHECK(bad(R"([{"id": "a", "when": {"system": {"is": "ok"}}, "stages": [{"after_s": 5, "severity": "error", "x": 1}]}])"));
    CHECK(!bad(R"([{"id": "a", "when": {"any": [{"system": {"is": "fault"}}, {"all": [{"event": {"code": "x"}}, {"metric": {"name": "t", "below": 1}}]}]},
                    "stages": [{"after_s": 2, "severity": "error", "do": [{"target": "w", "cmd": "c"}]}, {"after_s": 9, "severity": "critical"}]}])"));
}

// 오르내림 상한(기준 C12): 같은 이상이 창 안에 max_actions 번 대응을 보냈으면 그다음부터 멈추고 경고, ack 로 다시
static void test_flapping_limit() {
    fault::Engine e(fault::parse_rules(Json::parse(R"([
      {"id": "cam_lost", "when": {"health": {"worker": "cam1", "is": ["fault"]}}, "for_s": 0, "hold_s": 0,
       "max_actions": 2, "window_s": 60, "do": [{"target": "payload-manager", "cmd": "payload.power", "args": {"on": true}}]}])")));
    int64_t t = 0;
    auto flap = [&](size_t* sends, bool* suppressed_event) {
        e.set_system(sys("degraded", "fault"), t);
        auto o = e.tick(t, true);
        *sends = o.sends.size();
        *suppressed_event = false;
        for (const auto& ev : o.events) *suppressed_event = *suppressed_event || ev["code"] == "fault_action_suppressed";
        t += S;
        e.set_system(sys("ok", "ok"), t);
        e.tick(t, true);
        t += S;
    };
    size_t n = 0;
    bool sup = false;
    flap(&n, &sup);
    CHECK(n == 1 && !sup);
    flap(&n, &sup);
    CHECK(n == 1 && !sup);
    flap(&n, &sup);  // 셋째: 창 안 2번을 넘음 → 멈춤
    CHECK(n == 0 && sup);
    t += 120 * S;    // 창이 지나도 사람이 볼 때까지 멈춰 있다
    flap(&n, &sup);
    CHECK(n == 0 && sup);
    e.set_system(sys("degraded", "fault"), t);
    e.tick(t, true);
    auto snap = e.snapshot(t);
    CHECK(snap["active"]["cam_lost:cam1"]["suppressed"] == true && snap["active"]["cam_lost:cam1"]["actions"][0]["suppressed"] == true);
    CHECK(e.ack("cam_lost:cam1"));
    CHECK(e.snapshot(t)["active"]["cam_lost:cam1"]["suppressed"] == false);
    t += S;
    e.set_system(sys("ok", "ok"), t);
    e.tick(t, true);
    t += S;
    flap(&n, &sup);  // ack 뒤: 다시 보낸다
    CHECK(n == 1 && !sup);
    // 개발 모드는 세지 않는다(잡아 둘 뿐), max_actions 0 = 상한 없음
    fault::Engine d(fault::parse_rules(Json::parse(R"([
      {"id": "r", "when": {"health": {"worker": "cam1", "is": ["fault"]}}, "hold_s": 0, "max_actions": 0,
       "do": [{"target": "m", "cmd": "x"}]}])")));
    size_t total = 0;
    for (int i = 0; i < 10; ++i) {
        d.set_system(sys("degraded", "fault"), i * 2 * S);
        total += d.tick(i * 2 * S, true).sends.size();
        d.set_system(sys("ok", "ok"), (i * 2 + 1) * S);
        d.tick((i * 2 + 1) * S, true);
    }
    CHECK(total == 10);
    bool threw = false;
    try {
        fault::parse_rules(Json::parse(R"([{"id": "r", "when": {"system": {"is": ["fault"]}}, "max_actions": -1}])"));
    } catch (const std::invalid_argument&) {
        threw = true;
    }
    CHECK(threw);
}

// 운용 대응 표(design.md 4.2): 묶음·심각도로 대응. 워커 선언은 자기 일만, 다른 곳을 시키는 것은 표가
static void test_policy() {
    // 워커 등록부에서 온 규칙(Manager가 worker 칸·self를 채워 줌)
    auto rules = fault::parse_rules(Json::parse(R"([
      {"id": "cam_t.link", "when": {"metric": {"worker": "cam", "name": "link", "below": 0.5}}, "severity": "critical",
       "do": [{"target": "cam", "cmd": "reconnect"}]},
      {"id": "cam_t.hot", "when": {"metric": {"worker": "cam", "name": "temp", "above": 70}}, "severity": "warning",
       "stages": [{"after_s": 5, "severity": "critical"}]},
      {"id": "log_t.full", "when": {"metric": {"worker": "log", "name": "free", "below": 1}}, "severity": "critical"}])"));
    for (auto& r : rules) r.owner = r.id.rfind("cam_t.", 0) == 0 ? "cam" : "log";
    fault::Engine e(rules);
    e.set_groups({{"cam", "flight"}, {"log", "storage"}});
    e.set_policy(fault::parse_policy(Json::parse(R"([
      {"group": "flight", "severity": "critical", "do": [{"target": "fc", "cmd": "rtl"}]},
      {"rule": "cam_t.*", "severity": "critical", "do": [{"target": "fc", "cmd": "rtl"}, {"target": "cam", "cmd": "reconnect"}]}])")));
    e.set_metrics("cam", {{"link", 0}, {"temp", 20}});
    e.set_metrics("log", {{"free", 0}});
    auto o = e.tick(0, true);
    // cam: 자기 복구 + 표의 귀환(같은 대응은 한 번). log: storage 묶음이라 표에 안 맞음 → 대응 없음(알림만)
    int rtl = 0, reconnect = 0, other = 0;
    for (const auto& s : o.sends) {
        if (s.action.target == "fc" && s.action.cmd == "rtl") ++rtl;
        else if (s.action.target == "cam" && s.action.cmd == "reconnect") ++reconnect;
        else ++other;
    }
    CHECK(rtl == 1 && reconnect == 1 && other == 0);
    CHECK(e.active() == 2);
    // 단계로 심각도가 오르면 그때 표를 다시 봄
    e.set_metrics("cam", {{"link", 1}, {"temp", 80}});
    o = e.tick(1 * S, true);
    CHECK(o.sends.empty());  // warning: 표에 없음
    o = e.tick(6 * S, true);
    CHECK(o.sends.size() == 2 && o.sends[0].action.cmd == "rtl" && o.sends[1].action.cmd == "reconnect");  // 두 항목이 맞아도 같은 대응은 한 번
    // 표가 비면(플랫폼 기본값) 알림만
    fault::Engine bare(rules);
    bare.set_metrics("cam", {{"link", 0}});
    o = bare.tick(0, true);
    CHECK(o.sends.size() == 1 && o.sends[0].action.target == "cam");  // 자기 복구만
    // set_rules: 빠진 규칙의 이상은 내려감
    e.set_rules({});
    e.tick(7 * S, true);
    CHECK(e.active() == 0);
    // 표 검사
    bool threw = false;
    try { fault::parse_policy(Json::parse(R"([{"severity": "bad", "do": []}])")); } catch (const std::invalid_argument&) { threw = true; }
    CHECK(threw);
    threw = false;
    try { fault::parse_policy(Json::parse(R"([{"group": "x"}])")); } catch (const std::invalid_argument&) { threw = true; }
    CHECK(threw);
}

int main() {
    test_policy();
    test_combined();
    test_stages();
    test_rules_v2();
    test_health_rule();
    test_dev_mode_and_many();
    test_held();
    test_metric_event_system();
    test_status_lost();
    test_rules();
    test_flapping_limit();
    if (failures) {
        std::cerr << failures << " failure(s)\n";
        return 1;
    }
    std::cout << "fault core: all tests passed\n";
    return 0;
}
