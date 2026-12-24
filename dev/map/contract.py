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
               나머지 축: 화면 식구(패널·탭, family_lists) · 통로 이름(name_lists) · 설정 항목(setting_lists) — 위반이 아니라 같이 고칠 자리
이 도구는 '주인이 누구여야 하나'·'어느 것이 공개여야 하나'를 정하지 않는다. 지금 그런 것을 잰다.
"""
import ast
import collections
import json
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
        led = any(k.strip('"') in name for k in ledger)  # 장부 이름이 코드 글자("records")일 때는 따옴표를 떼고 맞댄다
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
                out.append((gname, f.path, len(hit), len(members), hit, _is_test_file(f)))
    return sorted(out)


def _is_test_file(f):
    return is_test(f.path) or f.module == "ci" or os.path.basename(f.path).startswith("e2e")


NAME_KINDS = ("op", "sub", "cmd", "topic", "metric", "event", "rest", "errcode")


def name_lists(U, roles, kinds=NAME_KINDS, min_names=3):
    """통로 이름 축의 닫힌 목록 후보: 파일 하나가 '다른 모듈 하나만 주는' 이름을 받는 쪽으로 적은 자리.
    → [(종류←주인, 파일, 적은 이름 수, 주인이 주는 이름 수, 이름들, 시험)]. 한 파일이 그 종류의 남의 이름을 모두 합쳐 min_names 개
    이상 적었으면 주인마다 한 줄씩 싣는다. 여럿이 주는 이름(공통 어휘)은 주인을 못 정하므로 뺀다. 받는 쪽이 쓰는 이름을 적는 것은
    정상이므로 이것은 '이름을 더하거나 바꾸면 같이 고칠 자리'의 목록이지 위반 목록이 아니다(적은 수/주인 전체로 베낀 정도를 본다)"""
    owner, total = {}, collections.Counter()
    for (key, name), r in roles.items():
        g = r["give"] | r["decl"]
        if key in kinds and len(g) == 1:
            owner[(key, name)] = next(iter(g))
            total[(key, next(iter(g)))] += 1
    per = collections.defaultdict(lambda: collections.defaultdict(set))
    for c in U.channels.ch.values():
        if c.key not in kinds:
            continue
        for s in c.sites:
            o = owner.get((c.key, s.name))
            m = inventory.module_of(s.path)
            if s.role != "take" or not o or o == m or is_test(s.path) or m in ("map", "docs"):
                continue
            per[(c.key, s.path)][o].add(s.name)
    out = []
    for (key, path), d in per.items():
        for o, names in d.items():
            if sum(len(v) for v in d.values()) >= min_names:
                out.append((f"{key}←{o}", path, len(names), total[(key, o)], sorted(names), False))
    return sorted(out)


SHARED_KINDS = ("env", "launch", "i18n")


def shared_name_files(U, roles, kinds=SHARED_KINDS, min_names=3):
    """주인이 따로 없는 이름 축(환경 변수·실행 파일 이름·언어팩 키): 둘 이상 모듈이 적는 이름을 한 파일이 min_names 개 이상 적은 자리.
    → {종류: {"names": 이름 수, "shared": 둘 이상 모듈이 적는 이름 수, "files": [(파일, 적은 수, 이름들)]}} (시험·측정 도구 뺌).
    이름 하나를 바꾸면 그 이름을 적은 모든 모듈을 고쳐야 하므로, 이 파일들이 '이름이 모이는 자리'다"""
    out = {}
    for key in kinds:
        names = {n for (k, n) in roles if k == key}
        shared = {n for (k, n), r in roles.items() if k == key and len(r["give"] | r["take"] | r["decl"]) >= 2}
        per = collections.defaultdict(set)
        for c in U.channels.ch.values():
            if c.key != key:
                continue
            for s in c.sites:
                if s.name in shared and not is_test(s.path) and inventory.module_of(s.path) not in ("map", "docs"):
                    per[s.path].add(s.name)
        files = sorted(((p, len(v), sorted(v)) for p, v in per.items() if len(v) >= min_names), key=lambda x: (-x[1], x[0]))
        out[key] = {"names": len(names), "shared": len(shared), "files": files}
    return out


def _siblings(inv, prefix, files):
    """prefix 바로 아래 식구 이름 → 식구 자리(폴더는 '/'로 끝남). files=True 면 .js 파일이 식구, 아니면 폴더가 식구"""
    out = {}
    for f in inv.ours():
        if not f.path.startswith(prefix):
            continue
        rest = f.path[len(prefix):]
        if files and "/" not in rest and rest.endswith(".js"):
            out[rest[:-3]] = f.path
        elif not files and "/" in rest:
            out[rest.split("/")[0]] = prefix + rest.split("/")[0] + "/"
    return out


# 화면 식구: 이름이 흔한 낱말(logs·settings…)이라 화면 폴더 안에서 따옴표 친 글자로 적힌 것만 본다
UI_FAMILIES = {"panels": ("ui/web/", "ui/web/panels/", False), "tabs": ("ui/web/", "ui/web/panels/workspace/tabs/", True)}


def family_lists(inv, families=UI_FAMILIES):
    """화면 식구(패널·탭) 이름을 식구 밖 파일이 둘 이상 적은 자리 → closed_lists 와 같은 모양"""
    out = []
    for gname, (scope, prefix, files) in families.items():
        members = _siblings(inv, prefix, files)
        pats = {n: re.compile(r"[\"'`]" + re.escape(n) + r"[\"'`]") for n in members}
        for f in inv.ours():
            if not f.path.startswith(scope) or any(f.path.startswith(p) for p in members.values()) or f.lang in ("md", "svg", "json"):
                continue
            try:
                text = STRIP.get(f.lang, lambda x: x)(inv.read(f.path))
            except (OSError, UnicodeDecodeError):
                continue
            hit = sorted(n for n, p in pats.items() if p.search(text))
            if len(hit) >= 2:
                out.append((gname, f.path, len(hit), len(members), hit, _is_test_file(f)))
    return sorted(out)


def _field_keys(doc):
    """설정 폼 선언({"groups": [{"fields": [{"key": …}]}]})의 항목 이름. 다른 것 안에 든 선언(worker-types.json 의 config_schema)도 찾는다"""
    out = []
    if isinstance(doc, dict):
        for g in doc.get("groups") or [] if isinstance(doc.get("groups"), list) else []:
            if isinstance(g, dict) and isinstance(g.get("fields"), list):
                out += [f["key"] for f in g["fields"] if isinstance(f, dict) and isinstance(f.get("key"), str)]
        for v in doc.values():
            out += _field_keys(v)
    elif isinstance(doc, list):
        for v in doc:
            out += _field_keys(v)
    return list(dict.fromkeys(out))


def setting_lists(inv, min_names=3):
    """설정 항목 축: 설정 폼 선언 파일의 항목 이름을 다른 파일이 min_names 개 이상(항목이 그보다 적으면 전부) 적은 자리 —
    항목을 더하거나 이름을 바꾸면 같이 고칠 곳. → closed_lists 와 같은 모양, 무리 이름은 'set:<선언 파일>'(코드가 적음) 또는
    'setcopy:<선언 파일>'(다른 선언 파일이 같은 항목을 또 듦 = 사본).
    코드 파일은 제 모듈이 선언한 항목 이름을 빼고 센다(두 모듈이 같은 이름의 설정을 따로 가진 것은 목록이 아니다)"""
    decl = {}
    for f in inv.ours():
        if f.lang != "json" or f.module in ("map", "docs"):
            continue
        try:
            keys = _field_keys(json.loads(inv.read(f.path)))
        except (OSError, ValueError):
            continue
        if len(keys) >= 2:
            decl[f.path] = (f.module, keys)
    own = collections.defaultdict(set)
    for mod, keys in decl.values():
        own[mod] |= set(keys)
    texts = {}
    for f in inv.ours():
        if f.path in decl or f.module in ("map", "docs") or f.lang in ("md", "svg") or "/lang/" in f.path:
            continue
        try:
            texts[f.path] = (f, STRIP.get(f.lang, lambda x: x)(inv.read(f.path)))
        except (OSError, UnicodeDecodeError):
            continue
    out = []
    for src, (smod, keys) in decl.items():
        need = min(min_names, len(keys))
        for other, (omod, okeys) in decl.items():
            hit = sorted(set(keys) & set(okeys))
            if other > src and len(hit) >= min(need, len(okeys)):  # 쌍마다 한 번, 작은 쪽 항목 수에 맞춘다
                out.append((f"setcopy:{src}", other, len(hit), len(keys), hit, False))
        pats = {k: re.compile(r"(?<![\w-])" + re.escape(k) + r"(?![\w-])") if k.isupper()  # 환경 변수 꼴은 맨글자로, 그 밖은 따옴표 친 글자로
                else re.compile(r"[\"'`]" + re.escape(k) + r"[\"'`]") for k in keys}
        for path, (f, text) in texts.items():
            mine = own[f.module] if f.module != smod else set()
            hit = sorted(k for k, p in pats.items() if k not in mine and p.search(text))
            if len(hit) >= need:
                out.append((f"set:{src}", path, len(hit), len(keys), hit, _is_test_file(f)))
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
            "data": shared_data(roles, owners_ledger(inv.root)), "closed": closed_lists(inv),
            "names": name_lists(U, roles), "shared_names": shared_name_files(U, roles), "families": family_lists(inv), "settings": setting_lists(inv)}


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
    for title, key, note in (("화면 식구(패널·탭) 이름을 식구 밖 화면 파일이 둘 이상 적음", "families", ""),
                             ("통로 이름(op·sub·cmd·topic·metric·event·rest·errcode)을 다른 모듈 파일이 적음", "names", " — 한 파일이 그 종류의 남의 이름을 3개 이상(주인마다 한 줄, 적은 수/주인 전체)"),
                             ("설정 항목 이름을 선언 파일 밖에서 3개 이상 적음", "settings", " — 선언 파일은 groups·fields·key 꼴만, set=코드가 적음 · setcopy=선언 사본")):
        rows_ = m[key]
        prod_ = [c for c in rows_ if not c[5]]
        out.append(f"닫힌 목록 후보 — {title} {len(rows_)}{note} (제품 {len(prod_)} · 시험 {len(rows_) - len(prod_)})")
        for gname, path, n, total, hit, test in rows_:
            if verbose or not test:
                where = ""
                if gname.startswith("set"):
                    where = " [같은 모듈]" if inventory.module_of(gname.split(":", 1)[1]) == inventory.module_of(path) else " [다른 모듈]"
                out.append(f"   {'시험' if test else '제품'} {gname}  {n}/{total}  {path}{where}" + (f"  ({' '.join(hit)})" if verbose else ""))
    out.append("이름이 모이는 자리 — 주인이 따로 없는 이름(환경 변수·실행 파일 이름·언어팩 키)을 둘 이상 모듈이 적고, 그런 이름을 3개 이상 적은 파일")
    for key, d in m["shared_names"].items():
        out.append(f"   {key:7s} 이름 {d['names']} · 둘 이상 모듈이 적음 {d['shared']} · 파일 {len(d['files'])}")
        for path, n, names in d["files"] if verbose else d["files"][:5]:
            out.append(f"      {n:3d}  {path}" + (f"  ({' '.join(names[:12])}{' …' if len(names) > 12 else ''})" if verbose else ""))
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


DRAFT_KINDS = ("op", "sub", "rest", "cmd", "topic", "data", "event")  # 받는 곳이 있어야 뜻이 있는 통로(metric 은 화면이 통째로 읽어 뺀다)


def draft(m, inv=None):
    """모듈 규약 초안의 잰 칸 → {모듈: {"public": [공개 자리 헤더], "used": {헤더: {쓰는 모듈}}, "test_only": [시험만 쓰는 헤더],
    "unused": [아무 모듈도 안 쓰는 공개 헤더], "funcs": 밖에서 부르는 함수 수, "no_taker": [(종류, 이름)] 주는데 받는 모듈이 없는 통로 이름,
    "give": {종류: 수}, "take": {종류: 수}}}. 공개 자리 = C++ 의 include/ 아래 헤더(다른 언어는 공개 자리 표시가 없어 재지 않는다)"""
    inv = inv or inventory.Inventory()
    out = collections.defaultdict(lambda: {"public": [], "used": {}, "test_only": [], "unused": [], "funcs": 0, "no_taker": [],
                                           "give": collections.Counter(), "take": collections.Counter()})
    for f in inv.ours(("cpp",)):
        mod = inventory.module_of(f.path)
        if mod in ("map", "docs") or not public_file(f.path, "cpp") or not f.path.endswith((".hpp", ".h")):
            continue
        d = out[mod]
        d["public"].append(f.path)
        e = m["entries"].get(mod)
        who = e["files"].get(f.path) if e else None
        if who:
            d["used"][f.path] = set(who)
        elif e and e["test_files"].get(f.path):
            d["test_only"].append(f.path)
        else:
            d["unused"].append(f.path)
    for mod, e in m["entries"].items():
        out[mod]["funcs"] = len(e["funcs"])
    for (key, name), r in sorted(m["roles"].items()):
        givers = r["give"] | r["decl"]
        for mod in givers:
            out[mod]["give"][key] += 1
            if key in DRAFT_KINDS and not (r["take"] - {mod}):
                out[mod]["no_taker"].append((key, name))
        for mod in r["take"]:
            out[mod]["take"][key] += 1
    return out


def draft_report(m=None, inv=None):
    m = m or measure()
    d = draft(m, inv)
    rows = module_rows(m)
    out = ["모듈 규약 초안의 잰 칸 — 공개 자리(C++ include/ 헤더)가 실제로 쓰이나, 주는 통로를 받는 모듈이 있나",
           "| 모듈 | 공개 헤더 | 다른 모듈이 씀 | 시험만 씀 | 아무도 안 씀 | 밖에서 부르는 함수 | 주는 통로 이름(이름을 적어 받는 모듈 없음/전체) |", "|---|---|---|---|---|---|---|"]
    for r in rows:
        x = d.get(r["module"])
        if x is None:
            out.append(f"| {r['module']} | — | — | — | — | {r['entry_funcs']} | — |")
            continue
        tot = sum(x["give"][k] for k in DRAFT_KINDS)
        out.append(f"| {r['module']} | {len(x['public']) or '—'} | {len(x['used']) or '—'} | {len(x['test_only']) or '—'} | {len(x['unused']) or '—'} "
                   f"| {r['entry_funcs']} | {(str(len(x['no_taker'])) + '/' + str(tot)) if tot else '—'} |")
    tot = [sum(len(x[k]) for x in d.values()) for k in ("public", "used", "test_only", "unused", "no_taker")]
    out.append(f"합: 공개 헤더 {tot[0]} — 다른 모듈이 씀 {tot[1]} · 시험만 씀 {tot[2]} · 아무도 안 씀 {tot[3]} / 이름을 적어 받는 모듈이 없는 통로 이름 {tot[4]}")
    out.append("(통로 이름을 적어 받는 모듈이 없다 = 죽었다가 아니다: 화면·게이트웨이는 계약(GET /io)을 읽어 이름 없이 보내고, rest 는 브라우저·바깥이 부른다)")
    out.append("")
    for r in rows:
        x = d.get(r["module"])
        if not x or not (x["unused"] or x["test_only"] or x["no_taker"]):
            continue
        out.append(f"  {r['module']}")
        for f in x["unused"]:
            out.append(f"      공개인데 아무 모듈도 안 씀  {f}")
        for f in x["test_only"]:
            out.append(f"      공개인데 시험만 씀          {f}")
        by = collections.defaultdict(list)
        for k, n in x["no_taker"]:
            by[k].append(n)
        for k in DRAFT_KINDS:
            if by[k]:
                out.append(f"      이름을 적어 받는 모듈 없음 {k} {len(by[k])}: {' '.join(sorted(by[k]))}")
    return "\n".join(out)


if __name__ == "__main__":
    import sys
    print(draft_report() if sys.argv[1:] == ["draft"] else report("-v" in sys.argv))
