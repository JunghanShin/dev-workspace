"""실행 대조(dev/map): 계측판 시험이 남긴 실제 부르기 기록을 정적 함수 연결도와 맞춘다.

기록은 dev/map/trace/ 의 두 고리가 남긴다(리눅스 컨테이너에서 계측 빌드·시험을 돌려서).
  C++   c-<pid>-<exe>.txt : "<불린 함수 오프셋> <부른 자리 오프셋> <불린 오브젝트> <부른 오브젝트>" (-finstrument-functions)
  Py    p-<pid>-<argv0>.txt : "<부른 파일>\\t<첫 줄>\\t<이름>\\t<불린 파일>\\t<첫 줄>\\t<이름>" (sys.setprofile)

  python3 dev/map/trace_cmp.py symbolize <기록 폴더> -o <sym.json>   # 리눅스(addr2line·c++filt 있는 곳)
  python3 dev/map/trace_cmp.py merge <합친 폴더> <기록 폴더>...      # 판(컨테이너)마다 심볼화한 폴더를 하나로
  python3 dev/map/ws_map.py trace <기록 폴더 또는 sym.json 이 든 폴더>  # 대조 표

기록 폴더 밖에서 돈 사본(작업 사본·시험이 임시 폴더에 복사한 코드)은 절대 경로로 오고 저장소 파일 경로 꼬리로 맞춘다(_rel).
판이 지운 /tmp 실행 파일은 기록기가 <기록>/objs/ 에 둔 복사본으로 심볼화한다.

C++ 주소는 addr2line 으로 파일:줄을 얻고, 그 줄을 품는 가장 작은 정적 노드(정의 범위)에 붙인다.
람다 몸은 정적 그래프와 같게 품은 함수로 붙는다. 저장소 밖(표준 라이브러리 헤더 등) 줄은 '밖'.
"""
import collections
import functools
import glob
import json
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

SRC_PREFIXES = ("/src/",)  # 컨테이너 마운트 경로 — 저장소 상대 경로로 바꾼다
TOOL_PREFIX = "dev/map/"  # 지도 도구 자체(정적 지도에 넣지 않는 폴더)


_REPO_FILES = None


def _repo_files():
    global _REPO_FILES
    if _REPO_FILES is None:
        root = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")
        out = subprocess.run(["git", "-C", root, "ls-files"], capture_output=True, text=True).stdout
        _REPO_FILES = set(out.split("\n")) - {""}
    return _REPO_FILES


@functools.lru_cache(maxsize=None)
def _rel(path):
    """기록의 절대 경로 → 저장소 상대 경로. /src(읽기 전용 마운트) 밖이면 사본(작업 사본 /root/ws·시험이 임시 폴더에
    복사한 스크립트 등)이다: 저장소 파일 경로가 꼬리로 맞는 가장 긴 것. new-worker.sh 가 틀을 복사해 만든 워커
    (`workers/<새 이름>/…`)는 틀(`workers/_template/…`)로. 못 맞추면 None(밖)"""
    for p in SRC_PREFIXES:
        if path.startswith(p):
            return path[len(p):]
    if not path.startswith("/"):
        return None
    files = _repo_files()
    parts = path.split("/")
    for i in range(1, len(parts) - 1):
        cand = "/".join(parts[i:])
        if cand in files:
            return cand
    for i in range(1, len(parts) - 2):
        if parts[i] == "workers":
            cand = "/".join(["workers", "_template"] + parts[i + 2:])
            if cand in files:
                return cand
    return None


@functools.lru_cache(maxsize=None)
def _by_name(base):
    """Python 마지막 길(C++ 은 안 씀): 시험이 다른 자리·이름 폴더로 복사한 저장소 파일(manager/test_manager_api 가 워커 틀
    workspace_worker.py 를 임시 워크스페이스 workers/<id>/workspace/ 에) — 저장소에 그 이름이 하나뿐일 때만.
    이름만 같은 다른 파일일 수 있어 load_py_rows 가 줄마다 그 줄에 그 함수가 있는지 본다(_line_has)"""
    hits = [f for f in _repo_files() if f.rsplit("/", 1)[-1] == base]
    return hits[0] if len(hits) == 1 else None


