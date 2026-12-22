#!/usr/bin/env python3
"""C++ 함수 연결도(정적): libclang 으로 빌드의 compile_commands.json 을 읽어 함수 정의와 부르기를 잇는다.

리눅스(빌드가 되는 곳)에서 돈다 — 맥은 리눅스 전용 API 때문에 해석이 깨진다.
    python3 dev/map/cpp_ast.py <빌드 폴더>... -o cpp_graph.json
필요: python3-clang-14(libclang). 출력 JSON 은 callgraph.py 가 읽는다.

노드 = 우리 코드(사본은 원본 경로로)에 몸이 있는 함수·메서드·생성자. 람다 몸 안의 부르기는 람다를 품은 함수의 것으로 센다.
선의 모양(shape):
  direct       이름으로 바로 부름(정의가 우리 코드)
  virtual      가상 메서드를 부름 — 대표 선언으로 잇고, 덮어쓴 메서드들로도 펼친다(virtual_fan)
  ext          표준 라이브러리·OS·서드파티 함수(밖) — 놓친 몫 아님, 셈만
못 이은 모양(miss):
  callable     std::function·함수 포인터·람다를 담은 변수·멤버·매개변수를 부름(대상이 실행 때 정해짐)
  dependent    템플릿 안의 의존 이름(인스턴스마다 다름)
  unknown      그 밖(참조를 못 얻음)
  nodef        우리 코드에 선언만 있고 몸을 못 찾음(헤더만 본 TU 등)
"""
import argparse
import collections
import json
import os
import shlex
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import inventory  # noqa: E402

import clang.cindex as ci  # noqa: E402

