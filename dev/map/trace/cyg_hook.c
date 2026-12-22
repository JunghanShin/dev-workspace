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
#include <unistd.h>

#define NI __attribute__((no_instrument_function))
#define SLOTS (1u << 20)

static uintptr_t seen_a[SLOTS], seen_b[SLOTS];
static pthread_mutex_t mu = PTHREAD_MUTEX_INITIALIZER;
static int fd = -2;
static __thread int busy;

NI static void open_out(void) {
    const char* d = getenv("DWMAP_TRACE");
    if (!d || !*d) { fd = -1; return; }
    char exe[256] = "?", path[512];
    ssize_t n = readlink("/proc/self/exe", exe, sizeof exe - 1);
    if (n > 0) exe[n] = 0;
    const char* b = strrchr(exe, '/');
    snprintf(path, sizeof path, "%s/c-%d-%s.txt", d, (int)getpid(), b ? b + 1 : exe);
    fd = open(path, O_WRONLY | O_CREAT | O_APPEND | O_CLOEXEC, 0644);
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
                             (unsigned long)(b - (uintptr_t)ib.dli_fbase), ia.dli_fname, ib.dli_fname);
            if (n > 0) (void)!write(fd, line, (size_t)n);
        }
    }
    busy = 0;
}

NI void __cyg_profile_func_exit(void* fn, void* site) { (void)fn; (void)site; }
