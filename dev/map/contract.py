"""모듈 규약 재기(dev/map): 지도에서 모듈마다 '실제로 쓰이는 입구'·'주는 통로'·'데이터 주인'을 뽑고 경계 위반을 센다.

재는 것(전부 통합 연결도 `unified.build()` 에서 — 따로 글자 찾기를 하지 않는다)
  entry        다른 모듈이 실제로 쓰는 것: 파일 선(include·import)의 끝 파일, 부르기 선의 끝 함수. 시험이 쓰는 것은 따로 센다
  internal     공개 자리가 아닌 파일을 다른 모듈이 끌어 씀(C++: include/ 밖의 헤더, 그 밖 언어: 시험 파일을 끌어 씀)
  dep          기대는 선 = 파일 선(include·import·cmake)만. 이름을 알고 끌어 쓴 것이다
  cycles       기대는 선의 순환 — 크기 2 이상인 강한 연결 묶음
  upward       라이브러리(lib*·tpl.ports)가 라이브러리 아닌 모듈에 기댐
  seam         끼우는 자리: 모듈 A 의 함수가 모듈 B 의 함수를 부르는데 A 가 B 에 기대지 않는다(파일 선 없음) — 넘겨받은 것을
               부른다(가상 함수·콜백·템플릿 인자·이름으로 불러온 패널). 식구를 더해도 A 를 고치지 않는 축
  multi_give   통로 이름 하나를 주는 모듈이 둘 이상('하나뿐인가') — 통로 종류마다. 시험 자리는 뺀다
  data         경로 통로에서 둘 이상 모듈이 다루는 데이터 경로 가운데, 저장소의 주인 장부(dev/test_workers.py StateOwners.OWNERS)에
               없는 것 = 주인이 적히지 않은 공유 데이터
  closed       닫힌 목록 후보: 같은 무리(매니저·워커·틀 조각)의 식구 이름을 무리 밖 파일이 둘 이상 적은 자리 — 식구를 더하면 고칠 곳
이 도구는 '주인이 누구여야 하나'·'어느 것이 공개여야 하나'를 정하지 않는다. 지금 그런 것을 잰다.
"""
import ast
import collections
import os
import re

import inventory
import unified
import channels_base
from channels_base import is_test

STRIP = {k: getattr(channels_base, "strip_" + k) for k in ("cpp", "py", "js", "sh") if hasattr(channels_base, "strip_" + k)}

FILE_HOW = {"include", "import", "cmake"}
SKIP_HOW = {"defines", "builds", "script_ref", "script_fan", "generated"}
LIBS = {"libworker", "libframebus", "libvideo", "tpl.ports"}
# 무리: 식구를 더할 때 본체를 고치지 않아야 하는 축. 식구 이름 = 폴더 이름·실행 파일 이름
GROUPS = {
    "managers": {"m.config": ("managers/config", "config-manager"), "m.fault": ("managers/fault", "fault-manager"),
                 "m.mission": ("managers/mission", "mission-manager"), "m.payload": ("managers/payload", "payload-manager"),
                 "m.record": ("managers/record", "record-manager"), "m.status": ("managers/status", "status-manager")},
    "workers": {"template": ("workers/_template",), "replay": ("workers/replay",)},
    "tpl": {"tpl.peer": ("lib/peer",), "tpl.processor": ("lib/processor",), "tpl.source": ("lib/source",)},
}


def _mod(U, nid):
    return U.nodes[nid].get("module") or ""


def _file(U, nid):
    return U.nodes[nid].get("file") or ""


def code_edges(U):
    """모듈을 넘는 코드 선 → [(쓰는 모듈, 쓰이는 모듈, how, src nid, dst nid, 시험이 쓰나)]"""
    out = []
    for (a, b, how), _n in U.edges.items():
        if how in SKIP_HOW or a not in U.nodes or b not in U.nodes:
            continue
        ma, mb = _mod(U, a), _mod(U, b)
        if not ma or not mb or ma == mb or "map" in (ma, mb):
            continue
        out.append((ma, mb, how, a, b, is_test(_file(U, a))))
    return out


def public_file(path, lang):
    if is_test(path):
        return False
    if lang == "cpp":
        return "/include/" in path
    return True


def entries(U, edges):
    """모듈마다 밖에서 쓰는 것 → {모듈: {"files": {파일: {쓰는 모듈}}, "funcs": {함수 nid: {쓰는 모듈}}, "test_only": {...}}}"""
    out = collections.defaultdict(lambda: {"files": collections.defaultdict(set), "funcs": collections.defaultdict(set),
                                           "test_files": collections.defaultdict(set), "test_funcs": collections.defaultdict(set)})
    for ma, mb, how, a, b, test in edges:
        kind = U.nodes[b].get("kind")
        if how in FILE_HOW or kind == "file":
            out[mb]["test_files" if test else "files"][_file(U, b)].add(ma)
        else:
            out[mb]["test_funcs" if test else "funcs"][b].add(ma)
    return out