_BY_NAME_SEEN = {}


def _line_has(rel, line, name):
    """저장소 파일 rel 의 line 줄이 함수 name 의 첫 줄인가(<module> 은 1줄)"""
    if name == "<module>":
        return line == 1
    lines = _BY_NAME_SEEN.get(rel)
    if lines is None:
        root = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")
        try:
            lines = open(os.path.join(root, rel), errors="replace").read().split("\n")
        except OSError:
            lines = []
        _BY_NAME_SEEN[rel] = lines
    short = name.rsplit(".", 1)[-1]
    return 0 < line <= len(lines) and re.search(r"\b(def|class)\s+" + re.escape(short) + r"\b", lines[line - 1]) is not None


def _py_path(path, line, name):
    """기록의 Python 파일 → 저장소 상대 경로(못 맞추면 None). 이름만으로 맞춘 사본은 그 줄에 그 함수가 있어야"""
    if not path.startswith("/"):
        return path
    r = _rel(path)
    if r is None:
        r = _by_name(path.rsplit("/", 1)[-1])
        if r is None or not _line_has(r, line, name):
            return None
    return r


# ---------------------------------------------------------------- 심볼화(리눅스)

def _inlined_build(real):
    """계측 오브젝트가 인라인을 허용한 최적화 빌드인가(DWARF 의 컴파일 줄). 그런 빌드는 인라인된 함수 안의 부르기가
    품은 함수의 부르기로 기록된다(strip 이 py_int 에 인라인되면 strip→is_ws 가 py_int→is_ws) — 선은 못 믿고
    '이 함수가 돌았다'만 믿는다. 함수 기록 판(func_env.sh)은 -fno-inline 으로 빌드해 이 일이 없다"""
    r = subprocess.run(["readelf", "--debug-dump=info", "--dwarf-depth=1", real], capture_output=True, text=True,
                       errors="replace")
    for ln in r.stdout.splitlines():
        if "DW_AT_producer" in ln and "-finstrument-functions" in ln:
            opt = re.findall(r" -O(\w*)", ln)  # 마지막 -O 가 이긴다
            if opt and opt[-1] != "0" and not re.search(r" -fno-inline(?![-\w])", ln):
                return True
    return False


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
    inlined = set()
    for obj, addrs in want.items():
        if obj.startswith(("/lib", "/usr/lib")):
            continue
        # 기록기(cyg_hook)가 <기록>/objs/ 에 둔 복사본이 있으면 늘 그것 — 돌았던 바로 그 실행 파일이다. 같은 자리가 판 뒤에
        # 지워지거나(임시 빌드·e2e 제품) 다른 파일로 바뀐다(9차: 설치 판을 중간부터 다시 돌리며 /root/ws 를 새로 복사 →
        # 저장소의 빌드 안 된 실행 파일로 바뀌어 3320 짝이 ?? 로 풀렸다)
        real = os.path.join(trace_dir, "objs", obj.replace("/", "_"))
        if not os.path.exists(real):
            real = obj
            if not os.path.exists(real):
                continue
        if _inlined_build(real):
            inlined.add(obj)
        addrs = sorted(addrs)
        r = subprocess.run(["addr2line", "-f", "-e", real], input="\n".join("%x" % a for a in addrs),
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
                     "callee_obj": fo, "site_obj": so, "procs": n, "inlined": so in inlined or fo in inlined})
    json.dump({"rows": rows, "procs": procs, "copies": copy_check(rows)}, open(out, "w"))
    print(f"{len(rows)} 짝, 프로세스 {sum(procs.values())}개 → {out}")


# new-worker.sh 가 틀을 복사하며 고쳐 쓰는 파일(이름 바꾸기) — 지워진 사본은 열어 볼 수 없으니 이것들은 다르다고 본다
NEW_WORKER_EDITS = ("src/main.cpp", "test/test_worker.cpp", "CMakeLists.txt")


