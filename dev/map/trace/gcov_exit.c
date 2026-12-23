// 줄 단위 실행 기록(dev/map, cov_probe.py): _exit 으로 끝나는 프로그램(process-manager main.cpp:213 — 떼어 둔 스레드 때문에
// 소멸자를 일부러 안 돌린다)은 gcov 가 .gcda 를 못 쓴다(쓰기는 exit 의 atexit 처리기에서). 정적 링크된 libgcov 의 쓰기 함수는
// 밖으로 안 보여 부를 수 없으므로, LD_PRELOAD 로 그 프로세스(첫 프로세스만 — 자식의 exec 실패 _exit 127 은 그대로)의 _exit 를
// exit 로 바꾼다. 소멸자가 돌아 끝이 달라질 수 있어 줄 기록 판에서만 쓴다.
//   gcc -shared -fPIC -O1 -o gcov_exit.so gcov_exit.c -ldl     DWMAP_EXIT_PID=<그 프로세스 pid 를 몰라도 됨: 처음 불린 프로세스>
#define _GNU_SOURCE
#include <dlfcn.h>
#include <stdlib.h>
#include <unistd.h>

static pid_t first;

__attribute__((constructor)) static void init(void) { first = getpid(); }

void _exit(int rc) {
    if (getpid() == first) exit(rc);
    void (*real)(int) = (void (*)(int))dlsym(RTLD_NEXT, "_exit");
    real(rc);
    for (;;) {}
}
