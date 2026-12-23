"""두 번째 방법 대조(C++): GCC 의 부르기 그래프(-fcallgraph-info, linux/gcc_cg.sh) ↔ 정적 지도(cpp_ast.py, libclang).

  python3 dev/map/ws_map.py cgcheck <cg 폴더> [-v]
앞단이 다른 컴파일러가 실제로 낸 부르기(소멸자·임시 값·잠금·템플릿 실체 포함)를 우리 노드 짝으로 접어 정적 선과 견준다.
접기: GCC 노드를 정의 자리(파일:줄)로 우리 노드에 붙인다(람다는 품은 함수로). 우리 노드가 아닌 것(표준 라이브러리·
컴파일러가 만든 멤버)은 지나가는 길 — 그 너머 처음 닿는 우리 노드까지를 한 선으로 본다. 간접 부르기(__indirect_call:
가상·함수 값)는 GCC 도 대상을 모르므로 견줌에서 뺀다(정적 virtual·virtual_fan·ref 선은 이 대조의 분모가 아니다).
칸
  both          두 방법 모두 그은 짝
  gcc_only      GCC 만 — 정적 지도가 놓친 부르기(같은 줄이 '못 이은 자리' 칸이면 그 칸 이름을 붙인다)
  static_only   정적만 — 부른 쪽 몸을 GCC 가 냈는데 그 부르기가 없다(거짓 선이거나, 컴파일 때 계산돼 사라진 부르기)
  no_gcc_body   정적만인데 부른 쪽 몸을 GCC 가 내지 않음(어느 TU 도 쓰지 않는 인라인·템플릿) — 견줄 수 없다
"""
import collections
import json
import os
import re

import inventory

ROOT = inventory.ROOT
SRC = "/src/"
CALL_KINDS = {"direct", "implicit_dtor", "implicit_ctor", "raii_lock", "ctor_init", "template_member"}
_NODE = re.compile(r'^node: \{ title: "([^"]*)" label: "([^"]*)"')
# 함수 안에 적힌 것(_ZZ… — 람다·그 함수 안 지역 클래스의 멤버)도 같다: 정의 자리로 접으면 그것을 적은 함수가 된다
_STATIC_INIT = re.compile(r"__static_initialization_and_destruction|_GLOBAL__sub_[ID]_")
_CLOSURE = re.compile(r"U[lt][A-Za-z0-9_]*E\d*_cl")
_LAMBDA = re.compile(r"U[lt][A-Za-z0-9_]*E\d*_cl|(^|:)_ZZ")  # 닫힘 형(Ul…E_)의 부르기 연산자(cl) — 우리 지도에서는 그것을 적은 함수의 노드
_EDGE = re.compile(r'^edge: \{ sourcename: "([^"]*)" targetname: "([^"]*)"(?: label: "([^"]*)")?')


def _loc(text):
    """'<경로>:<줄>:<열>' → (경로, 줄) — 경로에 ':' 가 없다고 보지 않는다(뒤에서 둘을 뗀다)"""
    p = text.rsplit(":", 2)
    return (p[0], int(p[1])) if len(p) == 3 and p[1].isdigit() else None


