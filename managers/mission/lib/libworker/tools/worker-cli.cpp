// worker-cli: 실행 중인 워커 아무것에나 명령 보내기·상태 보기·스트림 보기(통신 규칙 PROTOCOL.md 3·4).
// 워크스페이스 없이 단독으로 띄운 워커에도 그대로 쓴다. 워커마다 다른 것은 명령 이름뿐(io/self.json).
//
//   worker-cli [--worker ID | --socket PATH] [--stream PATH] [--timeout S] COMMAND ...
//     status                         get_status(JSON 전체)
//     call <명령> [키=값 ...]         명령 하나. 값은 JSON으로 읽고(숫자·true·[1,2]·{"a":1}), 안 되면 글자
//     call <명령> '<JSON 객체>'       args를 통째로
//     watch [주제 ...]                스트림 줄을 받는 대로(주제를 적으면 그 주제만). Ctrl-C로 끝
//
// --worker ID(기본: 없음, 필수 아니면 --socket): 소켓은 PROTOCOL.md 2 그대로
//   단독 빌드: $XDG_RUNTIME_DIR(없으면 /tmp)/<id>.sock, 스트림 <id>.stream.sock
//   연동 빌드: <데이터 폴더>/run/cmd/<id>.sock, run/stream/<id>.sock (데이터 폴더 = $WORKSPACE_DATA 또는 <워크스페이스>_data)
// 결과: ok면 data를 출력하고 exit 0, 오류면 error를 stderr에 내고 exit 1, 사용법 오류 exit 2
#include <poll.h>
#include <sys/socket.h>
#include <sys/un.h>
#include <unistd.h>

#include <cerrno>
#include <chrono>
#include <csignal>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <string>
#include <vector>

#include "worker/client.hpp"
#include "worker/config.hpp"

