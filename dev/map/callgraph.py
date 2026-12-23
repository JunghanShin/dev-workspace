"""함수 연결도: C++(cpp_ast.py 가 리눅스에서 뽑은 JSON) + Python(pygraph.py, ast) + JS(js_ast.js 가 리눅스에서 뽑은 JSON, acorn).

노드 = 함수·메서드·안쪽 함수(파이썬·JS 는 모듈 맨 위 코드도 '<module>' 노드). 선 = 부르기.
파일·셸·통로 마디까지 넣은 통합 연결도는 unified.py, 조회·HTML 은 mapview.py.
못 이은 자리는 모양별 칸으로 센다(칸 뜻은 SHAPES). 밖(표준 라이브러리·DOM·서드파티)은 놓친 몫이 아니라 따로 센다.

C++ JSON 은 DWMAP_CPP_GRAPH(없으면 docs/audit/cpp_graph.json), JS 는 DWMAP_JS_GRAPH(없으면 docs/audit/js_graph.json).
없으면 그 언어는 '못 잼'으로 적는다.
"""
import collections
import json
import os

import inventory

SHAPES = {
    "cpp.callable": "C++ std::function·함수 포인터·람다 변수·매개변수를 부름(대상이 실행 때 정해짐)",
    "cpp.dependent": "C++ 템플릿 의존 이름",
    "cpp.unknown": "C++ 참조를 못 얻은 부르기",
    "cpp.nodef": "C++ 우리 선언인데 몸(정의)을 못 찾음 — 부르는 선은 있으나 끝 노드가 없다",
    "py.attr_unknown": "Python 형 모르는 값의 메서드(변수.메서드)",
    "py.attr_one_candidate": "Python 형 모르는 값의 메서드인데 저장소에 그 이름 메서드가 하나뿐(이름만으로 잇지 않음 — 틀린 선이 나와서)",
    "py.attr_builtin_like": "Python 형 모르는 값의 흔한 내장 메서드 이름(get·append·group·read…) — 밖일 공산이 크나 확인 못 함",
    "py.self_missing": "Python self.x() 인데 그 클래스·저장소 안 부모에 x 없음(동적 붙임 등)",
    "py.name_unknown": "Python 이름을 못 찾음",
    "py.param_call": "Python 매개변수로 받은 함수(콜백)를 부름",
    "py.value_call": "Python 값 부르기(딕셔너리[키](), 속성에 담은 함수, 부르기 결과)",
    "py.code_in_string": "Python 문자열 안 코드(시험이 띄우는 작은 스크립트 — 실행 때만 보임)",
    "js.member_unknown": "JS 형 모르는 값의 메서드",
    "js.member_one_candidate": "JS 형 모르는 값의 메서드인데 객체에 꽂은 그 이름 메서드가 하나뿐(이름만으로 잇지 않음)",
    "js.builtin_like": "JS 형 모르는 값의 흔한 DOM·배열·문자열 메서드 이름 — 밖일 공산이 크나 확인 못 함",
    "js.param_call": "JS 매개변수로 받은 함수(콜백)를 부름",
    "js.name_unknown": "JS 이름을 못 찾음",
    "js.value_call": "JS 값 부르기",
    "js.dynamic_import": "JS 동적 import 후보 파일을 못 정함",
}


class Graph:
    def __init__(self):
        self.nodes = {}  # id → {name, file, line, end, module, lang}
        self.edges = collections.Counter()  # (src, dst, kind)
        self.sites = collections.defaultdict(set)  # (src, dst, kind) → {(파일, 시작 줄, 끝 줄)} 부르는 식의 자리
        self.miss = collections.defaultdict(list)  # shape → [(file, line, what)]
        self.ext = collections.Counter()  # lang → 밖 부르기 수
        self.notes = []

    def node(self, nid, **kw):
        self.nodes.setdefault(nid, kw)
        return nid


# ---------------------------------------------------------------- C++

def nodef_kind(f, line, name):
    """몸 못 찾은 선언이 왜 몸이 없는가(선언 줄을 읽어): 순수 가상(= 0) / 물려받은 생성자(using B::B — 컴파일러가 만든다) /
    람다 → 함수 포인터 바꿈(컴파일러가 만든다) / 람다 몸(이름 없음 — 품은 함수에 넣어 센다) / unknown(몸이 있어야 하는데 없음)"""
    text = ""
    if f:
        try:
            with open(os.path.join(inventory.ROOT, f), errors="replace") as fh:
                text = fh.read().split("\n")[line - 1] if line else ""
        except (OSError, IndexError):
            text = ""
    if "= 0" in text:
        return "pure_virtual"
    if "using " in text and name and name in text:
        return "inherited_ctor"
    if name.startswith("operator ") and "(*)" in name:
        return "lambda_to_fnptr"
    if name == "" and "[" in text:
        return "lambda_body"
    return "unknown"