def load_project(d):
    """프로젝트(빌드 폴더 하나) → (정의 자리 {키: (경로, 줄)}, 선 [(src, dst, 자리)], 여러 곳에 다른 몸이 있는 이름 수)
    키 = (링크 이름, 정의 자리). 같은 이름이 TU 마다 다른 몸이면(실행 파일마다 있는 main·시험 도우미) 따로 둔다:
    TU 안에서 부르면 그 TU 의 몸, 밖 이름이면 프로젝트에 몸이 하나뿐일 때만 잇는다."""
    tus = []
    glob = collections.defaultdict(set)
    for f in sorted(os.listdir(d)):
        if not f.endswith(".ci"):
            continue
        local, edges = {}, []
        with open(os.path.join(d, f), errors="replace") as fh:
            for line in fh:
                m = _NODE.match(line)
                if m:
                    lab = m.group(2).split("\\n")
                    loc = _loc(lab[-1]) if len(lab) > 1 else None
                    if loc and "shape : ellipse" not in line:  # 타원 = 몸이 이 TU 에 없는 밖 이름(자리는 선언 줄)
                        local.setdefault(m.group(1), loc)
                        glob[m.group(1)].add(loc)
                    continue
                m = _EDGE.match(line)
                if m:
                    edges.append((m.group(1), m.group(2), _loc(m.group(3)) if m.group(3) else None))
        tus.append((local, edges))
    defs, out, ambiguous = {}, [], set()

    def alias(local, title):
        """완전 생성자·소멸자(C1·D1)는 몸이 밑 생성자·소멸자(C2·D2)의 별칭일 때 노드가 없다 — 몸 있는 쪽 이름으로"""
        if title in local or title in glob:
            return title
        for a, b in (("C1E", "C2E"), ("D1E", "D2E")):
            k = title.rfind(a)
            if k >= 0:
                t = title[:k] + b + title[k + 3:]
                if t in local or t in glob:
                    return t
        return title

    def key(local, title):
        title = alias(local, title)
        if title in local:
            return (title, local[title])
        locs = glob.get(title, ())
        if len(locs) == 1:
            return (title, next(iter(locs)))
        if len(locs) > 1:
            ambiguous.add(title)
        return (title, None)
    for local, edges in tus:
        for title, loc in local.items():
            defs[(title, loc)] = loc
        for s, t, site in edges:
            out.append((key(local, s), key(local, t), site))
    return defs, out, len(ambiguous)


class Ours:
    def __init__(self, graph, inv):
        self.inv = inv
        self.by = collections.defaultdict(list)
        self.mangled = collections.defaultdict(set)
        self.nodes = {n["usr"]: n for n in graph["nodes"]}
        for n in graph["nodes"]:
            self.by[n["file"]].append((n["line"], n["end"], n["usr"]))
            if n.get("mangled"):
                self.mangled[n["mangled"]].add(n["usr"])

    def rel(self, path):
        if not path.startswith(SRC):
            return None
        r = os.path.normpath(path[len(SRC):])
        return self.inv.files[r].canon if r in self.inv.files else None

    def at(self, loc):
        r = self.rel(loc[0]) if loc else None
        best = None
        for a, b, usr in self.by.get(r, ()):
            if a <= loc[1] <= b and (best is None or b - a < best[0]):
                best = (b - a, usr)
        return best[1] if best else None

    def of(self, key, defs):
        """GCC 노드 키 → 우리 노드. 정의 자리가 있으면 자리로, 없으면(이 프로젝트에 몸이 없는 밖 이름) 링크 이름이 하나뿐일 때만"""
        if key in defs:
            return self.at(defs[key])
        hit = self.mangled.get(key[0].rsplit(":", 1)[-1], ())
        return next(iter(hit)) if len(hit) == 1 else None