def copy_check(rows):
    """사본(/src 밖) 소스 파일마다 저장소 파일과 같은가: same·differs·gone. 같은 줄 번호로 정적 노드에 붙여도 되는 건
    same 뿐이다(판이 고친 사본 — vidw main.cpp 에 송출 모듈 줄을 더함 — 은 줄이 밀린다). 컨테이너 안(/src 가 있는 곳)에서"""
    out = {}
    for r in rows:
        for s in (r["callee"], r["site"]):
            if not s or s[2] in out or s[2].startswith(SRC_PREFIXES) or not s[2].startswith("/"):
                continue
            rel = _rel(s[2])
            if rel is None:
                continue
            try:
                with open(s[2], "rb") as a, open(SRC_PREFIXES[0] + rel, "rb") as b:
                    out[s[2]] = "same" if a.read() == b.read() else "differs"
            except OSError:
                out[s[2]] = "gone"
    return out


def copy_rel(path, copies):
    """C++ 기록 파일 → 저장소 경로(대조용). 저장소와 다른 사본은 None(밖) — 다르다고 기록됐거나, 지워졌고 틀에서
    new-worker.sh 가 고쳐 쓴 파일로 맞춰진 것"""
    rel = _rel(path)
    if rel is None or path.startswith(SRC_PREFIXES) or not path.startswith("/"):
        return rel
    st = copies.get(path)
    if st == "differs":
        return None
    if st == "gone" and rel.startswith("workers/_template/") and rel.endswith(NEW_WORKER_EDITS) \
            and not path.endswith("/" + rel):
        return None
    return rel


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
                self.mangled[n["mangled"]] = (n["file"], nid)

    def by_mangled(self, path, mangled):
        """줄로 못 찾을 때 링크 이름으로 — 같은 파일의 노드일 때만(다른 파일의 같은 이름 `main` 에 붙이지 않는다)"""
        hit = self.mangled.get(mangled)
        return hit[1] if hit and hit[0] == path else None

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
    call_lines = set()  # (파일, 줄): 실행 기록에서 우리 함수 부르기가 일어난 줄
    from_outside = set()  # 표준 라이브러리·libc 안(std::thread·std::function·signal)에서 불린 노드
    from_dtor = set()
    from_implicit = g.from_implicit = set()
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

    copies = sym.get("copies", {})

    def node_of(s):
        if not s:
            return None, "unsym"
        rel = copy_rel(s[2], copies)
        if rel is None:
            if _rel(s[2]) is not None:
                return None, "copy_differs"  # 판이 고친 사본(줄이 밀림) — 저장소 노드에 붙이지 않는다
            return None, "outside"  # 표준 라이브러리 헤더·libc 안(std::thread·std::function 불러주기 등)
        if _static_init(s):
            return None, "static_init"  # 전역 객체 초기화(시험 등록 매크로 등) — 정적은 함수 밖 초기화를 노드로 안 둠
        if rel.startswith(TOOL_PREFIX):
            return None, "tool"  # 판 도구 코드(dev/map 탐침 워커 등) — 지도 밖, 그 안에서 부른 저장소 함수는 callee 로만 센다
        rel = canon(rel)
        nid = idx.at(rel, s[3]) or idx.by_mangled(rel, s[0])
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
            if why_s in ("outside", "unsym"):
                from_outside.add(c)
            elif why_s == "implicit_member" and _member_kind(r["site"][1]) == "dtor":
                from_dtor.add(c)  # 컴파일러가 만든 파생 소멸자(노드 없음) 안에서 바탕 소멸자
            elif why_s == "implicit_member":
                from_implicit.add(c)  # 컴파일러가 만든 생성자(노드 없음) 안에서 멤버·바탕 생성자
            continue
        ran_nodes.add(s)
        call_lines.add((canon(copy_rel(r["site"][2], copies)), r["site"][3]))  # 이 줄에서 우리 함수 부르기가 일어났다
        if _member_kind(r["site"][1]) == "dtor":
            from_dtor.add(c)  # 다른 소멸자 안에서 불림(파생 → 바탕 소멸자 사슬, 멤버 소멸)
        if r.get("inlined"):
            shapes["inlined_build.nodes_only"] += 1  # 인라인 허용 최적화 빌드: 두 함수가 돈 것만 믿고 선은 안 센다
            continue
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
    return _summary(g, "cpp", static, run, ran_nodes, shapes, samples, no_node, kinds, call_lines, from_outside, from_dtor)