namespace {

using worker::Json;

volatile std::sig_atomic_t g_stop = 0;
void on_signal(int) { g_stop = 1; }

void usage() {
    std::fprintf(stderr,
                 "usage: worker-cli [--worker ID | --socket PATH] [--stream PATH] [--timeout S] COMMAND ...\n"
                 "  status                     get_status\n"
                 "  call <cmd> [key=value ...] one command (values parsed as JSON, else string)\n"
                 "  call <cmd> '<json object>' args as one JSON object\n"
                 "  watch [topic ...]          stream lines as they come (Ctrl-C to stop)\n"
                 "sockets (PROTOCOL.md 2): standalone $XDG_RUNTIME_DIR/<id>.sock, <id>.stream.sock;\n"
                 "  workspace <data>/run/cmd/<id>.sock, <data>/run/stream/<id>.sock\n");
}

std::string command_path(const std::string& id) {
    const std::string data = worker::workspace_data_dir();
    return data.empty() ? worker::default_command_socket(id) : data + "/run/cmd/" + id + ".sock";
}

std::string stream_path(const std::string& id) {
    const std::string data = worker::workspace_data_dir();
    return data.empty() ? worker::default_stream_socket(id) : data + "/run/stream/" + id + ".sock";
}

Json parse_value(const std::string& s) {
    Json v = Json::parse(s, nullptr, false);
    return v.is_discarded() ? Json(s) : v;
}

int call(const std::string& socket, const std::string& cmd, const std::vector<std::string>& rest, double timeout_s) {
    Json args = Json::object();
    if (rest.size() == 1 && !rest[0].empty() && rest[0][0] == '{') {
        args = Json::parse(rest[0], nullptr, false);
        if (!args.is_object()) {
            std::fprintf(stderr, "args: not a JSON object\n");
            return 2;
        }
    } else {
        for (const auto& kv : rest) {
            const size_t eq = kv.find('=');
            if (eq == std::string::npos || eq == 0) {
                std::fprintf(stderr, "bad argument '%s' (want key=value)\n", kv.c_str());
                return 2;
            }
            args[kv.substr(0, eq)] = parse_value(kv.substr(eq + 1));
        }
    }
    const Json r = worker::send_command(socket, cmd, args,
                                        std::chrono::milliseconds(static_cast<long long>(timeout_s * 1000)));
    if (r.value("ok", false)) {
        std::printf("%s\n", r.value("data", Json()).dump(2).c_str());
        return 0;
    }
    std::fprintf(stderr, "%s\n", r.value("error", r).dump().c_str());
    return 1;
}

int watch(const std::string& path, const std::vector<std::string>& topics) {
    sockaddr_un addr{};
    if (path.size() >= sizeof(addr.sun_path)) {
        std::fprintf(stderr, "stream socket path too long\n");
        return 2;
    }
    const int fd = ::socket(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC, 0);
    addr.sun_family = AF_UNIX;
    std::strcpy(addr.sun_path, path.c_str());
    if (fd < 0 || ::connect(fd, reinterpret_cast<sockaddr*>(&addr), sizeof addr) != 0) {
        std::fprintf(stderr, "connect %s: %s\n", path.c_str(), std::strerror(errno));
        if (fd >= 0) ::close(fd);
        return 1;
    }
    std::string buf;
    char chunk[65536];
    while (!g_stop) {
        pollfd p{fd, POLLIN, 0};
        if (::poll(&p, 1, 200) <= 0) continue;
        const ssize_t n = ::read(fd, chunk, sizeof chunk);
        if (n <= 0) {
            std::fprintf(stderr, "stream closed\n");
            ::close(fd);
            return 1;
        }
        buf.append(chunk, static_cast<size_t>(n));
        size_t nl;
        while ((nl = buf.find('\n')) != std::string::npos) {
            const std::string line = buf.substr(0, nl);
            buf.erase(0, nl + 1);
            if (topics.empty()) {
                std::printf("%s\n", line.c_str());
                continue;
            }
            const Json j = Json::parse(line, nullptr, false);
            if (!j.is_object() || !j.contains("topics") || !j["topics"].is_object()) continue;
            for (const auto& t : topics)
                if (j["topics"].contains(t)) std::printf("%s %s\n", t.c_str(), j["topics"][t].dump().c_str());
        }
        std::fflush(stdout);
    }
    ::close(fd);
    return 0;
}

}  // namespace

int main(int argc, char** argv) {
    std::string id, socket, stream;
    double timeout_s = 5.0;
    std::vector<std::string> rest;
    for (int i = 1; i < argc; ++i) {
        const std::string a = argv[i];
        auto next = [&](std::string& out) {
            if (i + 1 >= argc) return false;
            out = argv[++i];
            return true;
        };
        std::string v;
        if (a == "--worker" && next(v)) id = v;
        else if (a == "--socket" && next(v)) socket = v;
        else if (a == "--stream" && next(v)) stream = v;
        else if (a == "--timeout" && next(v)) timeout_s = std::atof(v.c_str());
        else if (a == "-h" || a == "--help") { usage(); return 0; }
        else if (!a.empty() && a[0] == '-' && rest.empty()) { usage(); return 2; }
        else rest.push_back(a);
    }
    if (rest.empty() || (id.empty() && socket.empty() && stream.empty()) || timeout_s <= 0) {
        usage();
        return 2;
    }
    if (socket.empty() && !id.empty()) socket = command_path(id);
    if (stream.empty() && !id.empty()) stream = stream_path(id);
    const std::string cmd = rest[0];
    const std::vector<std::string> more(rest.begin() + 1, rest.end());
    if (cmd == "watch") {
        if (stream.empty()) { usage(); return 2; }
        std::signal(SIGINT, on_signal);
        std::signal(SIGTERM, on_signal);
        return watch(stream, more);
    }
    if (socket.empty()) { usage(); return 2; }
    if (cmd == "status") return call(socket, "get_status", more, timeout_s);
    if (cmd == "call" && !more.empty())
        return call(socket, more[0], std::vector<std::string>(more.begin() + 1, more.end()), timeout_s);
    usage();
    return 2;
}
