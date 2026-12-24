// record 코어 단위 시험: 플랫폼 규칙(예전 workspace-logger와 같은 줄), 기록 파일(이어 쓰기·나누기·지우기), 찾기
#include <dirent.h>
#include <sys/stat.h>
#include <ctime>
#include <sys/time.h>
#include <unistd.h>

#include <cstdio>
#include <cstdlib>
#include <fstream>
#include <iostream>
#include <map>
#include <string>
#include <vector>

#include "record/counts.hpp"
#include "record/platform.hpp"
#include "record/store.hpp"
#include "record/topics.hpp"

using record::Json;

static int failures = 0;
#define CHECK(cond)                                                              \
    do {                                                                         \
        if (!(cond)) {                                                           \
            std::cerr << __FILE__ << ":" << __LINE__ << ": FAIL " #cond "\n";   \
            ++failures;                                                          \
        }                                                                        \
    } while (0)

static std::string tmpdir() {
    char tmpl[] = "/tmp/rec-test-XXXXXX";
    return mkdtemp(tmpl);
}

static std::vector<std::string> names(const std::string& dir) {
    std::vector<std::string> out;
    if (DIR* d = opendir(dir.c_str())) {
        while (dirent* e = readdir(d))
            if (std::string(e->d_name).size() > 6 && std::string(e->d_name).find(".jsonl") != std::string::npos)
                out.push_back(e->d_name);
        closedir(d);
    }
    return out;
}

static Json worker_msg(const std::string& id, const std::string& actual, int cpu) {
    return Json::parse(R"({"event":"worker_status","data":{"id":")" + id + R"(","type":"cam","desired_state":"running","actual_state":")" +
                       actual + R"(","pid":10,"metrics":{"cpu":)" + std::to_string(cpu) + "}}}");
}

static void test_platform() {
    record::PlatformRecorder p(1.0);
    // 처음: 바뀐 것으로 남김. type은 빠지고 끝에 worker_type, 키 순서는 type, changed, data...
    auto r = p.handle(worker_msg("cam1", "running", 1), 10.0);
    CHECK(r.size() == 1);
    CHECK(r[0].dump() ==
          R"({"type":"worker","changed":true,"id":"cam1","desired_state":"running","actual_state":"running","pid":10,"metrics":{"cpu":1},"worker_type":"cam"})");
    // 상태 같고 간격 안: 안 남김
    CHECK(p.handle(worker_msg("cam1", "running", 2), 10.5).empty());
    // 간격 지남: changed false로 남김
    r = p.handle(worker_msg("cam1", "running", 3), 11.0);
    CHECK(r.size() == 1 && r[0]["changed"] == false);
    {  // 실행 중이 아닌 워커는 stopped 간격(retention.md): 상태가 바뀌면 바로, 그 뒤 60 s 안에는 안 남김
        record::PlatformRecorder ps(5.0, 60.0);
        CHECK(ps.handle(worker_msg("x", "stopped", 1), 100.0).size() == 1);
        CHECK(ps.handle(worker_msg("x", "stopped", 2), 130.0).empty());
        CHECK(ps.handle(worker_msg("x", "stopped", 3), 161.0).size() == 1);
        CHECK(ps.handle(worker_msg("x", "running", 4), 162.0).size() == 1);  // 바뀜: 바로
        CHECK(ps.handle(worker_msg("x", "running", 5), 165.0).empty());      // 실행 중 5 s 안
        CHECK(ps.handle(worker_msg("x", "running", 6), 167.5).size() == 1);
    }
    // 상태 바뀜: 간격 안이라도 바로
    r = p.handle(worker_msg("cam1", "stopping", 3), 11.1);
    CHECK(r.size() == 1 && r[0]["changed"] == true);
    // 빠짐
    r = p.handle(Json::parse(R"({"event":"worker_removed","data":{"id":"cam1"}})"), 12);
    CHECK(r.size() == 1 && r[0].dump() == R"({"type":"removed","id":"cam1"})");
    // 명령: 모두
    r = p.handle(Json::parse(R"({"event":"command","data":{"op":"start","id":"x","ok":true}})"), 12);
    CHECK(r.size() == 1 && r[0].dump() == R"({"type":"command","op":"start","id":"x","ok":true})");
    // system: 바뀔 때만
    const Json sys = Json::parse(R"({"event":"manager_status","data":{"clients":{"rest":true}}})");
    CHECK(p.handle(sys, 13).size() == 1);
    CHECK(p.handle(sys, 14).empty());
    // 모르는 event·깨진 모양: 무시
    CHECK(p.handle(Json::parse(R"({"event":"other","data":{}})"), 15).empty());
    CHECK(p.handle(Json::parse(R"([1,2])"), 15).empty());
    // 끊김: 붙어 있지 않으면 안 남김, 붙어 있었으면 하나. 그 뒤 모두 새로
    CHECK(p.disconnected("x").empty());
    CHECK(p.connected().dump() == R"({"type":"logger","event":"connected"})");
    auto d = p.disconnected("gone");
    CHECK(d.size() == 1 && d[0].dump() == R"({"type":"logger","event":"disconnected","reason":"gone"})");
    CHECK(p.handle(sys, 16).size() == 1);  // 잊었으니 다시 남김
}