def collapse(cg_dir, graph, inv=None):
    """→ (짝 {(a, b): {자리}}, 몸이 나온 우리 노드, 프로젝트 수, 간접 부르기 자리 수)"""
    inv = inv or inventory.Inventory()
    ours = Ours(graph, inv)
    pairs = collections.defaultdict(set)
    local_cls = set()
    plain = set()  # 람다 몸이 아닌 길로도 이어진 짝 — pairs 에서 이것을 뺀 나머지가 '닫힘만으로 이어진 짝'(collapse.closure_only)
    bodied, nproj, indirect, ambiguous = set(), 0, 0, 0
    static_init = set()
    for proj in sorted(os.listdir(cg_dir)):
        d = os.path.join(cg_dir, proj)
        if not os.path.isdir(d):
            continue
        defs, edges, amb = load_project(d)
        ambiguous += amb
        if not edges:
            continue
        nproj += 1
        out = collections.defaultdict(list)
        for s, t, site in edges:
            out[s].append((t, site))
        memo = {}

        def own(k):
            if k not in memo:
                memo[k] = None if _STATIC_INIT.search(k[0]) else ours.of(k, defs)
            return memo[k]
        for k in defs:
            if _STATIC_INIT.search(k[0]):
                # 파일 범위 변수의 초기식(const Json k = J(...)): GCC 는 TU 끝 줄에 놓인 가짜 함수로 묶는다 — 그 줄이 우연히 든
                # 함수(main)의 부르기로 세면 틀린 선. 우리 지도에는 부른 쪽 노드가 없다(불린 함수만 모아 둔다)
                static_init |= {b for b in (own(t) for t, _ in out.get(k, ())) if b is not None}
                continue
            a = own(k)
            if a is None:
                continue
            bodied.add(a)
            seen, stack = {k}, [(t, site) for t, site in out.get(k, ())]
            while stack:
                t, site = stack.pop()
                if t[0] == "__indirect_call":
                    indirect += 1
                    continue
                b = own(t)
                if b is not None:
                    if b != a:
                        s = (ours.rel(site[0]), site[1]) if site else None
                        pairs[(a, b)].add(s)
                        if not _LAMBDA.search(t[0]):
                            plain.add((a, b))
                        elif not _CLOSURE.search(t[0]):
                            local_cls.add((a, b))  # 람다가 아니라 그 함수 안에 적힌 지역 클래스의 멤버
                    continue
                if t not in seen:  # 우리 노드가 아니다 — 지나가는 길(첫 발의 자리를 들고 간다)
                    seen.add(t)
                    stack += [(t2, site) for t2, _ in out.get(t, ())]
    collapse.closure_only = set(pairs) - plain
    collapse.local_only = collapse.closure_only & local_cls
    collapse.static_init = static_init
    return pairs, bodied, nproj, indirect, ambiguous


def compare(cg_dir, graph=None, inv=None):
    inv = inv or inventory.Inventory()
    if graph is None:
        with open(os.path.join(ROOT, "docs/audit/cpp_graph.json")) as fh:
            graph = json.load(fh)
    gcc, bodied, nproj, indirect, ambiguous = collapse(cg_dir, graph, inv)
    kinds = collections.defaultdict(set)
    for e in graph["edges"]:
        if e["src"] != e["dst"]:
            kinds[(e["src"], e["dst"])].add(e["kind"])
    miss_at = collections.defaultdict(set)
    for m in graph.get("misses", []):
        miss_at[(m["file"], m["line"])].add(m["shape"])
    name = {n["usr"]: n["name"] for n in graph["nodes"]}
    call = {p for p, ks in kinds.items() if ks & CALL_KINDS and p[1] in name}  # 끝 노드 없는 선(몸 못 찾음)은 견줄 수 없다
    out = {"projects": nproj, "indirect": indirect, "ambiguous": ambiguous, "gcc": len(gcc), "static_call": len(call), "bodied": len(bodied),
           "both": sorted(p for p in gcc if p in kinds), "gcc_only": [], "static_only": [], "no_gcc_body": []}
    for p in sorted(gcc):
        if p not in kinds:
            sites = sorted(s for s in gcc[p] if s and s[0])
            shape = sorted({sh for s in sites for sh in miss_at.get(s, ())})
            out["gcc_only"].append((name[p[0]], name[p[1]], sites[:3], shape))
    for p in sorted(call):
        if p not in gcc:
            row = (name[p[0]], name[p[1]], sorted(kinds[p]))
            out["static_only" if p[0] in bodied else "no_gcc_body"].append(row)
    return out


LEDGER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "cc_edges.json")


