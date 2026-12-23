#!/usr/bin/env python3
"""워크스페이스 연결 지도(읽기만 한다, 표준 라이브러리만). 자세한 뜻은 dev/map/README.md.

    python3 dev/map/ws_map.py scale [--detail]        규모: 모듈 × 언어 줄 수, 사본·서드파티·실행 파일은 칸을 따로
    python3 dev/map/ws_map.py modules [-v]            모듈 경계와 모듈 사이 선(include·import·CMake·스크립트 경로)
    python3 dev/map/ws_map.py channels [-v] [--only C] 통로 종류마다 주는 쪽·받는 쪽·짝 없는 이름·이름 모름(놓친 몫)
    python3 dev/map/ws_map.py calls [-v]              함수 연결도: 노드·선, 못 이은 부르기를 모양별 칸으로
    python3 dev/map/ws_map.py cross [-v]               통로 측정기 ↔ 넓은 git grep 교차 확인
    python3 dev/map/ws_map.py graph [--callers X|--callees X|--path A B|--orphans|--trial|--html F|--observed-check]
                                                     통합 연결도(모든 파일·함수·통로 마디·관찰 선) — mapview.py
    python3 dev/map/ws_map.py chantrace <기록 폴더> [-v] 통로 실행 대조(chan_hook.so 기록 ↔ 정적 통로 이름) — chan_cmp.py
    python3 dev/map/ws_map.py jstrace <기록 JSON>... [-v]  화면 JS 실행 대조(trace/js_instr.js 계측 화면 기록) — js_trace.py
    python3 dev/map/ws_map.py pydef <결과 JSON> [-v]   두 번째 방법 대조(Python): jedi 정의로 가기 ↔ 정적 지도 — py_defcheck.py
    python3 dev/map/ws_map.py jsdef <결과 JSON> [-v]   두 번째 방법 대조(JS): TS 검사기 기호 풀기 ↔ 정적 지도 — js_defcheck.js·.py
    python3 dev/map/ws_map.py cgcheck <cg 폴더> [-v]   두 번째 방법 대조(C++): GCC 부르기 그래프 ↔ 정적 지도 — gcc_cg.py
    python3 dev/map/ws_map.py observed <기록 폴더>      관찰 선 장부(dev/map/observed.json) 다시 쓰기
    python3 dev/map/ws_map.py trace <기록 폴더>        실행 기록(dev/map/trace/)과 정적 지도 대조
    python3 dev/map/ws_map.py detach <모듈>           모듈 하나 떼기: 그 모듈에 닿는 선을 통로별로
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import inventory  # noqa: E402


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("scale")
    p.add_argument("--detail", action="store_true")
    p = sub.add_parser("modules")
    p.add_argument("-v", action="store_true")
    p = sub.add_parser("channels")
    p.add_argument("-v", action="store_true")
    p.add_argument("--only")
    p = sub.add_parser("calls")
    p.add_argument("-v", action="store_true")
    p.add_argument("--lang")
    p = sub.add_parser("trace")
    p.add_argument("dir")
    p.add_argument("-v", action="store_true")
    p = sub.add_parser("cross")
    p.add_argument("-v", action="store_true")
    p = sub.add_parser("detach")
    p.add_argument("module")
    p = sub.add_parser("graph")
    p.add_argument("--callers")
    p.add_argument("--callees")
    p.add_argument("--path", nargs=2)
    p.add_argument("--orphans", action="store_true")
    p.add_argument("--html")
    p.add_argument("--observed-check", action="store_true")
    p.add_argument("--trial", action="store_true")
    p.add_argument("-v", action="store_true")
    p = sub.add_parser("chantrace")
    p.add_argument("dir")
    p.add_argument("-v", action="store_true")
    p = sub.add_parser("jstrace")
    p.add_argument("record", nargs="+")  # 여러 판이면 판마다 열 보정표로 되돌려 합침(js_trace.merge)
    p.add_argument("-v", action="store_true")
    p = sub.add_parser("observed")
    p.add_argument("dir")
    p = sub.add_parser("pydef")
    p.add_argument("json")
    p.add_argument("--trace")
    p.add_argument("-v", action="store_true")
    p = sub.add_parser("jsdef")
    p.add_argument("json")
    p.add_argument("-v", action="store_true")
    p = sub.add_parser("contract")
    p.add_argument("-v", action="store_true")
    p = sub.add_parser("rules")
    p.add_argument("standard")
    p.add_argument("-v", action="store_true")
    p = sub.add_parser("shtrace")
    p.add_argument("dirs", nargs="+")
    p.add_argument("-v", action="store_true")
    p = sub.add_parser("cgcheck")
    p.add_argument("dir")
    p.add_argument("--write", action="store_true")
    p.add_argument("-v", action="store_true")
    a = ap.parse_args(argv)
    inv = inventory.Inventory()
    if a.cmd == "scale":
        print(inventory.scale(inv, a.detail))
    elif a.cmd == "modules":
        import modmap
        print(modmap.report(modmap.build(inv), a.v))
    elif a.cmd == "channels":
        import channels
        print(channels.report(channels.build(inv), a.v, a.only))
    elif a.cmd == "calls":
        import callgraph
        print(callgraph.report(callgraph.build(inv), a.v, a.lang))
    elif a.cmd == "trace":
        import trace_cmp
        trace_cmp.report(a.dir, a.v)
    elif a.cmd == "cross":
        import crosscheck
        print(crosscheck.report(a.v))
    elif a.cmd == "detach":
        import modmap
        import channels
        print(modmap.detach(inv, a.module, modmap.build(inv), channels.build(inv)))
    elif a.cmd == "graph":
        import mapview
        import observed
        U = mapview.load()
        if a.callers:
            print(mapview.neighbours(U, a.callers, "callers"))
        elif a.callees:
            print(mapview.neighbours(U, a.callees, "callees"))
        elif a.path:
            print(mapview.path(U, *a.path))
        elif a.trial:
            print(mapview.trial_report(U, a.v))
        elif a.orphans:
            print(mapview.orphan_report(U, a.v))
        elif a.html:
            print("노드 %d · 선 %d → %s" % (*mapview.write_html(U, a.html), a.html))
        elif a.observed_check:
            U0 = mapview.load(with_observed=False)
            r = observed.check(U0)
            print(f"관찰 장부 {r['rows']}: 끝 노드 사라짐(stale) {len(r['stale'])}, 정적이 이제 그음(now_static) {len(r['now_static'])}")
            for x in (r["stale"] + r["now_static"])[:20]:
                print("   ", x)
        else:
            print(mapview.summary(U))
    elif a.cmd == "chantrace":
        import chan_cmp
        print(chan_cmp.report(a.dir, a.v))
    elif a.cmd == "jstrace":
        import js_trace
        print(js_trace.report(a.record, a.v))
    elif a.cmd == "pydef":
        import py_defcheck
        print(py_defcheck.report(a.json, a.v, a.trace))
    elif a.cmd == "jsdef":
        import js_defcheck
        print(js_defcheck.report(a.json, a.v))
    elif a.cmd == "contract":
        import contract
        print(contract.report(a.v))
    elif a.cmd == "rules":
        import rules
        print(rules.report(a.standard, a.v))
    elif a.cmd == "shtrace":
        import sh_trace
        print(sh_trace.report(a.dirs, a.v))
    elif a.cmd == "cgcheck":
        import gcc_cg
        if a.write:
            n, alloc = gcc_cg.write_ledger(a.dir)
            print(f"컴파일러가 본 선 장부 {n}줄 → {gcc_cg.LEDGER} (전역 new/delete 짝 {alloc} 은 뺌)")
        else:
            print(gcc_cg.report(a.dir, a.v))
    elif a.cmd == "observed":
        import observed
        rows = observed.build(a.dir)
        observed.write(rows)
        print(f"관찰 장부 {len(rows)}줄 → {observed.LEDGER}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
