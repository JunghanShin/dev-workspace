#include "auth.hpp"

#include <fcntl.h>
#include <sys/random.h>
#include <sys/stat.h>
#include <unistd.h>

#include <cerrno>
#include <stdexcept>

#include "worker/fs.hpp"

#include "log.hpp"
#include "routes.hpp"
#include "sys.hpp"
#include "totp.hpp"

namespace gw {

std::string random_bytes(size_t n) {
    std::string out(n, '\0');
    size_t got = 0;
    while (got < n) {
        const ssize_t r = ::getrandom(&out[got], n - got, 0);
        if (r < 0) {
            if (errno == EINTR) continue;
            throw std::runtime_error("getrandom: " + errno_text(errno));
        }
        got += static_cast<size_t>(r);
    }
    return out;
}

bool write_file_atomic(const std::string& path, const std::string& data, int mode, std::string& err) {
    return worker::write_file_atomic(path, data, mode, &err);  // libworker 하나로(손 사본 두지 않음)
}

bool load_users(const std::string& path, UsersDb& out, std::string& err) {
    int e = 0;
    auto text = read_file(path, 1 << 20, &e);
    if (!text) {
        if (e == ENOENT) {
            out = UsersDb{};
            return true;
        }
        err = path + ": " + errno_text(e);
        return false;
    }
    if (strip(*text).empty()) {
        out = UsersDb{};
        return true;
    }
    return parse_users(*text, out, err);
}

// ---- UsersFile ----

namespace {
std::string file_sig(const std::string& path) {
    struct stat st{};
    if (::stat(path.c_str(), &st) != 0) return errno == ENOENT ? "missing" : "error";
    return std::to_string(st.st_mtim.tv_sec) + "." + std::to_string(st.st_mtim.tv_nsec) + ":" +
           std::to_string(st.st_size) + ":" + std::to_string(st.st_ino);
}
}  // namespace

UsersFile::UsersFile(std::string path, double check_s) : path_(std::move(path)), check_s_(check_s) {
    db_ = std::make_shared<const UsersDb>();
    reload_if_changed();
    next_check_.store(mono_now() + check_s_);
}

std::shared_ptr<const UsersDb> UsersFile::get() {
    const double now = mono_now();
    double due = next_check_.load();
    // 확인은 주기마다 한 스레드만(나머지는 지금 사본)
    if (now >= due && next_check_.compare_exchange_strong(due, now + check_s_)) reload_if_changed();
    std::lock_guard<std::mutex> lock(mu_);
    return db_;
}

void UsersFile::reload_if_changed() {
    std::unique_lock<std::mutex> rl(reload_mu_, std::try_to_lock);
    if (!rl.owns_lock()) return;
    const std::string sig = file_sig(path_);
    {
        std::lock_guard<std::mutex> lock(mu_);
        if (sig == sig_) return;
    }
    UsersDb db;
    std::string err;
    const bool ok = load_users(path_, db, err);  // 잠금 밖에서 읽고 해석
    std::lock_guard<std::mutex> lock(mu_);
    sig_ = sig;
    if (!ok) {
        // 고치는 중에 깨진 파일: 마지막으로 읽은 목록을 그대로 쓴다
        GW_ERROR("users file %s: %s (keeping %zu users from the last good read)", path_.c_str(), err.c_str(),
                 db_->users.size());
        return;
    }
    GW_INFO("users file %s: %zu users", path_.c_str(), db.users.size());
    db_ = std::make_shared<const UsersDb>(std::move(db));
}

// ---- AuthOn ----

AuthOn::AuthOn(AuthConfig cfg)
    : cfg_(std::move(cfg)),
      users_(cfg_.users_file, cfg_.users_check_s),
      sessions_(cfg_.idle_s, cfg_.absolute_s),
      limiter_(cfg_.max_failures, cfg_.lock_s) {}

bool AuthOn::has_users() { return !users_.get()->users.empty(); }

Identity AuthOn::identify(const RequestView& rq) {
    const auto db = users_.get();
    std::string tok = bearer_token(rq.header("Authorization"));
    if (tok.empty() && rq.method == "GET") {  // EventSource는 헤더를 못 붙인다
        const Params q = parse_qs(rq.query);
        auto it = q.find("token");
        if (it != q.end()) tok = it->second;
    }
    Identity who;
    if (!tok.empty()) {
        std::string tname;
        if (const User* u = db->by_token(tok, &tname)) {
            who.user = u->name;
            who.role = u->role;
            who.anonymous = false;
            who.via = "token";
            who.token = tname;
        }
        return who;  // 틀린 토큰이면 쿠키를 보지 않고 익명(뒤섞이지 않게)
    }
    const std::string sid = cookie_value(rq.header("Cookie"), "workspace_session");
    if (sid.empty()) return who;
    const auto s = sessions_.touch(sid, mono_now());
    if (!s) return who;
    const User* u = db->find(s->user);
    if (!u || u->password_hash != s->stamp) {  // 지워졌거나 비밀번호가 바뀐 사용자
        sessions_.remove(sid);
        return who;
    }
    who.user = u->name;
    who.role = u->role;
    who.anonymous = false;
    who.via = "session";
    who.sid = sid;
    return who;
}

Decision AuthOn::authorize(const Identity& who, const RequestView& rq) {
    Decision d;
    const std::string p = starts_with(rq.path, "/api/board/") ? rq.path.substr(10) : rq.path;
    const bool health = rstrip_char(p, '/') == "/health";
    // 사용자가 없으면 /health 말고 모두 503(조용히 열어 두지도, 아무도 못 들어오는 401로 두지도 않음).
    // 제품 모드와 같고, 0.86부터 워크스페이스에서 로그인을 켰을 때도(설정 탭에서 실행 중에 켜도)
    if (!health && !has_users()) {
        if (!warned_empty_.exchange(true))
            GW_ERROR("%s: no users in %s; refusing all requests but /health (add one: gateway user add)",
                     cfg_.product ? "product mode" : "login on", users_.path().c_str());
        d.allowed = false;
        d.status = 503;
        d.code = "unavailable";
        d.message = cfg_.product ? "no users configured on this board (product mode requires login)"
                                 : "no users configured on this board (login is on: add one with gateway user add)";
        return d;
    }
    const Need need = classify(rq.method, rq.path, cfg_.ui_enabled);
    if (need == Need::Open) return d;
    if (who.anonymous) {
        d.allowed = false;
        d.status = 401;
        d.code = "unauthorized";
        d.message = "login required (POST /api/auth/login or Authorization: Bearer <token>)";
        return d;
    }
    if (!allows(who.role, need)) {
        d.allowed = false;
        d.status = 403;
        d.code = "forbidden";
        d.message = std::string("role ") + role_name(who.role) + " may not " + need_name(need) +
                    (need == Need::Operate ? " (needs operator)" : need == Need::Maintain ? " (needs maintainer)" : "");
    }
    return d;
}

AuthOn::LoginResult AuthOn::login(const std::string& name, const std::string& password, const std::string& remote,
                                  const std::string& otp) {
    LoginResult r;
    const double now = mono_now();
    const double wait = limiter_.locked_for(remote, now);
    if (wait > 0) {
        r.status = 429;
        r.code = "too_many_requests";
        r.retry_after = wait;
        r.message = "too many failed logins; retry in " + std::to_string(static_cast<int>(wait + 0.999)) + " s";
        return r;
    }
    const auto db = users_.get();
    const User* u = db->find(name);
    r.known_user = u != nullptr;
    bool ok = false;
    if (u && !u->password_hash.empty()) ok = verify_password(u->password_hash, password);
    else burn_password_time(password);  // 없는 이름도 같은 시간(이름을 알아내지 못하게)
    if (!ok) {
        limiter_.failure(remote, now);
        r.status = 401;
        r.code = "unauthorized";
        r.message = "wrong name or password";
        return r;
    }
    if (!u->totp.empty()) {  // 다중 인증을 고른 계정(기준 S14): 비밀번호가 맞아도 코드가 더 든다
        std::string key;
        bool good = false;
        if (!otp.empty() && base32_decode(u->totp, key)) {
            std::lock_guard<std::mutex> lock(otp_mu_);
            good = totp_check(key, otp, static_cast<uint64_t>(wall_now()), otp_used_[u->name]);
        }
        if (!good) {
            if (!otp.empty()) limiter_.failure(remote, now);  // 틀린 코드는 실패로 센다(코드를 맞혀 보지 못하게)
            r.status = 401;
            r.code = otp.empty() ? "otp_required" : "unauthorized";
            r.message = otp.empty() ? "this account needs a 6-digit code from its authenticator app" : "wrong code";
            return r;
        }
    }
    limiter_.success(remote);
    r.sid = to_hex(random_bytes(32));
    sessions_.add(r.sid, u->name, u->password_hash, now);
    r.status = 200;
    r.who.user = u->name;
    r.who.role = u->role;
    r.who.anonymous = false;
    r.who.via = "session";
    r.who.sid = r.sid;
    return r;
}

Role AuthOn::media_role(const MediaRequest& rq, std::string& who) {
    who = "-";
    if (rq.user.empty() && rq.password.empty() && rq.token.empty()) return Role::None;  // 처음 묻기(자격 없음): 실패로 세지 않음
    const double now = mono_now();
    const std::string key = "media:" + rq.ip;  // 화면 로그인과 따로 셈(같은 규칙)
    const std::string ukey = !rq.user.empty() ? "media-user:" + rq.user : "";
    if (limiter_.locked_for(key, now) > 0 || (!ukey.empty() && limiter_.locked_for(ukey, now) > 0)) return Role::None;
    const auto db = users_.get();
    std::string tname;
    if (const User* u = media_token_user(*db, rq, &tname)) {
        limiter_.success(key);
        if (!ukey.empty()) limiter_.success(ukey);
        who = u->name + " (token " + tname + ")";
        return u->role;
    }
    // 평문 RTSP·HLS 포트는 계정 비밀번호를 받지 않는다(토큰만 허용, 기준 S12)
    const std::string proto = to_lower(rq.protocol);
    const bool plaintext = (proto == "rtsp" || proto == "hls");
    if (!plaintext && !rq.user.empty() && !rq.password.empty()) {  // 계정 이름 + 계정 비밀번호(평문 제외)
        const User* u = db->find(rq.user);
        bool ok = false;
        if (u && !u->password_hash.empty()) ok = verify_password(u->password_hash, rq.password);
        else burn_password_time(rq.password);
        if (ok && !u->totp.empty()) ok = false;  // 다중 인증 계정은 영상에도 비밀번호만으로 못 들어온다(토큰으로)
        if (ok) {
            limiter_.success(key);
            if (!ukey.empty()) limiter_.success(ukey);
            who = u->name;
            return u->role;
        }
    }
    limiter_.failure(key, now);
    if (!ukey.empty()) limiter_.failure(ukey, now);
    return Role::None;
}

Json AuthOn::state() {
    Json o = Json::object();
    o["users"] = users_.get()->users.size();
    o["sessions"] = sessions_.size(mono_now());
    return o;
}

}  // namespace gw
