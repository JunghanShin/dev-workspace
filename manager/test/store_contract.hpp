// pm::Store 포트 계약 시험 하나를 실제(pm.store 스레드, test_threads)와 가짜(FakeStore, test_core)에 똑같이 돌린다
// (아키텍처 기준 A18: 가짜가 실제와 다르게 굴면 core 시험이 거짓으로 통과한다).
//
//   store_contract(store, pump, dir, check)   pump(): 낸 요청의 done 이 다 불릴 때까지 돌린다(가짜는 flush, 실제는 poll 루프)
//                                            check(조건, 설명): 쓰는 쪽 시험 틀의 확인
#pragma once

#include <sys/stat.h>

#include <fstream>
#include <functional>
#include <sstream>
#include <string>
#include <vector>

#include "ports.hpp"

namespace store_contract_detail {
inline std::string slurp(const std::string& p) {
    std::ifstream f(p);
    std::stringstream ss;
    ss << f.rdbuf();
    return ss.str();
}
inline bool exists(const std::string& p) {
    struct stat st {};
    return ::stat(p.c_str(), &st) == 0;
}
inline pm::FileOp write(const std::string& path, const std::string& text) {
    pm::FileOp op;
    op.path = path;
    op.text = text;
    return op;
}
}  // namespace store_contract_detail

#define SC_CHECK(c) check((c), #c)
inline void store_contract(pm::Store& store, const std::function<void()>& pump, const std::string& dir,
                           const std::function<void(bool, const char*)>& check) {
    using namespace store_contract_detail;
    std::vector<std::pair<int, bool>> done;
    std::vector<std::string> errs;
    auto record = [&](int n) {
        return [&done, &errs, n](bool ok, const std::string& err) {
            done.emplace_back(n, ok);
            errs.push_back(err);
        };
    };
    // 1) 한 요청의 op 는 차례로: 쓰고 → 이름 바꾸기(없는 하위 폴더는 만든다)
    pm::FileOp ren;
    ren.kind = pm::FileOp::Kind::Rename;
    ren.path = dir + "/a/one.json";
    ren.to = dir + "/a/two.json";
    store.submit({write(dir + "/a/one.json", "{\"v\": 1}\n"), ren}, record(1));
    // 2) 앞 op 가 실패하면 멈춘다(뒤 op 는 하지 않음), done(false, 이유)
    pm::FileOp bad_ren = ren;
    bad_ren.path = dir + "/a/none.json";
    bad_ren.to = dir + "/a/x.json";
    store.submit({bad_ren, write(dir + "/a/after.json", "x")}, record(2));
    // 3) 지우기: 없는데 missing_ok 면 성공, 아니면 실패
    pm::FileOp rm;
    rm.kind = pm::FileOp::Kind::Remove;
    rm.path = dir + "/a/gone.json";
    rm.missing_ok = true;
    store.submit({rm}, record(3));
    rm.missing_ok = false;
    store.submit({rm}, record(4));
    // 4) ignore_error 면 실패해도 다음 op 를 한다
    pm::FileOp soft = bad_ren;
    soft.ignore_error = true;
    store.submit({soft, write(dir + "/a/soft.json", "s")}, record(5));
    pump();
    SC_CHECK(done.size() == 5);
    if (done.size() != 5) return;
    // done 은 낸 순서대로
    for (size_t i = 0; i < done.size(); ++i) SC_CHECK(done[i].first == static_cast<int>(i) + 1);
    SC_CHECK(done[0].second && slurp(dir + "/a/two.json") == "{\"v\": 1}\n" && !exists(dir + "/a/one.json"));
    SC_CHECK(!done[1].second && !errs[1].empty() && !exists(dir + "/a/after.json"));
    SC_CHECK(done[2].second);
    SC_CHECK(!done[3].second && !errs[3].empty());
    SC_CHECK(done[4].second && slurp(dir + "/a/soft.json") == "s");
    // 임시 파일이 남지 않는다
    SC_CHECK(!exists(dir + "/a/two.json.tmp") && !exists(dir + "/a/soft.json.tmp"));
}
#undef SC_CHECK
