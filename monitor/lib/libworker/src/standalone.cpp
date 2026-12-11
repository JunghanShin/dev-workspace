// 워크스페이스 없이 쓰는 구현(WORKER_WORKSPACE=OFF). 소켓은 $XDG_RUNTIME_DIR 또는 /tmp.
// heartbeat는 systemd가 NOTIFY_SOCKET을 줄 때만 sd_notify 형식(READY=1·WATCHDOG=1·STOPPING=1)으로 보낸다
// → 단독 서비스에서 Type=notify, WatchdogSec를 쓸 수 있다(PROTOCOL.md 6). 지표 등 뒤 칸은 보내지 않는다
#include <sys/socket.h>
#include <unistd.h>

#include <cstddef>
#include <cstdlib>
#include <cstring>

#include "worker/workspace.hpp"

namespace worker {

namespace {

std::string runtime_dir_socket(const std::string& name) {
    const char* d = std::getenv("XDG_RUNTIME_DIR");
    return (d && *d ? std::string(d) : std::string("/tmp")) + "/" + name;
}

}  // namespace

bool workspace_build() { return false; }

Notifier::Notifier() {
    const char* path = std::getenv("NOTIFY_SOCKET");
    if (!path || !*path || std::strlen(path) >= sizeof(addr_.sun_path)) return;
    if (path[0] != '/' && path[0] != '@') return;  // 경로 또는 추상 이름(@)만
    fd_ = socket(AF_UNIX, SOCK_DGRAM | SOCK_NONBLOCK | SOCK_CLOEXEC, 0);
    addr_.sun_family = AF_UNIX;
    std::strcpy(addr_.sun_path, path);
    if (path[0] == '@') addr_.sun_path[0] = '\0';
    len_ = static_cast<unsigned>(offsetof(sockaddr_un, sun_path) + std::strlen(path));
}

Notifier::~Notifier() {
    if (fd_ >= 0) close(fd_);
}

void Notifier::send(const std::string& msg) {
    if (fd_ < 0) return;
    // "WATCHDOG=1 id=… progress=…" → "WATCHDOG=1": systemd는 줄마다 KEY=VALUE를 정확히 맞춰 본다
    const std::string head = msg.substr(0, msg.find(' '));
    if (head != "READY=1" && head != "WATCHDOG=1" && head != "STOPPING=1") return;
    (void)!sendto(fd_, head.data(), head.size(), MSG_DONTWAIT | MSG_NOSIGNAL,
                  reinterpret_cast<const sockaddr*>(&addr_), len_);
}

std::string worker_id_from_environment() { return ""; }
std::string default_command_socket(const std::string& id) { return runtime_dir_socket(id + ".sock"); }
std::string default_stream_socket(const std::string& id) { return runtime_dir_socket(id + ".stream.sock"); }
std::string default_socket(const std::string& id, const std::string& kind) {
    return runtime_dir_socket(id + "." + kind + ".sock");
}
std::string workspace_data_dir() { return ""; }

}  // namespace worker
