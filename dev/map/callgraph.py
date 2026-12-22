"""함수 연결도: C++(cpp_ast.py 가 리눅스에서 뽑은 JSON) + Python(ast) + JS(글 모양).

노드 = 함수·메서드(파이썬은 모듈 맨 위 코드도 '<module>' 노드). 선 = 부르기.
못 이은 자리는 모양별 칸으로 센다(칸 뜻은 SHAPES). 밖(표준 라이브러리·DOM·서드파티)은 놓친 몫이 아니라 따로 센다.

C++ JSON 은 DWMAP_CPP_GRAPH(없으면 docs/audit/cpp_graph.json). 없으면 C++ 는 '못 잼'으로 적는다.
"""
import ast
import builtins
import collections
import json
import os
import re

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
    "py.name_unknown": "Python 이름을 못 찾음(동적·exec 문자열 안 코드 등)",
    "py.value_call": "Python 값 부르기(딕셔너리[키](), 콜백 매개변수, 람다)",
    "js.member_unknown": "JS 넘겨받은 객체의 메서드(ctx.x(), el.x())",
    "js.name_unknown": "JS 이름을 못 찾음",
    "js.value_call": "JS 값 부르기(콜백·배열 원소)",
}


class Graph:
    def __init__(self):
        self.nodes = {}  # id → {name, file, line, end, module, lang}
        self.edges = collections.Counter()  # (src, dst, kind)
        self.miss = collections.defaultdict(list)  # shape → [(file, line, what)]
        self.ext = collections.Counter()  # lang → 밖 부르기 수
        self.notes = []

    def node(self, nid, **kw):
        self.nodes.setdefault(nid, kw)
        return nid


# ---------------------------------------------------------------- C++

def load_cpp(g, path):
    if not path or not os.path.exists(path):
        g.notes.append(f"C++: {path} 없음 — 리눅스에서 dev/map/cpp_ast.py 를 먼저 돌린다")
        return None
    d = json.load(open(path))
    for n in d["nodes"]:
        g.node("c:" + n["usr"], name=n["name"], file=n["file"], line=n["line"], end=n["end"], module=n["module"],
               lang="cpp", mangled=n["mangled"], kind=n["kind"])
    for e in d["edges"]:
        g.edges[("c:" + e["src"], "c:" + e["dst"], e["kind"])] += e["n"]
    known = {n["usr"] for n in d["nodes"]}
    for m in d["misses"]:
        if m["shape"] == "ambiguous" and m.get("owner"):
            outs = [m["what"] + "@" + f for f in m["ref"].split(",") if m["what"] + "@" + f in known]
            if outs:  # 빌드 갈래(예: libworker workspace.cpp ↔ standalone.cpp)마다 정의가 하나씩 — 둘 다 잇는다
                for o in outs:
                    g.edges[("c:" + m["owner"], "c:" + o, "variant")] += 1
                g.variant_sites = getattr(g, "variant_sites", 0) + 1
                continue
        g.miss["cpp." + m["shape"]].append((m["file"], m["line"], m["ref"] or m["what"]))
    for u in d["nodef"]:
        dec = u.get("decl") or [None, 0, u["usr"]]
        g.miss["cpp.nodef"].append((dec[0], dec[1], dec[2]))
    g.ext["cpp"] += d["shapes"].get("ext", 0)
    g.cpp_shapes = d["shapes"]
    g.cpp_tus = len(d["tus"])
    g.cpp_tu_errors = d.get("diag_errors", {})
    return d


# ---------------------------------------------------------------- Python

PY_BUILTINS = set(dir(builtins))


class PyMod:
    def __init__(self, path, tree):
        self.path, self.tree = path, tree
        self.funcs = {}      # 맨 위 함수 이름 → id
        self.classes = {}    # 클래스 이름 → {메서드: id}, 부모 이름들
        self.bases = {}
        self.imports = {}    # 별칭 → ("mod", 경로) | ("name", 경로, 이름) | ("ext", 이름)