static void test_line() {
    Json rec = Json::parse(R"({"type":"logger","event":"start","pid":5,"text":"한글"})");
    const std::string line = record::make_line(rec, "2026-11-24T10:00:00.123+09:00", 42);
    CHECK(line == "{\"t\":\"2026-11-24T10:00:00.123+09:00\",\"t_mono_ns\":42,\"type\":\"logger\",\"event\":\"start\",\"pid\":5,\"text\":\"한글\"}\n");
    const std::string iso = record::now_iso();
    CHECK(iso.size() == 29 && iso[10] == 'T' && iso[19] == '.' && (iso[23] == '+' || iso[23] == '-'));
}

static void test_file() {
    const std::string dir = tmpdir();
    {
        record::RecordFile f(dir, 200, 450, 0, "bootaaaa");
        CHECK(names(dir).size() == 1);
        CHECK(f.path().find("_bootaaaa.jsonl") != std::string::npos);
        for (int i = 0; i < 3; ++i) CHECK(f.write(std::string(90, 'a' + i) + "\n"));  // 273 B → 넘어서 새 파일
        CHECK(names(dir).size() == 2);
    }
    // 같은 부팅이면 마지막 파일에 이어 씀
    {
        record::RecordFile f(dir, 200, 450, 0, "bootaaaa");
        CHECK(names(dir).size() == 2);
        // 많이 쓰면 오래된 파일부터 지움(전체 450 B 상한)
        for (int i = 0; i < 12; ++i) {
            CHECK(f.write(std::string(99, 'x') + "\n"));
            sleep(i == 5 ? 1 : 0);  // 파일 이름(초)이 겹치지 않게 한 번
        }
        CHECK(f.removed() > 0);
        uint64_t total = 0;
        for (const auto& n : names(dir)) {
            struct stat st {};
            stat((dir + "/" + n).c_str(), &st);
            total += st.st_size;
        }
        CHECK(total <= 450 + 200);
    }
    // 다른 부팅: 새 파일
    {
        record::RecordFile f(dir, 200, 100000, 0, "bootbbbb");
        CHECK(f.path().find("_bootbbbb.jsonl") != std::string::npos);
    }
    // 보존(retention.md): 기간이 지난 파일, 디스크 빈 곳이 모자라면 오래된 것부터. 지금 파일은 안 지움
    {
        const std::string d2 = tmpdir();
        for (const char* n : {"20200101-000000_old00001.jsonl", "20200102-000000_old00002.jsonl", "20200103-000000_old00003.jsonl"}) {
            std::ofstream(d2 + "/" + n) << "x\n";
        }
        const std::string old1 = d2 + "/20200101-000000_old00001.jsonl";
        timeval tv[2] = {{0, 0}, {0, 0}};
        tv[0].tv_sec = tv[1].tv_sec = ::time(nullptr) - 30 * 86400;  // 30일 전
        utimes(old1.c_str(), tv);
        record::RecordFile f(d2, 1 << 20, 1 << 30, 0, "bootcccc");
        CHECK(names(d2).size() == 4);
        uint64_t free_b = 1ull << 40;
        f.set_retention(14 * 86400.0, 100, [&] { return free_b; });  // 14일: 30일 된 파일 하나
        CHECK(names(d2).size() == 3 && f.removed_age() == 1);
        free_b = 50;  // 빈 곳 모자람: 지금 파일 빼고 다 지움
        f.set_retention(14 * 86400.0, 100, [&] { return free_b; });
        CHECK(names(d2).size() == 1 && f.removed_free() == 2 && names(d2)[0].find("bootcccc") != std::string::npos);
        (void)!std::system(("rm -rf " + d2).c_str());
    }
    (void)!std::system(("rm -rf " + dir).c_str());
}

