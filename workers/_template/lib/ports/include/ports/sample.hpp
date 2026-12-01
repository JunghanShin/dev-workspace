// 계약 꾸러미: 워커 안 모듈 사이 포트(아키텍처 기준 A4 — 인터페이스는 구현 모듈이 아니라 쓰는 쪽·별도 꾸러미가 가진다).
// 내주는 모듈(source)도 받는 모듈(processor)도 이 헤더만 안다. 그래서 source 폴더를 지우거나 다른 구현으로 바꿔도
// processor 는 그대로 빌드된다. 워커 간 연결은 포트가 아니라 통로(데이터 버스·스트림·명령 소켓, design.md 6.6.7).
#pragma once

#include <cstdint>
#include <functional>
#include <vector>

namespace ports {

struct Sample {
    uint64_t seq = 0;
    int64_t ts_ms = 0;                 // 단조 시계 ms
    const std::vector<float>* values;  // 콜백 안에서만 유효
};

class SamplePort {
public:
    virtual ~SamplePort() = default;
    // 표본이 생길 때마다 부른다(워커 루프 안, 짧게 끝낼 것)
    using Listener = std::function<void(const Sample&)>;
    virtual void subscribe(Listener fn) = 0;
};

}  // namespace ports
