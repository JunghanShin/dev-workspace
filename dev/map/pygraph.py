"""Python 함수 연결도(dev/map) — 스튜디오 `studio_call_graph.py` 와 같은 모양.

노드: `경로::qualname` — 맨 위 함수 `f`, 메서드 `C.m`, 안쪽 함수 `f.<locals>.g`, 모듈 맨 위 코드 `<module>`.
선(how):
  name     같은 파일·감싼 함수의 이름, import 한 이름
  module   `모듈.함수()`·`모듈.클래스()`
  class    `클래스()` → `__init__`(조상까지)
  self     `self.m()`·`cls.m()` → 그 클래스·조상의 m, 그리고 m 을 덮어쓴 자손(override)
  super    `super().m()` → 조상의 m
  local    형을 아는 지역 이름의 `x.m()` — `x = 클래스(…)`·`with 클래스(…) as x`·`x: 클래스`·매개변수 형 주석
  attr     형을 아는 속성의 `self.x.m()` — `self.x = 클래스(…)`
  ret      돌려주는 형을 아는 부르기 결과의 `f(…).m()` — `-> 클래스` 주석 또는 `return 클래스(…)`
  ref      함수를 값으로 넘김(`Thread(target=f)`·콜백 등록)
  defines  품은 쪽 → 정의(부르기 아님)
못 이은 자리(칸): attr_builtin_like · attr_one_candidate · attr_unknown · param_call · name_unknown · value_call ·
  self_missing · code_in_string
"""
import ast
import builtins
import collections
import os

PY_BUILTINS = set(dir(builtins))
BUILTIN_METHS = (set(dir(dict)) | set(dir(list)) | set(dir(str)) | set(dir(bytes)) | set(dir(set)) |
                 {"group", "groups", "groupdict", "span", "match", "search", "findall", "finditer", "sub", "read", "write",
                  "readline", "readlines", "flush", "close", "seek", "sendall", "send", "recv", "connect", "settimeout",
                  "setsockopt", "bind", "listen", "accept", "makefile", "shutdown", "fileno", "wait", "poll", "communicate",
                  "kill", "terminate", "start", "join", "is_set", "set", "is_alive", "acquire", "release", "put", "get_nowait",
                  "put_nowait", "exists", "is_file", "is_dir", "mkdir", "unlink", "getresponse", "request", "getheader",
                  "dumps", "loads", "decode", "encode", "total_seconds", "timestamp", "isoformat", "hexdigest", "digest",
                  "update", "items", "keys", "values", "copy", "setdefault", "extractall", "getmembers", "add", "addfile",
                  "recvfrom", "sendto", "getsockname", "setblocking", "register", "unregister", "modify", "assertEqual",
                  "assertTrue", "assertIn", "assertFalse", "assertIsNone", "assertRaises", "assertNotIn", "fail",
                  "assertGreater", "assertLess", "assertRegex", "assertIsNotNone", "assertGreaterEqual",
                  "assertLessEqual", "assertAlmostEqual", "assertNotEqual", "subTest", "skipTest", "addCleanup",
                  "assertCountEqual", "assertIsInstance", "assertDictEqual", "assertListEqual", "assertSetEqual",
                  "assertRaisesRegex", "assertNotRegex"})
FUNC = (ast.FunctionDef, ast.AsyncFunctionDef)


class PyFile:
    def __init__(self, path, tree):
        self.path, self.tree = path, tree
        self.top = {}        # 이름 → ("def", id) | ("class", key) | ("mod", 경로|None) | ("from", 경로|None, 이름)
        self.mod_id = f"{path}::<module>"


class Cls:
    def __init__(self, key, node, file, scope):
        self.key, self.node, self.file, self.scope = key, node, file, scope
        self.methods = {}    # 이름 → id
        self.bases = []      # 키 또는 "ext"
        self.attrs = {}      # 속성 이름 → 클래스 키
        self.subs = set()


def _first(fdef):
    return min([fdef.lineno] + [d.lineno for d in getattr(fdef, "decorator_list", [])])


def _short(text, n=60):
    text = " ".join(text.split())
    return text if len(text) <= n else text[:22] + "…" + text[-(n - 23):]


