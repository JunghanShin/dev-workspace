// 통로 실행 기록(dev/map) — LD_PRELOAD 로 붙여 프로세스가 실제로 주고받은 통로 이름을 남긴다.
//   gcc -shared -fPIC -O1 -o chan_hook.so chan_hook.c -ldl
//   DWMAP_CHAN=<폴더> LD_PRELOAD=chan_hook.so <프로그램>
// 줄(프로세스마다 파일 하나, 같은 줄은 한 번만): <갈래>\t<방향>\t<값>
//   env  get  NAME               getenv
//   json send|recv KEY=VALUE     소켓으로 오간 JSON 의 "op"·"cmd"·"code"·"event"·"topic"·"type"·"sub" 값,
//                                주제 목록("topics" 등)의 글 원소와 스트림 묶음 "topics": {주제: …} 의 키는 topic=이름
//   key  send|recv KEY           소켓으로 오간 JSON 의 모든 키 이름(지표 이름 등)
//   http send|recv METHOD PATH   소켓으로 오간 HTTP 요청 줄
//   exec run  NAME               execve 한 프로그램 이름(끝 이름)
//   kill give SIGNO / sig take SIGNO   kill·signal·sigaction(처리기·무시·기본 모두)·signalfd
//   open file DIR/NAME           연 파일(끝 폴더/이름, 시스템 폴더는 뺌) — open·fopen(64)·stat·access·mkdir·rename·symlink·
//                                opendir·Unix 소켓 bind/connect 의 경로(셸 [[ -e ]]·ln -sfn·mv -T·mkdir -p 도 여기로 온다)
//   shm  open NAME               shm_open·memfd_create
#define _GNU_SOURCE
#include <dirent.h>
#include <dlfcn.h>
#include <errno.h>
#include <fcntl.h>
#include <signal.h>
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/signalfd.h>
#include <sys/socket.h>
#include <sys/un.h>
#include <sys/stat.h>
#include <sys/syscall.h>
#include <sys/types.h>
#include <unistd.h>

#define SLOTS 65536
static uint64_t seen[SLOTS];
static int out_fd = -1;
static pid_t out_pid;
static ino_t out_ino;
static dev_t out_dev;
static __thread int busy;  // 기록 중 다시 들어오지 않게(우리가 부르는 open·write)

static uint64_t fnv(const char* s, size_t n) {
  uint64_t h = 1469598103934665603ULL;
  for (size_t i = 0; i < n; i++) { h ^= (unsigned char)s[i]; h *= 1099511628211ULL; }
  return h ? h : 1;
}

static void emit(const char* kind, const char* dir, const char* val, size_t n) {
  if (n > 200) n = 200;
  char line[320];
  int k = snprintf(line, sizeof line, "%s\t%s\t", kind, dir);
  for (size_t i = 0; i < n && k < (int)sizeof line - 2; i++) {
    char c = val[i];
    line[k++] = (c == '\t' || c == '\n' || c == '\r' || (unsigned char)c < 32) ? ' ' : c;
  }
  line[k++] = '\n';
  uint64_t h = fnv(line, k);
  size_t s = h % SLOTS;
  for (int probe = 0; probe < 64; probe++, s = (s + 1) % SLOTS) {
    uint64_t cur = __atomic_load_n(&seen[s], __ATOMIC_RELAXED);
    if (cur == h) return;
    if (cur == 0) {
      if (__atomic_compare_exchange_n(&seen[s], &cur, h, 0, __ATOMIC_RELAXED, __ATOMIC_RELAXED)) break;
      if (cur == h) return;
    }
  }
  // fork 한 자식이거나 프로그램이 그 번호를 닫고 다른 파일에 다시 썼으면 새로 연다(남의 파일에 쓰지 않게)
  if (out_fd >= 0) {
    struct stat st;
    if (out_pid != getpid() || syscall(SYS_fstat, out_fd, &st) != 0 || st.st_ino != out_ino || st.st_dev != out_dev) out_fd = -1;
  }
  if (out_fd < 0) {
    const char* d = getenv("DWMAP_CHAN");
    if (!d) return;
    char path[512], exe[256] = "?";
    ssize_t m = syscall(SYS_readlinkat, AT_FDCWD, "/proc/self/exe", exe, sizeof exe - 1);
    if (m > 0) exe[m] = 0;
    const char* base = strrchr(exe, '/');
    snprintf(path, sizeof path, "%s/k-%d-%s.txt", d, (int)getpid(), base ? base + 1 : exe);
    out_fd = syscall(SYS_openat, AT_FDCWD, path, O_WRONLY | O_CREAT | O_APPEND | O_CLOEXEC, 0666);
    if (out_fd < 0) return;
    struct stat st;
    if (syscall(SYS_fstat, out_fd, &st) == 0) { out_ino = st.st_ino; out_dev = st.st_dev; }
    out_pid = getpid();
  }
  syscall(SYS_write, out_fd, line, k);
}