def ledger_rows(cg_dir, graph=None, inv=None):
    """GCC 만 그은 짝 → 장부 줄(정적 지도에 '컴파일러가 본 선'으로 더한다). 전역 operator new/delete 로 가는 짝은 뺀다
    (시험 실행 파일이 할당 세기로 바꿔 낀 것 — 모든 new 가 그리로 가서 지도를 덮는다. 수만 적는다)."""
    inv = inv or inventory.Inventory()
    if graph is None:
        with open(os.path.join(ROOT, "docs/audit/cpp_graph.json")) as fh:
            graph = json.load(fh)
    gcc, *_ = collapse(cg_dir, graph, inv)
    have = {(e["src"], e["dst"]) for e in graph["edges"]}
    known = {n["usr"] for n in graph["nodes"]}
    for m in graph.get("misses", []):  # 빌드 갈래마다 몸이 하나씩인 이름(variant 선 — callgraph.load_cpp 와 같은 규칙)은 지도에 이미 있다
        if m["shape"] == "ambiguous" and m.get("owner"):
            have |= {(m["owner"], m["what"] + "@" + f) for f in m["ref"].split(",") if m["what"] + "@" + f in known}
    closure = collapse.closure_only
    name = {n["usr"]: n["name"] for n in graph["nodes"]}
    rows, alloc = [], 0
    for (a, b), sites in sorted(gcc.items()):
        if (a, b) in have:
            continue
        if name[b].startswith(("operator new", "operator delete")):
            alloc += 1
            continue
        row = {"src": a, "dst": b, "at": sorted(f"{f}:{ln}" for f, ln in (s for s in sites if s and s[0]))[:4]}
        if (a, b) in closure:
            # closure = 부른 쪽이 넘겨받은 람다를 부름(guard(fn) → fn()) / local = 끝 함수 안에 적힌 지역 클래스의 멤버를 부름
            row["via"] = "local" if (a, b) in collapse.local_only else "closure"  # 끝은 그 함수가 적은 람다 — 부른 쪽이 넘겨받은 닫힘을 부른다(guard(fn) → fn())
        rows.append(row)
    return rows, alloc


def write_ledger(cg_dir):
    rows, alloc = ledger_rows(cg_dir)
    with open(LEDGER, "w") as fh:
        json.dump({"edges": rows, "alloc_pairs": alloc}, fh, ensure_ascii=False, indent=1, sort_keys=True)
        fh.write("\n")
    return len(rows), alloc


def report(cg_dir, verbose=False):
    s = compare(cg_dir)
    both_call = len(s["both"])
    out = [f"GCC 부르기 그래프(프로젝트 {s['projects']}) → 우리 노드 짝 {s['gcc']} · 간접 부르기 자리 {s['indirect']}(대상 모름, 견줌 밖)"
           f" · 몸이 여럿이라 못 이은 밖 이름 {s['ambiguous']}",
           f"정적 부르기 짝(direct·소멸·생성·잠금) {s['static_call']} · 몸이 나온 우리 노드 {s['bodied']}",
           "| 칸 | 짝 |", "|---|---|",
           f"| both(둘 다) | {both_call} |",
           f"| gcc_only(정적 놓침) | {len(s['gcc_only'])} |",
           f"| static_only(정적만 — 부른 쪽 몸은 있음) | {len(s['static_only'])} |",
           f"| no_gcc_body(견줄 수 없음) | {len(s['no_gcc_body'])} |"]
    kc = collections.Counter("+".join(k) for _, _, k in s["static_only"])
    out.append("static_only 종류: " + ", ".join(f"{k} {v}" for k, v in kc.most_common()))
    sc = collections.Counter("+".join(sh) or "(칸 없음)" for *_, sh in s["gcc_only"])
    out.append("gcc_only 가 놓인 '못 이은 자리' 칸: " + ", ".join(f"{k} {v}" for k, v in sc.most_common()))
    rows, alloc = ledger_rows(cg_dir)
    old_rows = json.load(open(LEDGER))["edges"] if os.path.exists(LEDGER) else []
    key = lambda r: (r["src"], r["dst"])
    out.append(f"파일 범위 초기식이 부르는 우리 함수 {len(collapse.static_init)} — 부른 쪽 노드가 없어 선으로 못 그림(지도의 한계)")
    out.append(f"컴파일러가 본 선 장부(cc_edges.json): 지금 {len(rows)} · 장부 {len(old_rows)} · "
               f"장부에만 {len({key(r) for r in old_rows} - {key(r) for r in rows})} · "
               f"지금에만 {len({key(r) for r in rows} - {key(r) for r in old_rows})} · 전역 new/delete 짝 {alloc}(장부 밖)")
    if verbose:
        for key in ("gcc_only", "static_only", "no_gcc_body"):
            out.append(f"[{key}]")
            out += [f"   {r[0]} → {r[1]}  {r[2:]}" for r in s[key]]
    return "\n".join(out)
