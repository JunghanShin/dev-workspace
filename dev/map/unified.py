"""통합 연결도(dev/map) — 스튜디오 `studio_call_graph.py` 기준: 모든 우리 파일·함수가 노드, 통로는 마디.

노드
  함수      C++(libclang)·Python(pygraph)·JS(js_ast.js)·셸 함수(`path::f`)
  파일      모든 우리 파일 `path::<module>` — Python·JS 는 맨 위 코드, C++·셸·CMake·JSON·설정은 파일 자체
  통로 마디 `통로:<종류>:<이름>` — 주는 함수 → 마디 → 받는 함수. 부르기 선과 섞지 않는다(chan_edges)
선(how) — 부르기: callgraph 의 것 + 셸 name(함수 부르기)
          파일: include·import·cmake(add_subdirectory)·builds(CMake 가 소스를 빌드)·defines(파일 → 그 안 함수)·
                generated(CMake 가 만들어 넣는 코드가 부르는 함수)
          script_ref: 셸 글에 다른 스크립트 이름이 나옴(대개 실행, 일부는 안내 글·주석 — 실행인지는 가르지 않는다)
          통로: give·take·decl, launch 마디 → 그 실행 파일의 main(entry)
"""
import collections
import os
import re

import callgraph
import channels as channels_mod
import inventory
import modmap

SH_DEF = re.compile(r"^(\s*)(?:function\s+)?([A-Za-z_][\w-]*)\s*\(\)\s*(\{)?")
CMAKE_TGT = re.compile(r"\b(add_executable|add_library|target_sources)\s*\(\s*([\w${}.-]+)([^)]*)\)", re.S)
SCRIPT_REF = re.compile(r"(?<![\w/.-])((?:[\w.${}-]+/)*[\w-]+\.(?:sh|py))\b")


class Unified:
    def __init__(self):
        self.nodes = {}
        self.edges = collections.Counter()       # (src, dst, how) 부르기·파일 선
        self.chan_edges = collections.Counter()  # (src, dst, how) 통로 선
        self.miss = collections.defaultdict(list)
        self.notes = []
        self._by_file = collections.defaultdict(list)

    def node(self, nid, **kw):
        if nid not in self.nodes:
            self.nodes[nid] = kw
            if kw.get("file"):
                self._by_file[kw["file"]].append(nid)
        return nid

    def node_at(self, path, line):
        """그 줄을 품은 가장 안쪽 노드(함수), 없으면 파일 노드."""
        best = None
        for nid in self._by_file.get(path, ()):
            n = self.nodes[nid]
            if n.get("kind") in ("file", "channel") or n.get("name") == "<module>":
                continue
            if n["line"] <= line <= n["end"] and (best is None or n["end"] - n["line"] < best[0]):
                best = (n["end"] - n["line"], nid)
        return best[1] if best else f"{path}::<module>"


def file_id(path):
    return f"{path}::<module>"


def build(inv=None, cpp_json=None, js_json=None):
    inv = inv or inventory.Inventory()
    U = Unified()
    g = callgraph.build(inv, cpp_json=cpp_json, js_json=js_json)
    U.notes += g.notes
    U.calls = g
    for nid, n in g.nodes.items():
        U.node(nid, **n)
    for k, v in g.edges.items():
        U.edges[k] += v
    for shape, items in g.miss.items():
        U.miss[shape] += items
    ours = [f for f in inv.files.values() if f.kind == "ours"]
    for nid, n in U.nodes.items():
        if n.get("name") == "<module>":
            n["kind"] = "file"  # Python·JS 맨 위 코드 노드 = 파일 노드
    for f in ours:
        U.node(file_id(f.path), name="<module>", file=f.path, line=1, end=10 ** 6, module=f.module, lang=f.lang, kind="file")
    _defines(U)
    _file_edges(U, inv)
    _shell(U, inv)
    _cmake(U, inv)
    _channels(U, inv)
    return U