static int is_name(char c) {
  return (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') || (c >= '0' && c <= '9') || c == '_' || c == '.' ||
         c == '-' || c == ':' || c == '/' || c == '<' || c == '>';
}

// "KEY" : "VALUE" 와 "KEY": 를 뽑는다
static void scan_json(const char* dir, const char* b, size_t n) {
  static const char* keys[] = {"op", "cmd", "code", "event", "topic", "type", "sub", "subscribe", 0};
  for (size_t i = 0; i + 3 < n; i++) {
    if (b[i] != '"') continue;
    size_t j = i + 1;
    while (j < n && j - i < 64 && is_name(b[j])) j++;
    if (j >= n || b[j] != '"' || j == i + 1) continue;
    size_t ke = j;
    j++;
    while (j < n && (b[j] == ' ')) j++;
    if (j >= n || b[j] != ':') { i = ke; continue; }
    emit("key", dir, b + i + 1, ke - i - 1);
    j++;
    while (j < n && b[j] == ' ') j++;
    // 주제 목록: "topics"·"peer_topics"·"record_topics"·"provides": ["a", "b"] → json topic=a (주제는 이름 목록으로 오간다)
    static const char* lists[] = {"topics", "peer_topics", "record_topics", "provides", 0};
    if (j < n && b[j] == '[') {
      int is_list = 0;
      for (int q = 0; lists[q]; q++)
        if (strlen(lists[q]) == ke - i - 1 && memcmp(b + i + 1, lists[q], ke - i - 1) == 0) is_list = 1;
      for (size_t v = j + 1; is_list && v < n && b[v] != ']' && v - j < 2048; v++) {
        if (b[v] != '"') continue;
        size_t w = v + 1;
        while (w < n && w - v < 80 && is_name(b[w])) w++;
        if (w < n && b[w] == '"' && w > v + 1) {
          char kv[160];
          int m = snprintf(kv, sizeof kv, "topic=%.*s", (int)(w - v - 1), b + v + 1);
          emit("json", dir, kv, m);
        }
        v = w;
      }
    }
    // 스트림 묶음 {"topics": {"<주제>": {...}, …}} — 첫 깊이의 키가 주제
    if (j < n && b[j] == '{' && ke - i - 1 == 6 && memcmp(b + i + 1, "topics", 6) == 0) {
      int depth = 0;
      for (size_t v = j; v < n && v - j < 4096; v++) {
        if (b[v] == '{') depth++;
        else if (b[v] == '}') { if (--depth == 0) break; }
        else if (b[v] == '"' && depth == 1) {
          size_t w = v + 1;
          while (w < n && w - v < 80 && b[w] != '"') w++;
          size_t x = w + 1;
          while (x < n && b[x] == ' ') x++;
          if (w < n && x < n && b[x] == ':' && w > v + 1) {
            char kv[160];
            int m = snprintf(kv, sizeof kv, "topic=%.*s", (int)(w - v - 1), b + v + 1);
            emit("json", dir, kv, m);
          }
          v = w;  // 키·값 글자 안의 따옴표를 건너뜀(값 글자는 다음 바퀴에 같은 식으로 지남)
        }
      }
    }
    if (j < n && b[j] == '"') {
      size_t v = j + 1, w = v;
      while (w < n && w - v < 80 && is_name(b[w])) w++;
      if (w < n && b[w] == '"') {
        for (int q = 0; keys[q]; q++) {
          size_t kl = strlen(keys[q]);
          if (kl == ke - i - 1 && memcmp(b + i + 1, keys[q], kl) == 0) {
            char kv[160];
            int m = snprintf(kv, sizeof kv, "%s=%.*s", keys[q], (int)(w - v), b + v);
            emit("json", dir, kv, m);
          }
        }
      }
    }
    i = ke;
  }
}

static void scan(const char* dir, const void* buf, ssize_t n) {
  if (n <= 0 || busy) return;
  busy = 1;
  const char* b = buf;
  size_t m = n > 8192 ? 8192 : (size_t)n;
  static const char* meth[] = {"GET ", "POST ", "PUT ", "DELETE ", "PATCH ", "HEAD ", 0};
  for (int q = 0; meth[q]; q++) {
    size_t l = strlen(meth[q]);
    if (m > l && memcmp(b, meth[q], l) == 0) {
      size_t e = l;
      while (e < m && b[e] != ' ' && b[e] != '?' && b[e] != '\r') e++;
      emit("http", dir, b, e);
    }
  }
  scan_json(dir, b, m);
  // 지표 글(notify 소켓 "이름=값 이름=값"): 앞이 공백·줄 시작이고 값이 숫자인 짝의 이름
  for (size_t i = 0; i < m; i++) {
    if (i && b[i - 1] != ' ' && b[i - 1] != '\n') continue;
    size_t j = i;
    while (j < m && j - i < 80 && ((b[j] >= 'a' && b[j] <= 'z') || (b[j] >= '0' && b[j] <= '9') || b[j] == '_' || b[j] == '.')) j++;
    if (j > i && j + 1 < m && b[j] == '=' && ((b[j + 1] >= '0' && b[j + 1] <= '9') || b[j + 1] == '-')) emit("mkey", dir, b + i, j - i);
  }
  busy = 0;
}

static int is_sock(int fd) {
  struct stat st;
  return fstat(fd, &st) == 0 && S_ISSOCK(st.st_mode);
}

#define REAL(name, ret, ...) \
  static ret (*real_##name)(__VA_ARGS__); \
  if (!real_##name) real_##name = dlsym(RTLD_NEXT, #name);

char* getenv(const char* name) {
  static char* (*real)(const char*);
  if (!real) real = dlsym(RTLD_NEXT, "getenv");
  char* v = real(name);
  if (!busy && strncmp(name, "DWMAP_", 6) && strncmp(name, "LD_", 3)) {
    busy = 1;
    emit("env", v ? "get" : "get_unset", name, strlen(name));
    busy = 0;
  }
  return v;
}

ssize_t send(int fd, const void* b, size_t n, int f) {
  REAL(send, ssize_t, int, const void*, size_t, int)
  ssize_t r = real_send(fd, b, n, f);
  scan("send", b, r);
  return r;
}
ssize_t sendto(int fd, const void* b, size_t n, int f, const struct sockaddr* a, socklen_t l) {
  REAL(sendto, ssize_t, int, const void*, size_t, int, const struct sockaddr*, socklen_t)
  ssize_t r = real_sendto(fd, b, n, f, a, l);
  scan("send", b, r);
  return r;
}
ssize_t sendmsg(int fd, const struct msghdr* m, int f) {
  REAL(sendmsg, ssize_t, int, const struct msghdr*, int)
  ssize_t r = real_sendmsg(fd, m, f);
  if (r > 0 && m && m->msg_iovlen) scan("send", m->msg_iov[0].iov_base, m->msg_iov[0].iov_len);
  return r;
}
ssize_t write(int fd, const void* b, size_t n) {
  REAL(write, ssize_t, int, const void*, size_t)
  ssize_t r = real_write(fd, b, n);
  if (r > 0 && !busy && is_sock(fd)) scan("send", b, r);
  return r;
}
ssize_t recv(int fd, void* b, size_t n, int f) {
  REAL(recv, ssize_t, int, void*, size_t, int)
  ssize_t r = real_recv(fd, b, n, f);
  scan("recv", b, r);
  return r;
}
ssize_t recvfrom(int fd, void* b, size_t n, int f, struct sockaddr* a, socklen_t* l) {
  REAL(recvfrom, ssize_t, int, void*, size_t, int, struct sockaddr*, socklen_t*)
  ssize_t r = real_recvfrom(fd, b, n, f, a, l);
  scan("recv", b, r);
  return r;
}
ssize_t recvmsg(int fd, struct msghdr* m, int f) {
  REAL(recvmsg, ssize_t, int, struct msghdr*, int)
  ssize_t r = real_recvmsg(fd, m, f);
  if (r > 0 && m && m->msg_iovlen) scan("recv", m->msg_iov[0].iov_base, (size_t)r < m->msg_iov[0].iov_len ? (size_t)r : m->msg_iov[0].iov_len);
  return r;
}
ssize_t read(int fd, void* b, size_t n) {
  REAL(read, ssize_t, int, void*, size_t)
  ssize_t r = real_read(fd, b, n);
  if (r > 0 && !busy && is_sock(fd)) scan("recv", b, r);
  return r;
}

static void note_exec(const char* path) {
  if (!path || busy) return;
  busy = 1;
  const char* b = strrchr(path, '/');
  b = b ? b + 1 : path;
  emit("exec", "run", b, strlen(b));
  busy = 0;
}
// env·셸·python 으로 띄운 것은 다음 인자(스크립트·프로그램)도: env X=1 prog · bash x.sh · python3 x.py ·
// python3 -m unittest test_x(모듈과 그 뒤 시험 이름) — env 가 python3 을 execvp 로 띄워도 같은 규칙
static void note_args(const char* p, char* const a[]) {
  const char* b = strrchr(p, '/');
  b = b ? b + 1 : p;
  if (!(!strcmp(b, "env") || !strcmp(b, "bash") || !strcmp(b, "sh") || !strncmp(b, "python3", 7) || !strcmp(b, "timeout")))
    return;
  for (int i = 1; a[i]; i++) {
    if (!strcmp(a[i], "-c")) break;  // 글로 준 코드
    if (!strcmp(a[i], "-m") && a[i + 1]) {
      note_exec(a[i + 1]);
      if (!strcmp(a[i + 1], "unittest"))
        for (int j = i + 2; a[j]; j++)
          if (a[j][0] != '-') note_exec(a[j]);
      break;
    }
    if (a[i][0] == '-' || strchr(a[i], '=') || (i == 1 && !strcmp(b, "timeout"))) continue;
    note_exec(a[i]);
    break;
  }
}
int execve(const char* p, char* const a[], char* const e[]) {
  REAL(execve, int, const char*, char* const*, char* const*)
  note_exec(p);
  note_args(p, a);
  return real_execve(p, a, e);
}
int execv(const char* p, char* const a[]) {
  REAL(execv, int, const char*, char* const*)
  note_exec(p);
  note_args(p, a);
  return real_execv(p, a);
}
int execvp(const char* p, char* const a[]) {
  REAL(execvp, int, const char*, char* const*)
  note_exec(p);
  note_args(p, a);
  return real_execvp(p, a);
}

int kill(pid_t pid, int sig) {
  REAL(kill, int, pid_t, int)
  if (!busy && sig) {
    busy = 1;
    char s[16];
    int m = snprintf(s, sizeof s, "%d", sig);
    emit("kill", "give", s, m);
    busy = 0;
  }
  return real_kill(pid, sig);
}
// 처리기·무시(SIG_IGN)·기본으로 되돌림(SIG_DFL) 모두 그 신호를 코드가 정한 것 — signal(SIGPIPE, SIG_IGN) 도 통로
int sigaction(int sig, const struct sigaction* a, struct sigaction* o) {
  REAL(sigaction, int, int, const struct sigaction*, struct sigaction*)
  if (!busy && a) {
    busy = 1;
    char s[16];
    int m = snprintf(s, sizeof s, "%d", sig);
    emit("sig", "take", s, m);
    busy = 0;
  }
  return real_sigaction(sig, a, o);
}
sighandler_t signal(int sig, sighandler_t h) {  // glibc signal() 은 안에서 sigaction 을 PLT 로 안 부른다
  REAL(signal, sighandler_t, int, sighandler_t)
  if (!busy) {
    busy = 1;
    char s[16];
    int m = snprintf(s, sizeof s, "%d", sig);
    emit("sig", "take", s, m);
    busy = 0;
  }
  return real_signal(sig, h);
}
int signalfd(int fd, const sigset_t* mask, int flags) {
  REAL(signalfd, int, int, const sigset_t*, int)
  if (!busy) {
    busy = 1;
    for (int s = 1; s < 65; s++) {
      if (sigismember(mask, s) == 1) {
        char t[16];
        int m = snprintf(t, sizeof t, "%d", s);
        emit("sig", "take", t, m);
      }
    }
    busy = 0;
  }
  return real_signalfd(fd, mask, flags);
}

static void note_open(const char* path) {
  if (!path || busy || !path[0] || !strcmp(path, ".") || !strcmp(path, "..")) return;
  if (!strncmp(path, "/usr/", 5) || !strncmp(path, "/lib", 4) || !strncmp(path, "/proc/", 6) || !strncmp(path, "/sys/", 5) ||
      !strncmp(path, "/dev/", 5) || !strncmp(path, "/etc/", 5) || strstr(path, "__pycache__") || strstr(path, ".py"))
    return;
  char buf[512];
  size_t n = strlen(path);
  if (n >= sizeof buf) n = sizeof buf - 1;
  memcpy(buf, path, n);
  while (n > 0 && buf[n - 1] == '/') n--;  // "dir/" · "/" — 끝 / 는 이름이 아니다
  buf[n] = 0;
  if (!n || !strcmp(buf, ".")) return;
  busy = 1;
  const char* last = strrchr(buf, '/');
  const char* start = buf;
  if (last == buf) {
    start = buf + 1;  // "/x" — 한 마디(앞 글자를 읽지 않는다)
  } else if (last) {
    const char* p = last - 1;
    while (p > buf && *p != '/') p--;
    start = (*p == '/') ? p + 1 : p;
  }
  if (*start) emit("open", "file", start, strlen(start));
  busy = 0;
}
int open(const char* p, int f, ...) {
  REAL(open, int, const char*, int, ...)
  va_list ap; va_start(ap, f); mode_t m = va_arg(ap, int); va_end(ap);
  note_open(p);
  return real_open(p, f, m);
}
int open64(const char* p, int f, ...) {
  REAL(open64, int, const char*, int, ...)
  va_list ap; va_start(ap, f); mode_t m = va_arg(ap, int); va_end(ap);
  note_open(p);
  return real_open64(p, f, m);
}
int openat(int d, const char* p, int f, ...) {
  REAL(openat, int, int, const char*, int, ...)
  va_list ap; va_start(ap, f); mode_t m = va_arg(ap, int); va_end(ap);
  note_open(p);
  return real_openat(d, p, f, m);
}
FILE* fopen(const char* p, const char* m) {
  REAL(fopen, FILE*, const char*, const char*)
  note_open(p);
  return real_fopen(p, m);
}
FILE* fopen64(const char* p, const char* m) {  // libstdc++ ifstream·ofstream 은 fopen64 를 부른다
  REAL(fopen64, FILE*, const char*, const char*)
  note_open(p);
  return real_fopen64(p, m);
}
// 열지 않고 보거나 만드는 경로: 있나 보기(stat·access — 셸 [[ -e/-f/-r ]]·Python os.path.exists), 폴더 만들기,
// 이름 바꾸기·링크(쓰고 나서 rename, ln -sfn x.new && mv -T x.new x), 폴더 훑기
int stat(const char* p, struct stat* b) {
  REAL(stat, int, const char*, struct stat*)
  note_open(p);
  return real_stat(p, b);
}
int lstat(const char* p, struct stat* b) {
  REAL(lstat, int, const char*, struct stat*)
  note_open(p);
  return real_lstat(p, b);
}
int fstatat(int d, const char* p, struct stat* b, int f) {
  REAL(fstatat, int, int, const char*, struct stat*, int)
  if (*p) note_open(p);
  return real_fstatat(d, p, b, f);
}
int stat64(const char* p, struct stat64* b) {  // _FILE_OFFSET_BITS=64 로 빌드한 프로그램(Python 등)은 이 이름으로 부른다
  REAL(stat64, int, const char*, struct stat64*)
  note_open(p);
  return real_stat64(p, b);
}
int lstat64(const char* p, struct stat64* b) {
  REAL(lstat64, int, const char*, struct stat64*)
  note_open(p);
  return real_lstat64(p, b);
}
int fstatat64(int d, const char* p, struct stat64* b, int f) {
  REAL(fstatat64, int, int, const char*, struct stat64*, int)
  if (*p) note_open(p);
  return real_fstatat64(d, p, b, f);
}
int openat64(int d, const char* p, int f, ...) {
  REAL(openat64, int, int, const char*, int, ...)
  va_list ap; va_start(ap, f); mode_t m = va_arg(ap, int); va_end(ap);
  note_open(p);
  return real_openat64(d, p, f, m);
}
int access(const char* p, int m) {
  REAL(access, int, const char*, int)
  note_open(p);
  return real_access(p, m);
}
int faccessat(int d, const char* p, int m, int f) {
  REAL(faccessat, int, int, const char*, int, int)
  note_open(p);
  return real_faccessat(d, p, m, f);
}
int eaccess(const char* p, int m) {
  REAL(eaccess, int, const char*, int)
  note_open(p);
  return real_eaccess(p, m);
}
int mkdir(const char* p, mode_t m) {
  REAL(mkdir, int, const char*, mode_t)
  note_open(p);
  return real_mkdir(p, m);
}
int mkdirat(int d, const char* p, mode_t m) {
  REAL(mkdirat, int, int, const char*, mode_t)
  note_open(p);
  return real_mkdirat(d, p, m);
}
int rename(const char* a, const char* b) {
  REAL(rename, int, const char*, const char*)
  note_open(a); note_open(b);
  return real_rename(a, b);
}
int renameat(int da, const char* a, int db, const char* b) {
  REAL(renameat, int, int, const char*, int, const char*)
  note_open(a); note_open(b);
  return real_renameat(da, a, db, b);
}
int renameat2(int da, const char* a, int db, const char* b, unsigned int f) {
  REAL(renameat2, int, int, const char*, int, const char*, unsigned int)
  note_open(a); note_open(b);
  return real_renameat2(da, a, db, b, f);
}
int symlink(const char* t, const char* l) {
  REAL(symlink, int, const char*, const char*)
  note_open(l);
  return real_symlink(t, l);
}
int symlinkat(const char* t, int d, const char* l) {
  REAL(symlinkat, int, const char*, int, const char*)
  note_open(l);
  return real_symlinkat(t, d, l);
}
DIR* opendir(const char* p) {
  REAL(opendir, DIR*, const char*)
  note_open(p);
  return real_opendir(p);
}
int bind(int fd, const struct sockaddr* a, socklen_t l) {  // 소켓을 만드는 쪽(Manager notify.sock·게이트웨이 gateway.sock)
  REAL(bind, int, int, const struct sockaddr*, socklen_t)
  if (!busy && a && a->sa_family == AF_UNIX && ((const struct sockaddr_un*)a)->sun_path[0])
    note_open(((const struct sockaddr_un*)a)->sun_path);
  return real_bind(fd, a, l);
}
int memfd_create(const char* n, unsigned int f) {  // 데이터 버스(libframebus)는 memfd 로 공유 메모리를 만든다
  REAL(memfd_create, int, const char*, unsigned int)
  if (!busy && n) { busy = 1; emit("shm", "open", n, strlen(n)); busy = 0; }
  return real_memfd_create(n, f);
}
int shm_open(const char* n, int f, mode_t m) {
  REAL(shm_open, int, const char*, int, mode_t)
  if (!busy && n) { busy = 1; emit("shm", "open", n, strlen(n)); busy = 0; }
  return real_shm_open(n, f, m);
}
int connect(int fd, const struct sockaddr* a, socklen_t l) {
  REAL(connect, int, int, const struct sockaddr*, socklen_t)
  if (!busy && a && a->sa_family == AF_UNIX) note_open(((const struct sockaddr_un*)a)->sun_path);
  return real_connect(fd, a, l);
}