def compare_py(g, rows):
    call_lines = set()
    from_outside = set()  # 저장소 밖(라이브러리·스레드·콜백)에서 불린 노드 — 값으로 넘긴 함수(ref 선)가 불린 길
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
                from_outside.add(c)
            continue
        c = idx.at(b_file, b_line)
        if c is None:
            no_node[b_file] += 1
            shapes["callee.no_node"] += 1
            continue
        ran_nodes.add(c)
        if a_file == "-":
            shapes["site.outside"] += 1  # 저장소 밖에서 처음 불림(unittest 실행기·스레드 시작 등)
            from_outside.add(c)
            continue
        s = idx.at(a_file, a_line)
        if s is None:
            no_node[a_file] += 1
            shapes["site.no_node"] += 1
            continue
        ran_nodes.add(s)
        call_lines.add((a_file, a_line))
        inner = b_name != "<module>" and (b_name.startswith("<") or g.nodes[c]["name"].split(".")[-1] != b_name)
        if s == c and inner:
            shapes["inner_code_object"] += 1  # 컴프리헨션·람다·안쪽 함수 — 품은 함수와 같은 노드
            continue
        run[(s, c)] += 1  # s == c 이고 이름이 같으면 재귀(walk → walk) — 정적에도 자기 선이 있다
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
    return _summary(g, "py", static, run, ran_nodes, shapes, samples, no_node, kinds, call_lines, from_outside)


EXEC_LINES = set()  # 줄 단위 실행 기록(gcov, dev/map/linux/cov_run.sh 의 lines.json) — (파일, 줄). 기록 폴더에 있으면 report 가 채운다


def load_exec_lines(trace_dir, canon=lambda p: p):
    """기록 폴더의 lines.json(gcov 가 센 '돈 줄')을 (저장소 기준 파일, 줄) 집합으로. 없으면 빈 집합"""
    f = os.path.join(trace_dir, "lines.json")
    if not os.path.exists(f):
        return set()
    return {(canon(p), ln) for p, lns in json.load(open(f)).items() for ln in lns}


def unrun_line_state(g, pair, call_lines, kinds_of=None, from_outside=(), from_dtor=(), ran=()):
    """안 지난 정적 선 (부른 쪽, 불린 쪽) → (상태, 자리들). 자리 = 정적이 본 부르는 식(파일, 시작 줄, 끝 줄).
    line_ran: 그 식 범위 안 어느 줄에서 우리 함수 부르기가 기록됐다(줄은 돌았는데 이 대상은 아님 — 줄 안 갈래·가상 고르기)
    line_unseen: 그 범위에서 기록된 부르기가 없다(그 줄까지 안 감 — 갈래·오류 길) / no_site: 정적이 자리를 못 남김
    기록이 못 담는 모양(C++ 은 그 자리까지 간 것을 줄 기록으로 확인한 때만 — 다른 곳에서 돌았다는 것만으로는 안 됨):
      dtor_in_std: 소멸이 표준 라이브러리 안 / dtor_chain: 바탕·멤버 소멸자 / raii_in_std: lock_guard 가 표준 틀 안에서 lock·unlock
      ref_called_outside: 값으로 넘긴 함수가 라이브러리 안에서 불림
    Python 기록기는 부른 줄이 없어 자리 확인을 못 한다 — 부른 쪽이 돌았는지(짝 단위)만 본다"""
    sites = set()
    for k in kinds_of or ():
        sites |= g.sites.get((pair[0], pair[1], k), set())
    seen = any((f, ln) in call_lines or (f, ln) in EXEC_LINES for f, a, b in sites for ln in range(a, b + 1))
    py = g.nodes.get(pair[0], {}).get("lang") == "py"
    ks = set(kinds_of or ())
    own_name = g.nodes.get(pair[0], {}).get("name", "")
    in_dtor = own_name.rsplit("::", 1)[-1].startswith("~")
    # 소멸자 몸 뒤 멤버·기반 소멸은 그 소멸자가 돌면 늘 일어난다 — 부른 쪽이 돈 것이 곧 그 자리를 지난 것
    reached = (pair[0] in ran) if py or (in_dtor and ks <= {"implicit_dtor"}) else seen
    if ks and reached:
        if ks <= {"implicit_dtor"} and pair[1] in from_outside:
            return "dtor_in_std", sorted(sites)
        if ks <= {"implicit_dtor"} and pair[1] in from_dtor:
            return "dtor_chain", sorted(sites)
        if ks <= {"raii_lock"} and pair[1] in from_outside:
            return "raii_in_std", sorted(sites)
        if ks <= {"ref"} and pair[1] in from_outside:
            return "ref_called_outside", sorted(sites)
        if pair in getattr(g, "cc_pairs", ()) and pair[1] in from_outside and \
                g.nodes[pair[1]].get("kind") == "CONSTRUCTOR":
            return "ctor_in_std", sorted(sites)  # make_unique·emplace·optional 안에서 생성자가 불림 — 기록의 부른 쪽은 표준 라이브러리
    if ks and reached and pair in getattr(g, "cc_pairs", ()) and pair[1] in getattr(g, "from_implicit", ()) and \
            g.nodes[pair[1]].get("kind") == "CONSTRUCTOR":
        return "ctor_via_implicit", sorted(sites)  # 글에 없는(컴파일러가 만든) 생성자가 멤버 생성자를 부름 — 기록의 부른 쪽에 노드가 없다
    if not sites:
        return "no_site", []
    return ("line_ran" if seen else "line_unseen"), sorted(sites)


