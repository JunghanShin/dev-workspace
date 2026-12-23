/* 실행 대조(dev/map) 고장 넣기: 이름이 DWMAP_FAULT_THREAD 인 스레드의 poll() 을 처음 부른 뒤 DWMAP_FAULT_AFTER_MS(기본 500)
 * 지나면 -1·ENOMEM 으로. 스레드 예외 → WorkerThread::failed → 모듈 failed() → 호스트 exit 4 길(바깥에서는 못 만드는 실패)을
 * 지나게 하려는 것이다. 저장소 코드는 그대로, 판에서만 LD_PRELOAD 로:
 *   gcc -shared -fPIC -O1 -o fault_poll.so dev/map/trace/fault_poll.c -ldl -lpthread
 *   LD_PRELOAD=fault_poll.so DWMAP_FAULT_THREAD=source.pub <워커> --config …                                  */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <errno.h>
#include <poll.h>
#include <pthread.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

static long long now_ms(void) {
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return t.tv_sec * 1000LL + t.tv_nsec / 1000000;
}

int poll(struct pollfd* fds, nfds_t n, int timeout) {
    static int (*real)(struct pollfd*, nfds_t, int);
    static __thread long long first;
    if (!real) real = (int (*)(struct pollfd*, nfds_t, int))dlsym(RTLD_NEXT, "poll");
    const char* want = getenv("DWMAP_FAULT_THREAD");
    if (want && *want) {
        char name[32] = "";
        pthread_getname_np(pthread_self(), name, sizeof name);
        if (strcmp(name, want) == 0) {
            if (!first) first = now_ms();
            const char* a = getenv("DWMAP_FAULT_AFTER_MS");
            if (now_ms() - first >= (a ? atoll(a) : 500)) {
                errno = ENOMEM;
                return -1;
            }
        }
    }
    return real(fds, n, timeout);
}