def _defines(U):
    """C++ 파일 → 그 파일에 정의된 함수(람다·안쪽은 품은 함수가 이미 품는다). Python·JS 는 그래프가 이미 잇는다."""
    for nid, n in list(U.nodes.items()):
        if n.get("lang") == "cpp" and n.get("kind") != "file" and file_id(n["file"]) in U.nodes:
            U.edges[(file_id(n["file"]), nid, "defines")] += 1


def _file_edges(U, inv):
    mg = modmap.build(inv)
    for src, dst, kind in mg.file_edges:
        if file_id(src) in U.nodes and file_id(dst) in U.nodes:
            U.edges[(file_id(src), file_id(dst), kind)] += 1


def _sh_funcs(U, path, lines):
    funcs = {}
    for i, ln in enumerate(lines, 1):
        m = SH_DEF.match(ln)
        if not m or ln.lstrip().startswith("#"):
            continue
        indent, name = m.group(1), m.group(2)
        end = i
        rest = ln[m.end():]
        if rest.count("{") + (1 if m.group(3) else 0) > rest.count("}"):
            for j in range(i + 1, len(lines) + 1):
                if re.match(r"^" + re.escape(indent) + r"\}", lines[j - 1]):
                    end = j
                    break
            else:
                U.miss["sh.func_end"].append((path, i, name))
        funcs[name] = U.node(f"{path}::{name}", name=name, file=path, line=i, end=end, module=inventory_module(U, path),
                             lang="sh", kind="function")
        U.edges[(U.node_at(path, i) if U.node_at(path, i) != funcs[name] else file_id(path), funcs[name], "defines")] += 1
    return funcs


def inventory_module(U, path):
    n = U.nodes.get(file_id(path))
    return n["module"] if n else "?"


