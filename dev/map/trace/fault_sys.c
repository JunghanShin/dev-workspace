/* 실행 대조(dev/map) 고장 넣기: 고른 libc 호출을 고른 조건에서 실패시킨다(LD_PRELOAD). 오류 갈래(열기·쓰기·소켓·만들기 실패)를
 * 판에서만 지나게 하려는 것이다 — 저장소 코드는 그대로.
 *   DWMAP_FAULT_SYS="규칙,규칙,…"   규칙 = 함수:맞출글:errno이름[:몇 번째부터[:몇 번]]
 *     함수     open openat fopen mkdir rmdir rename unlink write read recv send sendmsg bind connect fstat getrandom
 *              posix_spawn posix_spawnp fork socket opendir ftruncate fsync pipe2 waitpid
 *     맞출글   경로 함수는 경로에, 파일 기술자 함수(write read recv send sendmsg fstat ftruncate fsync)는
 *              /proc/self/fd/N 의 대상(예 "socket:", "/commands/")에, bind·connect 는 유닉스 소켓 경로에 들어 있는 글.
 *              "*" 는 아무거나
 *     몇 번째부터·몇 번  맞은 호출을 센다: 기본 1번째부터 끝없이(몇 번 0)
 *     errno이름 자리에 SLEEP<밀리초>(예 SLEEP4000) 를 두면 실패 대신 그만큼 잔 뒤 원래 호출을 한다(멈춘 디스크·막힌 스레드)
 *   DWMAP_FAULT_ARM=<파일>  그 파일이 있는 동안만 규칙이 산다(판이 요청 바로 앞뒤로 만들고 지운다 — 시작 때의 같은 호출은 두고)
 *   DWMAP_FAULT_TNAME=<스레드 이름 앞글>  이름이 그렇게 시작하는 스레드에서만(예 gw.up. — 스트림 상류만)
 *   DWMAP_FAULT_EXE=<실행 파일 이름에 든 글>  그 프로세스에서만(없으면 모두)
 *   DWMAP_FAULT_LOG=<파일>  실패시킬 때마다 한 줄(함수·맞은 글·pid)
 *   gcc -shared -fPIC -O1 -o fault_sys.so dev/map/trace/fault_sys.c -ldl -lpthread                                   */
#define _GNU_SOURCE
#include <dirent.h>
#include <dlfcn.h>
#include <errno.h>
#include <fcntl.h>
#include <pthread.h>
#include <spawn.h>
#include <stdarg.h>
#include <stddef.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/random.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/un.h>
#include <time.h>
#include <unistd.h>

#define MAXR 16
struct rule {
    char fn[24];
    char match[200];
    int err;
    long sleep_ms;  /* > 0: 실패 대신 잔다 */
    long from, count;
    long seen;
};
static struct rule rules[MAXR];
static int nrules = -1;
static int active = 0;
static pthread_mutex_t mu = PTHREAD_MUTEX_INITIALIZER;
static __thread int busy;  /* 안에서 부르는 libc(로그 쓰기·readlink)는 다시 걸지 않는다 */

static int errno_of(const char* n) {
    static const struct { const char* n; int v; } t[] = {
        {"ENOENT", ENOENT}, {"EACCES", EACCES}, {"EPERM", EPERM}, {"EIO", EIO}, {"ENOSPC", ENOSPC},
        {"EAGAIN", EAGAIN}, {"EPIPE", EPIPE}, {"ECONNRESET", ECONNRESET}, {"EADDRINUSE", EADDRINUSE},
        {"ENOMEM", ENOMEM}, {"EMFILE", EMFILE}, {"EINVAL", EINVAL}, {"EROFS", EROFS}, {"ENOTDIR", ENOTDIR},
        {"EBADF", EBADF}, {"ECONNREFUSED", ECONNREFUSED}, {"ENOSYS", ENOSYS}, {"EEXIST", EEXIST}};
    for (size_t i = 0; i < sizeof t / sizeof t[0]; ++i)
        if (strcmp(t[i].n, n) == 0) return t[i].v;
    return atoi(n) > 0 ? atoi(n) : EIO;
}