def load_cpp(g, path):
    if not path or not os.path.exists(path):
        g.notes.append(f"C++: {path} 없음 — 리눅스에서 dev/map/cpp_ast.py 를 먼저 돌린다")
        return None
    with open(path) as fh:
        d = json.load(fh)
    for n in d["nodes"]:
        g.node("c:" + n["usr"], name=n["name"], file=n["file"], line=n["line"], end=n["end"], module=n["module"],
               lang="cpp", mangled=n["mangled"], kind=n["kind"], virtual=n.get("virtual", False))
    for e in d["edges"]:
        g.edges[("c:" + e["src"], "c:" + e["dst"], e["kind"])] += e["n"]
        for x in e.get("at", ()):
            f, _, ab = x.rpartition(":")
            a, _, b = ab.partition("-")
            g.sites[("c:" + e["src"], "c:" + e["dst"], e["kind"])].add((f, int(a), int(b or a)))
    known = {n["usr"] for n in d["nodes"]}
    # 컴파일러가 본 선(gcc_cg.py 장부): libclang 해석이 놓친 부르기 — make_unique 안 생성자·unique_ptr::reset 의 소멸자·
    # 생성자가 던질 때의 멤버 정리·기본 인자. 종류는 끝 노드로(소멸자면 implicit_dtor, 아니면 direct), 출처는 g.cc_pairs
    g.cc_pairs, g.cc_stale = set(), 0
    ccf = os.path.join(os.path.dirname(os.path.abspath(__file__)), "cc_edges.json")
    if os.path.exists(ccf) and os.path.abspath(path) == os.path.join(inventory.ROOT, "docs/audit/cpp_graph.json"):
        have = {(a, b) for (a, b, _) in g.edges}
        with open(ccf) as fh:
            cc_rows = json.load(fh)["edges"]
        for e in cc_rows:
            a, b = "c:" + e["src"], "c:" + e["dst"]
            if e["src"] not in known or e["dst"] not in known or (a, b) in have:
                g.cc_stale += 1  # 지도가 바뀌어 이제 정적이 긋거나 끝 노드가 사라짐 — cgcheck 가 알려 준다
                continue
            kind = "closure_call" if e.get("via") in ("closure", "local") else \
                "implicit_dtor" if g.nodes[b].get("kind") == "DESTRUCTOR" else "direct"
            g.edges[(a, b, kind)] += 1
            g.cc_pairs.add((a, b))
            for x in e.get("at", ()):
                f, _, ln = x.rpartition(":")
                g.sites[(a, b, kind)].add((f, int(ln), int(ln)))
    for m in d["misses"]:
        if m["shape"] == "ambiguous" and m.get("owner"):
            outs = [m["what"] + "@" + f for f in m["ref"].split(",") if m["what"] + "@" + f in known]
            if outs:  # 빌드 갈래(예: libworker workspace.cpp ↔ standalone.cpp)마다 정의가 하나씩 — 둘 다 잇는다
                for o in outs:
                    g.edges[("c:" + m["owner"], "c:" + o, "variant")] += 1
                    for x in m.get("at", ()):
                        f, _, ab = x.rpartition(":")
                        a, _, b = ab.partition("-")
                        g.sites[("c:" + m["owner"], "c:" + o, "variant")].add((f, int(a), int(b or a)))
                g.variant_sites = getattr(g, "variant_sites", 0) + 1
                continue
        g.miss["cpp." + m["shape"]].append((m["file"], m["line"], m["ref"] or m["what"]))
    g.cpp_nodef_kinds = collections.Counter()
    for u in d["nodef"]:
        dec = u.get("decl") or [None, 0, u["usr"]]
        g.miss["cpp.nodef"].append((dec[0], dec[1], dec[2]))
        g.cpp_nodef_kinds[nodef_kind(dec[0], dec[1], dec[2])] += 1
    g.ext["cpp"] += d["shapes"].get("ext", 0)
    g.cpp_shapes = d["shapes"]
    g.cpp_tus = len(d["tus"])
    g.cpp_tu_errors = d.get("diag_errors", {})
    return d


# ---------------------------------------------------------------- Python (pygraph.py)