def _summary(g, lang, static, run, ran_nodes, shapes, samples, no_node, kinds=None, call_lines=None, from_outside=None,
             from_dtor=None):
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
            "run_only_pairs": {p: (kinds or {}).get(p, ("run_only.same_node", "", 0)) for p in run_only},
            "unran": sorted(n for n in nodes if n not in ran_nodes), "run_set": set(run), "ran_set": set(ran_nodes),
            "unrun_pairs": sorted(p for p in real_static if p not in run),
            "unrun_fan": sorted(p for p in fan_only if p not in run),
            "static_kinds": {p: set(ks) for p, ks in static.items() if p not in run},
            "unrun_lines": {p: unrun_line_state(g, p, call_lines or set(), static[p], from_outside or set(), from_dtor or set(),
                                                ran_nodes)
                            for p in static if p not in run}}


def load_py_rows(trace_dir):
    rows = set()
    files = glob.glob(os.path.join(trace_dir, "p-*.txt"))
    for f in files:
        for ln in open(f, errors="replace"):
            p = ln.rstrip("\n").split("\t")
            if len(p) in (6, 7):
                # 사본에서 돈 파일은 절대 경로로 온다(sitecustomize) → 저장소 경로로, 못 맞추면 밖("-")
                a = p[0] if not p[0].startswith("/") else (_py_path(p[0], int(p[1]), p[2]) or "-")
                b = _py_path(p[3], int(p[4]), p[5])
                if b is None:
                    continue
                rows.add((a, int(p[1]) if a != "-" else 0, p[2] if a != "-" else "-", b, int(p[4]), p[5],
                          p[6] if len(p) == 7 else "?"))
    return sorted(rows), len(files)


def compare_all(trace_dir, g=None, inv=None):
    """[(언어, 요약, 프로세스 수)] — 요약의 run_only_pairs 가 관찰 선 장부(observed.py)의 재료."""
    import callgraph
    import inventory
    inv = inv or inventory.Inventory()
    g = g or callgraph.build(inv)
    canon = lambda p: inv.files[p].canon if p in inv.files else p
    EXEC_LINES.clear()
    EXEC_LINES.update(load_exec_lines(trace_dir, canon))
    symf = os.path.join(trace_dir, "sym.json")
    out = []
    if os.path.exists(symf):
        sym = json.load(open(symf))
        out.append(("C++", compare_cpp(g, sym, canon), sum(sym["procs"].values())))
    rows, nfiles = load_py_rows(trace_dir)
    out.append(("Python", compare_py(g, rows), nfiles))
    return out


