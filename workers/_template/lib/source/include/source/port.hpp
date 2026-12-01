// source 가 내주는 포트 — 정의는 계약 꾸러미(lib/ports/include/ports/sample.hpp)에 있다(기준 A4). 옛 이름 별칭
#pragma once

#include "ports/sample.hpp"

namespace source {
using Sample = ports::Sample;
using SourcePort = ports::SamplePort;
}  // namespace source