static void load(void) {
    if (nrules >= 0) return;
    pthread_mutex_lock(&mu);
    if (nrules < 0) {
        int n = 0;
        const char* exe = getenv("DWMAP_FAULT_EXE");
        int ok = 1;
        if (exe && *exe) {
            char self[512];
            busy = 1;
            ssize_t k = readlink("/proc/self/exe", self, sizeof self - 1);
            busy = 0;
            self[k > 0 ? k : 0] = 0;
            const char* base = strrchr(self, '/');
            ok = strstr(base ? base + 1 : self, exe) != NULL;
        }
        const char* spec = getenv("DWMAP_FAULT_SYS");
        if (ok && spec) {
            char buf[2048];
            strncpy(buf, spec, sizeof buf - 1);
            buf[sizeof buf - 1] = 0;
            char* save = NULL;
            for (char* r = strtok_r(buf, ",", &save); r && n < MAXR; r = strtok_r(NULL, ",", &save)) {
                char* f[5] = {0};
                char* s2 = NULL;
                int i = 0;
                for (char* p = strtok_r(r, ":", &s2); p && i < 5; p = strtok_r(NULL, ":", &s2)) f[i++] = p;
                if (i < 3) continue;
                struct rule* x = &rules[n++];
                snprintf(x->fn, sizeof x->fn, "%s", f[0]);
                snprintf(x->match, sizeof x->match, "%s", f[1]);
                x->sleep_ms = strncmp(f[2], "SLEEP", 5) == 0 ? atol(f[2] + 5) : 0;
                x->err = x->sleep_ms > 0 ? 0 : errno_of(f[2]);
                x->from = f[3] ? atol(f[3]) : 1;
                x->count = f[4] ? atol(f[4]) : 0;
                x->seen = 0;
            }
        }
        active = n > 0;
        nrules = n;
    }
    pthread_mutex_unlock(&mu);
}

static void note(const char* fn, const char* what) {
    const char* p = getenv("DWMAP_FAULT_LOG");
    if (!p || !*p) return;
    int fd = ((int (*)(const char*, int, ...))dlsym(RTLD_NEXT, "open"))(p, O_WRONLY | O_CREAT | O_APPEND | O_CLOEXEC, 0644);
    if (fd < 0) return;
    char line[400];
    int k = snprintf(line, sizeof line, "%s\t%s\t%d\n", fn, what ? what : "", (int)getpid());
    ((ssize_t (*)(int, const void*, size_t))dlsym(RTLD_NEXT, "write"))(fd, line, (size_t)k);
    close(fd);
}

/* 이 호출을 실패시킬까: 맞으면 errno 를 두고 1 */
static int hit(const char* fn, const char* what) {
    if (busy) return 0;
    load();
    if (!active) return 0;
    const char* arm = getenv("DWMAP_FAULT_ARM");
    const char* tn = getenv("DWMAP_FAULT_TNAME");
    if ((arm && *arm) || (tn && *tn)) {
        busy = 1;
        int off = arm && *arm && access(arm, F_OK) != 0;
        if (!off && tn && *tn) {
            char name[32] = {0};
            pthread_getname_np(pthread_self(), name, sizeof name);
            off = strncmp(name, tn, strlen(tn)) != 0;
        }
        busy = 0;
        if (off) return 0;
    }
    int out = 0;
    long nap = 0;
    pthread_mutex_lock(&mu);
    for (int i = 0; i < nrules; ++i) {
        struct rule* x = &rules[i];
        if (strcmp(x->fn, fn) != 0) continue;
        if (strcmp(x->match, "*") != 0 && (!what || !strstr(what, x->match))) continue;
        long k = ++x->seen;
        if (k < x->from || (x->count > 0 && k >= x->from + x->count)) continue;
        out = x->err;
        nap = x->sleep_ms;
        break;
    }
    pthread_mutex_unlock(&mu);
    if (nap > 0) {
        busy = 1;
        note(fn, what);
        struct timespec ts = {nap / 1000, (nap % 1000) * 1000000L};
        nanosleep(&ts, NULL);
        busy = 0;
        return 0;  /* 원래 호출로 */
    }
    if (out) {
        busy = 1;
        note(fn, what);
        busy = 0;
        errno = out;
        return 1;
    }
    return 0;
}