def _is_test_file(f):
    return "/test/" in f or os.path.basename(f).startswith("test_")


def load_evidence(path=None):
    """안 돈 것의 근거 장부(docs/audit/unrun_evidence.json, 손으로 적음 — 코드 읽기·판 결과의 출처를 칸마다).
    {"edges": [{"caller", "callee"("*" = 그 부른 쪽의 안 지난 선 전부), "at"(파일:줄, 선택), "why", "class"}],
     "nodes": [{"node"(이름), "file", "why", "class"}]}"""
    path = path or os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "docs", "audit", "unrun_evidence.json")
    if not os.path.exists(path):
        return {"edges": [], "nodes": []}
    d = json.load(open(path, encoding="utf-8"))
    return {"edges": d.get("edges", []), "nodes": d.get("nodes", [])}


def unrun_why(g, s, evidence):
    """안 지난 정적 선·안 돈 노드마다 이유 칸 하나. 이유 없는 것은 'none' — 0 이어야 '빈 곳 없음'.
    선: 끝 노드가 안 돎(노드 칸으로) / 기록이 못 담는 모양(dtor_in_std·dtor_chain·ref_called_outside·default_arg) /
    몸 없는 대상(순수 가상 선언) / 제품 코드 → 시험 대역 가상 펼침 / 근거 장부 칸 / none.
    돌아온 값: {"edges": {pair: 칸}, "nodes": {node: 칸}, "stale": [쓰이지 않은 근거 칸]}"""
    un = set(s["unran"])
    used = set()

    def same_file(sf, f):
        return bool(f) and (sf == f or sf.endswith("/" + f))

    def ev_edge(a, b, sites):
        an, bn = g.nodes[a]["name"], g.nodes[b]["name"] if b in g.nodes else b
        for i, e in enumerate(evidence["edges"]):
            if e["caller"] != an or e.get("callee", "*") not in ("*", bn):
                continue
            f, _, ln = e.get("at", "").rpartition(":")
            if not ln.isdigit():
                raise ValueError(f"근거 칸 at 은 '파일:줄' 이어야 한다: {e}")  # 자리 없는 칸은 너무 넓게 먹는다
            if not any(same_file(sf, f) and sa <= int(ln) <= sb for sf, sa, sb in sites):
                continue
            used.add(("e", i))
            return "evidence:" + e.get("class", "why")
        return None

    edges = {}
    for p, (st, sites) in s["unrun_lines"].items():
        a, b = p
        kinds = s["static_kinds"].get(p, set())
        if a in un or b in un:
            edges[p] = "end_node_unran"
        elif p in getattr(g, "cc_pairs", ()) and g.nodes[a].get("kind") == "CONSTRUCTOR" and \
                g.nodes[b].get("kind") == "DESTRUCTOR":
            # 컴파일러가 넣은 정리 길: 생성자가 중간에 던지면 이미 만든 멤버·기반을 없앤다(글에는 없는 부르기 — GCC 그래프로만 보임).
            # 소멸자가 다른 길로 돈 것(dtor_chain)과 다르다 — 이 길은 생성자가 던진 판에서만 돈다
            edges[p] = "ctor_unwind"
        elif st in ("dtor_in_std", "dtor_chain", "ref_called_outside", "raii_in_std", "ctor_in_std", "ctor_via_implicit"):
            edges[p] = st
        elif kinds <= {"closure_call"} and st == "line_ran":
            # 끝은 그 함수 안에 적힌 지역 클래스의 멤버(GCC 는 정의 자리로 그 함수에 접는다). 실행 기록은 지역 클래스 이름을
            # 노드로 못 접어(callee.no_node) 선이 안 보인다 — 두 함수 다 돌았고 부르는 줄도 돌았다
            edges[p] = "inner_body_untraced"
        elif b not in g.nodes and st == "line_ran":
            edges[p] = "bodiless"  # 몸 없는 대상(순수 가상 선언) — 그 줄은 돌았고 덮어쓴 쪽으로 갔다
        elif kinds <= {"ref", "defines"} and "<locals>" in g.nodes[b]["name"] and a not in un:
            # 품은 함수가 만든 닫힘(closure)을 값으로 넘김(wait_for(peers)) — 닫힘은 받은 쪽이 부르고 그렇게 돌았다(위에서 둘 다 돎)
            edges[p] = "closure_called_elsewhere"
        elif kinds <= {"virtual", "virtual_fan"} and st == "line_ran" and _is_test_file(g.nodes[b]["file"]) and \
                not _is_test_file(g.nodes[a]["file"]):
            edges[p] = "test_double_fan"  # 그 줄은 돌았고 제품 클래스로 갔다 — 시험 대역은 시험 판에서만
        else:
            edges[p] = ev_edge(a, b, sites) or "none"
    nodes = {}
    for n in un:
        v = g.nodes[n]
        hit = None
        for i, e in enumerate(evidence["nodes"]):
            if not e.get("file"):
                raise ValueError(f"노드 근거 칸에 file 이 없다: {e}")
            if e["node"] == v["name"] and same_file(v.get("file", ""), e["file"]):
                used.add(("n", i))
                hit = "evidence:" + e.get("class", "why")
                break
        nodes[n] = hit or "none"
    return {"edges": edges, "nodes": nodes, "used": used}