def internal_uses(U, edges):
    """공개 자리가 아닌 파일을 다른 모듈이 끌어 쓴 자리(파일 선) → [(쓰는 파일, 쓰이는 파일, how)]. 시험이 끌어 쓴 것은 뺀다"""
    out = set()
    for ma, mb, how, a, b, test in edges:
        if how not in ("include", "import") or test:
            continue
        f = _file(U, b)
        if not public_file(f, U.nodes[b].get("lang")):
            out.add((_file(U, a), f, how))
    return sorted(out)


def deps(edges):
    """기대는 선(파일 선, 시험 뺌) → {쓰는 모듈: {쓰이는 모듈}}"""
    g = collections.defaultdict(set)
    for ma, mb, how, _a, _b, test in edges:
        if how in FILE_HOW and not test:
            g[ma].add(mb)
    return g


def seams(U, edges):
    """끼우는 자리 → {(부르는 모듈, 부르는 함수 nid): {끼워진 모듈}} 와 how 별 선 수"""
    g = deps(edges)
    out = collections.defaultdict(set)
    hows = collections.Counter()
    for ma, mb, how, a, b, test in edges:
        if how in FILE_HOW or test or mb in g.get(ma, ()) or U.nodes[b].get("kind") == "file":
            continue
        out[(ma, a)].add(mb)
        hows[how] += 1
    return out, hows


def cycles(edges):
    g = deps(edges)
    index, low, on, stack, out, n = {}, {}, set(), [], [], [0]

    def visit(v):
        index[v] = low[v] = n[0]
        n[0] += 1
        stack.append(v)
        on.add(v)
        for w in sorted(g.get(v, ())):
            if w not in index:
                visit(w)
                low[v] = min(low[v], low[w])
            elif w in on:
                low[v] = min(low[v], index[w])
        if low[v] == index[v]:
            comp = []
            while True:
                w = stack.pop()
                on.discard(w)
                comp.append(w)
                if w == v:
                    break
            if len(comp) > 1:
                out.append(sorted(comp))
    for v in sorted(set(g) | {w for ws in g.values() for w in ws}):
        if v not in index:
            visit(v)
    return sorted(out)


def upward(edges):
    return sorted((ma, mb) for ma, mbs in deps(edges).items() for mb in mbs if ma in LIBS and mb not in LIBS)


def chan_roles(U):
    """통로 이름마다 주는 모듈·받는 모듈(시험 자리 뺌) → {(종류, 이름): {"give": {모듈}, "take": {모듈}, "decl": {모듈}}}"""
    out = collections.defaultdict(lambda: {"give": set(), "take": set(), "decl": set()})
    for c in U.channels.ch.values():
        for s in c.sites:
            if is_test(s.path):
                continue
            m = inventory.module_of(s.path)
            if m in ("map", "docs"):
                continue
            out[(c.key, s.name)][s.role].add(m)
    return out


def multi_give(roles, skip=("path", "env", "signal", "launch", "errcode", "i18n")):
    """통로 이름 하나를 둘 이상 모듈이 준다. 여럿이 주는 것이 본래 뜻인 통로(skip — 환경 변수 놓기·신호·오류 코드…)는 수만 센다"""
    out, counted = [], collections.Counter()
    for (key, name), r in sorted(roles.items()):
        if len(r["give"]) > 1:
            counted[key] += 1
            if key not in skip:
                out.append((key, name, sorted(r["give"])))
    return out, counted


def owners_ledger(root):
    """저장소의 데이터 주인 장부(dev/test_workers.py StateOwners.OWNERS) 이름 집합. 없으면 빈 집합"""
    path = os.path.join(root, "dev/test_workers.py")
    try:
        tree = ast.parse(open(path, errors="replace").read())
    except (OSError, SyntaxError):
        return set()
    for cls in ast.walk(tree):
        if isinstance(cls, ast.ClassDef) and cls.name == "StateOwners":
            for st in cls.body:
                if isinstance(st, ast.Assign) and any(getattr(t, "id", "") == "OWNERS" for t in st.targets):
                    try:
                        return set(ast.literal_eval(st.value))
                    except ValueError:
                        return set()
    return set()


