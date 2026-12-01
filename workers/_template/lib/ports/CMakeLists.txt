# 계약 꾸러미(헤더만): 워커 안 모듈 사이 포트. 내주는 쪽·받는 쪽이 모두 이것에 링크한다(기준 A4)
add_library(ports INTERFACE)
target_include_directories(ports INTERFACE include)
target_compile_features(ports INTERFACE cxx_std_17)
