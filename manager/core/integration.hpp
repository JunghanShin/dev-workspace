// 워커 등록 때 매니저 연동(design.md 4.2). 시스템 호출을 모른다.
//
// 워커 type 선언의 "integration" 블록을 등록할 때 한 번 읽어 검사하고, 매니저가 그대로 쓰는 모양으로 바꾼다.
// 매니저(fault·payload·record)는 워커가 아니라 이 결과(워커 상태 "integration", op get_integration)만 쓴다.
//
//   선언  {"payload": {"group"}, "faults": [fault 규칙, worker 칸 없이, do.target "self"만], "record": {"topics": [{"topic", "interval_ms"}]}}
//   결과  {"group": "<이름>"|null, "faults": [규칙: id "<type>.<id>", 조건마다 worker = 워커 id, target "self" → 워커 id],
//          "record": [{"match": "<워커 id>.<주제>", "interval_ms"}]}
//
// 무엇을 할지(귀환 등 다른 워커를 시키는 대응)는 운용 쪽(fault-manager 설정 policy·rules)이 정한다 — 워커 선언에는 자기 일만.
// 틀리면 error에 이유를 적고 null(그 워커만 연동에서 빠짐, 워커 기동은 막지 않음). fault 규칙의 나머지 칸은 fault-manager가 검사
#pragma once

#include <string>

#include "json_util.hpp"

namespace pm {

Json normalize_integration(const Json& decl, const std::string& type, const std::string& worker_id, std::string* error);

}  // namespace pm
