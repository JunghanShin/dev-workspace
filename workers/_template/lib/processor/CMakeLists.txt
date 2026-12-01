# processor 모듈(예제: 워커 안 처리). 두 라이브러리:
#   processor_core : ① 유닛 Window(core/). libworker 의존 없음
#   processor      : ② 모듈. 계약 꾸러미의 포트(lib/ports, ports/sample.hpp)만 안다 — source 를 지워도 빌드된다(기준 A4)
# 워커 CMakeLists에서 lib/source 다음에 add_subdirectory(lib/processor)

add_library(processor_core STATIC core/src/window.cpp)
target_include_directories(processor_core PUBLIC core/include)
target_compile_features(processor_core PUBLIC cxx_std_17)
target_compile_options(processor_core PRIVATE -Wall -Wextra -Wpedantic)

add_library(processor STATIC src/module.cpp)
# 계약 꾸러미만 쓴다(source 모듈의 헤더·라이브러리를 모름)
target_include_directories(processor PUBLIC include)
target_link_libraries(processor PUBLIC processor_core worker ports)
target_compile_options(processor PRIVATE -Wall -Wextra -Wpedantic)

if(BUILD_TESTING)
    add_executable(test_processor test/test_processor.cpp)
    target_link_libraries(test_processor PRIVATE processor)
    add_test(NAME processor COMMAND test_processor)
endif()