def load_js(g, inv, path):
    """JS 연결도 = 리눅스에서 dev/map/js_ast.js(acorn AST)로 만든 js_graph.json."""
    if not path or not os.path.exists(path):
        g.notes.append(f"JS: {path} 없음 — 리눅스에서 node dev/map/js_ast.js 를 먼저 돌린다")
        return
    with open(path) as fh:
        d = json.load(fh)
    for n in d["nodes"]:
        f = inv.files.get(n["file"])
        g.node(n["id"], name=n["qual"], file=n["file"], line=n["line"], end=n["end"], col=n.get("col"), end_col=n.get("end_col"),
               module=f.module if f else "?", lang="js")
    for e in d["edges"]:
        g.edges[(e["src"], e["dst"], e["how"])] += 1
    for m in d["misses"]:
        g.miss["js." + m["shape"]].append((m["file"], m["line"], m["what"]))
    g.ext["js"] += d["ext"]


def build(inv, cpp_json=None, js_json=None):
    g = Graph()
    cpp_json = cpp_json or os.environ.get("DWMAP_CPP_GRAPH") or os.path.join(inventory.ROOT, "docs", "audit", "cpp_graph.json")
    load_cpp(g, cpp_json)
    import pygraph
    pygraph.build_python(g, inv)
    load_js(g, inv, js_json or os.environ.get("DWMAP_JS_GRAPH") or os.path.join(inventory.ROOT, "docs", "audit", "js_graph.json"))
    return g


def report(g, verbose=False, lang=None):
    out = []
    langs = ["cpp", "py", "js"]
    out.append("| 언어 | 노드(함수) | 선(짝) | 부르기 자리 | 모듈 사이 선 | 밖 부르기(표준·DOM·서드파티) | 못 이은 자리 |")
    out.append("|---|---|---|---|---|---|---|")
    for L in langs:
        if lang and L != lang:
            continue
        nodes = [k for k, v in g.nodes.items() if v["lang"] == L]
        es = [(k, n) for k, n in g.edges.items() if g.nodes.get(k[0], {}).get("lang") == L and k[2] != "virtual_fan"]
        cross = sum(n for (k, n) in es if k[1] in g.nodes and g.nodes[k[0]]["module"] != g.nodes[k[1]]["module"])
        miss = sum(len(v) for s, v in g.miss.items() if s.startswith(L[:3] if L != "cpp" else "cpp"))
        out.append(f"| {L} | {len(nodes)} | {len(es)} | {sum(n for _, n in es)} | {cross} | {g.ext.get(L, 0)} | {miss} |")
    out.append("\n못 이은 자리(모양별 칸):")
    for s in sorted(g.miss):
        if lang and not s.startswith(lang):
            continue
        out.append(f"  {s:18} {len(g.miss[s]):5}  {SHAPES.get(s, '')}")
        if verbose:
            for f, ln, w in g.miss[s][:30]:
                out.append(f"        {f}:{ln}  {w}")
    if hasattr(g, "cpp_shapes"):
        s = g.cpp_shapes
        out.append(f"\nC++ 부르기 모양(정적, TU {g.cpp_tus}개): 바로 {s.get('direct', 0)} · 빌드 갈래(정의 둘 다 이음) {getattr(g, 'variant_sites', 0)} · 가상 {s.get('virtual', 0)} · 람다(품은 함수로) {s.get('lambda', 0)} · "
                   f"밖 {s.get('ext', 0)} · 함수 값 {s.get('callable', 0)} · 템플릿 의존 {s.get('dependent', 0)} · 모름 {s.get('unknown', 0)}")
        nk = getattr(g, "cpp_nodef_kinds", None)
        if nk:
            out.append(f"  몸 못 찾은 선언 {sum(nk.values())}: " + " · ".join(f"{k} {v}" for k, v in nk.most_common()) +
                       " (unknown 이 0 이면 전부 '몸이 없는 것이 맞는' 선언)")
        out.append(f"  컴파일러가 본 선(cc_edges.json, GCC 부르기 그래프): {len(getattr(g, 'cc_pairs', ()))} 짝 더함 · 낡은 줄 {getattr(g, 'cc_stale', 0)}")
        errs = {k: v for k, v in g.cpp_tu_errors.items() if v}
        if errs:
            out.append(f"  해석 오류가 난 TU: {errs}")
    mods = collections.Counter()
    for (a, b, k), n in g.edges.items():
        if k == "virtual_fan" or b not in g.nodes:
            continue
        ma, mb = g.nodes[a]["module"], g.nodes[b]["module"]
        if ma != mb:
            mods[(ma, mb)] += n
    out.append(f"\n모듈 사이 함수 선(모듈 짝 {len(mods)}):")
    for (a, b), n in sorted(mods.items()):
        out.append(f"  {a:14} → {b:14} {n}")
    for n in g.notes:
        out.append("※ " + n)
    return "\n".join(out)