static void test_find() {
    const std::string dir = tmpdir();
    {
        std::ofstream a(dir + "/20261124-100000_bootold0.jsonl");
        a << R"({"t":"2026-11-24T10:00:00.000+09:00","type":"worker","id":"cam1"})" "\n";
        a << R"({"t":"2026-11-24T10:00:05.000+09:00","type":"command","id":"cam2"})" "\n";
        std::ofstream b(dir + "/20261124-110000_bootnew0.jsonl");
        b << R"({"t":"2026-11-24T11:00:00.000+09:00","t_mono_ns":100,"type":"event","src":"cam1","topic":"camera"})" "\n";
        b << "not json\n";
        b << R"({"t":"2026-11-24T11:00:01.000+09:00","t_mono_ns":200,"type":"topic","src":"cam2","topic":"camera"})" "\n";
    }
    auto q = [&](const char* text) { return record::find(dir, Json::parse(text), "bootnew0"); };
    CHECK(q("{}")["lines"].size() == 4);
    CHECK(q(R"({"types":["worker","command"]})")["lines"].size() == 2);
    CHECK(q(R"({"src":"cam1"})")["lines"].size() == 2);   // id 또는 src
    CHECK(q(R"({"src":"cam*","topic":"camera"})")["lines"].size() == 2);
    CHECK(q(R"({"since":"2026-11-24T10:00:01"})")["lines"].size() == 3);
    CHECK(q(R"({"until":"2026-11-24T10"})")["lines"].size() == 2);  // 앞부분 포함
    auto m = q(R"({"since_ns":150})");
    CHECK(m["lines"].size() == 1 && m["files"] == 1);  // 이 부팅 파일만
    auto l = q(R"({"limit":3})");
    CHECK(l["lines"].size() == 3 && l["more"] == true);
    CHECK(q(R"({"limit":100000})")["more"] == false);
    (void)!std::system(("rm -rf " + dir).c_str());
}

