"""실행 대조(dev/map): 계측판 시험이 남긴 실제 부르기 기록을 정적 함수 연결도와 맞춘다.

기록은 dev/map/trace/ 의 두 고리가 남긴다(리눅스 컨테이너에서 계측 빌드·시험을 돌려서).
  C++   c-<pid>-<exe>.txt : "<불린 함수 오프셋> <부른 자리 오프셋> <불린 오브젝트> <부른 오브젝트>" (-finstrument-functions)
  Py    p-<pid>-<argv0>.txt : "<부른 파일>\\t<첫 줄>\\t<이름>\\t<불린 파일>\\t<첫 줄>\\t<이름>" (sys.setprofile)

  python3 dev/map/trace_cmp.py symbolize <기록 폴더> -o <sym.json>   # 리눅스(addr2line·c++filt 있는 곳)
  python3 dev/map/ws_map.py trace <기록 폴더 또는 sym.json 이 든 폴더>  # 대조 표

C++ 주소는 addr2line 으로 파일:줄을 얻고, 그 줄을 품는 가장 작은 정적 노드(정의 범위)에 붙인다.
람다 몸은 정적 그래프와 같게 품은 함수로 붙는다. 저장소 밖(표준 라이브러리 헤더 등) 줄은 '밖'.
"""
import collections
import glob
import json
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

SRC_PREFIXES = ("/src/",)  # 컨테이너 마운트 경로 — 저장소 상대 경로로 바꾼다


def _rel(path):
    for p in SRC_PREFIXES:
        if path.startswith(p):
            return path[len(p):]
    return None


# ---------------------------------------------------------------- 심볼화(리눅스)

def symbolize(trace_dir, out):
    pairs = collections.Counter()  # (fn_obj, fn_off, site_obj, site_off) → 프로세스 수
    procs = collections.Counter()
    for f in glob.glob(os.path.join(trace_dir, "c-*.txt")):
        exe = os.path.basename(f).split("-", 2)[2][:-4]
        procs[exe] += 1
        for ln in open(f, errors="replace"):
            p = ln.split()
            if len(p) == 4:
                pairs[(p[2], int(p[0], 16), p[3], int(p[1], 16))] += 1
    want = collections.defaultdict(set)
    for fo, fa, so, sa in pairs:
        want[fo].add(fa)
        if sa:
            want[so].add(sa - 1)  # 돌아올 주소 바로 앞 = 부른 명령
    sym = {}
    for obj, addrs in want.items():
        if not os.path.exists(obj) or obj.startswith(("/lib", "/usr/lib")):
            continue
        addrs = sorted(addrs)
        r = subprocess.run(["addr2line", "-f", "-e", obj], input="\n".join("%x" % a for a in addrs),
                           capture_output=True, text=True)
        lines = r.stdout.splitlines()
        for i, a in enumerate(addrs):
            fn, loc = lines[2 * i], lines[2 * i + 1]
            m = re.match(r"(.*):(\d+)", loc.split(" (")[0])
            sym[(obj, a)] = (fn, m.group(1) if m else "?", int(m.group(2)) if m else 0)
    names = sorted({v[0] for v in sym.values() if v[0].startswith("_Z")})
    dem = dict(zip(names, subprocess.run(["c++filt"], input="\n".join(names), capture_output=True,
                                         text=True).stdout.splitlines())) if names else {}
    rows = []
    for (fo, fa, so, sa), n in pairs.items():
        c = sym.get((fo, fa))
        s = sym.get((so, sa - 1)) if sa else None
        rows.append({"callee": [c[0], dem.get(c[0], c[0]), c[1], c[2]] if c else None,
                     "site": [s[0], dem.get(s[0], s[0]), s[1], s[2]] if s else None,
                     "callee_obj": fo, "site_obj": so, "procs": n})
    json.dump({"rows": rows, "procs": procs}, open(out, "w"))
    print(f"{len(rows)} 짝, 프로세스 {sum(procs.values())}개 → {out}")


# ---------------------------------------------------------------- 대조

class NodeIndex:
    """파일 → [(line, end, id)] — 줄을 품는 가장 작은 정의 범위를 찾는다."""

    def __init__(self, g, lang):
        self.by = collections.defaultdict(list)
        self.mangled = {}
        for nid, n in g.nodes.items():
            if n.get("lang") != lang:
                continue
            self.by[n["file"]].append((n["line"], n["end"], nid))
            if n.get("mangled"):
                self.mangled[n["mangled"]] = nid

    def at(self, path, line):
        best = None
        for a, b, nid in self.by.get(path, ()):
            if a <= line <= b and (best is None or b - a < best[0]):
                best = (b - a, nid)
        return best[1] if best else None


