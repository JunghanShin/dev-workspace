/* 실행 대조용 계측 고리(dev/map). -finstrument-functions 로 빌드한 실행 파일에 링크한다.
 * 함수에 들어갈 때마다 (불린 함수, 부른 자리)를 프로세스별 파일에 한 번씩 남긴다.
 *   DWMAP_TRACE=<폴더>  없으면 아무것도 안 함
 * 줄 모양: <불린 함수 오프셋 hex> <부른 자리 오프셋 hex> <불린 쪽 오브젝트> <부른 쪽 오브젝트>
 * 오프셋 = 주소 - 그 오브젝트 적재 주소(PIE 실행 파일은 addr2line 에 그대로 넣는다) */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <fcntl.h>
#include <pthread.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

#define NI __attribute__((no_instrument_function))
#define SLOTS (1u << 20)

static uintptr_t seen_a[SLOTS], seen_b[SLOTS];
static pthread_mutex_t mu = PTHREAD_MUTEX_INITIALIZER;
static int fd = -2;
static __thread int busy;
static char self_exe[256] = "?";  /* 실행 파일 절대 경로 — dladdr 는 실행 파일을 argv 그대로(./b/t) 돌려준다 */

NI static void open_out(void) {
    const char* d = getenv("DWMAP_TRACE");
    if (!d || !*d) { fd = -1; return; }
    char exe[256] = "?", path[512];
    ssize_t n = readlink("/proc/self/exe", exe, sizeof exe - 1);
    if (n > 0) exe[n] = 0;
    memcpy(self_exe, exe, sizeof self_exe);
    const char* b = strrchr(exe, '/');
    snprintf(path, sizeof path, "%s/c-%d-%s.txt", d, (int)getpid(), b ? b + 1 : exe);
    fd = open(path, O_WRONLY | O_CREAT | O_APPEND | O_CLOEXEC, 0644);
    /* 판이 지우는 실행 파일(임시 폴더 빌드, e2e 가 깔았다 지우는 /opt 제품 등)은 심볼화를 못 한다 → 경로마다 한 번
     * <기록>/objs/ 에 복사(trace_cmp.symbolize 가 씀). 남는 자리(/out 빌드 폴더·/src·/usr)만 빼고 다 */
    if (fd >= 0 && exe[0] == '/' && strncmp(exe, "/out/", 5) != 0 && strncmp(exe, "/src/", 5) != 0 &&
        strncmp(exe, "/usr/", 5) != 0) {
        char dst[700], tmp[720];
        int k = snprintf(dst, sizeof dst, "%s/objs/", d);
        mkdir(dst, 0777);
        for (const char* p = exe; *p && k < (int)sizeof dst - 1; ++p) dst[k++] = *p == '/' ? '_' : *p;
        dst[k] = 0;
        if (access(dst, F_OK) != 0) {
            snprintf(tmp, sizeof tmp, "%s.%d", dst, (int)getpid());
            int in = open(exe, O_RDONLY | O_CLOEXEC), out = open(tmp, O_WRONLY | O_CREAT | O_EXCL | O_CLOEXEC, 0644);
            if (in >= 0 && out >= 0) {
                char buf[65536];
                ssize_t r;
                while ((r = read(in, buf, sizeof buf)) > 0) (void)!write(out, buf, (size_t)r);
                rename(tmp, dst);
            } else if (out >= 0) unlink(tmp);
            if (in >= 0) close(in);
            if (out >= 0) close(out);
        }
    }
}

/* 오브젝트 이름 → 실제 경로. 실행 파일은 dladdr 가 argv 그대로(./b/t, 판이 나중에 지우는 심볼릭 링크 /out/ws/…/build/x)
 * 주므로 /proc/self/exe, 나머지는 realpath. 같은 이름 글자(dli_fname 포인터)는 스레드마다 조금 기억 */
static __thread const char* rp_in[8];
static __thread char rp_out[8][512];
static __thread unsigned rp_next;
NI static const char* real_obj(const char* f) {
    if (f[0] != '/') return self_exe;
    for (unsigned i = 0; i < 8; ++i)
        if (rp_in[i] == f) return rp_out[i];
    unsigned k = rp_next++ & 7;
    if (!realpath(f, rp_out[k])) snprintf(rp_out[k], sizeof rp_out[k], "%s", f);
    rp_in[k] = f;
    return rp_out[k];
}

NI void __cyg_profile_func_enter(void* fn, void* site) {
    if (busy) return;
    busy = 1;
    uintptr_t a = (uintptr_t)fn, b = (uintptr_t)site;
    unsigned h = (unsigned)((a * 0x9E3779B97F4A7C15ull) ^ (b * 0xC2B2AE3D27D4EB4Full)) & (SLOTS - 1);
    pthread_mutex_lock(&mu);
    if (fd == -2) open_out();
    int fresh = 0;
    if (fd >= 0) {
        for (unsigned i = 0; i < 64; ++i) {
            unsigned k = (h + i) & (SLOTS - 1);
            if (seen_a[k] == a && seen_b[k] == b) break;
            if (seen_a[k] == 0) { seen_a[k] = a; seen_b[k] = b; fresh = 1; break; }
        }
    }
    pthread_mutex_unlock(&mu);
    if (fresh) {
        Dl_info ia, ib;
        char line[1200];
        if (dladdr(fn, &ia) && dladdr(site, &ib)) {
            int n = snprintf(line, sizeof line, "%lx %lx %s %s\n", (unsigned long)(a - (uintptr_t)ia.dli_fbase),
                             (unsigned long)(b - (uintptr_t)ib.dli_fbase), real_obj(ia.dli_fname),
                             real_obj(ib.dli_fname));
            if (n > 0) (void)!write(fd, line, (size_t)n);
        }
    }
    busy = 0;
}

NI void __cyg_profile_func_exit(void* fn, void* site) { (void)fn; (void)site; }
