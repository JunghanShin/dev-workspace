#include "record/store.hpp"

#include <dirent.h>
#include <fnmatch.h>
#include <sys/stat.h>
#include <sys/statvfs.h>
#include <unistd.h>

#include <algorithm>
#include <cerrno>
#include <cstring>
#include <ctime>
#include <fstream>
#include <vector>

namespace record {

namespace {

const char* kSuffix = ".jsonl";

double mono_s() {
    timespec ts{};
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return ts.tv_sec + ts.tv_nsec / 1e9;
}

bool ends_with(const std::string& s, const std::string& end) {
    return s.size() >= end.size() && s.compare(s.size() - end.size(), end.size(), end) == 0;
}

std::vector<std::string> list_records(const std::string& dir) {
    std::vector<std::string> names;
    if (DIR* d = opendir(dir.c_str())) {
        while (dirent* e = readdir(d)) {
            std::string n = e->d_name;
            if (ends_with(n, kSuffix)) names.push_back(n);
        }
        closedir(d);
    }
    std::sort(names.begin(), names.end());
    return names;
}

void make_dirs(const std::string& dir) {
    std::string cur;
    for (size_t i = 0; i <= dir.size(); ++i) {
        if (i == dir.size() || dir[i] == '/') {
            if (!cur.empty() && ::mkdir(cur.c_str(), 0755) == 0) ::chmod(cur.c_str(), 0755);  // 호스트 umask(0177)가 실행 비트를 빼므로 따로
        }
        if (i < dir.size()) cur += dir[i];
    }
}

std::string stamp_local() {
    std::time_t now = std::time(nullptr);
    std::tm tm{};
    localtime_r(&now, &tm);
    char buf[32];
    std::strftime(buf, sizeof buf, "%Y%m%d-%H%M%S", &tm);
    return buf;
}

bool glob_match(const Json& pattern, const Json& value) {
    if (!pattern.is_string()) return true;
    if (!value.is_string()) return false;
    return fnmatch(pattern.get<std::string>().c_str(), value.get<std::string>().c_str(), 0) == 0;
}

}  // namespace

std::string boot_id() {
    std::ifstream f("/proc/sys/kernel/random/boot_id");
    std::string s;
    if (!f || !std::getline(f, s)) return "noboot00";
    s.erase(std::remove(s.begin(), s.end(), '-'), s.end());
    while (!s.empty() && (s.back() == '\n' || s.back() == ' ')) s.pop_back();
    return s.size() >= 8 ? s.substr(0, 8) : "noboot00";
}

std::string now_iso() {
    timespec ts{};
    clock_gettime(CLOCK_REALTIME, &ts);
    std::tm tm{};
    localtime_r(&ts.tv_sec, &tm);
    char base[32];
    std::strftime(base, sizeof base, "%Y-%m-%dT%H:%M:%S", &tm);
    const long off = tm.tm_gmtoff;
    const long a = off < 0 ? -off : off;
    char out[96];
    std::snprintf(out, sizeof out, "%s.%03ld%c%02ld:%02ld", base, ts.tv_nsec / 1000000, off < 0 ? '-' : '+', a / 3600,
                  (a % 3600) / 60);
    return out;
}

int64_t mono_ns() {
    timespec ts{};
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return static_cast<int64_t>(ts.tv_sec) * 1000000000LL + ts.tv_nsec;
}

std::string make_line(const Json& rec, const std::string& t_iso, int64_t t_mono_ns) {
    Json line = Json::object();
    line["t"] = t_iso;
    line["t_mono_ns"] = t_mono_ns;
    if (rec.is_object())
        for (auto it = rec.begin(); it != rec.end(); ++it)
            if (it.key() != "t" && it.key() != "t_mono_ns") line[it.key()] = it.value();
    return line.dump(-1, ' ', false, Json::error_handler_t::replace) + "\n";
}

RecordFile::RecordFile(std::string dir, uint64_t max_file_bytes, uint64_t max_total_bytes, double fsync_s,
                       std::string boot)
    : dir_(std::move(dir)), boot_(std::move(boot)), max_file_(max_file_bytes), max_total_(max_total_bytes),
      fsync_s_(fsync_s) {
    make_dirs(dir_);
    std::string last;
    for (const auto& n : list_records(dir_))
        if (ends_with(n, "_" + boot_ + kSuffix)) last = n;  // 이 부팅의 마지막 파일에 이어 씀
    open(last.empty() ? "" : dir_ + "/" + last, nullptr);
}

RecordFile::~RecordFile() { close(); }

bool RecordFile::open(const std::string& path_in, std::string* error) {
    if (f_) {
        sync();
        std::fclose(f_);
        f_ = nullptr;
    }
    make_dirs(dir_);  // 데이터 폴더가 지워졌어도 다시 만든다
    std::string path = path_in;
    if (path.empty()) {
        path = dir_ + "/" + stamp_local() + "_" + boot_ + kSuffix;
        if (path == path_) {  // 같은 초에 넘어가면 이름이 겹친다
            timespec ts{};
            clock_gettime(CLOCK_REALTIME, &ts);
            path = path.substr(0, path.size() - std::strlen(kSuffix)) + "-" + std::to_string(ts.tv_nsec / 1000000) + kSuffix;
        }
    }
    f_ = std::fopen(path.c_str(), "a");
    if (!f_) {
        if (error) *error = "open " + path + ": " + std::strerror(errno);
        return false;
    }
    path_ = path;
    struct stat st {};
    size_ = ::stat(path.c_str(), &st) == 0 ? static_cast<uint64_t>(st.st_size) : 0;
    ++files_opened_;
    prune();
    return true;
}

void RecordFile::set_retention(double keep_s, uint64_t min_free_bytes, std::function<uint64_t()> free_fn) {
    keep_s_ = keep_s;
    min_free_ = min_free_bytes;
    free_fn_ = std::move(free_fn);
    prune();
}

// 오래된 파일(이름 = 처음 쓴 시각 순)부터, 셋 중 하나라도 걸리면 지운다: 전체 상한, 기간, 디스크 빈 곳. 지금 파일은 빼고
void RecordFile::prune() {
    last_prune_ = mono_s();
    struct Item {
        std::string path;
        uint64_t size;
        time_t mtime;
    };
    std::vector<Item> files;
    uint64_t total = 0;
    for (const auto& n : list_records(dir_)) {
        const std::string p = dir_ + "/" + n;
        struct stat st {};
        if (::stat(p.c_str(), &st) != 0) continue;
        files.push_back({p, static_cast<uint64_t>(st.st_size), st.st_mtime});
        total += st.st_size;
    }
    auto free_now = [this]() -> uint64_t {
        if (free_fn_) return free_fn_();
        struct statvfs v {};
        if (::statvfs(dir_.c_str(), &v) != 0) return UINT64_MAX;
        return static_cast<uint64_t>(v.f_bavail) * v.f_frsize;
    };
    const time_t now = ::time(nullptr);
    for (const auto& it : files) {
        if (it.path == path_) continue;
        std::atomic<uint64_t>* why = nullptr;
        if (total > max_total_) why = &removed_size_;
        else if (keep_s_ > 0 && static_cast<double>(now - it.mtime) > keep_s_) why = &removed_age_;
        else if (min_free_ > 0 && free_now() < min_free_) why = &removed_free_;
        if (!why) break;
        if (::unlink(it.path.c_str()) == 0) {
            total -= it.size;
            why->fetch_add(1);
        }
    }
}

void RecordFile::sync() {
    if (!f_) return;
    std::fflush(f_);
    ::fsync(fileno(f_));
    last_sync_ = mono_s();
}

bool RecordFile::write(const std::string& line, std::string* error) {
    if (!f_ && !open("", error)) return false;
    if (std::fwrite(line.data(), 1, line.size(), f_) != line.size() || std::fflush(f_) != 0) {
        if (error) *error = std::string("write: ") + std::strerror(errno);
        std::fclose(f_);
        f_ = nullptr;  // 다음 줄에서 새로 연다
        return false;
    }
    size_ += line.size();
    if (mono_s() - last_sync_ >= fsync_s_) sync();
    if (size_ >= max_file_) open("", nullptr);  // 새 파일을 열면 prune
    else if (mono_s() - last_prune_ >= kPruneEveryS) prune();
    return true;
}

void RecordFile::close() {
    if (!f_) return;
    sync();
    std::fclose(f_);
    f_ = nullptr;
}

FindQuery parse_find(const Json& q, const std::string& boot) {
    auto str = [&](const char* k) { return q.contains(k) && q[k].is_string() ? q[k].get<std::string>() : std::string(); };
    auto num = [&](const char* k, int64_t def) { return q.contains(k) && q[k].is_number() ? q[k].get<int64_t>() : def; };
    FindQuery f;
    f.boot = boot;
    f.since = str("since");
    f.until = str("until");
    f.since_ns = num("since_ns", -1);
    f.until_ns = num("until_ns", -1);
    f.by_mono = f.since_ns >= 0 || f.until_ns >= 0;
    f.limit = std::max<int64_t>(1, std::min<int64_t>(num("limit", 1000), 5000));
    f.types = q.contains("types") && q["types"].is_array() ? q["types"] : Json();
    f.src = q.contains("src") ? q["src"] : Json();
    f.topic = q.contains("topic") ? q["topic"] : Json();
    return f;
}

std::vector<std::string> find_candidates(const std::string& dir, const FindQuery& q) {
    std::vector<std::string> out;
    for (const auto& n : list_records(dir)) {
        if (q.by_mono && !ends_with(n, "_" + q.boot + kSuffix)) continue;  // 단조 시계는 이 부팅에서만 뜻이 있음
        out.push_back(dir + "/" + n);
    }
    return out;
}

namespace {
// 파일의 첫 줄과 끝 줄(비어 있지 않은 것). 못 읽으면 false
bool first_last(const std::string& path, std::string* first, std::string* last) {
    std::ifstream f(path, std::ios::binary);
    if (!f || !std::getline(f, *first) || first->empty()) return false;
    f.clear();
    f.seekg(0, std::ios::end);
    const std::streamoff size = f.tellg();
    const std::streamoff back = std::min<std::streamoff>(size, 64 * 1024);
    std::string tail(static_cast<size_t>(back), '\0');
    f.seekg(size - back);
    f.read(&tail[0], back);
    while (!tail.empty() && (tail.back() == '\n' || tail.back() == '\r')) tail.pop_back();
    const auto nl = tail.rfind('\n');
    if (nl == std::string::npos && back < size) return false;  // 끝 줄이 64 KB보다 김 — 모름
    *last = nl == std::string::npos ? tail : tail.substr(nl + 1);
    return !last->empty();
}
}  // namespace

void find_prune(const FindQuery& q, std::vector<std::string>& files) {
    const bool by_wall = !q.since.empty() || !q.until.empty();
    if (!by_wall && !q.by_mono) return;
    std::vector<std::string> keep;
    for (const auto& path : files) {
        std::string a, b;
        if (!first_last(path, &a, &b)) {
            keep.push_back(path);
            continue;
        }
        const Json ja = Json::parse(a, nullptr, false), jb = Json::parse(b, nullptr, false);
        bool out = false;
        if (by_wall && ja.is_object() && jb.is_object() && ja.contains("t") && jb.contains("t") && ja["t"].is_string() &&
            jb["t"].is_string()) {
            // 시계가 뒤로 간 파일도 있을 수 있어 첫·끝 중 작은 쪽·큰 쪽으로 판단(그 사이에서 튄 줄은 못 봄 — design.md 2.4)
            const std::string ta = ja["t"].get<std::string>(), tb = jb["t"].get<std::string>();
            const std::string lo = std::min(ta, tb), hi = std::max(ta, tb);
            if (!q.since.empty() && hi < q.since) out = true;
            if (!q.until.empty() && lo > q.until && lo.compare(0, q.until.size(), q.until) != 0) out = true;
        }
        if (q.by_mono && ja.is_object() && jb.is_object() && ja.contains("t_mono_ns") && jb.contains("t_mono_ns") &&
            ja["t_mono_ns"].is_number() && jb["t_mono_ns"].is_number()) {
            const int64_t lo = std::min(ja["t_mono_ns"].get<int64_t>(), jb["t_mono_ns"].get<int64_t>());
            const int64_t hi = std::max(ja["t_mono_ns"].get<int64_t>(), jb["t_mono_ns"].get<int64_t>());
            if (q.since_ns >= 0 && hi < q.since_ns) out = true;
            if (q.until_ns >= 0 && lo > q.until_ns) out = true;
        }
        if (!out) keep.push_back(path);
    }
    files.swap(keep);
}

bool find_match(const FindQuery& q, const std::string& text, Json* out) {
    if (text.empty()) return false;
    Json r = Json::parse(text, nullptr, false);
    if (!r.is_object()) return false;
    const std::string t = r.contains("t") && r["t"].is_string() ? r["t"].get<std::string>() : "";
    if (!q.since.empty() && t < q.since) return false;
    if (!q.until.empty() && t > q.until && t.compare(0, q.until.size(), q.until) != 0) return false;  // until은 앞부분 포함
    if (q.by_mono) {
        if (!r.contains("t_mono_ns") || !r["t_mono_ns"].is_number()) return false;
        const int64_t m = r["t_mono_ns"].get<int64_t>();
        if (q.since_ns >= 0 && m < q.since_ns) return false;
        if (q.until_ns >= 0 && m > q.until_ns) return false;
    }
    if (q.types.is_array()) {
        const Json ty = r.contains("type") ? r["type"] : Json();
        if (std::find(q.types.begin(), q.types.end(), ty) == q.types.end()) return false;
    }
    if (!q.src.is_null()) {
        const Json s = r.contains("src") ? r["src"] : (r.contains("id") ? r["id"] : Json());
        if (!glob_match(q.src, s)) return false;
    }
    if (!q.topic.is_null() && !glob_match(q.topic, r.contains("topic") ? r["topic"] : Json())) return false;
    if (out) *out = std::move(r);
    return true;
}

std::string find_chunk(const FindQuery& q, std::string_view data) {
    std::string out;
    int64_t n = 0;
    size_t pos = 0;
    while (pos < data.size() && n <= q.limit) {
        size_t nl = data.find('\n', pos);
        if (nl == std::string_view::npos) nl = data.size();
        std::string line(data.substr(pos, nl - pos));
        if (!line.empty() && line.back() == '\r') line.pop_back();
        if (find_match(q, line)) {
            out += line;
            out += '\n';
            ++n;
        }
        pos = nl + 1;
    }
    return out;
}

Json find_merge(const FindQuery& q, const std::vector<std::string>& parts, size_t files) {
    Json lines = Json::array();
    bool more = false;
    for (const auto& p : parts) {
        size_t pos = 0;
        while (pos < p.size()) {
            size_t nl = p.find('\n', pos);
            if (nl == std::string::npos) nl = p.size();
            if (nl > pos) {
                if (static_cast<int64_t>(lines.size()) >= q.limit) {
                    more = true;
                    break;
                }
                Json r = Json::parse(p.substr(pos, nl - pos), nullptr, false);
                if (r.is_object()) lines.push_back(std::move(r));
            }
            pos = nl + 1;
        }
        if (more) break;
    }
    Json out = Json::object();
    out["lines"] = std::move(lines);
    out["more"] = more;
    out["files"] = files;
    return out;
}

// 나누지 않고 차례로(시험·작은 폴더). 모듈은 분할·병합으로 같은 결과를 낸다
Json find(const std::string& dir, const Json& qj, const std::string& boot) {
    const FindQuery q = parse_find(qj, boot);
    auto files = find_candidates(dir, q);
    find_prune(q, files);
    std::vector<std::string> parts;
    int64_t total = 0;
    for (const auto& path : files) {
        std::ifstream f(path, std::ios::binary);
        if (!f) continue;
        std::string data{std::istreambuf_iterator<char>(f), std::istreambuf_iterator<char>()};
        parts.push_back(find_chunk(q, data));
        total += static_cast<int64_t>(std::count(parts.back().begin(), parts.back().end(), '\n'));
        if (total > q.limit) break;
    }
    return find_merge(q, parts, files.size());
}

}  // namespace record
