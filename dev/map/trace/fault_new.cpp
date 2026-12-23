// 실행 대조(dev/map) 고장 넣기: 이름이 DWMAP_FAULT_NEW_THREAD 인 스레드에서, 그 스레드가 처음 보인 뒤 DWMAP_FAULT_NEW_AFTER_MS
// (기본 500) 가 지나면 operator new 가 std::bad_alloc 을 던진다(DWMAP_FAULT_NEW_COUNT 번, 기본 1). 스레드 몸이 던지는 곳이
// 없어(라이브러리의 메모리 부족만) 판에서 못 지나던 '그 스레드가 실패함' 갈래(모듈 failed() 가 이름·오류를 읽음)를 지나게 한다.
// DWMAP_FAULT_NEW_ARM=<파일> 이 있으면 그 파일이 있는 동안만 던진다(판이 요청 바로 앞에 만든다 — 시작 때의 할당은 두고).
// DWMAP_FAULT_NEW_SKIP=<n>: 조건이 맞은 뒤 할당 n 번은 그냥 두고 그다음에 던진다(요청 읽기를 지나 처리 안쪽에서 던지게).
// 저장소 코드는 그대로. C 의 malloc 은 건드리지 않는다(C++ 할당만 — 메모리 부족의 C++ 쪽 모양 그대로).
//   g++ -shared -fPIC -O1 -o fault_new.so dev/map/trace/fault_new.cpp -lpthread
//   LD_PRELOAD=fault_new.so DWMAP_FAULT_NEW_THREAD=replay.rec <워커> --config …
#include <pthread.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>

#include <atomic>
#include <cstdlib>
#include <new>

namespace {

std::atomic<int> left{-1};  // 아직 던질 횟수(-1 = 설정 안 읽음)
const char* want = nullptr;
const char* arm = nullptr;
long after_ns = 500L * 1000000;
std::atomic<long> skip{0};
thread_local int state = 0;  // 0 모름, 1 대상, 2 아님
thread_local long first_ns = 0;
thread_local unsigned calls = 0;
thread_local bool busy = false;

long now_ns() {
    timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return t.tv_sec * 1000000000L + t.tv_nsec;
}

void load() {
    int expect = -1;
    if (left.load() != -1) return;
    want = getenv("DWMAP_FAULT_NEW_THREAD");
    arm = getenv("DWMAP_FAULT_NEW_ARM");
    if (const char* a = getenv("DWMAP_FAULT_NEW_AFTER_MS")) after_ns = atol(a) * 1000000L;
    if (const char* k = getenv("DWMAP_FAULT_NEW_SKIP")) skip.store(atol(k));
    const char* c = getenv("DWMAP_FAULT_NEW_COUNT");
    left.compare_exchange_strong(expect, want && *want ? (c ? atoi(c) : 1) : 0);
}

bool should_fail() {
    if (busy) return false;
    load();
    if (left.load() <= 0) return false;
    // 스레드 이름은 만든 뒤에 붙으므로 가끔 다시 본다
    if (state != 1 && (state == 0 || (++calls & 255) == 0)) {
        char name[32] = {0};
        busy = true;
        pthread_getname_np(pthread_self(), name, sizeof name);
        busy = false;
        state = strcmp(name, want) == 0 ? 1 : 2;
        if (state == 1) first_ns = now_ns();
    }
    if (state != 1 || now_ns() - first_ns < after_ns) return false;
    if (arm && *arm) {
        busy = true;
        const bool off = access(arm, F_OK) != 0;
        busy = false;
        if (off) return false;
    }
    if (skip.load() > 0 && skip.fetch_sub(1) > 0) return false;
    int n = left.load();
    while (n > 0 && !left.compare_exchange_weak(n, n - 1)) {
    }
    return n > 0;
}

void* alloc(std::size_t n) {
    if (should_fail()) throw std::bad_alloc();
    for (;;) {
        if (void* p = std::malloc(n ? n : 1)) return p;
        if (std::new_handler h = std::get_new_handler()) h();
        else throw std::bad_alloc();
    }
}

}  // namespace

void* operator new(std::size_t n) { return alloc(n); }
void* operator new[](std::size_t n) { return alloc(n); }
void* operator new(std::size_t n, const std::nothrow_t&) noexcept {
    try {
        return alloc(n);
    } catch (...) {
        return nullptr;
    }
}
void* operator new[](std::size_t n, const std::nothrow_t&) noexcept {
    try {
        return alloc(n);
    } catch (...) {
        return nullptr;
    }
}
void operator delete(void* p) noexcept { std::free(p); }
void operator delete[](void* p) noexcept { std::free(p); }
void operator delete(void* p, std::size_t) noexcept { std::free(p); }
void operator delete[](void* p, std::size_t) noexcept { std::free(p); }
