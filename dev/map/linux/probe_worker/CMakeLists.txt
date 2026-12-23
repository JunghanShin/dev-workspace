# 함수 실행 기록(dev/map) 탐침 워커: libworker 의 기본 구현(덮어쓰지 않은 Module::handle·reconfigure·metrics, 출력 단계의
# Stage::process·Output::metrics)과 ThreadWatch 를 받는 두 인자 생성자(Subscriber·CommandClient)를 지나게 한다.
# 저장소의 워커는 모두 이것들을 덮어쓰거나 세 인자 판을 써서 안 지난다. 단독 판(WORKER_WORKSPACE 끔)으로 빌드:
#   cmake -S dev/map/linux/probe_worker -B <빌드> -DCMAKE_BUILD_TYPE=Debug && cmake --build <빌드>
cmake_minimum_required(VERSION 3.16)
project(dwmap_probe_worker LANGUAGES CXX)
set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(BUILD_TESTING OFF CACHE BOOL "" FORCE)
add_subdirectory(${CMAKE_CURRENT_SOURCE_DIR}/../../../../workers/_template/lib/libworker libworker)
add_executable(probe-worker main.cpp)
target_link_libraries(probe-worker PRIVATE worker)