def _static_pairs(g, lang):
    pairs = collections.defaultdict(set)
    for (a, b, k), _ in g.edges.items():
        if g.nodes.get(a, {}).get("lang") == lang and k != "defines":  # 품기는 부르기가 아니다
            pairs[(a, b)].add(k)
    return pairs


def _is_lambda(dem):
    return "{lambda(" in dem


def _member_kind(dem, node=None):
    """ctor·dtor·assign·new_delete 또는 None. 정적 노드가 있으면 그 종류를 먼저 본다."""
    k = (node or {}).get("kind", "")
    if k == "CONSTRUCTOR":
        return "ctor"
    if k == "DESTRUCTOR":
        return "dtor"
    head = re.sub(r"<[^<>]*>", "", dem.replace("(anonymous namespace)::", "").replace("[abi:cxx11]", ""))
    head = re.sub(r"<[^<>]*>", "", head).split("(")[0]
    parts = head.split("::")
    if "~" in parts[-1]:
        return "dtor"
    if "operator new" in head or "operator delete" in head:
        return "new_delete"
    if parts[-1].strip() == "operator=":
        return "assign"
    if len(parts) >= 2 and parts[-1] == parts[-2]:
        return "ctor"
    return None


def _static_init(sym):
    return bool(sym) and (sym[0].startswith(("_GLOBAL__sub_I", "_Z41__static_initialization")) or
                          "__static_initialization" in sym[1])


def compare_cpp(g, sym, canon=lambda p: p):
    cpp_miss_at = {}  # (파일, 줄) → 정적 '못 이은 자리' 칸(의존 이름·모름 등)
    for shape, items in g.miss.items():
        if shape.startswith("cpp.") and shape != "cpp.nodef":
            for f, ln, _ in items:
                cpp_miss_at.setdefault((canon(f), ln), shape)
                cpp_miss_at.setdefault((f, ln), shape)
    idx = NodeIndex(g, "cpp")
    static = _static_pairs(g, "cpp")
    run = collections.Counter()
    shapes = collections.Counter()
    samples = collections.defaultdict(list)
    ran_nodes = set()
    no_node = collections.Counter()

    def node_of(s):
        if not s:
            return None, "unsym"
        rel = _rel(s[2])
        if rel is None:
            return None, "outside"  # 표준 라이브러리 헤더·libc 안(std::thread·std::function 불러주기 등)
        if _static_init(s):
            return None, "static_init"  # 전역 객체 초기화(시험 등록 매크로 등) — 정적은 함수 밖 초기화를 노드로 안 둠
        rel = canon(rel)
        nid = idx.at(rel, s[3]) or idx.mangled.get(s[0])
        if nid is None:
            mk = _member_kind(s[1])
            if mk in ("ctor", "dtor", "assign"):
                return None, "implicit_member"  # 컴파일러가 만든 생성자·소멸자·대입 — 정적이 일부러 뺀 암묵 멤버
            if mk == "new_delete":
                return None, "operator_new_delete"
            no_node[rel] += 1
            samples["no_node"].append((rel, s[3], s[1][:80]))
            return None, "no_node"
        return nid, None

    kinds = {}  # 실행에만 있는 짝 → (칸, 부른 파일, 줄)
    for r in sym["rows"]:
        c, why_c = node_of(r["callee"])
        if c is None:
            shapes["callee." + why_c] += 1
            continue
        ran_nodes.add(c)
        s, why_s = node_of(r["site"])
        if s is None:
            shapes["site." + why_s] += 1
            continue
        ran_nodes.add(s)
        if s == c:
            if _is_lambda(r["callee"][1]):
                shapes["lambda_in_own_body"] += 1  # 람다 몸 = 품은 함수 — 정적도 같은 노드
            else:
                run[(s, c)] += 1
            continue
        run[(s, c)] += 1
        if (s, c) in static:
            continue
        dem = r["callee"][1]
        mk = _member_kind(dem, g.nodes[c])
        if _is_lambda(dem):
            k = "run_only.lambda_callee"  # 람다를 함수 값으로 받아 부름 — 정적은 람다를 품은 함수로 보므로 짝이 다름
        elif mk == "dtor":
            k = "run_only.dtor"  # 소멸자: 정적은 암묵 부르기(범위 끝·delete)를 안 셈
        elif mk == "ctor":
            k = "run_only.ctor"  # make_unique·emplace·멤버 기본 초기화 안에서 부른 생성자
        elif g.nodes[c]["name"].split("::")[-1].startswith("operator"):
            k = "run_only.operator"  # 우리 연산자(operator<·==·<< 등) — 정적은 연산자 식을 부르기로 안 셈
        elif "/usr/include" in (r["site"][2] or ""):
            k = "run_only.via_std_header"
        elif any((p, r["site"][3]) in cpp_miss_at for p in (_rel(r["site"][2]), canon(_rel(r["site"][2]) or ""))):
            k = "run_only.static_miss:" + next(cpp_miss_at[(p, r["site"][3])] for p in (_rel(r["site"][2]), canon(_rel(r["site"][2]) or ""))
                                                if (p, r["site"][3]) in cpp_miss_at)
        else:
            k = "run_only.other"
        shapes[k] += 1
        samples[k].append((g.nodes[s]["name"], g.nodes[c]["name"], _rel(r["site"][2]), r["site"][3]))
        kinds.setdefault((s, c), (k, _rel(r["site"][2]), r["site"][3]))
    return _summary(g, "cpp", static, run, ran_nodes, shapes, samples, no_node, kinds)


