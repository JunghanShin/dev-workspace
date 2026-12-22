#!/usr/bin/env python3
"""워크스페이스 연결 지도(읽기만 한다, 표준 라이브러리만). 자세한 뜻은 dev/map/README.md.

    python3 dev/map/ws_map.py scale [--detail]        규모: 모듈 × 언어 줄 수, 사본·서드파티·실행 파일은 칸을 따로
    python3 dev/map/ws_map.py modules [-v]            모듈 경계와 모듈 사이 선(include·import·CMake·스크립트 경로)
    python3 dev/map/ws_map.py channels [-v] [--only C] 통로 종류마다 주는 쪽·받는 쪽·짝 없는 이름·이름 모름(놓친 몫)
    python3 dev/map/ws_map.py calls [-v]              함수 연결도: 노드·선, 못 이은 부르기를 모양별 칸으로
    python3 dev/map/ws_map.py cross [-v]               통로 측정기 ↔ 넓은 git grep 교차 확인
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
    return 0


if __name__ == "__main__":
    sys.exit(main())