def _bound_names(d):
    """함수가 묶는 이름: 매개변수·대입·for·with·except·람다·컴프리헨션 인자."""
    a = d.args
    out = {x.arg for x in a.args + a.kwonlyargs + a.posonlyargs} | ({a.vararg.arg} if a.vararg else set()) | \
          ({a.kwarg.arg} if a.kwarg else set())
    for n in _iter_own(d):
        if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store):
            out.add(n.id)
        elif isinstance(n, ast.Lambda):
            out |= {x.arg for x in n.args.args + n.args.kwonlyargs}
        elif isinstance(n, ast.ExceptHandler) and n.name:
            out.add(n.name)
    return out


def _iter_own(node):
    """node 아래를 돌되 안쪽 def·class 몸에는 들어가지 않는다(그건 그 노드의 것). 람다·컴프리헨션은 품은 함수의 것."""
    stack = list(ast.iter_child_nodes(node))
    while stack:
        n = stack.pop()
        yield n
        if isinstance(n, FUNC):
            stack.extend(n.decorator_list)
            stack.extend(d for d in n.args.defaults + n.args.kw_defaults if d is not None)
            continue
        if isinstance(n, ast.ClassDef):
            stack.extend(n.decorator_list + n.bases)
            continue
        stack.extend(ast.iter_child_nodes(n))