// 나눠 찾기(B18): 범위 밖 파일 빼기, 조각으로 나눠 합쳐도 차례로 찾은 것과 같음
static void test_find_split() {
    const std::string dir = tmpdir();
    std::vector<std::string> all;
    for (int f = 0; f < 3; ++f) {
        std::ofstream o(dir + "/2026112" + std::to_string(4 + f) + "-100000_bootnew0.jsonl");
        for (int i = 0; i < 300; ++i) {
            char t[64];
            std::snprintf(t, sizeof t, "2026-11-2%dT10:%02d:%02d.000+09:00", 4 + f, i / 60, i % 60);
            const std::string line = std::string(R"({"t":")") + t + R"(","t_mono_ns":)" + std::to_string(f * 1000 + i) +
                                     R"(,"type":"topic","src":")" + (i % 7 == 0 ? "needle" : "hay") + R"("})";
            o << line << "\n";
            all.push_back(line);
        }
    }
    const auto q1 = record::parse_find(Json::parse(R"({"since":"2026-11-26"})"), "bootnew0");
    auto files = record::find_candidates(dir, q1);
    CHECK(files.size() == 3);
    record::find_prune(q1, files);
    CHECK(files.size() == 1 && files[0].find("20261126") != std::string::npos);  // 앞 두 파일은 열지 않음
    const auto q2 = record::parse_find(Json::parse(R"({"until":"2026-11-24"})"), "bootnew0");
    files = record::find_candidates(dir, q2);
    record::find_prune(q2, files);
    CHECK(files.size() == 1);  // 앞부분 포함: 24일 파일만
    const auto q3 = record::parse_find(Json::parse(R"({"until_ns":500})"), "bootnew0");
    files = record::find_candidates(dir, q3);
    record::find_prune(q3, files);
    CHECK(files.size() == 1);

    // 조각을 아무 데서나(줄 끝) 잘라 find_chunk → find_merge = find
    for (const char* text : {R"({"src":"needle"})", R"({"limit":10})", R"({"since":"2026-11-25T10:02"})", "{}"}) {
        const auto q = record::parse_find(Json::parse(text), "bootnew0");
        auto fs = record::find_candidates(dir, q);
        record::find_prune(q, fs);
        std::vector<std::string> parts;
        for (const auto& path : fs) {
            std::ifstream in(path);
            std::string data{std::istreambuf_iterator<char>(in), std::istreambuf_iterator<char>()};
            for (size_t pos = 0; pos < data.size();) {
                size_t end = std::min(data.size(), pos + 1000);
                end = data.find('\n', end == 0 ? 0 : end - 1);
                end = end == std::string::npos ? data.size() : end + 1;
                parts.push_back(record::find_chunk(q, std::string_view(data).substr(pos, end - pos)));
                pos = end;
            }
        }
        const Json merged = record::find_merge(q, parts, fs.size());
        const Json direct = record::find(dir, Json::parse(text), "bootnew0");
        CHECK(merged["lines"] == direct["lines"] && merged["more"] == direct["more"]);
    }
    CHECK(record::find(dir, Json::parse(R"({"src":"needle","limit":5000})"), "bootnew0")["lines"].size() == 3 * 43);
    auto l = record::find(dir, Json::parse(R"({"limit":10})"), "bootnew0");
    CHECK(l["lines"].size() == 10 && l["more"] == true && l["lines"][9]["t_mono_ns"] == 9);
    (void)!std::system(("rm -rf " + dir).c_str());
}

// 워커 등록부의 기록 주기(design.md 4.2): 운용 쪽 topics → 워커 선언 → 기본값 순, 처음 맞는 것
static void test_declared_topics() {
    const int64_t S = 1000000000;
    std::map<std::string, Json> decl = {{"cam", Json::parse(R"([{"match": "cam.pose", "interval_ms": 100}, {"match": "other.x", "interval_ms": 0}])")}};
    record::TopicRules d;  // topics 안 적음: 선언 + 기본값
    d.set_declared(decl);
    CHECK(d.declared() == 1);  // 남의 주제(other.x)는 뺌
    CHECK(d.take("cam", "pose", 1 * S, false) && d.take("cam", "pose", 1 * S + S / 5, false));  // 100 ms
    CHECK(d.take("cam", "img", 1 * S, false) && !d.take("cam", "img", 1 * S + S / 5, false));   // 기본 1 s
    CHECK(d.take("other", "x", 1 * S, false) && !d.take("other", "x", 1 * S + S / 5, false));
    record::TopicRules p;  // 운용 쪽이 같은 주제를 적으면 운용 쪽이 이김
    p.configure(Json::parse(R"([{"match": "cam.*", "interval_ms": 5000}])"), Json());
    p.set_declared(decl);
    CHECK(p.take("cam", "pose", 1 * S, false) && !p.take("cam", "pose", 2 * S, false));
    record::TopicRules q;  // 운용 쪽 topics 가 다른 주제만: 선언은 그대로 쓰이고 기본값은 없음
    q.configure(Json::parse(R"([{"match": "gps.*", "interval_ms": 0}])"), Json());
    q.set_declared(decl);
    CHECK(q.take("cam", "pose", 1 * S, false) && q.take("cam", "pose", 1 * S + S / 5, false));
    CHECK(!q.take("cam", "img", 1 * S, false));
    q.set_declared({});
    CHECK(!q.take("cam", "pose", 3 * S, false));
}

static void test_topics() {
    {  // 기본 규칙(retention.md): 관리 요약 주제(status·payload)는 5 s, 그 밖 1 s
        record::TopicRules d;
        const int64_t S = 1000000000;
        CHECK(d.take("status-manager", "system", 1 * S, false) && !d.take("status-manager", "system", 3 * S, false));
        CHECK(d.take("status-manager", "system", 6 * S + 1, false));
        CHECK(d.take("cam", "x", 1 * S, false) && d.take("cam", "x", 2 * S + 1, false));
    }
    record::TopicRules r;  // 기본: 그 밖 주제는 1 s에 하나
    const int64_t s = 1000000000;
    auto t = Json::parse(R"({"camera":{"fps":30,"t_mono_ns":777},"mount":{"yaw":1}})");
    auto ev = Json::parse(R"([{"t_mono_ns":555,"source":"cam1.link","severity":"warning","code":"link_down","text":"x"}])");
    auto out = r.records("cam1", t, ev, false, 10 * s);
    CHECK(out.size() == 3);
    CHECK(out[0].rec.dump() == R"({"type":"topic","src":"cam1","topic":"camera","v":{"fps":30,"t_mono_ns":777}})");
    CHECK(out[0].t_mono_ns == 777);        // 잰 시각
    CHECK(out[1].t_mono_ns == 10 * s);     // 없으면 받은 시각
    CHECK(out[2].rec["type"] == "event" && out[2].t_mono_ns == 555);
    // 간격 안: 주제는 안 남김. 같은 이벤트(kf에 다시 실려 옴)도 안 남김, 새 이벤트는 남김
    out = r.records("cam1", t, ev, false, 10 * s + s / 2);
    CHECK(out.empty());
    auto ev2 = Json::parse(R"([{"t_mono_ns":555,"source":"cam1.link","code":"link_down"},{"t_mono_ns":556,"source":"cam1.link","code":"link_up"},{"code":"no_time"}])");
    out = r.records("cam1", Json(), ev2, false, 10 * s + s / 2);
    CHECK(out.size() == 2 && out[0].rec["v"]["code"] == "link_up" && out[1].rec["v"]["code"] == "no_time");
    r.forget("cam1");  // 끊겨도 이벤트는 잊지 않음
    CHECK(r.records("cam1", Json(), ev, false, 10 * s + s / 2).empty());
    // 한 번에 난 이벤트(같은 시각)는 seq로 가린다. 다시 실려 오면 버림. 낸 쪽이 다시 시작해 seq가 처음부터여도 시각이 늦으면 새것
    auto same = Json::parse(R"([{"t_mono_ns":900,"seq":5,"source":"m.s","code":"a"},{"t_mono_ns":900,"seq":6,"source":"m.s","code":"b"}])");
    CHECK(r.records("mgr", Json(), same, false, 0).size() == 2);
    CHECK(r.records("mgr", Json(), same, true, 0).empty());
    CHECK(r.records("mgr", Json(), Json::parse(R"([{"t_mono_ns":901,"seq":1,"source":"m.s","code":"restarted"}])"), false, 0).size() == 1);
    // kf는 늘(표시 kf)
    out = r.records("cam1", t, Json::array(), true, 10 * s + s / 2 + 1);
    CHECK(out.size() == 2 && out[0].rec["kf"] == true);
    // 간격 지남
    CHECK(r.records("cam1", t, Json(), false, 12 * s).size() == 2);
    // 다른 보낸 곳은 따로
    CHECK(r.records("cam2", t, Json(), false, 12 * s).size() == 2);
    // forget: 다시 붙으면 바로
    r.forget("cam1");
    CHECK(r.records("cam1", t, Json(), false, 12 * s + 1).size() == 2);
    // 규칙: 위에서부터 처음 맞는 것, 0이면 모두, exclude
    r.configure(Json::parse(R"([{"match":"*.camera","interval_ms":0},{"match":"cam1.*","interval_ms":2000}])"),
                Json::parse(R"(["*.secret"])"));
    CHECK(r.take("cam1", "camera", 1, false) && r.take("cam1", "camera", 2, false));
    CHECK(r.take("cam1", "mount", s, false) && !r.take("cam1", "mount", 2 * s, false) && r.take("cam1", "mount", 3 * s, false));
    CHECK(!r.take("cam1", "secret", 5 * s, true));
    CHECK(!r.take("cam9", "mount", 5 * s, false));  // 어느 규칙에도 안 맞음
    bool threw = false;
    try {
        r.configure(Json::parse(R"([{"match":1}])"), Json());
    } catch (const std::invalid_argument&) {
        threw = true;
    }
    CHECK(threw);
}

// 종류별 횟수(design.md 2.5): 이벤트 code·명령 실패 code·워커 실패 사유. 사람 글은 나가지 않음. 조각으로 나눠도 같음
static void test_counts() {
    const std::string dir = tmpdir();
    {
        std::ofstream a(dir + "/20261209-100000_bootold0.jsonl");
        a << R"({"t":"2026-12-09T10:00:00.000+09:00","type":"event","src":"cam1","v":{"severity":"warning","code":"link_down","text":"secret words"}})" "\n";
        a << R"({"t":"2026-12-09T10:00:01.000+09:00","type":"command","op":"x","ok":false,"error":{"code":"bad_request","message":"no"}})" "\n";
        a << R"({"t":"2026-12-09T10:00:02.000+09:00","type":"command","op":"x","ok":true})" "\n";
        a << R"({"t":"2026-12-09T10:00:03.000+09:00","type":"worker","changed":true,"id":"fc","actual_state":"exited","last_exit_code":2,"last_signal":null,"last_error":"exit 2"})" "\n";
        a << R"({"t":"2026-12-09T10:00:04.000+09:00","type":"worker","changed":false,"id":"fc","actual_state":"exited","last_exit_code":2,"last_signal":null,"last_error":"exit 2"})" "\n";
        std::ofstream b(dir + "/20261210-100000_bootnew0.jsonl");
        b << R"({"t":"2026-12-10T10:00:00.000+09:00","t_mono_ns":1,"type":"event","src":"cam1","v":{"severity":"error","code":"link_down"}})" "\n";
        b << R"({"t":"2026-12-10T10:00:01.000+09:00","t_mono_ns":2,"type":"worker","changed":true,"id":"fc","actual_state":"exited","last_exit_code":null,"last_signal":"SIGSEGV","last_error":"killed by SIGSEGV"})" "\n";
        b << R"({"t":"2026-12-10T10:00:02.000+09:00","t_mono_ns":3,"type":"worker","changed":true,"id":"cam","actual_state":"exited","last_exit_code":null,"last_signal":"SIGKILL","last_error":"stalled: no heartbeat for 5s"})" "\n";
        b << R"({"t":"2026-12-10T10:00:03.000+09:00","t_mono_ns":4,"type":"worker","changed":true,"id":"cam","actual_state":"running"})" "\n";
        b << R"({"t":"2026-12-10T10:00:04.000+09:00","t_mono_ns":5,"type":"command","ok":false,"error":{"code":"bad_request"}})" "\n";
        b << "not json\n";
    }
    const Json all = record::counts(dir, Json::object(), "bootnew0");
    CHECK(all["events"]["cam1"]["link_down"]["n"] == 2 && all["events"]["cam1"]["link_down"]["severity"] == "error");  // 심각도는 나중 것
    CHECK(all["command_errors"] == Json::parse(R"({"bad_request":2})"));
    CHECK(all["worker_failures"] == Json::parse(R"({"fc":{"exit_2":1,"SIGSEGV":1},"cam":{"stalled":1}})"));  // changed:false 는 안 셈
    CHECK(all["files"] == 2 && all["lines"] == 11);  // 본 줄(JSON 아닌 줄 포함)
    CHECK(all.dump().find("secret") == std::string::npos && all.dump().find("heartbeat") == std::string::npos);  // 사람 글 없음
    const Json day = record::counts(dir, Json::parse(R"({"since":"2026-12-10"})"), "bootnew0");
    CHECK(day["files"] == 1 && day["command_errors"]["bad_request"] == 1 && day["worker_failures"].contains("cam"));
    // 조각을 아무 데서나(줄 끝) 잘라 세어 더해도 같다
    const record::FindQuery q = record::parse_find(Json::object(), "bootnew0");
    std::vector<std::string> parts;
    for (const char* f : {"/20261209-100000_bootold0.jsonl", "/20261210-100000_bootnew0.jsonl"}) {
        std::ifstream in(dir + f);
        std::string data{std::istreambuf_iterator<char>(in), std::istreambuf_iterator<char>()};
        size_t pos = 0;
        while (pos < data.size()) {
            size_t end = data.find('\n', pos);
            end = end == std::string::npos ? data.size() : end + 1;
            parts.push_back(record::count_chunk(q, std::string_view(data).substr(pos, end - pos)));  // 줄마다 한 조각
            pos = end;
        }
    }
    CHECK(record::counts_merge(parts, 2) == all);
}

int main() {
    test_declared_topics();
    test_topics();
    test_platform();
    test_line();
    test_file();
    test_find();
    test_find_split();
    test_counts();
    if (failures) {
        std::cerr << failures << " failure(s)\n";
        return 1;
    }
    std::cout << "record core: all tests passed\n";
    return 0;
}
