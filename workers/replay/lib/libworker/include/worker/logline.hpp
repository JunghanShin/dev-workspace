// 로그 한 줄 쓰기(아키텍처 기준 O1): 형식 하나 + 양 예산. 게이트웨이·Manager 가 부른다(헤더 하나라 부분 사본도 그대로).
//
//   기본(글):  "2026-12-01 10:00:00,123 INFO workspace.gateway: <글>"   — 저널·사람이 읽기
//   WORKSPACE_LOG_FORMAT=json:  {"t": "2026-12-01T10:00:00.123+09:00", "level": "INFO", "logger": "workspace.gateway", "msg": "<글>"}
//   양 예산: 초당 kLogBudget 줄을 넘으면 그 초의 나머지는 버리고, 다음 줄 앞에 "log budget: dropped N lines" 경고 한 줄
//   (요청 폭주·고장 반복이 디스크·저널을 채우지 않게). 부르는 쪽이 잠금을 쥔 채 부른다(한 줄씩 섞이지 않게)
#pragma once

#include <sys/time.h>

#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <ctime>
#include <string>

namespace worker {

constexpr int kLogBudget = 200;  // 초당 줄

inline std::string log_json_escape(const char* s) {
    std::string out;
    for (const unsigned char* p = reinterpret_cast<const unsigned char*>(s); *p; ++p) {
        switch (*p) {
            case '"': out += "\\\""; break;
            case '\\': out += "\\\\"; break;
            case '\n': out += "\\n"; break;
            case '\r': out += "\\r"; break;
            case '\t': out += "\\t"; break;
            default:
                if (*p < 0x20) {
                    char b[8];
                    std::snprintf(b, sizeof b, "\\u%04x", *p);
                    out += b;
                } else {
                    out += static_cast<char>(*p);
                }
        }
    }
    return out;
}

inline void write_log_line(const char* logger, const char* level, const char* msg) {
    static const bool json = [] {
        const char* f = std::getenv("WORKSPACE_LOG_FORMAT");
        return f && std::strcmp(f, "json") == 0;
    }();
    static long budget_sec = 0;
    static int used = 0;
    static long dropped = 0;
    timeval tv{};
    gettimeofday(&tv, nullptr);
    if (tv.tv_sec != budget_sec) {
        budget_sec = tv.tv_sec;
        used = 0;
    }
    if (++used > kLogBudget) {
        ++dropped;
        return;
    }
    tm t{};
    localtime_r(&tv.tv_sec, &t);
    const int ms = static_cast<int>(tv.tv_usec / 1000);
    auto emit = [&](const char* lv, const char* text) {
        if (json) {
            char ts[40], off[8];
            std::strftime(ts, sizeof ts, "%Y-%m-%dT%H:%M:%S", &t);
            std::strftime(off, sizeof off, "%z", &t);
            std::fprintf(stderr, "{\"t\": \"%s.%03d%.3s:%s\", \"level\": \"%s\", \"logger\": \"%s\", \"msg\": \"%s\"}\n", ts, ms, off,
                         off + 3, lv, logger, log_json_escape(text).c_str());
        } else {
            char ts[32];
            std::strftime(ts, sizeof ts, "%Y-%m-%d %H:%M:%S", &t);
            std::fprintf(stderr, "%s,%03d %s %s: %s\n", ts, ms, lv, logger, text);
        }
    };
    if (dropped) {
        const std::string note = "log budget: dropped " + std::to_string(dropped) + " lines (more than " +
                                 std::to_string(kLogBudget) + " per second)";
        dropped = 0;
        emit("WARNING", note.c_str());
    }
    emit(level, msg);
    std::fflush(stderr);
}

}  // namespace worker