def build_python(g, inv):
    by_name = collections.defaultdict(list)
    mods = {}
    for f in inv.files.values():
        if f.lang != "py" or f.kind != "ours" or f.module == "map":
            continue
        try:
            tree = ast.parse(inv.read(f.path), f.path)
        except SyntaxError as e:
            g.notes.append(f"Python 해석 실패 {f.path}: {e}")
            continue
        m = PyMod(f.path, tree)
        mods[f.path] = m
        by_name[os.path.splitext(os.path.basename(f.path))[0]].append(f.path)
    mod_of = lambda p: inventory.module_of(p)  # noqa: E731

    def nid(path, qual):
        return f"p:{path}:{qual}"

    for p, m in mods.items():
        g.node(nid(p, "<module>"), name="<module>", file=p, line=1, end=10 ** 6, module=mod_of(p), lang="py")
        for st in m.tree.body:
            if isinstance(st, (ast.FunctionDef, ast.AsyncFunctionDef)):
                m.funcs[st.name] = g.node(nid(p, st.name), name=st.name, file=p, line=_first(st), end=st.end_lineno,
                                          module=mod_of(p), lang="py")
            elif isinstance(st, ast.ClassDef):
                meths = {}
                for s2 in st.body:
                    if isinstance(s2, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        meths[s2.name] = g.node(nid(p, st.name + "." + s2.name), name=st.name + "." + s2.name, file=p,
                                                line=_first(s2), end=s2.end_lineno, module=mod_of(p), lang="py")
                m.classes[st.name] = meths
                m.bases[st.name] = [b.id if isinstance(b, ast.Name) else (b.attr if isinstance(b, ast.Attribute) else "?")
                                    for b in st.bases]
        for st in ast.walk(m.tree):
            if isinstance(st, ast.Import):
                for a in st.names:
                    nm = a.name.split(".")[0]
                    tgt = _pick(by_name.get(nm, []), p)
                    m.imports[a.asname or nm] = ("mod", tgt) if tgt else ("ext", nm)
            elif isinstance(st, ast.ImportFrom) and st.module:
                nm = st.module.split(".")[0]
                tgt = _pick(by_name.get(nm, []), p)
                for a in st.names:
                    m.imports[a.asname or a.name] = ("name", tgt, a.name) if tgt else ("ext", nm)

    def resolve_class_method(path, cls, meth, depth=0):
        m = mods[path]
        if cls in m.classes and meth in m.classes[cls]:
            return m.classes[cls][meth], False
        outside = False
        for b in m.bases.get(cls, []):
            if b in m.classes:
                r, o = resolve_class_method(path, b, meth, depth + 1)
                if r:
                    return r, False
                outside |= o
            elif b in m.imports and m.imports[b][0] == "name" and depth < 5:
                tp = m.imports[b][1]
                r, o = resolve_class_method(tp, m.imports[b][2], meth, depth + 1) if tp in mods else (None, True)
                if r:
                    return r, False
                outside |= o
            elif b != "object":
                outside = True
        return None, outside

    meth_index = collections.defaultdict(list)
    class_at = {}
    for p, m in mods.items():
        for cname, meths in m.classes.items():
            class_at.setdefault(cname, p)
            for mn, mid in meths.items():
                if not mn.startswith("__"):
                    meth_index[mn].append(mid)
    var_types, attr_types = {}, {}

    def ctor_type(p, call):
        if not isinstance(call, ast.Call):
            return None
        f = call.func
        m = mods[p]
        if isinstance(f, ast.Name):
            if f.id in m.classes:
                return (p, f.id)
            imp = m.imports.get(f.id)
            if imp and imp[0] == "name" and imp[1] in mods and imp[2] in mods[imp[1]].classes:
                return (imp[1], imp[2])
        if isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name):
            imp = m.imports.get(f.value.id)
            if imp and imp[0] == "mod" and imp[1] in mods and f.attr in mods[imp[1]].classes:
                return (imp[1], f.attr)
        return None
    for p, m in mods.items():
        for cname in m.classes:
            pass
        for top in ast.walk(m.tree):
            if isinstance(top, ast.ClassDef):
                for st in ast.walk(top):
                    if isinstance(st, ast.Assign):
                        ct = ctor_type(p, st.value)
                        for tg in st.targets:
                            if ct and isinstance(tg, ast.Attribute) and isinstance(tg.value, ast.Name) and tg.value.id in ("self", "cls"):
                                attr_types[(p, top.name, tg.attr)] = ct
        for fdef in ast.walk(m.tree):
            if isinstance(fdef, (ast.FunctionDef, ast.AsyncFunctionDef)):
                cls = next((c for c, ms in m.classes.items() if fdef.name in ms and ms[fdef.name] == nid(p, c + "." + fdef.name)
                            and any(x is fdef for x in ast.walk(_class_node(m.tree, c)))), None)
                owner = nid(p, (cls + "." if cls else "") + fdef.name)
                for st in ast.walk(fdef):
                    if isinstance(st, ast.Assign):
                        ct = ctor_type(p, st.value)
                        if ct:
                            for tg in st.targets:
                                if isinstance(tg, ast.Name):
                                    var_types[(owner, tg.id)] = ct
                    elif isinstance(st, (ast.With, ast.AsyncWith)):
                        for it in st.items:
                            ct = ctor_type(p, it.context_expr)
                            if ct and isinstance(it.optional_vars, ast.Name):
                                var_types[(owner, it.optional_vars.id)] = ct

    for p, m in mods.items():
        def target_of_name(name, local_defs):
            if name in local_defs:
                return local_defs[name]
            if name in m.funcs:
                return m.funcs[name]
            if name in m.classes:
                return m.classes[name].get("__init__") or "class"
            if name in m.imports:
                imp = m.imports[name]
                if imp[0] == "name" and imp[1] in mods:
                    tm = mods[imp[1]]
                    if imp[2] in tm.funcs:
                        return tm.funcs[imp[2]]
                    if imp[2] in tm.classes:
                        return tm.classes[imp[2]].get("__init__") or "class"
                    return None
                return "ext"
            if name in PY_BUILTINS:
                return "ext"
            return None

        def walk(owner, body_nodes, cls, local_defs, ext_vars):
            for node in body_nodes:
                for sub in _py_iter(node):
                    if isinstance(sub, ast.Assign) and isinstance(sub.value, ast.Call):
                        t = _py_call_root(sub.value.func)
                        if t and (t in m.imports and m.imports[t][0] == "ext" or t in PY_BUILTINS):
                            for tg in sub.targets:
                                if isinstance(tg, ast.Name):
                                    ext_vars.add(tg.id)
                        elif isinstance(sub.value.func, ast.Name) and sub.value.func.id in m.classes:
                            for tg in sub.targets:
                                if isinstance(tg, ast.Name):
                                    ext_vars.discard(tg.id)
                    if not isinstance(sub, ast.Call):
                        continue
                    fn = sub.func
                    ln = sub.lineno
                    if isinstance(fn, ast.Name):
                        t = target_of_name(fn.id, local_defs)
                        if t == "ext" or t == "class":
                            g.ext["py"] += 1
                        elif t:
                            g.edges[(owner, t, "direct")] += 1
                        elif fn.id in local_params.get(owner, set()):
                            g.miss["py.value_call"].append((p, ln, fn.id + "()"))
                        else:
                            g.miss["py.name_unknown"].append((p, ln, fn.id))
                    elif isinstance(fn, ast.Attribute):
                        v = fn.value
                        if isinstance(v, ast.Name) and v.id in ("self", "cls") and cls:
                            t, outside = resolve_class_method(p, cls, fn.attr)
                            if t:
                                g.edges[(owner, t, "method")] += 1
                            elif outside:
                                g.ext["py"] += 1  # 저장소 밖 부모(unittest.TestCase 등)의 메서드
                            else:
                                g.miss["py.self_missing"].append((p, ln, "self." + fn.attr))
                        elif isinstance(v, ast.Name) and v.id in m.imports:
                            imp = m.imports[v.id]
                            if imp[0] == "mod" and imp[1] in mods:
                                tm = mods[imp[1]]
                                t = tm.funcs.get(fn.attr) or (tm.classes.get(fn.attr, {}).get("__init__") if fn.attr in tm.classes else None)
                                if t:
                                    g.edges[(owner, t, "direct")] += 1
                                elif fn.attr in tm.classes:
                                    g.ext["py"] += 1
                                else:
                                    g.miss["py.name_unknown"].append((p, ln, v.id + "." + fn.attr))
                            else:
                                g.ext["py"] += 1
                        elif isinstance(v, ast.Name) and (v.id in ext_vars or v.id in PY_BUILTINS):
                            g.ext["py"] += 1
                        elif isinstance(v, (ast.Constant, ast.JoinedStr, ast.List, ast.Dict, ast.ListComp, ast.Tuple, ast.Set)):
                            g.ext["py"] += 1  # "..".join, [..].append 등
                        elif isinstance(v, ast.Attribute) and _py_call_root(v) in m.imports and m.imports[_py_call_root(v)][0] == "ext":
                            g.ext["py"] += 1  # os.path.join 등
                        else:
                            vt = None
                            if isinstance(v, ast.Name):
                                vt = var_types.get((owner, v.id))
                            elif isinstance(v, ast.Attribute) and isinstance(v.value, ast.Name) and v.value.id == "self" and cls:
                                vt = attr_types.get((p, cls, v.attr))
                            if vt:
                                tp, tc = vt
                                t, outside = resolve_class_method(tp, tc, fn.attr)
                                if t:
                                    g.edges[(owner, t, "method")] += 1
                                    continue
                            if fn.attr in BUILTIN_METHS:
                                g.miss["py.attr_builtin_like"].append((p, ln, _short(ast.unparse(fn))))
                            else:
                                shape = "py.attr_one_candidate" if len(meth_index.get(fn.attr, [])) == 1 else "py.attr_unknown"
                                g.miss[shape].append((p, ln, _short(ast.unparse(fn))))
                    else:
                        g.miss["py.value_call"].append((p, ln, _short(ast.unparse(fn))))

        local_params = {}

        def func_walk(fdef, cls, owner):
            local_params[owner] = {a.arg for a in fdef.args.args + fdef.args.kwonlyargs}
            local_defs = {}
            for st in ast.walk(fdef):
                if st is not fdef and isinstance(st, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    local_defs[st.name] = owner  # 안쪽 함수는 품은 함수의 것으로
            walk(owner, fdef.body, cls, local_defs, set())

        top = []
        for st in m.tree.body:
            if isinstance(st, (ast.FunctionDef, ast.AsyncFunctionDef)):
                func_walk(st, None, m.funcs[st.name])
            elif isinstance(st, ast.ClassDef):
                for s2 in st.body:
                    if isinstance(s2, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        func_walk(s2, st.name, m.classes[st.name][s2.name])
                    else:
                        top.append(s2)
            else:
                top.append(st)
        local_params[nid(p, "<module>")] = set()
        walk(nid(p, "<module>"), top, None, {}, set())
        # 문자열 안 코드(시험이 띄우는 작은 워커 스크립트)는 해석하지 않는다 — 칸으로
        for st in ast.walk(m.tree):
            if isinstance(st, ast.Constant) and isinstance(st.value, str) and "\nimport " in st.value and "def " not in st.value[:0]:
                g.miss["py.name_unknown"].append((p, st.lineno, "문자열 안 Python 코드(실행 때만 보임)"))


def _first(fdef):
    """데코레이터 줄부터(실행 기록의 co_firstlineno 와 같게)."""
    return min([fdef.lineno] + [d.lineno for d in fdef.decorator_list])


def _short(text, n=60):
    """긴 부르기 글은 앞과 끝(부른 이름)을 남긴다 — 실행 대조가 끝 이름으로 맞춘다."""
    text = " ".join(text.split())
    return text if len(text) <= n else text[:22] + "…" + text[-(n - 23):]


def _class_node(tree, name):
    for st in tree.body:
        if isinstance(st, ast.ClassDef) and st.name == name:
            return st
    return ast.Module(body=[], type_ignores=[])


BUILTIN_METHS = (set(dir(dict)) | set(dir(list)) | set(dir(str)) | set(dir(bytes)) | set(dir(set)) |
                 {"group", "groups", "groupdict", "span", "match", "search", "findall", "finditer", "sub", "read", "write",
                  "readline", "readlines", "flush", "close", "seek", "sendall", "send", "recv", "connect", "settimeout",
                  "setsockopt", "bind", "listen", "accept", "makefile", "shutdown", "fileno", "wait", "poll", "communicate",
                  "kill", "terminate", "start", "join", "is_set", "set", "is_alive", "acquire", "release", "put", "get_nowait",
                  "put_nowait", "exists", "is_file", "is_dir", "mkdir", "unlink", "getresponse", "request", "getheader",
                  "dumps", "loads", "decode", "encode", "total_seconds", "timestamp", "isoformat", "hexdigest", "digest",
                  "update", "items", "keys", "values", "copy", "setdefault", "extractall", "getmembers", "add", "addfile",
                  "recvfrom", "sendto", "getsockname", "setblocking", "register", "unregister", "modify", "assertEqual",
                  "assertTrue", "assertIn", "assertFalse", "assertIsNone", "assertRaises", "assertNotIn", "fail"})


def _pick(cands, here):
    if not cands:
        return None
    same = [c for c in cands if os.path.dirname(c) == os.path.dirname(here)]
    return (same or sorted(cands))[0]


def _py_call_root(fn):
    while isinstance(fn, ast.Attribute):
        fn = fn.value
    return fn.id if isinstance(fn, ast.Name) else None


def _py_iter(node):
    """함수 몸 걷기 — 안쪽 def·class 몸도 품은 함수 것으로 센다"""
    yield from ast.walk(node)


# ---------------------------------------------------------------- JS

JS_GLOBALS = {"document", "window", "Math", "JSON", "Object", "Array", "Number", "String", "Promise", "console", "Date",
              "Set", "Map", "fetch", "setTimeout", "clearTimeout", "setInterval", "clearInterval", "encodeURIComponent",
              "decodeURIComponent", "navigator", "location", "history", "localStorage", "sessionStorage", "EventSource",
              "URL", "URLSearchParams", "Blob", "AbortController", "Intl", "Boolean", "parseInt", "parseFloat", "isNaN",
              "requestAnimationFrame", "alert", "confirm", "prompt", "Error", "RegExp", "Symbol", "structuredClone",
              "TextDecoder", "TextEncoder", "crypto", "performance", "Uint8Array", "Float32Array", "addEventListener",
              "getComputedStyle", "matchMedia", "ResizeObserver", "MutationObserver", "queueMicrotask", "atob", "btoa",
              "isFinite", "Reflect", "WeakMap", "RTCPeerConnection", "MediaStream", "FormData", "Response", "Headers",
              "DOMParser", "Image", "Event", "CustomEvent", "KeyboardEvent", "Node", "Element", "HTMLElement"}
JS_KEYWORDS = {"if", "for", "while", "switch", "catch", "function", "return", "typeof", "new", "await", "import",
               "super", "async", "of", "in", "delete", "void", "yield", "else", "do", "try", "export", "class", "throw"}
JS_DEF = re.compile(r'(?m)^\s*(?:export\s+)?(?:default\s+)?(?:async\s+)?function\s*\*?\s*([A-Za-z_$][\w$]*)\s*\(|'
                    r'^\s*(?:export\s+)?(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*(?:async\s+)?(?:function\b|\([^()]*\)\s*=>|[A-Za-z_$][\w$]*\s*=>)|'
                    r'^\s+(?:async\s+)?([A-Za-z_$][\w$]*)\s*\([^()]*\)\s*\{')


def build_js(g, inv):
    files = {f.path: f for f in inv.files.values() if f.lang == "js" and f.kind == "ours"}
    defs = {}      # path → {이름: (줄, 끝줄)}
    imports = {}   # path → {별칭: (경로, 이름|None=네임스페이스)}
    texts = {}
    for p in files:
        raw = inv.read(p)
        t = re.sub(r"/\*.*?\*/", lambda m: re.sub(r"[^\n]", " ", m.group(0)), raw, flags=re.S)
        t = re.sub(r"(?m)(^|[^:\"'`\\])//[^\n]*", r"\1", t)
        t = re.sub(r"`(?:\\.|[^`\\])*`|\"(?:\\.|[^\"\\\n])*\"|'(?:\\.|[^'\\\n])*'",
                   lambda m: m.group(0)[0] + re.sub(r"[^\n]", " ", m.group(0)[1:-1]) + m.group(0)[-1], t)
        texts[p] = (raw, t)
        d = {}
        for m in JS_DEF.finditer(t):
            name = m.group(1) or m.group(2) or m.group(3)
            if not name or name in JS_KEYWORDS:
                continue
            ln = t.count("\n", 0, m.start()) + 1
            end = _js_body_end(t, m.end())
            d.setdefault(name, (ln, t.count("\n", 0, end) + 1))
        if re.search(r'export\s+default\s+(?:async\s+)?function\s*\(|export\s+default\s*\{', t):
            ln = t.count("\n", 0, re.search(r'export\s+default', t).start()) + 1
            d.setdefault("default", (ln, ln))
        defs[p] = d
        im = {}
        for m in re.finditer(r'import\s*\{([^}]*)\}\s*from\s*"([^"]+)"', raw):
            tgt = "ui/web" + m.group(2) if m.group(2).startswith("/") else os.path.normpath(os.path.join(os.path.dirname(p), m.group(2)))
            for part in m.group(1).split(","):
                part = part.strip()
                if not part:
                    continue
                a, _, b = part.partition(" as ")
                im[(b or a).strip()] = (tgt, a.strip())
        for m in re.finditer(r'import\s*\*\s*as\s+(\w+)\s+from\s*"([^"]+)"', raw):
            tgt = "ui/web" + m.group(2) if m.group(2).startswith("/") else os.path.normpath(os.path.join(os.path.dirname(p), m.group(2)))
            im[m.group(1)] = (tgt, None)
        imports[p] = im
    for p, d in defs.items():
        mod = inventory.module_of(p)
        g.node(f"j:{p}:<module>", name="<module>", file=p, line=1, end=10 ** 6, module=mod, lang="js")
        for name, (ln, end) in d.items():
            g.node(f"j:{p}:{name}", name=name, file=p, line=ln, end=end, module=mod, lang="js")
    for p, (raw, t) in texts.items():
        d, im = defs[p], imports[p]
        spans = sorted(((ln, end, name) for name, (ln, end) in d.items()), key=lambda x: (x[0], -x[1]))

        def owner_at(line):
            best = None
            for ln, end, name in spans:
                if ln <= line <= end and (best is None or ln >= best[0]):
                    best = (ln, end, name)
            return f"j:{p}:{best[2]}" if best else f"j:{p}:<module>"
        for m in re.finditer(r'(?<![\w$.])([A-Za-z_$][\w$]*)\s*(?:\?\.)?\(|([A-Za-z_$][\w$]*)\s*\??\.\s*([A-Za-z_$][\w$]*)\s*\(', t):
            line = t.count("\n", 0, m.start()) + 1
            own = owner_at(line)
            if m.group(1):
                n = m.group(1)
                if n in JS_KEYWORDS:
                    continue
                pre = t[max(0, m.start() - 12): m.start()]
                if re.search(r'function\s*\*?\s*$|^\s*$', pre) and re.match(r'\s*\([^()]*\)\s*\{', t[m.end() - 1: m.end() + 80]) and n in d:
                    continue  # 정의 자리
                if n in d:
                    g.edges[(own, f"j:{p}:{n}", "direct")] += 1
                elif n in im and im[n][1]:
                    tp, tn = im[n]
                    if tn in defs.get(tp, {}):
                        g.edges[(own, f"j:{tp}:{tn}", "direct")] += 1
                    else:
                        g.miss["js.name_unknown"].append((p, line, n + " ← " + tp))
                elif n in JS_GLOBALS:
                    g.ext["js"] += 1
                else:
                    g.miss["js.value_call"].append((p, line, n + "()"))
            else:
                obj, meth = m.group(2), m.group(3)
                if obj in im and im[obj][1] is None:
                    tp = im[obj][0]
                    if meth in defs.get(tp, {}):
                        g.edges[(own, f"j:{tp}:{meth}", "direct")] += 1
                    else:
                        g.miss["js.name_unknown"].append((p, line, obj + "." + meth))
                elif obj in JS_GLOBALS or obj in ("this",) and meth in d:
                    if obj == "this" and meth in d:
                        g.edges[(own, f"j:{p}:{meth}", "method")] += 1
                    else:
                        g.ext["js"] += 1
                else:
                    g.miss["js.member_unknown"].append((p, line, obj + "." + meth))


def _js_body_end(t, start):
    i = t.find("{", start)
    if i < 0 or i - start > 200:
        nl = t.find("\n", start)
        return nl if nl > 0 else len(t)
    depth = 0
    for j in range(i, len(t)):
        if t[j] == "{":
            depth += 1
        elif t[j] == "}":
            depth -= 1
            if depth == 0:
                return j
    return len(t)


# ---------------------------------------------------------------- 묶기·보고

def build(inv, cpp_json=None):
    g = Graph()
    cpp_json = cpp_json or os.environ.get("DWMAP_CPP_GRAPH") or os.path.join(inventory.ROOT, "docs", "audit", "cpp_graph.json")
    load_cpp(g, cpp_json)
    build_python(g, inv)
    build_js(g, inv)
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