class PyGraph:
    def __init__(self, inv, g):
        self.inv, self.g = inv, g
        self.files = {}
        self.classes = {}           # 키(경로::qual) → Cls
        self.funcs = {}             # id → (PyFile, def 노드, 클래스 키|None, 바깥 스코프 이름표)
        self.by_base = collections.defaultdict(list)
        self.meth_index = collections.defaultdict(list)
        self.returns = {}           # 함수 id → 클래스 키
        self.parent = {}            # 함수 id → 품은 함수 id(또는 <module>)

    # ---------------------------------------------------------------- 모으기
    def collect(self):
        for f in self.inv.files.values():
            if f.lang != "py" or f.kind != "ours":
                continue
            try:
                tree = ast.parse(self.inv.read(f.path), f.path)
            except SyntaxError as e:
                self.g.notes.append(f"Python 해석 실패 {f.path}: {e}")
                continue
            pf = PyFile(f.path, tree)
            self.files[f.path] = pf
            self.by_base[os.path.basename(f.path)[:-3]].append(f.path)
        for pf in self.files.values():
            self.g.node(pf.mod_id, name="<module>", file=pf.path, line=1, end=10 ** 6, module=self.mod_of(pf.path), lang="py")
            self._imports(pf)
            self._defs(pf, pf.tree.body, "", None, pf.mod_id, pf.top)
        for c in self.classes.values():
            c.bases = [self._class_ref(c.file, b, c.scope) or "ext" for b in c.node.bases]
            for b in c.bases:
                if b != "ext":
                    self.classes[b].subs.add(c.key)
        for fid, (pf, d, ck, scope) in self.funcs.items():
            self._return_type(fid, pf, d, ck, scope)
        self.dict_types = {}  # (경로, 사전 이름, 키) → 클래스 — `T["srv"] = Server()` 처럼 모듈 사전에 담은 값
        for pf in self.files.values():
            for st in ast.walk(pf.tree):
                if isinstance(st, ast.Assign) and len(st.targets) == 1 and isinstance(st.targets[0], ast.Subscript):
                    tg = st.targets[0]
                    if isinstance(tg.value, ast.Name) and isinstance(tg.slice, ast.Constant) and isinstance(tg.slice.value, str):
                        t = self._ctor(pf, st.value, pf.top)
                        if t:
                            self.dict_types[(pf.path, tg.value.id, tg.slice.value)] = t
        for c in self.classes.values():
            for fid in c.methods.values():
                self._attr_types(c, fid)
        for _ in range(3):  # `x = C(); return x` 처럼 지역 이름을 돌려주는 함수(사슬이 깊으면 여러 번)
            for fid, (pf, d, ck, scope) in self.funcs.items():
                if fid in self.returns:
                    continue
                rets = [r.value for r in _iter_own(d) if isinstance(r, ast.Return) and isinstance(r.value, ast.Name)]
                if not rets:
                    continue
                vt, _ = self._local_types(pf, d, scope, ck)
                types = {vt.get(r.id) for r in rets}
                if len(types) == 1 and None not in types:
                    self.returns[fid] = types.pop()

    def mod_of(self, path):
        f = self.inv.files.get(path)
        return f.module if f else "?"

    def _module_file(self, pf, dotted):
        last = dotted.split(".")[-1]
        cands = self.by_base.get(last, [])
        if not cands:
            return None
        here = os.path.dirname(pf.path)
        same = [c for c in cands if os.path.dirname(c) == here]
        return (same or cands)[0] if len(same or cands) == 1 or same else sorted(cands)[0]

    def _imports(self, pf):
        for st in ast.walk(pf.tree):
            if isinstance(st, ast.Import):
                for a in st.names:
                    pf.top.setdefault(a.asname or a.name.split(".")[0], ("mod", self._module_file(pf, a.name)))
            elif isinstance(st, ast.ImportFrom) and st.module:
                tf = self._module_file(pf, st.module)
                for a in st.names:
                    pf.top.setdefault(a.asname or a.name, ("from", tf, a.name))

    def _defs(self, pf, body, prefix, cls_key, owner, scope):
        for st in body:
            if isinstance(st, FUNC):
                q = prefix + st.name
                fid = self.g.node(f"{pf.path}::{q}", name=q, file=pf.path, line=_first(st), end=st.end_lineno,
                                  module=self.mod_of(pf.path), lang="py")
                self.g.edges[(owner, fid, "defines")] += 1
                scope[st.name] = ("def", fid)
                inner = {}
                self.funcs[fid] = (pf, st, cls_key, scope)
                self.parent[fid] = owner
                if cls_key:
                    self.classes[cls_key].methods[st.name] = fid
                    self.meth_index[st.name].append(fid)
                self._defs(pf, st.body, q + ".<locals>.", None, fid, inner)
                outer = self.classes[cls_key].scope if cls_key else scope  # 메서드는 클래스 몸 이름을 못 본다
                self.funcs[fid] = (pf, st, cls_key, (outer, inner))
            elif isinstance(st, ast.ClassDef):
                q = prefix + st.name
                key = f"{pf.path}::{q}"
                self.classes[key] = Cls(key, st, pf, scope)
                self.classes[key].owner = owner
                scope[st.name] = ("class", key)
                self._defs(pf, st.body, q + ".", key, owner, {})
            elif isinstance(st, (ast.If, ast.Try, ast.With, ast.For, ast.While)):
                for part in ("body", "orelse", "finalbody", "handlers"):
                    sub = getattr(st, part, [])
                    for s in sub:
                        self._defs(pf, s.body if isinstance(s, ast.ExceptHandler) else [s], prefix, cls_key, owner, scope)

    # ---------------------------------------------------------------- 이름·형 풀기
    def _lookup(self, pf, scope, name, local_only=False):
        """scope: (바깥, 안) 짝을 겹친 사슬 또는 dict."""
        chain = []
        s = scope
        while isinstance(s, tuple):
            chain.append(s[1])
            s = s[0]
        if isinstance(s, dict):
            chain.append(s)
        for d in chain:
            if name in d and not (local_only and d is pf.top):
                return d[name]
        return None if local_only else pf.top.get(name)

    def _from_target(self, ent):
        kind, path, name = ent
        if path is None or path not in self.files:
            return ("ext",)
        t = self.files[path].top.get(name)
        if t and t[0] in ("def", "class"):
            return t
        if t and t[0] == "from":
            return self._from_target(t)
        return ("ext",) if t is None else t

    def _class_ref(self, pf, expr, scope):
        if isinstance(expr, ast.Name):
            ent = self._lookup(pf, scope, expr.id)
            if ent and ent[0] == "from":
                ent = self._from_target(ent)
            return ent[1] if ent and ent[0] == "class" else None
        if isinstance(expr, ast.Attribute) and isinstance(expr.value, ast.Name):
            ent = pf.top.get(expr.value.id)
            if ent and ent[0] == "mod" and ent[1] in self.files:
                t = self.files[ent[1]].top.get(expr.attr)
                return t[1] if t and t[0] == "class" else None
        if isinstance(expr, ast.Constant) and isinstance(expr.value, str):
            return self._class_ref(pf, ast.Name(id=expr.value.split("[")[0]), scope)
        if isinstance(expr, ast.Subscript):  # Optional[X]
            return self._class_ref(pf, expr.slice, scope)
        return None

    def mro(self, key, seen=None):
        seen = seen or set()
        if key in seen or key not in self.classes:
            return []
        seen.add(key)
        out = [key]
        for b in self.classes[key].bases:
            if b != "ext":
                out += self.mro(b, seen)
        return out

    def method(self, key, name):
        """(id|None, 밖 부모가 있나)"""
        outside = False
        for k in self.mro(key):
            c = self.classes[k]
            if name in c.methods:
                return c.methods[name], False
            outside = outside or "ext" in c.bases
        return None, outside

    def overrides(self, key, name):
        out, stack = [], list(self.classes.get(key, Cls(None, None, None, None)).subs if key in self.classes else [])
        seen = set()
        while stack:
            k = stack.pop()
            if k in seen:
                continue
            seen.add(k)
            c = self.classes[k]
            if name in c.methods:
                out.append(c.methods[name])
            stack.extend(c.subs)
        return out

    def _return_type(self, fid, pf, d, ck, scope):
        if d.returns is not None:
            t = self._class_ref(pf, d.returns, scope)
            if t:
                self.returns[fid] = t
                return
        rets = [r.value for r in _iter_own(d) if isinstance(r, ast.Return) and r.value is not None]
        types = {ck if (ck and isinstance(r, ast.Name) and r.id == "self") else self._ctor(pf, r, scope) for r in rets}
        types.discard("ext")
        if len(types) == 1 and None not in types:
            self.returns[fid] = types.pop()

    def _ctor(self, pf, expr, scope):
        if isinstance(expr, ast.Call):
            k = self._class_ref(pf, expr.func, scope)
            if k:
                return k
        return None

    def _attr_types(self, c, fid):
        pf, d, ck, scope = self.funcs[fid]
        for st in _iter_own(d):
            if isinstance(st, (ast.Assign, ast.AnnAssign)):
                tgs = st.targets if isinstance(st, ast.Assign) else [st.target]
                t = self._dict_type(pf, st.value) or self._ctor(pf, st.value, scope) if st.value is not None else None
                if isinstance(st, ast.AnnAssign):
                    t = self._class_ref(pf, st.annotation, scope) or t
                for tg in tgs:
                    if t and isinstance(tg, ast.Attribute) and isinstance(tg.value, ast.Name) and tg.value.id == "self":
                        c.attrs[tg.attr] = t

    # ---------------------------------------------------------------- 부르기
    def calls(self):
        for fid, (pf, d, ck, scope) in self.funcs.items():
            self._walk(pf, fid, d, ck, scope)
        for c in self.classes.values():  # 클래스 몸의 부르기(속성 기본값·데코레이터 인자)는 클래스를 품은 쪽의 것
            body = [st for st in c.node.body if not isinstance(st, (FUNC, ast.ClassDef))]
            if body:
                self._walk(c.file, c.owner, ast.Module(body=body, type_ignores=[]), None, c.scope)
        for pf in self.files.values():
            top = [st for st in pf.tree.body if not isinstance(st, FUNC)]
            mod = ast.Module(body=top, type_ignores=[])
            self._walk(pf, pf.mod_id, mod, None, pf.top)
            for st in ast.walk(pf.tree):
                if isinstance(st, ast.Constant) and isinstance(st.value, str) and "\nimport " in st.value:
                    self.g.miss["py.code_in_string"].append((pf.path, st.lineno, "문자열 안 Python 코드(실행 때만 보임)"))

    def _local_types(self, pf, d, scope, ck):
        """형을 아는 지역 이름(줄 순서대로) — 매개변수 주석·생성자·with·돌려주는 형을 아는 부르기."""
        vtypes = {}
        if isinstance(d, FUNC):
            for x in d.args.args + d.args.kwonlyargs:
                if x.annotation is not None:
                    t = self._class_ref(pf, x.annotation, scope)
                    if t:
                        vtypes[x.arg] = t
        nodes = list(_iter_own(d)) if isinstance(d, FUNC) else [n for st in d.body for n in [st] + list(_iter_own(st))]
        nodes.sort(key=lambda n: (getattr(n, "lineno", 0), getattr(n, "col_offset", 0)))
        for n in nodes:  # 형을 아는 지역 이름(줄 순서대로)
            if isinstance(n, ast.Assign):
                t = self._expr_type(pf, n.value, scope, ck, vtypes)
                for tg in n.targets:
                    if isinstance(tg, ast.Name) and t:
                        vtypes[tg.id] = t
            elif isinstance(n, ast.AnnAssign) and isinstance(n.target, ast.Name):
                t = self._class_ref(pf, n.annotation, scope) or (self._expr_type(pf, n.value, scope, ck, vtypes) if n.value else None)
                if t:
                    vtypes[n.target.id] = t
            elif isinstance(n, (ast.With, ast.AsyncWith)):
                for it in n.items:
                    t = self._expr_type(pf, it.context_expr, scope, ck, vtypes)
                    if t and isinstance(it.optional_vars, ast.Name):
                        vtypes[it.optional_vars.id] = t
        return vtypes, nodes

    def _walk(self, pf, owner, d, ck, scope):
        g = self.g
        params, lams = set(), set()
        fid = owner if isinstance(d, FUNC) else None
        while fid in self.funcs:  # 자기와 품은 함수들이 묶은 이름(매개변수·대입·for·람다 인자) — 값이라 대상 모름
            p2, d2, _, _ = self.funcs[fid]
            params |= _bound_names(d2)
            lams |= {t.id for n in _iter_own(d2) if isinstance(n, ast.Assign) and isinstance(n.value, ast.Lambda)
                     for t in n.targets if isinstance(t, ast.Name)}
            fid = self.parent.get(fid)
        params -= lams
        params.add(("lambda", frozenset(lams)))
        vtypes, nodes = self._local_types(pf, d, scope, ck)
        for n in nodes:
            if isinstance(n, ast.Call):
                self._call(pf, owner, n, scope, ck, params, vtypes)
                for v in list(n.args) + [k.value for k in n.keywords]:
                    self._ref(pf, owner, v, scope, ck)

    def _dict_type(self, pf, e):
        if isinstance(e, ast.Subscript) and isinstance(e.value, ast.Name) and isinstance(e.slice, ast.Constant):
            return self.dict_types.get((pf.path, e.value.id, e.slice.value))
        return None

    def _expr_type(self, pf, e, scope, ck, vtypes):
        if isinstance(e, ast.Subscript):
            return self._dict_type(pf, e)
        if isinstance(e, ast.Name):
            if e.id in ("self", "cls") and ck:
                return ck
            return vtypes.get(e.id)
        if isinstance(e, ast.Attribute) and isinstance(e.value, ast.Name) and e.value.id == "self" and ck:
            for k in self.mro(ck):
                if e.attr in self.classes[k].attrs:
                    return self.classes[k].attrs[e.attr]
            return None
        if isinstance(e, ast.Call):
            k = self._ctor(pf, e, scope)
            if k:
                return k
            root = e.func
            while isinstance(root, (ast.Attribute, ast.Call)):
                root = root.value if isinstance(root, ast.Attribute) else root.func
            if isinstance(root, ast.Name):  # 밖 모듈이 만든 값(argparse.ArgumentParser()·subprocess.Popen() 등)
                ent = self._lookup(pf, scope, root.id)
                if ent and (ent[0] == "mod" and ent[1] is None or ent[0] == "from" and self._from_target(ent)[0] == "ext"):
                    return "ext"
            t = self._resolve(pf, e.func, scope, ck, set(), vtypes)
            if t and t[0] == "edge":
                return self.returns.get(t[1][0])
        return None

    def _resolve(self, pf, fn, scope, ck, params, vtypes):
        """("edge", [ids], how) | ("ext",) | ("miss", shape, 글)"""
        if isinstance(fn, ast.Name):
            ent = self._lookup(pf, scope, fn.id)
            if ent is not None and fn.id in params and self._lookup(pf, scope, fn.id, local_only=True) is None:
                ent = None  # 지역에서 묶은 이름이 맨 위 이름을 가린다
            if ent is None:
                if any(isinstance(x, tuple) and fn.id in x[1] for x in params):
                    return ("lambda",)
                if fn.id in params:
                    return ("miss", "param_call", fn.id + "()")
                return ("ext",) if fn.id in PY_BUILTINS else ("miss", "name_unknown", fn.id)
            if ent[0] == "from":
                ent = self._from_target(ent)
            if ent[0] == "def":
                return ("edge", [ent[1]], "name")
            if ent[0] == "class":
                t, _ = self.method(ent[1], "__init__")
                return ("edge", [t], "class") if t else ("ext",)
            return ("ext",)
        if isinstance(fn, ast.Attribute):
            v = fn.value
            if isinstance(v, ast.Name) and v.id in ("self", "cls") and ck:
                t, outside = self.method(ck, fn.attr)
                if t:
                    return ("edge", [t] + self.overrides(ck, fn.attr), "self")
                if outside:
                    return ("ext",)
                if fn.attr in self.classes[ck].attrs or any(fn.attr in self.classes[k].attrs for k in self.mro(ck)):
                    return ("miss", "value_call", _short(ast.unparse(fn)))
                return ("miss", "self_missing", "self." + fn.attr)
            if isinstance(v, ast.Call) and isinstance(v.func, ast.Name) and v.func.id == "super" and ck:
                for b in self.classes[ck].bases:
                    if b != "ext":
                        t, _ = self.method(b, fn.attr)
                        if t:
                            return ("edge", [t], "super")
                return ("ext",)
            if isinstance(v, ast.Name):
                ent = self._lookup(pf, scope, v.id) if v.id not in vtypes else None
                if ent and ent[0] == "mod":
                    if ent[1] in self.files:
                        t = self.files[ent[1]].top.get(fn.attr)
                        if t and t[0] == "def":
                            return ("edge", [t[1]], "module")
                        if t and t[0] == "class":
                            m, _ = self.method(t[1], "__init__")
                            return ("edge", [m], "module") if m else ("ext",)
                        return ("miss", "name_unknown", v.id + "." + fn.attr)
                    return ("ext",)
                if ent and ent[0] == "from" and self._from_target(ent)[0] == "ext":
                    return ("ext",)
                if ent and ent[0] == "class":
                    t, outside = self.method(ent[1], fn.attr)
                    return ("edge", [t], "class") if t else ("ext",)
                if v.id in PY_BUILTINS and ent is None and v.id not in params and v.id not in vtypes:
                    return ("ext",)
            if isinstance(v, (ast.Constant, ast.JoinedStr, ast.List, ast.Dict, ast.ListComp, ast.Tuple, ast.Set,
                              ast.DictComp, ast.SetComp, ast.BinOp)):
                return ("ext",)
            root = v
            while isinstance(root, ast.Attribute):
                root = root.value
            if isinstance(root, ast.Name):
                ent = self._lookup(pf, scope, root.id)
                if ent and (ent[0] == "mod" and ent[1] is None or ent[0] == "from" and self._from_target(ent)[0] == "ext"):
                    return ("ext",)
            t = self._expr_type(pf, v, scope, ck, vtypes)
            if t == "ext":
                return ("ext",)
            if t:
                m, outside = self.method(t, fn.attr)
                how = "local" if isinstance(v, ast.Name) else ("ret" if isinstance(v, ast.Call) else "attr")
                if m:
                    return ("edge", [m] + self.overrides(t, fn.attr), how)
                if outside:
                    return ("ext",)
            text = _short(ast.unparse(fn))
            if fn.attr in BUILTIN_METHS:
                return ("miss", "attr_builtin_like", text)
            if len(self.meth_index.get(fn.attr, [])) == 1:
                return ("miss", "attr_one_candidate", text)
            return ("miss", "attr_unknown", text)
        return ("miss", "value_call", _short(ast.unparse(fn)))

    def _call(self, pf, owner, n, scope, ck, params, vtypes):
        r = self._resolve(pf, n.func, scope, ck, params, vtypes)
        if r[0] == "edge":
            for t in r[1]:
                self.g.edges[(owner, t, r[2])] += 1
        elif r[0] == "ext":
            self.g.ext["py"] += 1
        elif r[0] == "lambda":
            self.g.ext["py.lambda_local"] += 1  # 이름에 담은 람다 — 몸은 품은 함수의 것으로 이미 셌다
        else:
            self.g.miss["py." + r[1]].append((pf.path, n.lineno, r[2]))

    def _ref(self, pf, owner, v, scope, ck):
        if isinstance(v, ast.Name):
            ent = self._lookup(pf, scope, v.id)
            if ent and ent[0] == "from":
                ent = self._from_target(ent)
            if ent and ent[0] == "def":
                self.g.edges[(owner, ent[1], "ref")] += 1
        elif isinstance(v, ast.Attribute) and isinstance(v.value, ast.Name) and v.value.id == "self" and ck:
            t, _ = self.method(ck, v.attr)
            if t:
                self.g.edges[(owner, t, "ref")] += 1


def build_python(g, inv):
    pg = PyGraph(inv, g)
    pg.collect()
    pg.calls()
    return pg