def _shell(U, inv):
    by_base = collections.defaultdict(list)
    for p, f in inv.files.items():
        if f.kind == "ours":
            by_base[os.path.basename(p)].append(p)
    for f in inv.files.values():
        if f.kind != "ours" or f.lang != "sh":
            continue
        raw = inv.read(f.path).split("\n")
        lines = [re.sub(r"(^|\s)#(?![!{]).*$", r"\1", ln) for ln in raw]
        funcs = _sh_funcs(U, f.path, raw)
        wvars, wfuncs, wlit = _worker_dir_vars(lines, funcs, U)
        if funcs:
            alt = "|".join(re.escape(n) for n in sorted(funcs, key=len, reverse=True))
            call_re = re.compile(r"(?:^\s*|[;&|({!`]\s*|\$\(\s*|\b(?:then|do|else|if|while|until|time|exec|!)\s+)(" +
                                 alt + r")(?=\s|$|;|\)|\||&|`)")
            word_re = re.compile(r"(?<![\w$/.-])(" + alt + r")(?![\w-])")
        for i, ln in enumerate(lines, 1):
            if funcs:
                d = SH_DEF.match(ln)
                called = set()
                for m in call_re.finditer(ln):
                    if d and d.group(2) == m.group(1) and m.start(1) == ln.find(m.group(1)):
                        continue  # 정의 줄 자체
                    U.edges[(U.node_at(f.path, i), funcs[m.group(1)], "name")] += 1
                    called.add(m.start(1))
                # 함수 이름을 값으로 넘김: 함수 부르기·trap 의 인자 자리만(until_ok 5 api_ok · trap stop_all INT)
                spans = [(m.end(1), _seg_end(ln, m.end(1))) for m in call_re.finditer(ln)]
                spans += [(m.end(), _seg_end(ln, m.end())) for m in re.finditer(r"\btrap\b", ln)]
                bare = re.sub(r'"[^"]*"|\'[^\']*\'', lambda q: " " * len(q.group(0)), ln)  # 따옴표 안 글은 이름 넘김 아님
                for m in word_re.finditer(bare):
                    if m.start(1) in called or not any(a <= m.start(1) < b for a, b in spans):
                        continue
                    U.edges[(U.node_at(f.path, i), funcs[m.group(1)], "ref")] += 1
                for m in re.finditer(r"declare\s+-F\b.*?grep\s+['\"]\^([\w-]+)['\"]", ln):  # 이름 앞마디로 모아 부름
                    for name, fid in funcs.items():
                        if name.startswith(m.group(1)):
                            U.edges[(U.node_at(f.path, i), fid, "ref")] += 1
            for m in SCRIPT_REF.finditer(ln):
                ref = m.group(1)
                cands = by_base.get(os.path.basename(ref), [])
                # 이 스크립트가 쓰는 파일(cat > "…/prepare.sh" <<EOF): 부르는 것이 아니라 만든다
                if re.search(r'>\s*"?[^\s"]*$', ln[:m.start(1)]):
                    continue
                # 워커 폴더를 도는 변수(for wdir in …/workers/*/, W="$ROOT/workers/$NAME")나 그 변수로 경로를 만드는
                # 함수(worker_file) 자리: 워커마다의 파일 — 저장소의 모든 워커 파일로 펼친다(가상 펼침과 같은 뜻)
                pre = ln[:m.start(1)]
                in_worker = any(re.search(r"\$\{?" + v + r"\b", ln) for v in wvars) or \
                    any(re.search(r"(?:^|[\s;(`$])" + re.escape(w) + r"\b", pre) for w in wfuncs)
                wcands = [c for c in cands if WORKER_FILE.match(c)]
                fixed = {wlit[v] for v in wvars if v in wlit and re.search(r"\$\{?" + v + r"\b", ln)}
                if fixed:
                    wcands = [c for c in wcands if any(c.startswith(d + "/") for d in fixed)]
                if re.search(r'(?:==\s*_\*\s*\]\]\s*&&\s*continue|!=\s*_\*)', "\n".join(lines)):
                    wcands = [c for c in wcands if not c.split("/")[1].startswith("_")]  # 틀(_template)은 건너뛰는 고리
                if in_worker and wcands:
                    for c in wcands:
                        if c != f.path:
                            U.edges[(U.node_at(f.path, i), file_id(c), "script_fan")] += 1
                    continue
                if "${" in ref or "$" in ref.split("/")[-1]:
                    U.miss["sh.script_dynamic"].append((f.path, i, ref))
                    continue
                if not cands:
                    continue  # 저장소 밖(시스템 스크립트)·만들어지는 파일
                tail = [c for c in cands if c.endswith(ref.lstrip("./"))] or cands
                if len(tail) > 1:
                    here = [c for c in tail if os.path.dirname(c) == os.path.dirname(f.path)]
                    tail = here or tail
                if len(tail) > 1 and not in_worker:
                    # 워커 폴더가 아닌 자리(풀어 놓은 제품 묶음의 install.sh): 워커마다의 파일을 뺀 하나
                    other = [c for c in tail if not WORKER_FILE.match(c)]
                    tail = other if len(other) == 1 else tail
                if len(tail) > 1:
                    U.miss["sh.script_ambiguous"].append((f.path, i, ref + " → " + ", ".join(tail[:3])))
                    continue
                if tail[0] != f.path:
                    U.edges[(U.node_at(f.path, i), file_id(tail[0]), "script_ref")] += 1


WORKER_FILE = re.compile(r"^workers/[^/]+/workspace/[^/]+$")