RUNTIME_DATA = re.compile(r"^(config|state|run|logs?|records?|tmp|data)/|\.(sock|env|conf|yml|jsonl|pid|lock|line)$")
DECL_FILE = re.compile(r"^[\w.-]+\.json$")  # 폴더 없는 json 이름 = 저장소 안 선언 파일(io.json·panel.json…)을 여러 모듈이 읽음


def shared_data(roles, ledger):
    """둘 이상 모듈이 다루는 데이터 경로 → [(경로, 모듈들, 장부에 있나, 종류 state|decl)]. 소스 폴더 경로(빌드·설치가 가리키는
    저장소 안 자리)는 뺀다. state = 실행 중 생기는 데이터(주인이 필요), decl = 저장소 안 선언 파일 이름(읽기만 하는 약속)"""
    out = []
    for (key, name), r in sorted(roles.items()):
        if key != "path":
            continue
        mods = r["give"] | r["take"]
        led = any(k in name for k in ledger)
        kind = "state" if led or RUNTIME_DATA.search(name) else "decl" if DECL_FILE.match(name) else ""
        if len(mods) < 2 or not kind:
            continue
        out.append((name, sorted(mods), led, kind))
    return out


def closed_lists(inv, groups=GROUPS):
    """무리 밖(그 무리의 식구가 아닌 모듈) 우리 파일이 식구 이름을 둘 이상 적은 자리 → [(무리, 파일, 적힌 식구 수, 무리 크기, 식구들)]"""
    out = []
    for gname, members in groups.items():
        pats = {m: re.compile("|".join(r"(?<![\w-])" + re.escape(n) + r"(?![\w-])" for n in names)) for m, names in members.items()}
        for f in inv.ours():
            if f.module in members or f.module in ("map", "docs") or f.lang in ("md", "svg"):
                continue
            try:
                text = inv.read(f.path)
            except (OSError, UnicodeDecodeError):
                continue
            text = STRIP.get(f.lang, lambda x: x)(text)  # 주석에 적힌 이름(문서 가리키기)은 목록이 아니다
            hit = sorted(m for m, p in pats.items() if p.search(text))
            if len(hit) >= 2:
                out.append((gname, f.path, len(hit), len(members), hit, is_test(f.path) or f.module == "ci" or os.path.basename(f.path).startswith("e2e")))
    return sorted(out)


def measure(U=None, inv=None):
    inv = inv or inventory.Inventory()
    U = U or unified.build(inv)
    edges = code_edges(U)
    roles = chan_roles(U)
    mg, mg_count = multi_give(roles)
    sm, sm_hows = seams(U, edges)
    return {"U": U, "edges": edges, "entries": entries(U, edges), "internal": internal_uses(U, edges), "cycles": cycles(edges),
            "deps": deps(edges), "seams": sm, "seam_hows": sm_hows,
            "upward": upward(edges), "roles": roles, "multi_give": mg, "multi_give_count": mg_count,
            "data": shared_data(roles, owners_ledger(inv.root)), "closed": closed_lists(inv)}


def module_rows(m):
    U = m["U"]
    size = collections.defaultdict(lambda: [0, 0])
    for n in U.nodes.values():
        mod = n.get("module")
        if not mod or n.get("kind") == "channel" or mod == "map":
            continue
        size[mod][0 if n.get("kind") == "file" else 1] += 1
    uses = m["deps"]
    plugged = collections.defaultdict(set)
    for (ma, _a), mbs in m["seams"].items():
        plugged[ma] |= mbs
    give = collections.defaultdict(collections.Counter)
    take = collections.defaultdict(collections.Counter)
    for (key, _name), r in m["roles"].items():
        for mod in r["give"] | r["decl"]:
            give[mod][key] += 1
        for mod in r["take"]:
            take[mod][key] += 1
    rows = []
    for mod in sorted(size):
        e = m["entries"].get(mod)
        users = sorted({x for d in (e["files"], e["funcs"]) for v in d.values() for x in v}) if e else []
        rows.append({"module": mod, "files": size[mod][0], "funcs": size[mod][1], "users": users,
                     "entry_files": len(e["files"]) if e else 0, "entry_funcs": len(e["funcs"]) if e else 0,
                     "test_only_files": len(set(e["test_files"]) - set(e["files"])) if e else 0,
                     "uses": sorted(uses.get(mod, ())), "plugged": sorted(plugged.get(mod, ())), "give": dict(give.get(mod, {})), "take": dict(take.get(mod, {}))})
    return rows


def _kinds(d, keys=("op", "sub", "rest", "cmd", "topic", "metric", "data", "event")):
    return " ".join(f"{k} {d[k]}" for k in keys if d.get(k)) or "—"


