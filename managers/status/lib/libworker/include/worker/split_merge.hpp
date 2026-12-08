// 분할·병합 (제공 도구, 워크스페이스 design.md 6.6.9 ③ 「분할·병합」, 아키텍처 기준 B18). 쓰지 않아도 된다.
//
// 입력·출력 단계(stage.hpp)는 실시간 흐름용이라 한 덩어리 데이터는 스레드 하나가 처리한다. 큰 파일을 훑는 일처럼
// 데이터가 큰 일은 이것으로 조각을 나눠 처리 단위(스레드) 여럿이 같은 일을 나눠 하고, 번호 순서로 한 번 합친다.
//
//   submit(일) ─ 큐가 차면 false(거절, 버리지 않음)
//     ① [고르기(선택)] → 나누기: 파일마다 chunk_kb 안팎에서 줄 끝까지 → 조각 {작업 id, 번호, 파일, 바이트 범위, [sha256]}
//     ② 처리 단위 ×units: 번호 순서로 가져감 → 조각 일(바이트) → 결과. 예외면 그 조각만 다시(retries번까지)
//        충분한가(번호 순서로 이어진 결과 하나씩) = 참 → 아직 시작 안 한 뒤 조각은 취소
//     ③ 합치기: 끝나면(또는 취소·실패 뒤) 처리 단위 하나에서 한 번, 번호 순서 결과로
//
// 모듈의 start(host) 안에서 만든다:
//     auto& sm = host.split("record.find");
//     worker::SplitJob job;
//     job.id = "..."; job.files = {...};
//     job.work = [](const worker::Chunk& c, std::string_view data) { return 고른 줄들; };
//     job.enough = [n = 0](size_t, const std::string& part) mutable { n += 줄 수(part); return n > limit; };
//     job.merge = [this](worker::SplitResult&& r) { 결과를 호스트 루프로(큐) };
//     if (!sm.submit(std::move(job))) reply(busy);
//
// 조각 일·고르기·충분한가·합치기는 처리 단위 스레드에서 불린다(호스트 루프 아님) — 모듈 상태를 바꾸려면 큐로 넘긴다.
// 조각 일은 여러 단위에서 동시에 불린다(공유 상태를 바꾸지 말 것).
// 충분한가는 잠금 안에서 불리므로 짧게. 조각 하나는 thread_stall_sec 보다 충분히 짧게 끝나야 한다(chunk_kb로 조절).
// 장부(일의 ledger = true)를 켜면 끝난 조각을 <장부 폴더>/<작업 id>/<번호>.done 에 써 두고(임시 파일 → rename), 같은 작업
// id 를 다시 돌리면 같은 번호·같은 해시인 조각은 처리하지 않고 결과를 읽는다(워커가 죽었다 다시 떠도 중복·누락 없음).
// 설정 맨 위 "split": {"<이름>": {"units", "chunk_kb", "queue", "retries", "keep_s", "nice", "cpu"}}(코드 수정 없음).
#pragma once

#include <condition_variable>
#include <cstdint>
#include <deque>
#include <functional>
#include <memory>
#include <mutex>
#include <optional>
#include <string>
#include <string_view>
#include <vector>

#include "worker/stage.hpp"

namespace worker {

struct SplitOptions {
    int units = 2;             // 처리 단위(스레드) 수
    size_t chunk_kb = 4096;    // 조각 크기(줄 끝까지 늘어남)
    size_t queue = 4;          // 기다리는 일 수(넘치면 submit 거절)
    int retries = 2;           // 조각 하나를 다시 하는 횟수(넘으면 일 실패)
    int keep_s = 3600;         // 끝난 일의 장부를 남겨 두는 시간
    std::string ledger_dir;    // 장부 폴더(호스트가 <데이터>/jobs/<워커 id>/<이름>으로 채움). 비면 장부 일은 실패
    ThreadOptions thread;      // 기본 nice 10 — 실시간 워커·단계를 밀지 않게
    SplitOptions() { thread.nice = 10; }
};
// 설정 한 칸 {"units", "chunk_kb", "queue", "retries", "keep_s", "nice", "cpu"} → base 위에 덮어씀. 잘못된 값이면 ConfigError
SplitOptions parse_split_options(const Json& j, const std::string& name, SplitOptions base);

// 조각 신원: 작업 id + 번호(합치는 순서) + 내용 해시(장부를 켠 일만 채움)
struct Chunk {
    std::string job;
    size_t index = 0;
    std::string file;
    uint64_t offset = 0, length = 0;
    std::string hash;
};
// 파일들을 줄 끝에서 자른다(조각은 chunk_bytes 이상, 줄 중간에서 끊지 않음). 지금 크기까지만(뒤에 붙는 줄은 다음에).
// 열 수 없는 파일·빈 파일은 조각 없음
std::vector<Chunk> plan_chunks(const std::string& job, const std::vector<std::string>& files, uint64_t chunk_bytes);
std::string sha256_hex(std::string_view data);

struct SplitResult {
    std::string id;
    bool ok = true;
    std::string error;
    std::vector<std::string> parts;  // 번호 순서. 충분해서 끊었으면 끊은 조각까지
    bool cut = false;                // 충분한가가 참이라 뒤를 취소함
    size_t files = 0, chunks = 0, done = 0, skipped = 0, cancelled = 0, retries = 0;
};

struct SplitJob {
    std::string id;  // 작업 id(장부 폴더 이름 — 같은 일은 같은 id). 파일 이름에 쓸 수 있는 글자만
    std::vector<std::string> files;
    std::function<void(std::vector<std::string>& files)> select;             // 선택: 나누기 전에 파일 고르기(처리 단위에서)
    std::function<std::string(const Chunk&, std::string_view data)> work;    // 조각 하나 → 결과 바이트
    std::function<bool(size_t index, const std::string& part)> enough;       // 선택: 번호 순서로 하나씩, 참이면 뒤 취소
    std::function<void(SplitResult&&)> merge;                                // 한 번만
    bool ledger = false;
};

class SplitMerge : public Stage {
public:
    SplitMerge(std::string name, SplitOptions opts, ThreadWatch& watch);
    ~SplitMerge() override;
    const char* kind() const override { return "split"; }
    // 막히지 않는다. 큐가 찼거나 멈추는 중이면 false(일은 받지 않음 — 호출한 쪽이 busy로 답함)
    bool submit(SplitJob job);
    void stop() override;  // 남은 일은 합치기를 ok = false("stopped")로 부름
    bool failed(std::string* why) const override;
    std::string metrics() override;
    Json status() const override;
    const SplitOptions& options() const { return sopts_; }

private:
    struct Run;
    void unit(WorkerThread& t);
    bool do_chunk(Run& run, size_t idx, std::string* part, bool* skipped, std::string* error);
    void finish_locked(std::unique_ptr<Run>& out);
    void plan_next(std::unique_lock<std::mutex>& lock);
    void record_chunk(Run& run, size_t idx, bool ok, std::string&& part, bool skipped, const std::string& error);
    void deliver(std::unique_ptr<Run> out);
    void clean_ledger();

    SplitOptions sopts_;
    std::vector<std::unique_ptr<WorkerThread>> units_;
    mutable std::mutex mu_;  // 일괄 처리용(실시간 경로 아님)
    std::condition_variable cv_;
    std::deque<SplitJob> pending_;
    std::unique_ptr<Run> run_;
    bool planning_ = false, stopping_ = false;
    std::atomic<uint64_t> jobs_{0}, chunks_{0}, done_{0}, skipped_{0}, cancelled_{0}, retries_{0}, failed_{0}, rejects_{0};
};

}  // namespace worker