def _worker_dir_vars(lines, funcs, U):
    """워커 폴더를 담는 셸 변수(대입·for 목록에 workers/ 가 있음)와 그 변수로 경로를 만드는 함수 이름."""
    wvars = set()
    for ln in lines:
        for m in re.finditer(r"\bfor\s+(\w+)\s+in\s+([^;\n]*)", ln):
            if "workers/" in m.group(2):
                wvars.add(m.group(1))
        for m in re.finditer(r"(?:^|[\s;&(])(?:local\s+)?(\w+)=(\S*)", ln):
            if "workers/" in m.group(2):
                wvars.add(m.group(1))
    # 고정 폴더(T="$ROOT/workers/_template")와 그 폴더를 통째로 복사해 채운 변수(cd "$T" && tar … | (cd "$W" && tar x)):
    # 새로 만든 워커의 파일은 틀의 파일이다
    lit = {}
    for ln in lines:
        for m in re.finditer(r"(?:^|[\s;&(])(?:local\s+)?(\w+)=\"?[^\s\"]*?(workers/[\w.-]+)\"?(?:\s|$)", ln):
            if "$" not in m.group(2):
                lit[m.group(1)] = m.group(2)
    for ln in lines:
        if re.search(r"\b(?:tar|cp|rsync)\b", ln):
            used = re.findall(r"\$\{?(\w+)", ln)
            src = [v for v in used if v in lit]
            for v in used:
                if v in wvars and v not in lit and src:
                    lit[v] = lit[src[0]]
    wfuncs = set()
    for name, fid in funcs.items():
        n = U.nodes[fid]
        body = "\n".join(lines[n["line"] - 1: n["end"]])
        if any(re.search(r"\$\{?" + v + r"\b", body) for v in wvars) and re.search(r"\becho\b", body):
            wfuncs.add(name)
    return wvars, wfuncs, lit


def _seg_end(ln, i):
    """셸 한 명령의 끝(; | & ) 또는 줄 끝)."""
    m = re.search(r"[;|&)]", ln[i:])
    return i + m.start() if m else len(ln)


def _cmake(U, inv):
    U.exe_sources = collections.defaultdict(set)
    for f in inv.files.values():
        if f.kind != "ours" or f.lang != "cmake":
            continue
        text = re.sub(r"#[^\n]*", "", inv.read(f.path))
        here = os.path.dirname(f.path)
        for m in CMAKE_TGT.finditer(text):
            line = text.count("\n", 0, m.start()) + 1
            for tok in m.group(3).split():
                if tok in ("STATIC", "SHARED", "OBJECT", "INTERFACE", "PRIVATE", "PUBLIC", "MODULE", "EXCLUDE_FROM_ALL"):
                    continue
                if "${" in tok:
                    toks = _cmake_expand(tok.strip('"'), text, here)
                    if toks is None:
                        U.miss["cmake.source_var"].append((f.path, line, tok))
                        continue
                    if not toks:
                        continue  # 빌드 폴더에 만드는 파일(generated 선이 따로 그어짐)
                else:
                    toks = [tok]
                for tok in toks:
                    _cmake_src(U, inv, f, here, m, line, tok)
                continue
        # CMake 가 만들어 넣는 C++ 코드(string(APPEND src "… worker::register_io_files(kFiles) …")): 만든 코드가 부르는 함수
        for m in re.finditer(r'string\(APPEND\s+\w+\s+"((?:[^"\\]|\\.)*)"', text):
            for q in re.finditer(r"((?:\w+::)+\w+)\s*\(", m.group(1)):
                for nid, n in U.nodes.items():
                    if n.get("lang") == "cpp" and n.get("name") == q.group(1) and n.get("kind") not in ("file", "channel"):
                        U.edges[(file_id(f.path), nid, "generated")] += 1


def _cmake_src(U, inv, f, here, m, line, tok):
    if not re.search(r"\.(c|cc|cpp|h|hpp)$", tok):
        return
    src = os.path.normpath(os.path.join(here, tok))
    if src in inv.files and inv.files[src].kind == "copy":
        src = inv.files[src].canon  # 사본(lib/libworker 등)은 원본 노드로
    if file_id(src) in U.nodes:
        U.edges[(file_id(f.path), file_id(src), "builds")] += 1
        if m.group(1) == "add_executable":
            U.exe_sources[m.group(2)].add(src)
    else:
        U.miss["cmake.source_missing"].append((f.path, line, tok))