static const char* fd_target(int fd, char* buf, size_t n) {
    char p[64];
    snprintf(p, sizeof p, "/proc/self/fd/%d", fd);
    busy = 1;
    ssize_t k = readlink(p, buf, n - 1);
    busy = 0;
    buf[k > 0 ? k : 0] = 0;
    return buf;
}

#define REAL(name, type) static __typeof__(name)* real_##name; if (!real_##name) real_##name = (__typeof__(name)*)dlsym(RTLD_NEXT, #name)

int open(const char* path, int flags, ...) {
    REAL(open, int (*)(const char*, int, ...));
    mode_t m = 0;
    if (flags & (O_CREAT | O_TMPFILE)) { va_list a; va_start(a, flags); m = va_arg(a, mode_t); va_end(a); }
    if (hit("open", path)) return -1;
    return real_open(path, flags, m);
}
int open64(const char* path, int flags, ...) {
    REAL(open64, int (*)(const char*, int, ...));
    mode_t m = 0;
    if (flags & (O_CREAT | O_TMPFILE)) { va_list a; va_start(a, flags); m = va_arg(a, mode_t); va_end(a); }
    if (hit("open", path)) return -1;
    return real_open64(path, flags, m);
}
int openat(int d, const char* path, int flags, ...) {
    REAL(openat, int (*)(int, const char*, int, ...));
    mode_t m = 0;
    if (flags & (O_CREAT | O_TMPFILE)) { va_list a; va_start(a, flags); m = va_arg(a, mode_t); va_end(a); }
    if (hit("open", path) || hit("openat", path)) return -1;
    return real_openat(d, path, flags, m);
}
FILE* fopen(const char* path, const char* mode) {
    REAL(fopen, FILE* (*)(const char*, const char*));
    if (hit("fopen", path)) return NULL;
    return real_fopen(path, mode);
}
DIR* opendir(const char* path) {
    REAL(opendir, DIR* (*)(const char*));
    if (hit("opendir", path)) return NULL;
    return real_opendir(path);
}
int mkdir(const char* path, mode_t m) {
    REAL(mkdir, int (*)(const char*, mode_t));
    if (hit("mkdir", path)) return -1;
    return real_mkdir(path, m);
}
int rmdir(const char* path) {
    REAL(rmdir, int (*)(const char*));
    if (hit("rmdir", path)) return -1;
    return real_rmdir(path);
}
int pipe2(int fds[2], int fl) {
    REAL(pipe2, int (*)(int[2], int));
    if (hit("pipe2", "*")) return -1;
    return real_pipe2(fds, fl);
}
int rename(const char* a, const char* b) {
    REAL(rename, int (*)(const char*, const char*));
    if (hit("rename", a) || hit("rename", b)) return -1;
    return real_rename(a, b);
}
int unlink(const char* path) {
    REAL(unlink, int (*)(const char*));
    if (hit("unlink", path)) return -1;
    return real_unlink(path);
}
ssize_t write(int fd, const void* b, size_t n) {
    REAL(write, ssize_t (*)(int, const void*, size_t));
    if (active || nrules < 0) {
        char t[300];
        if (!busy && hit("write", fd_target(fd, t, sizeof t))) return -1;
    }
    return real_write(fd, b, n);
}
ssize_t read(int fd, void* b, size_t n) {
    REAL(read, ssize_t (*)(int, void*, size_t));
    if (active || nrules < 0) {
        char t[300];
        if (!busy && hit("read", fd_target(fd, t, sizeof t))) return -1;
    }
    return real_read(fd, b, n);
}
ssize_t recv(int fd, void* b, size_t n, int fl) {
    REAL(recv, ssize_t (*)(int, void*, size_t, int));
    char t[300];
    if (hit("recv", fd_target(fd, t, sizeof t))) return -1;
    return real_recv(fd, b, n, fl);
}
ssize_t send(int fd, const void* b, size_t n, int fl) {
    REAL(send, ssize_t (*)(int, const void*, size_t, int));
    char t[300];
    if (hit("send", fd_target(fd, t, sizeof t))) return -1;
    return real_send(fd, b, n, fl);
}
ssize_t sendmsg(int fd, const struct msghdr* m, int fl) {
    REAL(sendmsg, ssize_t (*)(int, const struct msghdr*, int));
    char t[300];
    if (hit("sendmsg", fd_target(fd, t, sizeof t))) return -1;
    return real_sendmsg(fd, m, fl);
}
static const char* sun_path(const struct sockaddr* a, socklen_t l, char* buf, size_t n) {
    if (a && a->sa_family == AF_UNIX && l > offsetof(struct sockaddr_un, sun_path)) {
        snprintf(buf, n, "%s", ((const struct sockaddr_un*)a)->sun_path);
        return buf;
    }
    snprintf(buf, n, "inet");
    return buf;
}
int bind(int fd, const struct sockaddr* a, socklen_t l) {
    REAL(bind, int (*)(int, const struct sockaddr*, socklen_t));
    char t[200];
    if (hit("bind", sun_path(a, l, t, sizeof t))) return -1;
    return real_bind(fd, a, l);
}
int connect(int fd, const struct sockaddr* a, socklen_t l) {
    REAL(connect, int (*)(int, const struct sockaddr*, socklen_t));
    char t[200];
    if (hit("connect", sun_path(a, l, t, sizeof t))) return -1;
    return real_connect(fd, a, l);
}
int socket(int d, int t, int p) {
    REAL(socket, int (*)(int, int, int));
    if (hit("socket", d == AF_UNIX ? "unix" : "inet")) return -1;
    return real_socket(d, t, p);
}
int fstat(int fd, struct stat* st) {
    REAL(fstat, int (*)(int, struct stat*));
    char t[300];
    if (hit("fstat", fd_target(fd, t, sizeof t))) return -1;
    return real_fstat(fd, st);
}
int ftruncate(int fd, off_t n) {
    REAL(ftruncate, int (*)(int, off_t));
    char t[300];
    if (hit("ftruncate", fd_target(fd, t, sizeof t))) return -1;
    return real_ftruncate(fd, n);
}
int fsync(int fd) {
    REAL(fsync, int (*)(int));
    char t[300];
    if (hit("fsync", fd_target(fd, t, sizeof t))) return -1;
    return real_fsync(fd);
}
ssize_t getrandom(void* b, size_t n, unsigned fl) {
    REAL(getrandom, ssize_t (*)(void*, size_t, unsigned));
    if (hit("getrandom", "*")) return -1;
    return real_getrandom(b, n, fl);
}
int posix_spawn(pid_t* pid, const char* path, const posix_spawn_file_actions_t* fa, const posix_spawnattr_t* at,
                char* const argv[], char* const envp[]) {
    REAL(posix_spawn, int (*)(pid_t*, const char*, const posix_spawn_file_actions_t*, const posix_spawnattr_t*,
                              char* const[], char* const[]));
    if (hit("posix_spawn", path)) return errno;
    return real_posix_spawn(pid, path, fa, at, argv, envp);
}
int posix_spawnp(pid_t* pid, const char* file, const posix_spawn_file_actions_t* fa, const posix_spawnattr_t* at,
                 char* const argv[], char* const envp[]) {
    REAL(posix_spawnp, int (*)(pid_t*, const char*, const posix_spawn_file_actions_t*, const posix_spawnattr_t*,
                               char* const[], char* const[]));
    if (hit("posix_spawnp", file)) return errno;
    return real_posix_spawnp(pid, file, fa, at, argv, envp);
}
pid_t fork(void) {
    REAL(fork, pid_t (*)(void));
    if (hit("fork", "*")) return -1;
    return real_fork();
}