def compare_py(g, rows):
    idx = NodeIndex(g, "py")
    static = _static_pairs(g, "py")
    run = collections.Counter()
    shapes = collections.Counter()
    samples = collections.defaultdict(list)
    ran_nodes = set()
    no_node = collections.Counter()
    miss_at = collections.defaultdict(list)  # 파일 → [(줄, 칸, 글)] — 정적이 '못 이은 자리'로 적은 곳
    for shape, items in g.miss.items():
        if shape.startswith("py."):
            for p, ln, what in items:
                miss_at[p].append((ln, shape, what))

    def in_miss(caller, b_name):
        n = g.nodes[caller]
        short = b_name.split(".")[-1]
        for ln, shape, what in miss_at.get(n["file"], ()):
            if n["line"] <= ln <= n["end"] and (what == short or what.endswith("." + short) or
                                                 re.search(r"\b" + re.escape(short) + r"\b", what)):
                return shape
        for ln, shape, what in miss_at.get(n["file"], ()) if n["name"] != "<module>" else ():
            if shape in ("py.value_call", "py.param_call") and n["line"] <= ln <= n["end"]:
                return shape  # 매개변수로 받은 함수(콜백)를 부름 — 이름이 달라도 그 자리
        return None

    kinds = {}
    for a_file, a_line, a_name, b_file, b_line, b_name, via in rows:
        if via == "v":
            shapes["site.via_outside"] += 1  # 표준 라이브러리(unittest·threading·콜백)를 거쳐 불림 — 저장소 코드 사이 선이 아님
            c = idx.at(b_file, b_line)
            if c:
                ran_nodes.add(c)
            continue
        c = idx.at(b_file, b_line)
        if c is None:
            no_node[b_file] += 1
            shapes["callee.no_node"] += 1
            continue
        ran_nodes.add(c)
        if a_file == "-":
            shapes["site.outside"] += 1  # 저장소 밖에서 처음 불림(unittest 실행기·스레드 시작 등)
            continue
        s = idx.at(a_file, a_line)
        if s is None:
            no_node[a_file] += 1
            shapes["site.no_node"] += 1
            continue
        ran_nodes.add(s)
        inner = b_name != "<module>" and (b_name.startswith("<") or g.nodes[c]["name"].split(".")[-1] != b_name)
        if s == c:
            shapes["inner_code_object"] += 1  # 컴프리헨션·람다·안쪽 함수 — 품은 함수와 같은 노드
            continue
        run[(s, c)] += 1
        if (s, c) in static:
            continue
        if b_name == "<module>":
            k = "run_only.import"  # import 가 모듈 몸을 돌림 — 정적은 import 를 모듈 지도(modmap)에서 봄
        elif inner:
            k = "run_only.lambda_callback"  # 람다를 넘겨받아 부름(람다 몸은 품은 함수 노드에 있다 — 스튜디오와 같음)
        elif b_name.startswith("__") and b_name.endswith("__"):
            k = "run_only.dunder"  # __init__·__enter__ 등 문법이 부르는 메서드
        elif in_miss(s, b_name):
            k = "run_only.static_miss:" + in_miss(s, b_name)  # 정적이 그 줄을 '못 이은 자리' 칸에 이미 적어 둠
        else:
            k = "run_only.not_in_any_miss"  # 정적이 줄도 칸도 못 남긴 진짜 놓침
        shapes[k] += 1
        samples[k].append((g.nodes[s]["name"] + "@" + a_file, g.nodes[c]["name"] + "@" + b_file, a_file, a_line))
        kinds.setdefault((s, c), (k, a_file, a_line))
    return _summary(g, "py", static, run, ran_nodes, shapes, samples, no_node, kinds)