def _cmake_expand(tok, text, here):
    """소스 칸의 CMake 변수: ${CMAKE_CURRENT_SOURCE_DIR}/x → x, 같은 파일 set(VAR …) 의 값 전부(if/else 갈래 모두),
    빌드 폴더(CMAKE_CURRENT_BINARY_DIR)에 만드는 파일 → [] . 모르면 None."""
    t = tok.replace("${CMAKE_CURRENT_SOURCE_DIR}/", "").replace("${CMAKE_CURRENT_LIST_DIR}/", "")
    if "${" not in t:
        return [t]
    m = re.fullmatch(r"\$\{(\w+)\}", t)
    if not m:
        return None
    vals = [v.group(1).strip() for v in re.finditer(r"\bset\(\s*" + m.group(1) + r"\s+([^)]*)\)", text)]
    if not vals:
        return None
    out = []
    for v in vals:
        for x in v.split():
            x = x.strip('"')
            if "CMAKE_CURRENT_BINARY_DIR" in x or "CMAKE_BINARY_DIR" in x:
                continue
            x = x.replace("${CMAKE_CURRENT_SOURCE_DIR}/", "")
            if "${" in x:
                return None
            out.append(x)
    return out


def _channels(U, inv):
    C = channels_mod.build(inv)
    U.channels = C
    mains = collections.defaultdict(list)
    for nid, n in U.nodes.items():
        if n.get("lang") == "cpp" and n.get("name") == "main":
            mains[n["file"]].append(nid)
    for c in C.ch.values():
        gives = {s.name for s in c.sites if s.role in ("give", "decl")}
        for s in c.sites:
            owner = U.node_at(s.path, s.line) if file_id(s.path) in U.nodes else None
            if owner is None:
                U.miss["chan.site_not_ours"].append((s.path, s.line, f"{c.key}:{s.name}"))
                continue
            targets = [s.name]
            if s.role == "take" and c.matcher and s.name not in gives:
                targets = sorted(gv for gv in gives if c.matcher(s.name, gv)) or [s.name]
            for t in targets:
                cid = U.node(f"통로:{c.key}:{t}", name=t, file="", line=0, end=0, module="", lang="chan", kind="channel",
                             chan=c.key)
                if s.role == "take":
                    U.chan_edges[(cid, owner, "take")] += 1
                else:
                    U.chan_edges[(owner, cid, s.role)] += 1
        if c.key == "launch":
            for name in gives:
                for src in U.exe_sources.get(name, ()):
                    for mn in mains.get(src, ()):
                        U.chan_edges[(f"통로:launch:{name}", mn, "entry")] += 1


# ---------------------------------------------------------------- 보고

def counts(U):
    by_lang = collections.Counter()
    kinds = collections.Counter()
    for n in U.nodes.values():
        kinds[n.get("kind") if n.get("kind") in ("file", "channel") else "function"] += 1
        if n.get("kind") not in ("file", "channel"):
            by_lang[n.get("lang")] += 1
    return kinds, by_lang


def report(U, verbose=False):
    kinds, by_lang = counts(U)
    hows = collections.Counter()
    for (a, b, k), v in U.edges.items():
        hows[k] += 1
    ch_hows = collections.Counter(k for (a, b, k) in U.chan_edges)
    out = [f"노드: 함수 {kinds['function']} · 파일 {kinds['file']} · 통로 마디 {kinds['channel']}",
           "  함수 언어별: " + ", ".join(f"{k} {v}" for k, v in sorted(by_lang.items())),
           f"선(짝): 부르기·파일 {len(U.edges)} · 통로 {len(U.chan_edges)}",
           "  부르기·파일 선 종류: " + ", ".join(f"{k} {v}" for k, v in hows.most_common()),
           "  통로 선 종류: " + ", ".join(f"{k} {v}" for k, v in ch_hows.most_common())]
    extra = {k: v for k, v in U.miss.items() if k.split(".")[0] in ("sh", "cmake", "chan")}
    if extra:
        out.append("못 이은 자리(셸·CMake·통로):")
        for k in sorted(extra):
            out.append(f"  {k:22} {len(extra[k])}")
            if verbose:
                for p, ln, w in extra[k][:12]:
                    out.append(f"      {p}:{ln}  {w}")
    return "\n".join(out + U.notes)