ci.Config.set_library_file(os.environ.get("LIBCLANG", "/usr/lib/llvm-14/lib/libclang.so.1"))
K = ci.CursorKind
FUNC_KINDS = {K.FUNCTION_DECL, K.CXX_METHOD, K.CONSTRUCTOR, K.DESTRUCTOR, K.FUNCTION_TEMPLATE, K.CONVERSION_FUNCTION}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("builds", nargs="+")
    ap.add_argument("-o", required=True)
    ap.add_argument("--root", default=inventory.ROOT)
    a = ap.parse_args()
    root = os.path.realpath(a.root)
    inv = inventory.Inventory(root)

    def rel(path):
        if not path:
            return None
        p = os.path.realpath(path)
        if not p.startswith(root + "/"):
            return None
        r = p[len(root) + 1:]
        f = inv.files.get(r)
        if f is None or f.kind in ("third_party", "bin"):
            return None
        return f.canon

    # TU: 원본 경로가 같은 것은 한 번만(사본 TU 는 원본 TU 와 같은 내용). 시험 TU 도 넣는다(시험이 부르는 선)
    tus = {}
    for b in a.builds:
        for e in json.load(open(os.path.join(b, "compile_commands.json"))):
            src = os.path.join(e["directory"], e["file"])
            r = rel(src)
            if r is None:
                continue
            args = e.get("arguments") or shlex.split(e["command"])
            args = [x for x in args[1:] if x not in ("-c",)]
            out = []
            skip = False
            for x in args:
                if skip:
                    skip = False
                    continue
                if x == "-o":
                    skip = True
                    continue
                if os.path.realpath(os.path.join(e["directory"], x)) == os.path.realpath(src):
                    continue
                out.append(x)
            if not any(x.startswith("-std=") for x in out):
                out.append("-std=c++17")  # cxx_std_17 을 GCC 기본(gnu++17)이 채우면 CMake 가 -std 를 안 넘김 — clang 기본은 C++14
            key = (r, "WORKER_WORKSPACE" in " ".join(out) and "-DWORKER_WORKSPACE=0" not in out)
            tus.setdefault(r, (src, e["directory"], out))

    index = ci.Index.create()
    nodes = {}
    edges = collections.Counter()
    shapes = collections.Counter()
    misses = []
    overrides = collections.defaultdict(set)  # 대표 선언 usr → 덮어쓴 정의 usr
    methods = collections.defaultdict(set)   # (클래스, 이름, 형) → 메서드 usr
    method_key = {}
    derived = collections.defaultdict(set)   # 클래스 usr → 바로 아래 클래스들
    defs_by_usr = collections.defaultdict(set)
    walked = set()
    raw_edges = collections.Counter()  # (owner id, 대상 usr, 정의 파일|None, kind)
    decl_of = {}  # 선언 usr → 우리 파일 위치(몸 없는 것 포함)
    diag_errors = collections.Counter()

    def node_of(c):
        loc = c.extent.start
        r = rel(loc.file.name if loc.file else None)
        if r is None:
            return None
        usr = c.get_usr() + "@" + r
        defs_by_usr[c.get_usr()].add(r)
        if usr not in nodes:
            parent = c.semantic_parent
            qual = c.spelling
            while parent is not None and parent.kind in (K.NAMESPACE, K.CLASS_DECL, K.STRUCT_DECL, K.CLASS_TEMPLATE):
                if parent.spelling:
                    qual = parent.spelling + "::" + qual
                parent = parent.semantic_parent
            nodes[usr] = {"usr": usr, "name": qual, "mangled": c.mangled_name or "", "file": r,
                          "line": loc.line, "name_line": c.location.line, "end": c.extent.end.line, "module": inventory.module_of(r),
                          "kind": c.kind.name, "virtual": bool(c.kind == K.CXX_METHOD and c.is_virtual_method())}
        return usr

    def callee_shape(call):
        ref = call.referenced
        if ref is None:
            kids = list(call.get_children())
            first = kids[0] if kids else None
            if first is not None and first.kind in (K.UNEXPOSED_EXPR, K.OVERLOADED_DECL_REF, K.MEMBER_REF_EXPR, K.DECL_REF_EXPR):
                t = first.type.spelling if first.type else ""
                if "dependent" in t or first.kind == K.OVERLOADED_DECL_REF or t == "":
                    return "dependent", None
            return "unknown", None
        if ref.kind in FUNC_KINDS:
            if ref.spelling == "operator()" and ref.semantic_parent is not None and ref.semantic_parent.spelling == "":
                return "callable", ref  # 람다 객체를 부름
            return "func", ref
        if ref.kind in (K.VAR_DECL, K.FIELD_DECL, K.PARM_DECL):
            return "callable", ref
        return "unknown", ref

    def callee_refs(c, out):
        if c.kind in (K.DECL_REF_EXPR, K.MEMBER_REF_EXPR):
            out.add(c.hash)
        for x in c.get_children():
            callee_refs(x, out)

    skip = set()  # 부르기의 머리(callee) 자리 — 함수 값 참조(ref)로 세지 않는다

    def walk_body(c, owner):
        for ch in c.get_children():
            if ch.kind in (K.DECL_REF_EXPR, K.MEMBER_REF_EXPR) and ch.hash not in skip:
                ref = ch.referenced
                if ref is not None and ref.kind in FUNC_KINDS and not ref.spelling.startswith("operator"):
                    defn = ref.get_definition() or ref
                    r = rel(defn.location.file.name if defn.location.file else None)
                    if r is not None:  # 함수를 값으로 넘김(signal(SIGTERM, on_term)·&C::m·std::thread(f))
                        tgt = defn.get_usr()
                        decl_of.setdefault(tgt, (r, defn.location.line, ref.spelling))
                        raw_edges[(owner, tgt, r if defn.is_definition() else None, "ref")] += 1
                        shapes["ref"] += 1
            if ch.kind == K.CALL_EXPR:
                kids = list(ch.get_children())
                if kids:
                    callee_refs(kids[0], skip)
                shape, ref = callee_shape(ch)
                if shape == "func":
                    defn = ref.get_definition() or ref
                    loc = defn.location
                    r = rel(loc.file.name if loc.file else None)
                    if r is None:
                        shapes["ext"] += 1
                    else:
                        tgt = defn.get_usr()
                        decl_of.setdefault(tgt, (r, loc.line, ref.spelling))
                        virt = ref.kind == K.CXX_METHOD and ref.is_virtual_method()
                        kind = "virtual" if virt else "direct"
                        raw_edges[(owner, tgt, r if defn.is_definition() else None, kind)] += 1
                        shapes[kind] += 1
                elif shape in ("callable", "dependent", "unknown"):
                    if shape == "callable" and ref is not None and ref.kind in FUNC_KINDS:
                        shapes["lambda"] += 1  # 람다 몸은 품은 함수에 넣어 셌으므로 선을 만들지 않음
                    else:
                        shapes[shape] += 1
                        loc = ch.location
                        misses.append({"shape": shape, "file": rel(loc.file.name if loc.file else None),
                                       "line": loc.line, "owner": owner, "what": (ch.spelling or "")[:60],
                                       "ref": (ref.spelling if ref is not None else "")})
            walk_body(ch, owner)

    def visit(c):
        for ch in c.get_children():
            loc = ch.location
            if loc.file is None or rel(loc.file.name) is None:
                if ch.kind in (K.NAMESPACE, K.CLASS_DECL, K.STRUCT_DECL, K.LINKAGE_SPEC):
                    visit(ch)  # 우리 네임스페이스가 밖 헤더에서 열린 경우 대비(드묾)
                continue
            if ch.kind in FUNC_KINDS:
                if ch.kind == K.CXX_METHOD and ch.is_virtual_method():
                    par = ch.semantic_parent
                    if par is not None:
                        methods[(par.get_usr(), ch.spelling, ch.type.get_canonical().spelling)].add(ch.get_usr())
                        method_key[ch.get_usr()] = (par.get_usr(), ch.spelling, ch.type.get_canonical().spelling)
                if ch.is_definition():
                    owner = node_of(ch)
                    if owner and owner not in walked:  # 헤더 몸은 여러 TU 에서 보이므로 한 번만 걷는다
                        walked.add(owner)
                        walk_body(ch, owner)
                else:
                    r = rel(loc.file.name)
                    decl_of.setdefault(ch.get_usr(), (r, loc.line, ch.spelling))
            elif ch.kind in (K.NAMESPACE, K.CLASS_DECL, K.STRUCT_DECL, K.CLASS_TEMPLATE, K.LINKAGE_SPEC,
                             K.UNEXPOSED_DECL):
                if ch.kind in (K.CLASS_DECL, K.STRUCT_DECL, K.CLASS_TEMPLATE):
                    for b in ch.get_children():
                        if b.kind == K.CXX_BASE_SPECIFIER and b.referenced is not None:
                            derived[b.referenced.get_usr()].add(ch.get_usr())
                visit(ch)

    for n, (r, (src, d, args)) in enumerate(sorted(tus.items())):
        os.chdir(d)
        tu = index.parse(src, args=args, options=ci.TranslationUnit.PARSE_SKIP_FUNCTION_BODIES * 0)
        for dg in tu.diagnostics:
            if dg.severity >= ci.Diagnostic.Error:
                diag_errors[r] += 1
                print(f"  error {r}: {dg.spelling} @ {dg.location.file}:{dg.location.line}", file=sys.stderr)
        visit(tu.cursor)
        print(f"[{n + 1}/{len(tus)}] {r} nodes={len(nodes)}", file=sys.stderr)

    import modmap  # noqa: E402
    by_loc = {}
    for nid, nd in nodes.items():
        by_loc.setdefault((nd["file"], nd["line"]), nid)
        by_loc.setdefault((nd["file"], nd.get("name_line", nd["line"])), nid)

    def implicit_name(usr, spelling):
        # 구조체 이름과 같은 생성자(struct X{...} 의 암묵 생성자): USR 이 ...@S@X@F@X# 꼴
        return ("@S@" + spelling + "@F@" + spelling + "#") in usr
    ambiguous = 0
    for (owner, tgt, deff, kind), n in raw_edges.items():
        files = defs_by_usr.get(tgt, set())
        if deff and deff in files:
            dst = tgt + "@" + deff
        elif len(files) == 1:
            dst = tgt + "@" + next(iter(files))
        elif files:
            proj = modmap.project_of(nodes[owner]["file"])
            same = [f for f in files if modmap.project_of(f) == proj]
            if len(same) == 1:
                dst = tgt + "@" + same[0]
            else:
                ambiguous += 1
                misses.append({"shape": "ambiguous", "file": nodes[owner]["file"], "line": nodes[owner]["line"],
                               "owner": owner, "what": tgt, "ref": ",".join(sorted(files))})
                continue
        else:
            dec = decl_of.get(tgt)
            hit = by_loc.get((dec[0], dec[1])) if dec else None
            if hit:
                dst = hit  # 템플릿 인스턴스 멤버 → 헤더의 템플릿 정의(같은 자리)
                shapes["template_inst"] += n
            elif dec and (dec[2].startswith("operator=") or dec[2].startswith("~") or implicit_name(tgt, dec[2])):
                shapes["implicit"] += n  # 컴파일러가 만든 생성자·대입·소멸자(몸 없음) — 놓친 몫 아님
                continue
            else:
                dst = tgt  # 몸 없음(nodef)
        edges[(owner, dst, kind)] += n
    # 가상 펼침: 대표 선언 → 덮어쓴 정의들(여러 단)
    def fan(usr):
        out = set()
        k = method_key.get(usr)
        if not k:
            return out
        cls, name, typ = k
        stack, seen = [cls], {cls}
        while stack:
            c = stack.pop()
            for d in derived.get(c, ()):
                if d not in seen:
                    seen.add(d)
                    stack.append(d)
                    out |= methods.get((d, name, typ), set())
        return out
    out_edges = []
    for (s, t, kind), n in edges.items():
        out_edges.append({"src": s, "dst": t, "kind": kind, "n": n})
        if kind == "virtual":
            base = t[:-(len(nodes[t]["file"]) + 1)] if t in nodes and t.endswith("@" + nodes[t]["file"]) else t
            for o in fan(base):  # 노드 id 는 USR@정의파일, 끝을 못 찾은 대상은 USR 그대로
                for f in defs_by_usr.get(o, ()):
                    out_edges.append({"src": s, "dst": o + "@" + f, "kind": "virtual_fan", "n": n})
    nodef = sorted({t for (s, t, k) in edges if t not in nodes})
    if ambiguous:
        print(f"ambiguous {ambiguous}", file=sys.stderr)
    json.dump({"nodes": list(nodes.values()), "edges": out_edges, "shapes": shapes, "misses": misses,
               "nodef": [{"usr": u, "decl": decl_of.get(u)} for u in nodef],
               "tus": sorted(tus), "diag_errors": diag_errors}, open(a.o, "w"), ensure_ascii=False)
    print(f"nodes {len(nodes)} edges {len(out_edges)} shapes {dict(shapes)} nodef {len(nodef)} tu_errors {sum(diag_errors.values())}",
          file=sys.stderr)


if __name__ == "__main__":
    main()