def _summary(g, lang, static, run, ran_nodes, shapes, samples, no_node, kinds=None):
    nodes = [n for n, v in g.nodes.items() if v.get("lang") == lang]
    real_static = {p for p, ks in static.items() if ks - {"virtual_fan"}}
    fan_only = {p for p, ks in static.items() if ks == {"virtual_fan"}}
    seen_real = {p for p in run if p in real_static}
    seen_fan = {p for p in run if p in fan_only}
    by_mod = collections.defaultdict(lambda: [0, 0])
    for n in nodes:
        by_mod[g.nodes[n]["module"]][0] += 1
        if n in ran_nodes:
            by_mod[g.nodes[n]["module"]][1] += 1
    run_only = [p for p in run if p not in static]
    return {"lang": lang, "nodes": len(nodes), "ran_nodes": len(ran_nodes & set(nodes)),
            "static_pairs": len(real_static), "static_seen": len(seen_real), "fan_pairs": len(fan_only),
            "fan_seen": len(seen_fan), "run_pairs": len(run), "run_matched": len(run) - len(run_only),
            "run_only": len(run_only), "shapes": dict(shapes), "by_mod": dict(by_mod),
            "samples": {k: v[:8] for k, v in samples.items()}, "no_node": no_node.most_common(10),
            "run_only_pairs": {p: (kinds or {}).get(p, ("run_only.same_node", "", 0)) for p in run_only}}


def load_py_rows(trace_dir):
    rows = set()
    files = glob.glob(os.path.join(trace_dir, "p-*.txt"))
    for f in files:
        for ln in open(f, errors="replace"):
            p = ln.rstrip("\n").split("\t")
            if len(p) in (6, 7):
                rows.add((p[0], int(p[1]), p[2], p[3], int(p[4]), p[5], p[6] if len(p) == 7 else "?"))
    return sorted(rows), len(files)


def compare_all(trace_dir, g=None, inv=None):
    """[(언어, 요약, 프로세스 수)] — 요약의 run_only_pairs 가 관찰 선 장부(observed.py)의 재료."""
    import callgraph
    import inventory
    inv = inv or inventory.Inventory()
    g = g or callgraph.build(inv)
    canon = lambda p: inv.files[p].canon if p in inv.files else p
    symf = os.path.join(trace_dir, "sym.json")
    out = []
    if os.path.exists(symf):
        sym = json.load(open(symf))
        out.append(("C++", compare_cpp(g, sym, canon), sum(sym["procs"].values())))
    rows, nfiles = load_py_rows(trace_dir)
    out.append(("Python", compare_py(g, rows), nfiles))
    return out


def report(trace_dir, verbose=False):
    import callgraph
    import inventory
    inv = inventory.Inventory()
    g = callgraph.build(inv)
    canon = lambda p: inv.files[p].canon if p in inv.files else p
    symf = os.path.join(trace_dir, "sym.json")
    out = []
    if os.path.exists(symf):
        sym = json.load(open(symf))
        out.append(("C++", compare_cpp(g, sym, canon), sum(sym["procs"].values())))
    else:
        print(f"C++: {symf} 없음 — 리눅스에서 symbolize 를 먼저 돌린다")
    rows, nfiles = load_py_rows(trace_dir)
    out.append(("Python", compare_py(g, rows), nfiles))
    js = sum(1 for v in g.nodes.values() if v.get("lang") == "js")
    print("| 언어 | 기록 프로세스 | 정적 노드 | 실행된 노드(분모 대비) | 정적 선(짝) | 실행이 지난 정적 선 | 가상 펼침 짝 지남 | 실행 선 | 정적에도 있음 | 실행에만 |")
    print("|---|---|---|---|---|---|---|---|---|---|")
    for name, s, np in out:
        print(f"| {name} | {np} | {s['nodes']} | {s['ran_nodes']} ({100 * s['ran_nodes'] / max(1, s['nodes']):.0f}%) | "
              f"{s['static_pairs']} | {s['static_seen']} ({100 * s['static_seen'] / max(1, s['static_pairs']):.0f}%) | "
              f"{s['fan_seen']}/{s['fan_pairs']} | {s['run_pairs']} | {s['run_matched']} | {s['run_only']} |")
    print(f"| JS | 0 | {js} | 못 돎 — 화면 시험 없음(브라우저 실행 기록 없음) | | | | | | |")
    for name, s, _ in out:
        print(f"\n{name} 실행 기록 칸:")
        for k, v in sorted(s["shapes"].items(), key=lambda x: -x[1]):
            print(f"  {k:28s} {v}")
        print(f"  모듈별 실행된 노드: " + ", ".join(f"{m} {b}/{a}" for m, (a, b) in sorted(s["by_mod"].items())))
        if verbose:
            for k, v in s["samples"].items():
                print(f"  [{k}]")
                for x in v:
                    print("    ", x)
            print("  정적 노드 없는 파일:", s["no_node"])
    return out


if __name__ == "__main__":
    if len(sys.argv) >= 3 and sys.argv[1] == "symbolize":
        symbolize(sys.argv[2], sys.argv[sys.argv.index("-o") + 1] if "-o" in sys.argv else
                  os.path.join(sys.argv[2], "sym.json"))
    elif len(sys.argv) >= 2:
        report(sys.argv[1], "-v" in sys.argv)