def fan_why(g, s):
    """안 지난 가상 펼침 짝(부르는 식 하나를 덮어쓴 몸 전부로 펼친 것 — 어느 몸으로 갈지는 실행 때 정해진다)마다 칸 하나.
    펼침은 '갈 수 있는 곳'이라 전부 지나야 하는 것은 아니다 — 그래도 왜 안 지났는지는 남김없이 나눈다:
    end_node_unran(그 몸·부른 쪽이 안 돎) / bodiless(몸 없는 선언) / test_double(제품 코드 → 시험 대역) /
    picked_other(부르는 줄은 돌았고 다른 몸으로 감) / site_unseen(부르는 줄까지 안 감) / no_site"""
    un = set(s["unran"])
    out = {}
    for p in s["unrun_fan"]:
        a, b = p
        st, _ = s["unrun_lines"].get(p, ("no_site", []))
        if b not in g.nodes:
            out[p] = "bodiless"
        elif a in un or b in un:
            out[p] = "end_node_unran"
        elif _is_test_file(g.nodes[b]["file"]) and not _is_test_file(g.nodes[a]["file"]):
            out[p] = "test_double"
        elif st == "line_ran":
            out[p] = "picked_other"
        elif st == "line_unseen":
            out[p] = "site_unseen"
        else:
            out[p] = st
    return out


def stale_evidence(evidence, used):
    """어느 언어의 안 돈 것에도 안 쓰인 근거 칸 — 그 길이 이제 돌았거나 근거 칸의 이름·자리가 틀림(장부를 고칠 것)"""
    return [e for i, e in enumerate(evidence["edges"]) if ("e", i) not in used] + \
           [e for i, e in enumerate(evidence["nodes"]) if ("n", i) not in used]


def print_why(g, name, s, evidence, verbose=False):
    w = unrun_why(g, s, evidence)
    ec = collections.Counter(w["edges"].values())
    nc = collections.Counter(w["nodes"].values())
    print(f"\n{name} 안 지난 정적 선 {len(w['edges'])} · 안 돈 노드 {len(w['nodes'])} — 이유 칸:")
    for k, v in sorted(ec.items(), key=lambda x: (x[0] == "none", -x[1])):
        print(f"  선 {k:34s} {v}")
    for k, v in sorted(nc.items(), key=lambda x: (x[0] == "none", -x[1])):
        print(f"  노드 {k:33s} {v}")
    print(f"  이유 없음: 선 {ec.get('none', 0)} · 노드 {nc.get('none', 0)}")
    fw = fan_why(g, s)
    if fw:
        fc = collections.Counter(fw.values())
        print(f"  가상 펼침 짝 안 지남 {len(fw)}: " + " · ".join(f"{k} {v}" for k, v in fc.most_common()))
        if verbose:
            for p, k in sorted(fw.items(), key=lambda x: x[1]):
                print("    펼침", k, g.nodes[p[0]]["name"], "->", g.nodes[p[1]]["name"] if p[1] in g.nodes else p[1])
    if verbose or ec.get("none") or nc.get("none"):
        for p, k in sorted(w["edges"].items()):
            if k == "none":
                st, sites = s["unrun_lines"][p]
                print("    선", g.nodes[p[0]]["name"], "->", g.nodes[p[1]]["name"] if p[1] in g.nodes else p[1], st,
                      ",".join("%s:%d" % (f, a) for f, a, _ in sites[:2]))
        for n, k in sorted(w["nodes"].items()):
            if k == "none":
                print("    노드", g.nodes[n]["name"], g.nodes[n].get("file", ""), g.nodes[n].get("line", ""))
    return w


