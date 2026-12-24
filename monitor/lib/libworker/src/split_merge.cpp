#include "worker/split_merge.hpp"

#include <algorithm>
#include <cstdio>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <thread>

#include <unistd.h>

#include "worker/config.hpp"
#include "worker/host.hpp"
#include "worker/workspace.hpp"

namespace worker {

namespace fs = std::filesystem;

// ---- sha256 (FIPS 180-4) -----------------------------------------------------------------------

namespace {
constexpr uint32_t kK[64] = {
    0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1, 0x923f82a4, 0xab1c5ed5, 0xd807aa98, 0x12835b01,
    0x243185be, 0x550c7dc3, 0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174, 0xe49b69c1, 0xefbe4786, 0x0fc19dc6, 0x240ca1cc,
    0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc, 0x76f988da, 0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7, 0xc6e00bf3, 0xd5a79147,
    0x06ca6351, 0x14292967, 0x27b70a85, 0x2e1b2138, 0x4d2c6dfc, 0x53380d13, 0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85,
    0xa2bfe8a1, 0xa81a664b, 0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070, 0x19a4c116, 0x1e376c08,
    0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a, 0x5b9cca4f, 0x682e6ff3, 0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208,
    0x90befffa, 0xa4506ceb, 0xbef9a3f7, 0xc67178f2};
inline uint32_t rotr(uint32_t x, int n) { return (x >> n) | (x << (32 - n)); }
void sha_block(uint32_t h[8], const unsigned char* p) {
    uint32_t w[64];
    for (int i = 0; i < 16; ++i)
        w[i] = (uint32_t(p[i * 4]) << 24) | (uint32_t(p[i * 4 + 1]) << 16) | (uint32_t(p[i * 4 + 2]) << 8) | uint32_t(p[i * 4 + 3]);
    for (int i = 16; i < 64; ++i) {
        const uint32_t s0 = rotr(w[i - 15], 7) ^ rotr(w[i - 15], 18) ^ (w[i - 15] >> 3);
        const uint32_t s1 = rotr(w[i - 2], 17) ^ rotr(w[i - 2], 19) ^ (w[i - 2] >> 10);
        w[i] = w[i - 16] + s0 + w[i - 7] + s1;
    }
    uint32_t a = h[0], b = h[1], c = h[2], d = h[3], e = h[4], f = h[5], g = h[6], k = h[7];
    for (int i = 0; i < 64; ++i) {
        const uint32_t t1 = k + (rotr(e, 6) ^ rotr(e, 11) ^ rotr(e, 25)) + ((e & f) ^ (~e & g)) + kK[i] + w[i];
        const uint32_t t2 = (rotr(a, 2) ^ rotr(a, 13) ^ rotr(a, 22)) + ((a & b) ^ (a & c) ^ (b & c));
        k = g; g = f; f = e; e = d + t1; d = c; c = b; b = a; a = t1 + t2;
    }
    h[0] += a; h[1] += b; h[2] += c; h[3] += d; h[4] += e; h[5] += f; h[6] += g; h[7] += k;
}

// 장부 한 칸: 임시 파일 → rename. fsync는 하지 않는다 — 전원이 끊겨 칸이 비거나 잘려도 첫 줄(해시·길이)이 안 맞아
// 그 조각을 다시 할 뿐이다(조각마다 fsync 두 번은 느림). 임시 이름에 pid·스레드: 처리 단위끼리 안 밟음
void write_ledger(const std::string& path, const std::string& data) {
    const std::string tmp = path + ".tmp." + std::to_string(::getpid()) + "." +
                            std::to_string(std::hash<std::thread::id>{}(std::this_thread::get_id()));
    {
        std::ofstream out(tmp, std::ios::binary | std::ios::trunc);
        out.write(data.data(), static_cast<std::streamsize>(data.size()));
        if (!out.flush()) throw std::runtime_error("ledger: cannot write " + tmp);
    }
    std::error_code ec;
    fs::rename(tmp, path, ec);
    if (ec) {
        fs::remove(tmp, ec);
        throw std::runtime_error("ledger: cannot rename " + path);
    }
}
}  // namespace

std::string sha256_hex(std::string_view data) {
    uint32_t h[8] = {0x6a09e667, 0xbb67ae85, 0x3c6ef372, 0xa54ff53a, 0x510e527f, 0x9b05688c, 0x1f83d9ab, 0x5be0cd19};
    const auto* p = reinterpret_cast<const unsigned char*>(data.data());
    size_t n = data.size(), i = 0;
    for (; i + 64 <= n; i += 64) sha_block(h, p + i);
    unsigned char tail[128] = {0};
    const size_t rest = n - i;
    std::memcpy(tail, p + i, rest);
    tail[rest] = 0x80;
    const size_t len = rest + 1 + 8 <= 64 ? 64 : 128;
    const uint64_t bits = static_cast<uint64_t>(n) * 8;
    for (int b = 0; b < 8; ++b) tail[len - 1 - b] = static_cast<unsigned char>(bits >> (8 * b));
    sha_block(h, tail);
    if (len == 128) sha_block(h, tail + 64);
    char out[65];
    for (int b = 0; b < 8; ++b) std::snprintf(out + b * 8, 9, "%08x", h[b]);
    return std::string(out, 64);
}

// ---- 설정·나누기 -------------------------------------------------------------------------------

SplitOptions parse_split_options(const Json& j, const std::string& name, SplitOptions base) {
    const std::string at = "config.split." + name;
    require(j.is_object(), at + " must be an object");
    check_keys(j, {"units", "chunk_kb", "queue", "retries", "keep_s", "nice", "cpu"});
    read(j, "units", base.units);
    require(base.units >= 1 && base.units <= 64, at + ".units must be 1..64");
    int kb = static_cast<int>(base.chunk_kb), q = static_cast<int>(base.queue);
    read(j, "chunk_kb", kb);
    require(kb >= 1 && kb <= 1048576, at + ".chunk_kb must be 1..1048576");
    base.chunk_kb = static_cast<size_t>(kb);
    read(j, "queue", q);
    require(q >= 1 && q <= 1024, at + ".queue must be 1..1024");
    base.queue = static_cast<size_t>(q);
    read(j, "retries", base.retries);
    require(base.retries >= 0 && base.retries <= 100, at + ".retries must be 0..100");
    read(j, "keep_s", base.keep_s);
    require(base.keep_s >= 0, at + ".keep_s must be >= 0");
    read(j, "nice", base.thread.nice);
    require(base.thread.nice >= -20 && base.thread.nice <= 19, at + ".nice must be -20..19");
    if (j.contains("cpu")) {
        require(j["cpu"].is_array(), at + ".cpu must be a list of CPU numbers");
        base.thread.cpus.clear();
        for (const auto& c : j["cpu"]) {
            require(c.is_number_integer() && c.get<int>() >= 0 && c.get<int>() < 1024, at + ".cpu items must be CPU numbers");
            base.thread.cpus.push_back(c.get<int>());
        }
    }
    return base;
}

std::vector<Chunk> plan_chunks(const std::string& job, const std::vector<std::string>& files, uint64_t chunk_bytes) {
    std::vector<Chunk> out;
    if (chunk_bytes == 0) chunk_bytes = 1;
    for (const auto& path : files) {
        std::ifstream f(path, std::ios::binary);
        if (!f) continue;
        f.seekg(0, std::ios::end);
        const auto end = f.tellg();
        if (end <= 0) continue;
        const uint64_t size = static_cast<uint64_t>(end);
        uint64_t start = 0;
        char buf[4096];
        while (start < size) {
            uint64_t cut = start + chunk_bytes;
            if (cut >= size) {
                cut = size;
            } else {
                // cut 앞의 바이트가 '\n'이 될 때까지 앞으로(줄 중간에서 끊지 않음)
                f.clear();
                f.seekg(static_cast<std::streamoff>(cut - 1));
                bool found = false;
                while (!found && cut < size) {
                    f.read(buf, sizeof buf);
                    const auto got = f.gcount();
                    if (got <= 0) break;
                    for (std::streamsize i = 0; i < got; ++i)
                        if (buf[i] == '\n') {
                            cut = cut - 1 + static_cast<uint64_t>(i) + 1;
                            found = true;
                            break;
                        }
                    if (!found) cut += static_cast<uint64_t>(got);
                }
                if (!found || cut > size) cut = size;
            }
            out.push_back(Chunk{job, out.size(), path, start, cut - start, {}});
            start = cut;
        }
    }
    return out;
}

// ---- 분할·병합 ---------------------------------------------------------------------------------

struct SplitMerge::Run {
    SplitJob job;
    std::vector<Chunk> chunks;
    std::vector<std::optional<std::string>> parts;
    std::vector<int> tries;
    std::deque<size_t> retry;  // 다시 할 조각(먼저)
    size_t next = 0, started = 0, finished = 0, prefix = 0, inflight = 0, files = 0;
    size_t skipped = 0, retries = 0;
    bool cut = false, failed = false;
    size_t cut_at = 0;  // 충분한가가 참이 된 번호(그 조각까지 남김)
    std::string error;
};

SplitMerge::SplitMerge(std::string name, SplitOptions opts, ThreadWatch& watch)
    : Stage(std::move(name), StageOptions{}), sopts_(std::move(opts)) {
    for (int i = 0; i < sopts_.units; ++i) {
        // 스레드 이름 15자까지: <이름 앞부분><번호>
        const std::string num = std::to_string(i);
        const std::string tn = name_.substr(0, 15 - num.size()) + num;
        units_.push_back(std::make_unique<WorkerThread>(tn, watch, [this](WorkerThread& t) { unit(t); }));
        units_.back()->set_options(sopts_.thread);
    }
    for (auto& u : units_) u->start();
}

SplitMerge::~SplitMerge() { stop(); }

bool SplitMerge::submit(SplitJob job) {
    {
        std::lock_guard<std::mutex> lock(mu_);
        if (stopping_ || pending_.size() >= sopts_.queue) {
            rejects_.fetch_add(1);
            return false;
        }
        pending_.push_back(std::move(job));
    }
    cv_.notify_all();
    return true;
}

void SplitMerge::stop() {
    std::deque<SplitJob> left;
    std::unique_ptr<Run> run;
    {
        std::lock_guard<std::mutex> lock(mu_);
        if (stopping_ && units_.empty()) return;
        stopping_ = true;
    }
    cv_.notify_all();
    for (auto& u : units_) u->request_stop();
    cv_.notify_all();
    for (auto& u : units_) u->join();
    units_.clear();
    {
        std::lock_guard<std::mutex> lock(mu_);
        left.swap(pending_);
        run = std::move(run_);
    }
    auto fail = [](SplitJob& j) {
        if (!j.merge) return;
        SplitResult r;
        r.id = j.id;
        r.ok = false;
        r.error = "stopped";
        j.merge(std::move(r));
    };
    if (run) fail(run->job);
    for (auto& j : left) fail(j);
}

bool SplitMerge::failed(std::string* why) const {
    for (const auto& u : units_)
        if (u && u->failed()) {
            *why = name_ + ": " + u->error();
            return true;
        }
    return false;
}

void SplitMerge::clean_ledger() {
    if (sopts_.ledger_dir.empty()) return;
    std::error_code ec;
    const auto now = fs::file_time_type::clock::now();
    for (fs::directory_iterator it(sopts_.ledger_dir, ec), end; !ec && it != end; it.increment(ec)) {
        std::error_code e2;
        const auto t = fs::last_write_time(it->path(), e2);
        if (e2) continue;
        if (now - t > std::chrono::seconds(sopts_.keep_s)) fs::remove_all(it->path(), e2);
    }
}

// 조각 하나: 읽기 → (장부면 해시·끝난 것 확인) → 조각 일 → (장부면 쓰기). 예외는 false + error
bool SplitMerge::do_chunk(Run& run, size_t idx, std::string* part, bool* skipped, std::string* error) {
    Chunk c = run.chunks[idx];
    try {
        std::ifstream f(c.file, std::ios::binary);
        if (!f) throw std::runtime_error("cannot open " + c.file);
        std::string data(c.length, '\0');
        f.seekg(static_cast<std::streamoff>(c.offset));
        f.read(&data[0], static_cast<std::streamsize>(c.length));
        if (static_cast<uint64_t>(f.gcount()) != c.length) throw std::runtime_error("short read " + c.file);
        std::string ledger_file;
        if (run.job.ledger) {
            c.hash = sha256_hex(data);
            ledger_file = sopts_.ledger_dir + "/" + c.job + "/" + std::to_string(idx) + ".done";
            std::ifstream done(ledger_file, std::ios::binary);
            std::string head;
            if (done && std::getline(done, head)) {
                // 첫 줄 "<입력 조각 sha256> <결과 바이트 수>" — 해시가 같고 결과가 다 있으면 건너뜀
                const auto sp = head.find(' ');
                if (sp != std::string::npos && head.compare(0, sp, c.hash) == 0) {
                    std::string got{std::istreambuf_iterator<char>(done), std::istreambuf_iterator<char>()};
                    if (std::to_string(got.size()) == head.substr(sp + 1)) {
                        *part = std::move(got);
                        *skipped = true;
                        return true;
                    }
                }
            }
        }
        *part = run.job.work(c, data);
        if (run.job.ledger) write_ledger(ledger_file, c.hash + " " + std::to_string(part->size()) + "\n" + *part);
        return true;
    } catch (const Fatal&) {
        throw;
    } catch (const std::exception& e) {
        *error = e.what();
        return false;
    }
}

// 잠금 안: 끝났으면 run_을 out으로 넘김(합치기는 잠금 밖에서)
void SplitMerge::finish_locked(std::unique_ptr<Run>& out) {
    Run& r = *run_;
    if (r.inflight > 0) return;
    if (!(r.finished == r.chunks.size() || r.cut || r.failed)) return;
    out = std::move(run_);
}

// 새 일 하나: 고르기·나누기는 잠금 밖에서(다른 단위는 기다림). 들어올 때 잠김, 나갈 때 풀림
void SplitMerge::plan_next(std::unique_lock<std::mutex>& lock) {
    SplitJob job = std::move(pending_.front());
    pending_.pop_front();
    planning_ = true;
    lock.unlock();
    auto run = std::make_unique<Run>();
    std::string plan_error;
    try {
        if (job.select) job.select(job.files);
        if (job.ledger) {
            if (sopts_.ledger_dir.empty()) throw std::runtime_error("no ledger folder (no data folder)");
            clean_ledger();
            std::error_code ec;
            fs::create_directories(sopts_.ledger_dir + "/" + job.id, ec);
            if (ec) throw std::runtime_error("ledger: " + ec.message());
            fs::last_write_time(sopts_.ledger_dir + "/" + job.id, fs::file_time_type::clock::now(), ec);
        }
        run->files = job.files.size();
        run->chunks = plan_chunks(job.id, job.files, static_cast<uint64_t>(sopts_.chunk_kb) * 1024);
    } catch (const Fatal&) {
        throw;
    } catch (const std::exception& e) {
        plan_error = e.what();
    }
    run->job = std::move(job);
    run->parts.resize(run->chunks.size());
    run->tries.assign(run->chunks.size(), 0);
    if (!plan_error.empty()) {
        run->failed = true;
        run->error = plan_error;
    }
    jobs_.fetch_add(1);
    chunks_.fetch_add(run->chunks.size());
    lock.lock();
    planning_ = false;
    run_ = std::move(run);
    std::unique_ptr<Run> out;
    finish_locked(out);  // 조각이 없거나 실패면 바로 끝
    lock.unlock();
    cv_.notify_all();
    if (out) deliver(std::move(out));
}

// 잠금 안: 조각 하나의 결과를 적고, 번호 순서로 이어진 결과를 충분한가에 하나씩
void SplitMerge::record_chunk(Run& run, size_t idx, bool ok, std::string&& part, bool skipped, const std::string& error) {
    --run.inflight;
    if (ok) {
        if (!run.parts[idx]) {  // 끝 표시는 한 번만
            run.parts[idx] = std::move(part);
            ++run.finished;
            if (skipped) {
                ++run.skipped;
                skipped_.fetch_add(1);
            } else {
                done_.fetch_add(1);
            }
        }
        while (run.prefix < run.parts.size() && run.parts[run.prefix] && !run.cut) {
            if (run.job.enough && run.job.enough(run.prefix, *run.parts[run.prefix])) {
                run.cut = true;
                run.cut_at = run.prefix;
            }
            ++run.prefix;
        }
    } else if (++run.tries[idx] <= sopts_.retries) {
        ++run.retries;
        retries_.fetch_add(1);
        run.retry.push_back(idx);
        note_error("work", std::runtime_error(error));
    } else {
        run.failed = true;
        run.error = "chunk " + std::to_string(idx) + ": " + error;
        note_error("work", std::runtime_error(error));
    }
}

// 잠금 밖: 끝난 일을 결과로 만들어 합치기를 한 번(run_을 넘겨받은 단위 하나에서)
void SplitMerge::deliver(std::unique_ptr<Run> out) {
    SplitResult res;
    res.id = out->job.id;
    res.ok = !out->failed;
    res.error = out->error;
    res.cut = out->cut;
    res.files = out->files;
    res.chunks = out->chunks.size();
    res.skipped = out->skipped;
    res.retries = out->retries;
    res.done = out->finished - out->skipped;
    if (out->failed) {
        failed_.fetch_add(1);
    } else {
        const size_t keep = out->cut ? out->cut_at + 1 : out->parts.size();
        res.parts.reserve(keep);
        for (size_t i = 0; i < keep; ++i) res.parts.push_back(std::move(*out->parts[i]));
        res.cancelled = out->chunks.size() - out->started;
        cancelled_.fetch_add(res.cancelled);
    }
    if (out->job.merge) out->job.merge(std::move(res));
}

void SplitMerge::unit(WorkerThread& t) {
    while (!t.stopping()) {
        t.beat();
        if (hold_if_paused(t)) continue;
        std::unique_lock<std::mutex> lock(mu_);
        auto has_work = [&] {
            if (stopping_) return true;
            if (!run_) return !planning_ && !pending_.empty();
            return !run_->failed && !run_->cut && (!run_->retry.empty() || run_->next < run_->chunks.size());
        };
        if (!cv_.wait_for(lock, std::chrono::milliseconds(100), has_work) || stopping_) continue;
        if (!run_) {
            plan_next(lock);
            continue;
        }
        // 조각 하나 가져가기(다시 할 것 먼저)
        Run& run = *run_;
        size_t idx;
        if (!run.retry.empty()) {
            idx = run.retry.front();
            run.retry.pop_front();
        } else {
            idx = run.next++;
            ++run.started;
        }
        ++run.inflight;
        lock.unlock();

        std::string part, error;
        bool skipped = false;
        const bool ok = do_chunk(run, idx, &part, &skipped, &error);
        t.beat();

        lock.lock();
        record_chunk(run, idx, ok, std::move(part), skipped, error);
        std::unique_ptr<Run> out;
        finish_locked(out);
        lock.unlock();
        cv_.notify_all();
        if (out) deliver(std::move(out));
    }
}

// 호스트 쪽(host.hpp): 설정 "split" 칸을 덮어 만들고, 장부 폴더는 <데이터>/jobs/<워커 id>/<이름>
SplitMerge& Host::split(const std::string& name, SplitOptions defaults) {
    SplitOptions o = split_cfg_.contains(name) ? parse_split_options(split_cfg_[name], name, defaults) : defaults;
    if (o.ledger_dir.empty()) {
        const std::string data = workspace_data_dir();
        if (!data.empty()) o.ledger_dir = data + "/jobs/" + (id_.empty() ? program_ : id_) + "/" + name;
    }
    auto st = std::make_unique<SplitMerge>(name, std::move(o), *watch_);
    SplitMerge& ref = *st;
    add_stage(std::move(st));
    return ref;
}

void Host::load_split_config(const Json& cfg) {
    split_cfg_ = Json::object();
    if (!cfg.contains("split")) return;
    require(cfg["split"].is_object(), "config.split must be an object {\"<module>.<role>\": {...}}");
    split_cfg_ = cfg["split"];
    for (const auto& [name, v] : split_cfg_.items()) parse_split_options(v, name, SplitOptions{});
}

void Host::warn_unknown_splits() const {
    for (const auto& item : split_cfg_.items()) {
        const std::string& name = item.key();  // 구조분해 이름은 C++17 에서 람다가 못 잡는다(C++20)
        if (std::none_of(stages_.begin(), stages_.end(), [&](const auto& s) { return s->name() == name; }))
            std::fprintf(stderr, "%s: warning: config.split.%s: no such split\n", program_.c_str(), name.c_str());
    }
}

std::string SplitMerge::metrics() {
    std::string k = name_;
    std::replace(k.begin(), k.end(), '.', '_');
    size_t q;
    {
        std::lock_guard<std::mutex> lock(mu_);
        q = pending_.size();
    }
    std::string out = k + "_q=" + std::to_string(q);
    auto add = [&](const char* n, uint64_t v) { out += " " + k + "_" + n + "=" + std::to_string(v); };
    add("jobs", jobs_.load());
    add("chunks", chunks_.load());
    add("done", done_.load());
    add("skipped", skipped_.load());
    add("cancelled", cancelled_.load());
    add("retries", retries_.load());
    add("failed", failed_.load());
    add("rejects", rejects_.load());
    add("errors", errors_.load());
    return out;
}

Json SplitMerge::status() const {
    Json j = {{"kind", kind()},          {"units", sopts_.units},     {"chunk_kb", sopts_.chunk_kb},
              {"queue", sopts_.queue},   {"retries", sopts_.retries}, {"jobs", jobs_.load()},
              {"chunks", chunks_.load()}, {"done", done_.load()},     {"skipped", skipped_.load()},
              {"cancelled", cancelled_.load()}, {"failed", failed_.load()}, {"rejects", rejects_.load()},
              {"errors", errors_.load()}};
    {
        std::lock_guard<std::mutex> lock(mu_);
        j["size"] = pending_.size();
        if (run_) j["current"] = {{"id", run_->job.id}, {"chunks", run_->chunks.size()}, {"finished", run_->finished}};
    }
    {
        std::lock_guard<Mutex> lock(err_mu_);
        if (!last_error_.empty()) j["last_error"] = last_error_;
    }
    Json th = Json::array();
    for (const auto& u : units_)
        if (u) th.push_back(u->info());
    j["threads"] = th;
    return j;
}

}  // namespace worker
