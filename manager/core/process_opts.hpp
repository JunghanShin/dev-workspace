// 워커 type "process" 칸 → 띄우기 옵션(SpawnSpec)과 상태에 보일 값(design.md 6.6.9, 아키텍처 기준 C7·C8·R3).
//   {"nice": -20..19, "cpu": [번호...], "rt_time_ms": 0..60000, "memory_mb": 1.., "cpu_pct": 1..6400, "pids": 16..}
// 잘못된 값은 무시. 시스템 호출 없음(적용은 Spawner)
#pragma once

#include <string>

#include "json_util.hpp"
#include "ports.hpp"

namespace pm {

// spec 의 nice·cpus·rt_time_us·cgroup·상한을 채우고, 상태 process 칸(정한 것만, 없으면 null)을 돌려준다
Json spawn_options(const Json& type_decl, const std::string& worker_id, SpawnSpec& spec);

}  // namespace pm
