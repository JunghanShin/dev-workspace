// 파일 원자 쓰기 (아키텍처 기준 A7·D4: 전원이 끊겨도 옛 파일 또는 새 파일, 반쯤 쓴 파일·빈 파일은 남지 않는다).
//
//   std::string err;
//   if (!worker::write_file_atomic(path, text, 0600, &err)) ... err 에 이유
//
// 같은 폴더의 임시 파일(.<이름>.tmp.<pid>)에 다 쓰고 → fsync → rename → 폴더 fsync. 헤더 하나라 게이트웨이·Manager 부분 사본도 그대로 쓴다.
// 모듈 코어(① 유닛)는 libworker 를 쓰지 않으므로 같은 순서를 손으로 지킨다(dev/test_workers.py AtomicWrites 가 본다).
#pragma once

#include <fcntl.h>
#include <sys/stat.h>
#include <unistd.h>

#include <cerrno>
#include <cstring>
#include <string>

namespace worker {

inline bool write_file_atomic(const std::string& path, const std::string& data, int mode, std::string* err = nullptr) {
    auto fail = [&](const std::string& what, int e) {
        if (err) *err = what + ": " + std::strerror(e);
        return false;
    };
    const auto slash = path.rfind('/');
    const std::string dir = slash == std::string::npos ? "." : (slash == 0 ? "/" : path.substr(0, slash));
    // 임시 이름에 pid: 두 프로세스(게이트웨이와 사용자 명령 도구)가 같은 파일을 써도 서로의 임시 파일을 밟지 않는다
    const std::string tmp =
        dir + "/." + path.substr(slash == std::string::npos ? 0 : slash + 1) + ".tmp." + std::to_string(::getpid());
    const int fd = ::open(tmp.c_str(), O_WRONLY | O_CREAT | O_TRUNC | O_CLOEXEC, mode);
    if (fd < 0) return fail(tmp, errno);
    ::fchmod(fd, static_cast<mode_t>(mode));  // umask 가 빼 간 비트를 되돌린다
    size_t off = 0;
    while (off < data.size()) {
        const ssize_t n = ::write(fd, data.data() + off, data.size() - off);
        if (n < 0) {
            if (errno == EINTR) continue;
            const int e = errno;
            ::close(fd);
            ::unlink(tmp.c_str());
            return fail(tmp, e);
        }
        off += static_cast<size_t>(n);
    }
    if (::fsync(fd) != 0) {
        const int e = errno;
        ::close(fd);
        ::unlink(tmp.c_str());
        return fail(tmp, e);
    }
    if (::close(fd) != 0) {
        const int e = errno;
        ::unlink(tmp.c_str());
        return fail(tmp, e);
    }
    if (::rename(tmp.c_str(), path.c_str()) != 0) {
        const int e = errno;
        ::unlink(tmp.c_str());
        return fail(path, e);
    }
    const int dfd = ::open(dir.c_str(), O_RDONLY | O_DIRECTORY | O_CLOEXEC);
    if (dfd >= 0) {  // 이름 바꾸기까지 디스크에
        ::fsync(dfd);
        ::close(dfd);
    }
    return true;
}

}  // namespace worker
