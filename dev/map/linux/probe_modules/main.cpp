// 줄 단위 실행 기록(dev/map) 탐침: 틀 모듈 + 영상 모듈을 한 호스트에(CMakeLists 머리 주석)
#include "peer/module.hpp"
#include "processor/module.hpp"
#include "source/module.hpp"
#include "video/module.hpp"
#include "video/tap.hpp"

int main(int argc, char** argv) {
    worker::Host host("probe-modules");
    auto& src = host.add<source::Module>();
    host.add<processor::Module>(src.port());
    host.add<peer::Module>();
    host.add<video::StreamsModule>();
    host.add<video::TapModule>();
    return host.run(argc, argv);
}
