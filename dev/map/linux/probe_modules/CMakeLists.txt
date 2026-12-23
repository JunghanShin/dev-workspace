# 줄 단위 실행 기록(dev/map, cov_probe.py) 탐침 워커: 틀의 모듈(source·processor·peer)과 영상 모듈(StreamsModule·TapModule)을
# 한 호스트에 싣는다 — 저장소에는 영상 모듈을 싣는 워커가 없어(new-worker --video 가 만드는 것) 설정 오류 갈래를 띄워 볼 곳이 없다.
#   cmake -S dev/map/linux/probe_modules -B <빌드> -DWORKER_WORKSPACE=ON && cmake --build <빌드>
cmake_minimum_required(VERSION 3.16)
project(dwmap_probe_modules LANGUAGES CXX)
set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(BUILD_TESTING OFF CACHE BOOL "" FORCE)
set(T ${CMAKE_CURRENT_SOURCE_DIR}/../../../../workers/_template/lib)
add_subdirectory(${T}/libworker libworker)
add_subdirectory(${T}/libframebus libframebus)
add_subdirectory(${T}/ports ports)
add_subdirectory(${T}/source source)
add_subdirectory(${T}/processor processor)
add_subdirectory(${T}/peer peer)
add_subdirectory(${T}/libvideo libvideo)
add_executable(probe-modules main.cpp)
target_link_libraries(probe-modules PRIVATE source processor peer video)
