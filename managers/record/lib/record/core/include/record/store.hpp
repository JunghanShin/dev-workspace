// 기록 파일과 찾기(managers/record/design.md 2.3·2.4). 예전 workspace-logger Recorder와 같은 동작:
//
//   파일 이름: {처음 쓴 시각 %Y%m%d-%H%M%S}_{boot_id 앞 8자}.jsonl
//   - 같은 부팅에서 다시 뜨면 그 부팅의 마지막 파일에 이어 쓴다
//   - 파일이 max_file_bytes를 넘으면 새 파일(이름순 = 시간순)
//   - 전체가 max_total_bytes를 넘으면 오래된 파일부터 지운다(쓰는 중인 파일 제외)
//   - 줄마다 flush(기록기가 죽어도 커널까지), fsync_s마다 fsync(전원 차단 대비)
//
// 쓰기 스레드 하나만 RecordFile을 쓴다(잠금 없음). 찾기(find)는 파일만 읽으므로 다른 스레드에서 돌려도 된다
#pragma once

#include <cstdint>
#include <atomic>
#include <cstdio>
#include <functional>
#include <string>
#include <string_view>
#include <vector>

#include "nlohmann/json.hpp"

namespace record {

using Json = nlohmann::ordered_json;

// 이 부팅의 boot_id 앞 8자(- 뺌). 읽지 못하면 "noboot00"
std::string boot_id();
// 지금 시각을 예전 logger 모양으로: 2026-11-24T10:00:00.123+09:00
std::string now_iso();
// 보드 CLOCK_MONOTONIC(ns)
int64_t mono_ns();
// 기록 하나 → 한 줄(끝에 \n). 맨 앞에 t, t_mono_ns를 붙인다(키 순서 고정, 공백 없음, UTF-8 그대로)
std::string make_line(const Json& rec, const std::string& t_iso, int64_t t_mono_ns);

class RecordFile {
public:
    RecordFile(std::string dir, uint64_t max_file_bytes, uint64_t max_total_bytes, double fsync_s,
               std::string boot = boot_id());
    ~RecordFile();
    RecordFile(const RecordFile&) = delete;
    RecordFile& operator=(const RecordFile&) = delete;

    // 한 줄 쓰기. 실패하면 false(error에 까닭). 실패해도 다음 줄에서 다시 연다
    bool write(const std::string& line, std::string* error = nullptr);
    void sync();
    void close();
    const std::string& path() const { return path_; }
    uint64_t files_opened() const { return files_opened_; }
    uint64_t removed() const { return removed_size_ + removed_age_ + removed_free_; }
    uint64_t removed_size() const { return removed_size_; }
    uint64_t removed_age() const { return removed_age_; }
    uint64_t removed_free() const { return removed_free_; }
    // 보존(retention.md): keep_s보다 오래된 파일, 디스크 빈 곳이 min_free 아래면 오래된 것부터. 0 = 안 봄.
    // free_fn: 빈 곳 재기(바이트, 시험에서 바꿔 끼움. 없으면 statvfs). 쓰는 스레드에서만 부른다
    void set_retention(double keep_s, uint64_t min_free_bytes, std::function<uint64_t()> free_fn = nullptr);
    static constexpr double kPruneEveryS = 600;

private:
    bool open(const std::string& path, std::string* error);
    void prune();
    std::string dir_, boot_, path_;
    uint64_t max_file_, max_total_;
    double fsync_s_;
    std::FILE* f_ = nullptr;
    uint64_t size_ = 0;
    double last_sync_ = 0;
    uint64_t files_opened_ = 0;
    std::atomic<uint64_t> removed_size_{0}, removed_age_{0}, removed_free_{0};
    double keep_s_ = 0, last_prune_ = 0;
    uint64_t min_free_ = 0;
    std::function<uint64_t()> free_fn_;
};

// 찾기. q: since/until(사람 시각 문자열, 앞에서부터 비교), since_ns/until_ns(t_mono_ns, 이 부팅 파일만),
//      types(문자열 배열), src(글롭, 줄의 src 또는 id), topic(글롭), limit(기본 1000, 최대 5000)
// 답: {"lines": [...기록...], "more": bool, "files": n}
// 나눠 돌릴 수 있게 조각으로도 준다(모듈이 libworker 분할·병합으로, 아키텍처 기준 B18):
//   find_files(고르기: 시간 범위 밖 파일은 첫·끝 줄만 보고 뺌) → find_chunk(조각 하나의 맞는 줄) → find_merge(번호 순서로)
struct FindQuery {
    std::string since, until, boot;
    int64_t since_ns = -1, until_ns = -1;
    bool by_mono = false;
    int64_t limit = 1000;
    Json types, src, topic;
};
FindQuery parse_find(const Json& q, const std::string& boot = boot_id());
// 기록 폴더의 파일(이름순 = 시간순, 경로). by_mono면 이 부팅 파일만
std::vector<std::string> find_candidates(const std::string& dir, const FindQuery& q);
// 시간 범위 밖이 확실한 파일을 뺀다(첫 줄·끝 줄의 t / t_mono_ns만 읽음). 확실하지 않으면 남긴다
void find_prune(const FindQuery& q, std::vector<std::string>& files);
// 줄 하나가 맞으면 true(out에 기록)
bool find_match(const FindQuery& q, const std::string& line, Json* out = nullptr);
// 조각(줄들) → 맞는 줄 원문을 줄마다 \n으로. limit + 1줄까지만(그 뒤는 합칠 때 버려짐)
std::string find_chunk(const FindQuery& q, std::string_view data);
// 번호 순서 결과들 → 답 {"lines", "more", "files"}
Json find_merge(const FindQuery& q, const std::vector<std::string>& parts, size_t files);
Json find(const std::string& dir, const Json& q, const std::string& boot = boot_id());

}  // namespace record
