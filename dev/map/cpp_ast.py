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
암묵 부르기(문법이 부름):
  implicit_dtor  지역 값·값으로 돌려받은 결과(임시)·delete·소멸자 몸 뒤 멤버·기반 소멸 → 우리 소멸자(표준 틀은 틀 인자 형으로, 인스턴스는 원래 틀로)
  raii_lock      std::lock_guard·unique_lock·scoped_lock·shared_lock<우리 클래스> 지역 값 → 그 클래스의 lock·unlock(표준 틀 안에서 부름)
  implicit_ctor  생성자가 초기화 목록에 없는 멤버를 기본 생성 → 그 멤버 형의 기본 생성자
  ctor_init      틀 안이라 안 풀린 생성자 부르기(초기화 목록의 멤버·기반, 지역 값) → 그 클래스의 인자 수 맞는 생성자
  template_member 틀 안 의존 부르기(obj.m()·this->m()) → 그 틀의 같은 이름 메서드(이름으로, 겹치면 모두). 일반 람다 auto 매개변수는 그 람다를 받은 알고리즘 범위의 원소 형으로
  생성자의 멤버 기본 초기화 식은 각 생성자가 부르는 것으로 센다. operator new/delete 교체는 링크 때 정해져 잇지 않음.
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


def specialized(c):
    """틀 인스턴스(BoundedQueue<std::string>) → 원래 틀(BoundedQueue<T>) 커서, 없으면 None."""
    f = ci.conf.lib.clang_getSpecializedCursorTemplate
    f.argtypes, f.restype = [ci.Cursor], ci.Cursor
    t = f(c)
    return None if t is None or t.kind.is_invalid() else t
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
    cur_site = [None]  # 지금 걷는 식의 자리(파일, 줄) — 선마다 부르는 줄을 남긴다(실행 기록의 부른 줄과 맞춰 '그 줄이 돌았나')
    raw_sites = collections.defaultdict(set)

    class SiteCounter(collections.Counter):
        def __setitem__(self, k, v):
            if cur_site[0] and cur_site[0][0]:
                raw_sites[k].add(cur_site[0])
            super().__setitem__(k, v)

    raw_edges = SiteCounter()  # (owner id, 대상 usr, 정의 파일|None, kind)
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

    def base_decl(b):
        """기반 클래스 선언. using 별칭(SourcePort = ports::SamplePort)으로 상속하면 referenced 가 별칭이라 형으로 푼다."""
        d = b.type.get_canonical().get_declaration() if b.type is not None else None
        if d is not None and not d.kind.is_invalid():
            t = specialized(d) if d.kind != K.CLASS_TEMPLATE else None
            return t or d
        return b.referenced

    def class_of_type(t):
        decl = t.get_canonical().get_declaration() if t is not None else None
        if decl is None or decl.kind.is_invalid():
            decl = t.get_declaration() if t is not None else None
        if decl is None or decl.kind.is_invalid():
            return None
        if decl.kind not in CLASSISH:
            return None
        tm = specialized(decl) if decl.kind != K.CLASS_TEMPLATE else None
        return tm or decl

    def methods_named(cls, name):
        if cls is None or cls.location.file is None or rel(cls.location.file.name) is None:
            return []
        return [x for x in cls.get_children() if x.kind in (K.CXX_METHOD, K.FUNCTION_TEMPLATE, K.CONSTRUCTOR)
                and x.spelling == name]

    def recv_class(e, e0, depth=0):
        """받는 쪽 식의 클래스: 식의 형 → 가리키는 멤버·변수 선언의 형 → 의존 멤버(in_.q_)는 앞 식의 클래스에서
        토큰 끝 이름의 필드를 찾아 그 형(in_.q_.push: in_ 은 Input<T>, q_ 는 BoundedQueue<…>)."""
        if e is None or depth > 4:
            return None
        for t in [e.type] + ([e0.referenced.type] if e0 is not None and e0.referenced is not None else []):
            if t is not None and t.kind == ci.TypeKind.POINTER:
                t = t.get_pointee()
            cls = class_of_type(t) if t is not None else None
            if cls is not None:
                return cls
        x = strip_x(e)
        if x is not None and x.kind == K.MEMBER_REF_EXPR and x.referenced is None:
            toks = [t.spelling for t in x.get_tokens()]
            field = toks[-1] if toks else ""
            inner = list(x.get_children())
            owner = recv_class(inner[0], strip_x(inner[0]), depth + 1) if inner else None
            for f in (owner.get_children() if owner is not None else []):
                if f.kind == K.FIELD_DECL and f.spelling == field:
                    return class_of_type(f.type)
        return None

    def dependent_targets(call, owner_cur):
        """틀 안의 의존 부르기: obj.m(…)·this->m(…)·m(…) 을 그 틀의 같은 이름 메서드들로(인스턴스와 무관하게 이름으로)."""
        kids = list(call.get_children())
        if not kids:
            return []
        head = kids[0]
        while head.kind == K.UNEXPOSED_EXPR and list(head.get_children()):
            head = list(head.get_children())[0]
        name = head.spelling or call.spelling
        if not name and head.kind == K.MEMBER_REF_EXPR:  # 의존 멤버 이름은 커서에 안 실림 — 토큰 끝 이름
            toks = [t.spelling for t in head.get_tokens()]
            name = toks[-1] if toks and (toks[-1][:1].isalpha() or toks[-1][:1] == "_") else ""
        if not name:
            return []
        if head.kind == K.MEMBER_REF_EXPR:
            base = list(head.get_children())
            b0 = strip_x(base[0]) if base else None
            if b0 is not None and b0.kind == K.DECL_REF_EXPR and b0.referenced is not None and \
                    b0.referenced.hash in param_cls:
                return methods_named(param_cls[b0.referenced.hash], name)
            if base and base[0].kind != K.CXX_THIS_EXPR:
                cls = recv_class(base[0], b0)
                return methods_named(cls, name) if cls is not None else []
        cls = owner_cur.semantic_parent if owner_cur is not None else None
        while cls is not None and cls.kind not in CLASSISH and cls.kind != K.TRANSLATION_UNIT:
            cls = cls.semantic_parent
        return methods_named(cls if cls is not None and cls.kind in CLASSISH else None, name)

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

    TK = ci.TypeKind
    CLASSISH = (K.CLASS_DECL, K.STRUCT_DECL, K.CLASS_TEMPLATE, K.UNION_DECL)

    def user_dtor(decl):
        for x in decl.get_children():
            if x.kind == K.DESTRUCTOR:
                return x
        return None

    OWNING = {"unique_ptr", "shared_ptr", "vector", "deque", "list", "forward_list", "map", "multimap", "unordered_map",
              "unordered_multimap", "set", "multiset", "unordered_set", "unordered_multiset", "optional", "variant", "pair",
              "tuple", "array", "queue", "stack", "priority_queue"}  # 틀 인자 값을 품어 함께 없애는 표준 틀

    def dtors_of(t, seen=None, members=True):
        """이 형의 값이 사라질 때 불리는 우리 소멸자 usr 들(암묵 소멸자는 펼쳐 멤버·기반으로, 표준 틀은 틀 인자로)."""
        seen = set() if seen is None else seen
        t = t.get_canonical()
        if t.kind in (TK.POINTER, TK.LVALUEREFERENCE, TK.RVALUEREFERENCE, TK.MEMBERPOINTER):
            return []
        if t.kind in (TK.CONSTANTARRAY, TK.INCOMPLETEARRAY):
            return dtors_of(t.element_type, seen, members)
        decl = t.get_declaration()
        if decl is None or decl.kind not in CLASSISH and decl.kind != K.TYPEDEF_DECL:
            return []
        key = decl.get_usr() or t.spelling
        if key in seen:
            return []
        seen.add(key)
        out = []
        ours = decl.location.file is not None and rel(decl.location.file.name) is not None
        tmpl = specialized(decl) if ours and decl.kind != K.CLASS_TEMPLATE else None
        if tmpl is not None and user_dtor(decl) is None:
            decl = tmpl  # 인스턴스에는 소멸자 커서가 안 보임 — 틀의 것으로
        if ours:
            d = user_dtor(decl)
            if d is not None:
                return [d.get_usr()]  # 사용자 소멸자 — 멤버·기반 소멸은 그 소멸자에서 잇는다(member_dtors)
            if members:
                out += member_dtors(decl, seen)
        if not ours and decl.spelling not in OWNING:
            return out  # 반복자·lock_guard·reference_wrapper·weak_ptr 등은 틀 인자 값을 갖지 않는다 — 없애지 않음
        for i in range(max(t.get_num_template_arguments(), 0)):  # unique_ptr<T>·vector<T>·optional<T> 가 T 를 없앤다
            a = t.get_template_argument_type(i)
            if a.kind != TK.INVALID:
                pointee = a.get_pointee() if a.kind == TK.POINTER else None
                out += dtors_of(a, seen) if pointee is None else []
        return out

    def default_ctors(t):
        t = t.get_canonical()
        if t.kind in (TK.CONSTANTARRAY,):
            t = t.element_type
        cls = class_of_type(t)
        if cls is None or cls.location.file is None or rel(cls.location.file.name) is None:
            return []
        return [x.get_usr() for x in cls.get_children()
                if x.kind == K.CONSTRUCTOR and all(any(c.kind not in (K.TYPE_REF, K.NAMESPACE_REF, K.TEMPLATE_REF)
                                                       for c in a.get_children()) for a in x.get_arguments())]

    def member_dtors(decl, seen=None):
        seen = set() if seen is None else seen
        out = []
        for x in decl.get_children():
            if x.kind == K.FIELD_DECL:
                out += dtors_of(x.type, seen)
            elif x.kind == K.CXX_BASE_SPECIFIER:
                out += dtors_of(x.type, seen)
        return out

    cur_fn = [None]  # 지금 걷는 함수 커서(의존 이름을 품은 틀 찾기)

    RAII_LOCKS = {"lock_guard": ("lock", "unlock"), "unique_lock": ("lock", "unlock"), "scoped_lock": ("lock", "unlock"),
                  "shared_lock": ("lock_shared", "unlock_shared")}

    def lock_tag(var):
        for x in var.walk_preorder():
            if x.kind == K.DECL_REF_EXPR and x.spelling in ("defer_lock", "adopt_lock", "try_to_lock"):
                return x.spelling
        return None

    def raii_locks(t, tag=None):
        """std::lock_guard<우리 Mutex> 같은 지역 값: 표준 틀이 만들 때 lock(), 없어질 때 unlock() 을 부른다 — 부르는 식이
        표준 헤더 안이라 글로는 안 보인다(10차 정적 한계 'lock_guard → Mutex::lock'). 틀 인자 클래스의 그 메서드로 잇는다"""
        ct = t.get_canonical()
        d = ct.get_declaration()
        if d is None or d.spelling not in RAII_LOCKS or d.semantic_parent is None or \
                d.semantic_parent.spelling not in ("std", "__1"):
            return []
        out = []
        for k in range(max(0, ct.get_num_template_arguments())):
            cls = class_of_type(ct.get_template_argument_type(k))
            lk, ul = RAII_LOCKS[d.spelling]
            names = {None: (lk, ul), "adopt_lock": (ul,), "try_to_lock": ("try_" + lk, ul), "defer_lock": ()}[tag]
            for nm in names:
                for m in methods_named(cls, nm):
                    defn = m.get_definition() or m
                    decl_of.setdefault(defn.get_usr(), (rel(defn.location.file.name), defn.location.line, m.spelling))
                    out.append(defn.get_usr())
        return out

    def implicit_edge(owner, usr, kind):
        raw_edges[(owner, usr, None, kind)] += 1
        shapes[kind] += 1

    def callee_refs(c, out):
        if c.kind in (K.DECL_REF_EXPR, K.MEMBER_REF_EXPR):
            out.add(c.hash)
        for x in c.get_children():
            callee_refs(x, out)

    skip = set()  # 부르기의 머리(callee) 자리 — 함수 값 참조(ref)로 세지 않는다

    param_cls = {}  # 일반 람다 auto 매개변수 → 그 람다를 받은 알고리즘의 범위 원소 클래스

    def strip_x(e):
        while e is not None and e.kind == K.UNEXPOSED_EXPR and list(e.get_children()):
            e = list(e.get_children())[0]
        return e

    def elem_class(t):
        """컨테이너 형 → 원소 클래스(unique_ptr·shared_ptr·포인터는 벗김)."""
        t = t.get_canonical()
        if t.kind in (TK.LVALUEREFERENCE, TK.RVALUEREFERENCE):
            t = t.get_pointee()
        if t.get_num_template_arguments() < 1:
            return None
        e = t.get_template_argument_type(0).get_canonical()
        for _ in range(2):
            if e.kind == TK.POINTER:
                e = e.get_pointee()
            elif e.get_num_template_arguments() >= 1 and e.get_declaration().spelling in ("unique_ptr", "shared_ptr"):
                e = e.get_template_argument_type(0).get_canonical()
        return class_of_type(e)

    def note_lambda_params(call):
        """std::none_of(c.begin(), c.end(), [&](const auto& s) {…}) — s 의 형을 c 의 원소로."""
        kids = list(call.get_children())[1:]
        lams = [strip_x(k) for k in kids if strip_x(k) is not None and strip_x(k).kind == K.LAMBDA_EXPR]
        if not lams or not kids:
            return
        first = strip_x(kids[0])
        if first is None or first.kind != K.CALL_EXPR:
            return
        head = strip_x(list(first.get_children())[0]) if list(first.get_children()) else None
        if head is None or head.kind != K.MEMBER_REF_EXPR or head.spelling not in ("begin", "cbegin"):
            return
        base = list(head.get_children())
        cls = elem_class(base[0].type) if base else None
        if cls is None:
            return
        for lam in lams:
            for prm in lam.get_children():
                if prm.kind == K.PARM_DECL:
                    param_cls[prm.hash] = cls

    def arg_count(e):
        if e is not None and e.kind == K.UNEXPOSED_EXPR:  # 틀 안 (a, b) 초기화는 UNEXPOSED 아래 인자들이 바로 달림
            return len([k for k in e.get_children() if k.kind.is_expression()])
        e = strip_x(e)
        if e is None:
            return None
        if e.kind in (K.CALL_EXPR, K.PAREN_EXPR) or e.kind.name in ("PAREN_LIST_EXPR", "CXX_UNRESOLVED_CONSTRUCT_EXPR",
                                                                       "INIT_LIST_EXPR"):
            return len([k for k in e.get_children() if k.kind.is_expression()])
        return 1

    def in_template(c):
        while c is not None and c.kind != K.TRANSLATION_UNIT:
            if c.kind in (K.CLASS_TEMPLATE, K.FUNCTION_TEMPLATE, K.CLASS_TEMPLATE_PARTIAL_SPECIALIZATION):
                return True
            c = c.semantic_parent
        return False

    def has_ctor_call(e, cls):
        for x in e.walk_preorder():
            if x.kind == K.CALL_EXPR and x.referenced is not None and x.referenced.kind == K.CONSTRUCTOR and \
                    x.referenced.semantic_parent is not None and \
                    (specialized(x.referenced.semantic_parent) or x.referenced.semantic_parent).get_usr() == cls.get_usr():
                return True
        return False

    def dep_ctor(owner, cls, init):
        """틀 안이라 생성자 부르기가 안 풀린 초기화(멤버·기반 초기화 목록, 지역 값) → 그 클래스의 인자 수 맞는 생성자."""
        if cls is None or cls.location.file is None or rel(cls.location.file.name) is None:
            return
        if init is not None and has_ctor_call(init, cls):
            return
        ctors = [x for x in cls.get_children() if x.kind in (K.CONSTRUCTOR, K.FUNCTION_TEMPLATE) and
                 x.spelling.split("<")[0] == cls.spelling.split("<")[0]]
        n = arg_count(init) if init is not None else 0
        pick = [x for x in ctors if n is not None and len(list(x.get_arguments())) == n] or \
               [x for x in ctors if n is not None and sum(1 for a in x.get_arguments()) >= n]
        for m in pick:
            r2 = rel(m.location.file.name)
            decl_of.setdefault(m.get_usr(), (r2, m.location.line, m.spelling))
            raw_edges[(owner, m.get_usr(), r2 if m.is_definition() else None, "ctor_init")] += 1
            shapes["ctor_init"] += 1

    scope_end = [0]  # 지금 걷는 { } 의 끝 줄 — 범위 끝에 일어나는 일(소멸·잠금 풀기)·값으로 넘긴 함수의 자리를 범위로 남긴다

    def scoped_site():
        """자리 = (파일, 이 줄, 품은 범위 끝 줄). 실행 기록이 이 범위 안 뒷줄에서 부르기를 남겼으면 이 줄을 지나갔다"""
        f, a, b = cur_site[0]
        return (f, a, max(b, scope_end[0]))

    in_default = [0]  # 매개변수 기본값 식 안 — 그 부르기는 이 함수가 아니라 인자를 안 준 부르는 쪽에서 일어난다

    def walk_body(c, owner):
        for ch in c.get_children():
            if ch.kind == K.PARM_DECL:
                in_default[0] += 1
                walk_body(ch, owner)
                in_default[0] -= 1
                continue
            cur_site[0] = (rel(ch.location.file.name) if ch.location.file else None, ch.location.line,
                           max(ch.location.line, ch.extent.end.line))
            if ch.kind == K.VAR_DECL:  # 지역 값은 범위 끝에서 소멸(정적은 이 부르기를 글로 볼 수 없어 형으로 잇는다)
                here = cur_site[0]
                cur_site[0] = scoped_site()
                for u in dtors_of(ch.type):
                    implicit_edge(owner, u, "implicit_dtor")
                for u in raii_locks(ch.type, lock_tag(ch)):
                    implicit_edge(owner, u, "raii_lock")
                cur_site[0] = here
                inits = [x for x in ch.get_children() if x.kind.is_expression()]
                if inits and ch.type.get_canonical().kind not in (TK.POINTER, TK.LVALUEREFERENCE, TK.RVALUEREFERENCE):
                    cls = class_of_type(ch.type)
                    if cls is not None and in_template(cur_fn[0]):  # 틀 안에서만(밖에서는 생성자 부르기가 풀려 있음)
                        dep_ctor(owner, cls, inits[-1])
            elif ch.kind == K.CXX_DELETE_EXPR:
                kids = list(ch.get_children())
                if kids and kids[0].type.kind == TK.POINTER:
                    for u in dtors_of(kids[0].type.get_pointee()):
                        implicit_edge(owner, u, "implicit_dtor")
            elif ch.kind in (K.CLASS_DECL, K.STRUCT_DECL) and ch.is_definition():
                visit_local_class(ch)  # 함수 안 구조체(범위 가드 등)의 메서드·소멸자도 노드로
                continue
            elif ch.kind in (K.CXX_NEW_EXPR, ):
                shapes["alloc_expr"] += 1  # 전역 operator new/delete 교체(시험의 할당 세기)는 링크 때 정해짐 — 실행 장부로만
            if ch.kind in (K.DECL_REF_EXPR, K.MEMBER_REF_EXPR) and ch.hash not in skip:
                ref = ch.referenced
                if ref is not None and ref.kind in FUNC_KINDS and not ref.spelling.startswith("operator"):
                    defn = ref.get_definition() or ref
                    r = rel(defn.location.file.name if defn.location.file else None)
                    if r is not None:  # 함수를 값으로 넘김(signal(SIGTERM, on_term)·&C::m·std::thread(f))
                        tgt = defn.get_usr()
                        decl_of.setdefault(tgt, (r, defn.location.line, ref.spelling))
                        here = cur_site[0]
                        cur_site[0] = scoped_site()
                        raw_edges[(owner, tgt, r if defn.is_definition() else None, "ref")] += 1
                        cur_site[0] = here
                        shapes["ref"] += 1
            if ch.kind == K.CALL_EXPR:
                kids = list(ch.get_children())
                if kids:
                    callee_refs(kids[0], skip)
                note_lambda_params(ch)
                rt = ch.type.get_canonical() if ch.type is not None else None
                fn_ret = ch.referenced.result_type.get_canonical() \
                    if ch.referenced is not None and ch.referenced.kind in FUNC_KINDS else None
                if rt is not None and rt.kind in (TK.RECORD, TK.ELABORATED, TK.UNEXPOSED) and \
                        not (ch.referenced is not None and ch.referenced.kind == K.CONSTRUCTOR) and \
                        not (fn_ret is not None and fn_ret.kind in (TK.LVALUEREFERENCE, TK.RVALUEREFERENCE)):
                    # 식의 형에는 참조가 안 보인다(operator*·operator[]·front() 는 참조를 돌려줘 아무것도 안 없앤다) — 함수의 돌려줌 형으로 가린다
                    here = cur_site[0]
                    cur_site[0] = scoped_site()
                    for u in dtors_of(ch.type):  # 값으로 돌려받은 것(임시·옮겨 받은 값)도 언젠가 소멸한다
                        implicit_edge(owner, u, "implicit_dtor")
                    cur_site[0] = here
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
                        kind = "default_arg" if in_default[0] else "virtual" if virt else "direct"
                        raw_edges[(owner, tgt, r if defn.is_definition() else None, kind)] += 1
                        shapes[kind] += 1
                elif shape in ("dependent", "unknown") and dependent_targets(ch, cur_fn[0]):
                    for m in dependent_targets(ch, cur_fn[0]):
                        r2 = rel(m.location.file.name)
                        decl_of.setdefault(m.get_usr(), (r2, m.location.line, m.spelling))
                        raw_edges[(owner, m.get_usr(), r2 if m.is_definition() else None, "template_member")] += 1
                        shapes["template_member"] += 1
                elif shape in ("callable", "dependent", "unknown"):
                    if shape == "callable" and ref is not None and ref.kind in FUNC_KINDS:
                        shapes["lambda"] += 1  # 람다 몸은 품은 함수에 넣어 셌으므로 선을 만들지 않음
                    else:
                        shapes[shape] += 1
                        loc = ch.location
                        misses.append({"shape": shape, "file": rel(loc.file.name if loc.file else None),
                                       "line": loc.line, "owner": owner, "what": (ch.spelling or "")[:60],
                                       "ref": (ref.spelling if ref is not None else "")})
            if ch.kind == K.COMPOUND_STMT:
                prev_end, scope_end[0] = scope_end[0], ch.extent.end.line
                walk_body(ch, owner)
                scope_end[0] = prev_end
            else:
                walk_body(ch, owner)

    def visit_local_class(c):
        visit_class(c)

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
                        prev, cur_fn[0] = cur_fn[0], ch
                        prev_end, scope_end[0] = scope_end[0], 0
                        walk_body(ch, owner)
                        cur_fn[0], scope_end[0] = prev, prev_end
                        par = ch.semantic_parent
                        if par is not None and par.kind in CLASSISH:
                            if ch.kind == K.DESTRUCTOR:  # 소멸자 몸 뒤에 멤버·기반 소멸자가 불린다
                                cur_site[0] = (rel(ch.location.file.name), ch.extent.end.line, ch.extent.end.line)
                                for u in member_dtors(par, {par.get_usr()}):
                                    implicit_edge(owner, u, "implicit_dtor")
                            elif ch.kind == K.CONSTRUCTOR:  # 멤버 기본 초기화(int x{f()}; Breaker b{…}) 는 생성자가 돌린다
                                kids = list(ch.get_children())
                                cur_site[0] = (rel(ch.location.file.name), ch.location.line, ch.location.line)
                                for i, k in enumerate(kids):  # 초기화 목록: 멤버·기반 다음 식이 그 초기화(틀 안이면 안 풀림)
                                    nxt = kids[i + 1] if i + 1 < len(kids) and kids[i + 1].kind.is_expression() else None
                                    if nxt is None:
                                        continue
                                    if k.kind == K.MEMBER_REF and k.referenced is not None:
                                        dep_ctor(owner, class_of_type(k.referenced.type), nxt)
                                    elif k.kind in (K.TYPE_REF, K.TEMPLATE_REF) and k.referenced is not None:
                                        tgt = k.referenced
                                        if tgt.kind == K.TYPEDEF_DECL or tgt.kind.name == "TYPE_ALIAS_DECL":
                                            tgt = class_of_type(k.type)
                                        if tgt is not None and tgt.kind in CLASSISH:
                                            dep_ctor(owner, specialized(tgt) or tgt, nxt)
                                listed = {x.spelling for x in ch.get_children() if x.kind in (K.MEMBER_REF, K.TYPE_REF)}
                                for f in par.get_children():
                                    if f.kind == K.FIELD_DECL:
                                        has_init = any(x.kind not in (K.TYPE_REF, K.TEMPLATE_REF, K.NAMESPACE_REF)
                                                       for x in f.get_children())
                                        if f.spelling in listed:
                                            continue  # 초기화 목록이 덮음 — 기본 초기화 식은 안 돈다
                                        if has_init:
                                            walk_body(f, owner)
                                        else:  # 기본 생성(Sha256 inner; Mutex m_;)
                                            cur_site[0] = (rel(ch.location.file.name), ch.location.line, ch.location.line)
                                            for c0 in default_ctors(f.type):
                                                implicit_edge(owner, c0, "implicit_ctor")
                else:
                    r = rel(loc.file.name)
                    decl_of.setdefault(ch.get_usr(), (r, loc.line, ch.spelling))
            elif ch.kind in (K.NAMESPACE, K.CLASS_DECL, K.STRUCT_DECL, K.CLASS_TEMPLATE, K.LINKAGE_SPEC,
                             K.UNEXPOSED_DECL):
                if ch.kind in (K.CLASS_DECL, K.STRUCT_DECL, K.CLASS_TEMPLATE):
                    for b in ch.get_children():
                        if b.kind == K.CXX_BASE_SPECIFIER and base_decl(b) is not None:
                            derived[base_decl(b).get_usr()].add(ch.get_usr())
                visit(ch)

    def visit_class(c):
        for b in c.get_children():
            if b.kind == K.CXX_BASE_SPECIFIER and base_decl(b) is not None:
                derived[base_decl(b).get_usr()].add(c.get_usr())
        visit(c)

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
    sites = collections.defaultdict(set)
    for (owner, tgt, deff, kind), n in raw_edges.items():
        here = raw_sites.get((owner, tgt, deff, kind), ())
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
                               "owner": owner, "what": tgt, "ref": ",".join(sorted(files)),
                               "at": sorted("%s:%d-%d" % x for x in here)})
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
        sites[(owner, dst, kind)] |= set(here)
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
        at = sorted("%s:%d-%d" % x for x in sites.get((s, t, kind), ()))
        out_edges.append({"src": s, "dst": t, "kind": kind, "n": n, "at": at})
        if kind == "virtual":
            base = t[:-(len(nodes[t]["file"]) + 1)] if t in nodes and t.endswith("@" + nodes[t]["file"]) else t
            for o in fan(base):  # 노드 id 는 USR@정의파일, 끝을 못 찾은 대상은 USR 그대로
                for f in defs_by_usr.get(o, ()):
                    out_edges.append({"src": s, "dst": o + "@" + f, "kind": "virtual_fan", "n": n, "at": at})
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