def report(trace_dir, verbose=False):
    import callgraph
    import inventory
    inv = inventory.Inventory()
    g = callgraph.build(inv)
    canon = lambda p: inv.files[p].canon if p in inv.files else p
    EXEC_LINES.clear()
    EXEC_LINES.update(load_exec_lines(trace_dir, canon))
    symf = os.path.join(trace_dir, "sym.json")
    out = []
    if os.path.exists(symf):
        sym = json.load(open(symf))
        out.append(("C++", compare_cpp(g, sym, canon), sum(sym["procs"].values())))
    else:
        print(f"C++: {symf} 없음 — 리눅스에서 symbolize 를 먼저 돌린다")
    rows, nfiles = load_py_rows(trace_dir)
    out.append(("Python", compare_py(g, rows), nfiles))
    if EXEC_LINES:
        print(f"줄 단위 실행 기록(lines.json): 줄 {len(EXEC_LINES)}")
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
            print(f"  안 돈 노드 {len(s['unran'])}:")
            for n in s["unran"]:
                print("    ", n, g.nodes[n].get("file", ""), g.nodes[n].get("line", ""))
    ev = load_evidence()
    used = set()
    for name, s, _ in out:
        used |= print_why(g, name, s, ev, verbose)["used"]
    stale = stale_evidence(ev, used)
    print(f"\n근거 장부 칸 {len(ev['edges']) + len(ev['nodes'])} · 쓰이지 않은 칸 {len(stale)}")
    for e in stale:
        print("    쓰이지 않은 근거:", e.get("caller") or e.get("node"), "->", e.get("callee", ""), e.get("at", ""))
    return out


def merge(out, dirs):
    """판마다(컨테이너마다) 심볼화한 기록 폴더 여럿 → 하나. sym.json 의 짝은 이어 붙이고 프로세스 수는 더하고,
    Python 기록(p-*.txt)은 폴더 번호를 붙여 잇는다(다른 컨테이너의 같은 pid 가 겹치지 않게)"""
    os.makedirs(out, exist_ok=True)
    rows, procs, copies = [], collections.Counter(), {}
    for k, d in enumerate(dirs):
        f = os.path.join(d, "sym.json")
        if os.path.exists(f):
            sym = json.load(open(f))
            rows += sym["rows"]
            procs.update(sym["procs"])
            copies.update(sym.get("copies", {}))
        for p in glob.glob(os.path.join(d, "p-*.txt")):
            dst = os.path.join(out, "p-%d%s" % (k, os.path.basename(p)[1:]))
            if not os.path.exists(dst):
                os.link(p, dst)
    json.dump({"rows": rows, "procs": procs, "copies": copies}, open(os.path.join(out, "sym.json"), "w"))
    print(f"{len(dirs)} 폴더 → {out}: C++ 짝 {len(rows)}, 프로세스 {sum(procs.values())}, Python 기록 {len(glob.glob(os.path.join(out, 'p-*.txt')))}")


if __name__ == "__main__":
    if len(sys.argv) >= 4 and sys.argv[1] == "merge":
        merge(sys.argv[2], sys.argv[3:])
    elif len(sys.argv) >= 3 and sys.argv[1] == "symbolize":
        symbolize(sys.argv[2], sys.argv[sys.argv.index("-o") + 1] if "-o" in sys.argv else
                  os.path.join(sys.argv[2], "sym.json"))
    elif len(sys.argv) >= 2:
        report(sys.argv[1], "-v" in sys.argv)