def report(verbose=False):
    m = measure()
    rows = module_rows(m)
    out = [f"모듈 {len(rows)} — 밖에서 실제로 쓰는 입구(시험 뺌)와 주는 통로",
           "| 모듈 | 파일 | 함수 | 쓰는 모듈 | 쓰이는 입구 파일 | 쓰이는 함수 | 기대는 모듈 | 끼워지는 모듈 수 | 주는 통로(이름 수) | 받는 통로 |", "|---|---|---|---|---|---|---|---|---|---|"]
    for r in rows:
        out.append(f"| {r['module']} | {r['files']} | {r['funcs']} | {len(r['users'])} | {r['entry_files']} | {r['entry_funcs']} | "
                   f"{' '.join(r['uses']) or '—'} | {len(r['plugged']) or '—'} | {_kinds(r['give'])} | {_kinds(r['take'])} |")
    alone = [r["module"] for r in rows if not r["users"] and not r["uses"] and not r["plugged"]]
    out.append(f"코드 선이 하나도 없는 모듈(통로·실행으로만 이어짐) {len(alone)}: {' '.join(alone)}")
    out.append("")
    out.append("경계 위반(지금 그런 것 — 고치지 않고 센다)")
    out.append(f"  공개 자리 밖 파일을 다른 모듈이 끌어 씀  {len(m['internal'])}")
    for a, b, how in m["internal"]:
        out.append(f"      {a} → {b} ({how})")
    out.append(f"  모듈 순환                                {len(m['cycles'])}" + "".join(f"\n      {' ↔ '.join(c)}" for c in m["cycles"]))
    out.append(f"  라이브러리가 위 모듈을 씀                {len(m['upward'])}" + "".join(f"\n      {a} → {b}" for a, b in m["upward"]))
    out.append(f"  통로 이름 하나를 둘 이상 모듈이 줌       {len(m['multi_give'])} (op·sub·rest·cmd·topic·metric·data·event 만)")
    for key, name, mods in m["multi_give"]:
        out.append(f"      {key}:{name}  ← {' · '.join(mods)}")
    c = m["multi_give_count"]
    out.append("      여럿이 주는 것이 본래 뜻인 통로(수만): " + " · ".join(f"{k} {c[k]}" for k in ("env", "launch", "signal", "errcode", "i18n", "path") if c.get(k)))
    data = [d for d in m["data"] if d[3] == "state"]
    decl = [d for d in m["data"] if d[3] == "decl"]
    no = [d for d in data if not d[2]]
    out.append(f"  둘 이상 모듈이 다루는 실행 데이터 경로   {len(data)} — 저장소 주인 장부(A12)에 있음 {len(data) - len(no)} · 없음 {len(no)}")
    for name, mods, led, _k in data:
        if verbose or not led:
            out.append(f"      {'장부' if led else '없음'}  {name}  ← {' · '.join(mods)}")
    out.append(f"  (참고) 여러 모듈이 읽는 선언 파일 이름    {len(decl)}: " + " · ".join(f"{d[0]}({len(d[1])})" for d in decl))
    out.append("")
    by = collections.defaultdict(lambda: [0, set()])
    for (ma, _a), mbs in m["seams"].items():
        by[ma][0] += 1
        by[ma][1] |= mbs
    out.append(f"끼우는 자리(기대지 않는 모듈의 함수를 부르는 함수) {len(m['seams'])} — 부르는 모듈 {len(by)}")
    for ma in sorted(by):
        out.append(f"   {ma:14s} 함수 {by[ma][0]:3d} → 끼워진 모듈 {len(by[ma][1])}: {' '.join(sorted(by[ma][1]))}")
    out.append("   선 종류: " + " · ".join(f"{k} {v}" for k, v in m["seam_hows"].most_common()))
    out.append("")
    cl = m["closed"]
    prod = [c for c in cl if not c[5]]
    out.append(f"닫힌 목록 후보(무리 밖 파일이 식구 이름을 둘 이상 적음) {len(cl)} — 제품 코드 {len(prod)} · 시험·CI {len(cl) - len(prod)}")
    for gname, path, n, total, hit, test in cl:
        out.append(f"   {'시험' if test else '제품'} {gname:9s} {n}/{total}  {path}" + (f"  ({' '.join(hit)})" if verbose else ""))
    if verbose:
        out.append("")
        out.append("모듈마다 밖에서 쓰는 입구 파일:")
        for r in rows:
            e = m["entries"].get(r["module"])
            if not e or not e["files"]:
                continue
            out.append(f"  {r['module']}")
            for f, who in sorted(e["files"].items()):
                out.append(f"      {f}  ← {' '.join(sorted(who))}")
    return "\n".join(out)
