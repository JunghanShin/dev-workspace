"""통합 연결도 조회·HTML·고립 노드 판정(dev/map).

  python3 dev/map/ws_map.py graph                  노드·선 요약
  python3 dev/map/ws_map.py graph --callers X      X 를 부르는(통로로 받는) 쪽
  python3 dev/map/ws_map.py graph --callees X      X 가 부르는(통로로 주는) 쪽
  python3 dev/map/ws_map.py graph --path A B       A → B 최단 길(부르기·파일·통로 선)
  python3 dev/map/ws_map.py graph --orphans [-v]   아무도 안 부르는 함수를 칸으로
  python3 dev/map/ws_map.py graph --html 파일      한 장짜리 지도(검색·이웃 펼치기)
X 는 노드 id 또는 id 의 일부(여럿이면 목록).
"""
import collections
import json
import os
import re

import inventory
import observed
import unified

ENTRY_NAMES = re.compile(r"(^|[.:])(main|setUp|tearDown|setUpClass|tearDownClass|setUpModule|tearDownModule|"
                         r"test\w*|__\w+__|mount|update|unmount|run|do_GET|do_POST|do_PUT|do_DELETE|do_HEAD|"
                         r"log_message|handle)$")


def load(cpp_json=None, js_json=None, with_observed=True):
    U = unified.build(cpp_json=cpp_json, js_json=js_json)
    U.observed_n = observed.merge(U) if with_observed else 0
    return U


def adjacency(U, include_defines=False):
    out, inc = collections.defaultdict(set), collections.defaultdict(set)
    for (a, b, k) in list(U.edges) + list(U.chan_edges):
        if k == "defines" and not include_defines:
            continue
        out[a].add((b, k))
        inc[b].add((a, k))
    return out, inc


def find(U, q):
    if q in U.nodes:
        return [q]
    return sorted(n for n in U.nodes if q in n)


def neighbours(U, q, direction):
    out, inc = adjacency(U)
    hits = find(U, q)
    lines = []
    for h in hits[:20]:
        side = inc if direction == "callers" else out
        lines.append(h)
        for (n, k) in sorted(side.get(h, ())):
            lines.append(f"    {'←' if direction == 'callers' else '→'} [{k}] {n}")
    if len(hits) > 20:
        lines.append(f"... 맞는 노드 {len(hits)}개 중 20개만")
    return "\n".join(lines) or f"{q}: 노드 없음"


def path(U, a, b):
    out, _ = adjacency(U)
    srcs, dsts = find(U, a), set(find(U, b))
    if not srcs or not dsts:
        return "노드 없음"
    prev = {s: None for s in srcs}
    q = collections.deque(srcs)
    while q:
        x = q.popleft()
        if x in dsts:
            steps = []
            while x is not None:
                steps.append(x)
                x = prev[x][0] if prev[x] else None
            steps.reverse()
            return "\n".join(f"  {s}" + (f"   [{prev[s][1]}]" if prev[s] else "") for s in steps)
        for (y, k) in out.get(x, ()):
            if y not in prev:
                prev[y] = (x, k)
                q.append(y)
    return "길 없음"


PY_PROTOCOL = {"fileno", "__enter__", "__exit__", "__iter__", "__next__", "__len__", "__call__", "__del__"}


# 워커 폴더에 복사해 쓰는 라이브러리(머리말이 그렇게 말함) — 밑줄 없는 이름은 사용자 워커가 부르는 공개 입구
PUBLIC_PY_LIBS = {"workers/_template/python/workspace_worker.py"}
_LINES = {}


def _public_api(n):
    f, ln, name = n.get("file", ""), n.get("line", 0), n.get("name", "")
    if n.get("lang") == "py":
        return f in PUBLIC_PY_LIBS and not any(p.startswith("_") for p in name.split("."))
    if n.get("lang") == "js" and ln:
        if f not in _LINES:
            try:
                with open(os.path.join(inventory.ROOT, f), encoding="utf-8", errors="replace") as fh:
                    _LINES[f] = fh.read().split("\n")
            except OSError:
                _LINES[f] = []
        src = _LINES[f][ln - 1] if 0 < ln <= len(_LINES[f]) else ""
        return src.lstrip().startswith("export ")
    return False


def orphans(U):
    """함수 노드 가운데 들어오는 선(부르기·통로·ref·observed)이 없는 것 → 칸."""
    _, inc = adjacency(U)
    js_exports = set()
    for (a, b, k) in U.edges:
        if k in ("import", "ns", "ctx", "dynamic"):
            js_exports.add(b)
    kinds = collections.defaultdict(list)
    for nid, n in U.nodes.items():
        if n.get("kind") in ("file", "channel"):
            continue
        if inc.get(nid):
            continue
        name = n.get("name", "")
        f = n.get("file", "")
        if n.get("lang") == "cpp" and (n.get("kind") in ("CONSTRUCTOR", "DESTRUCTOR") or "operator" in name.split("::")[-1]):
            k = "implicit"  # 생성자·소멸자·연산자 — 정적은 문법이 부르는 걸 선으로 안 셈(관찰 장부가 일부 덮음)
        elif ENTRY_NAMES.search(name) or "/test" in f or "test_" in f.split("/")[-1]:
            k = "entry"  # main·시험·수명 훅·HTTP 처리기 — 밖(실행기·런타임)이 부름
        elif n.get("lang") == "cpp" and n.get("virtual"):
            k = "virtual"  # 가상 메서드: 밖(서드파티·표준) 기반 클래스를 거쳐 불림 — 저장소 안 부르는 자리 없음
        elif n.get("lang") == "sh":
            k = "sh_function"  # 셸 함수: 같은 파일 안 부르기만 본다 — source 로 끌어 쓰는 쪽은 못 봄
        elif n.get("lang") == "js" and re.search(r"(^|\.)on[a-zA-Z]+$", name):
            k = "entry"  # DOM 사건 처리기(onchange·onmessage…) — 브라우저가 부름
        elif n.get("lang") == "js" and re.search(r"(\.<locals>\.[\w{}]+|^\{\})\.\w+$", name):
            k = "js_object_method"  # 만들어 돌려준 객체에 꽂은 메서드(box.set·d.show) — 부르는 쪽은 형 모르는 값의 x.set()
        elif n.get("lang") == "js" and "λ@" in name:
            k = "js_anon"  # 이름 없는 함수(콜백) — 넘겨받는 쪽(DOM·Promise)이 부름
        elif n.get("lang") == "py" and ".<locals>." in name:
            k = "py_inner"
        elif n.get("lang") == "py" and name.split(".")[-1] in PY_PROTOCOL:
            k = "entry"  # 파이썬 약속 이름(fileno 는 select·selectors 가 부름)
        elif _public_api(n):
            k = "public_api"  # 밖(사용자 워커·패널)이 쓰라고 내놓은 함수 — JS export, 워커 폴더에 복사해 쓰는 Python 도우미
        else:
            # 저장소 안 어디서도 안 부르는 함수 — 바깥 워커용 공개 입구이거나 죽은 코드 후보.
            # C++ 는 linux/refscan.py(모든 TU 의 clang 참조)로, JS·Python 은 이름 grep 으로 "못 본 부르기" 가 없음을 확인했다
            k = "no_caller"
        kinds[k].append(nid)
    return kinds


def orphan_report(U, verbose=False):
    kinds = orphans(U)
    fn = sum(1 for n in U.nodes.values() if n.get("kind") not in ("file", "channel"))
    out = [f"들어오는 선 없는 함수: {sum(len(v) for v in kinds.values())} / 함수 {fn}"]
    for k, v in sorted(kinds.items(), key=lambda x: -len(x[1])):
        out.append(f"  {k:12} {len(v)}")
        if verbose or k == "no_caller":
            for nid in sorted(v)[: (80 if k == "no_caller" else 10)]:
                n = U.nodes[nid]
                out.append(f"      {n.get('file')}:{n.get('line')}  {n.get('name')}")
    return "\n".join(out)


def summary(U):
    return unified.report(U) + f"\n관찰 선(장부 observed.json): {U.observed_n}"


def write_html(U, path):
    ids = sorted(U.nodes)
    ix = {n: i for i, n in enumerate(ids)}
    nodes = [[n, U.nodes[n].get("lang", ""), U.nodes[n].get("kind") or "function", U.nodes[n].get("file", ""),
              U.nodes[n].get("line", 0)] for n in ids]
    edges = [[ix[a], ix[b], k] for (a, b, k) in list(U.edges) + list(U.chan_edges) if a in ix and b in ix]
    data = json.dumps({"n": nodes, "e": edges}, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    page = f"""<!doctype html><html lang="ko"><meta charset="utf-8"><title>dev-workspace 연결도</title>
<style>body{{font:13px/1.5 system-ui,sans-serif;margin:16px;color:#222}}input{{width:420px;padding:4px}}
.n{{cursor:pointer;color:#0645ad}}.k{{color:#888;font-size:11px}}ul{{margin:2px 0 8px 18px;padding:0}}
#res{{max-height:30vh;overflow:auto;border:1px solid #ddd;padding:6px}}</style>
<h1>dev-workspace 연결도</h1><p>노드 {len(nodes)} · 선 {len(edges)} — dev/map/mapview.py 가 만든 한 장. 노드를 누르면 부르는 쪽·불리는 쪽.</p>
<input id="q" placeholder="함수·파일·통로 이름 일부"><div id="res"></div><div id="cur"></div>
<script>const D={data};
const inc={{}},out={{}};D.e.forEach(([a,b,k])=>{{(out[a]=out[a]||[]).push([b,k]);(inc[b]=inc[b]||[]).push([a,k]);}});
const esc=s=>String(s).replace(/[&<>]/g,c=>({{'&':'&amp;','<':'&lt;','>':'&gt;'}}[c]));
const link=i=>`<span class="n" data-i="${{i}}">${{esc(D.n[i][0])}}</span>`;
function show(i){{const n=D.n[i];const li=(a)=>(a||[]).map(([j,k])=>`<li>${{link(j)}} <span class="k">${{k}}</span></li>`).join('');
document.getElementById('cur').innerHTML=`<h2>${{esc(n[0])}}</h2><div class="k">${{n[1]}} · ${{n[2]}} · ${{esc(n[3])}}:${{n[4]}}</div>
<h3>← 부르는 쪽(받는 통로) ${{(inc[i]||[]).length}}</h3><ul>${{li(inc[i])}}</ul><h3>→ 부르는 대상(주는 통로) ${{(out[i]||[]).length}}</h3><ul>${{li(out[i])}}</ul>`;}}
document.addEventListener('click',e=>{{if(e.target.dataset.i!==undefined)show(+e.target.dataset.i);}});
document.getElementById('q').addEventListener('input',e=>{{const q=e.target.value.toLowerCase();if(q.length<2)return;
const hits=[];for(let i=0;i<D.n.length&&hits.length<200;i++)if(D.n[i][0].toLowerCase().includes(q))hits.push(i);
document.getElementById('res').innerHTML=hits.map(i=>`<div>${{link(i)}} <span class="k">${{D.n[i][1]}}</span></div>`).join('');}});
</script></html>"""
    with open(path, "w") as f:
        f.write(page)
    return len(nodes), len(edges)



NOT_A_CALL = {"defines", "include", "cmake", "builds"}  # 파일 선 — 모듈 사이 부르기로 세지 않는다(모듈 지도가 따로 셈)


def module_trial(U):
    """스튜디오 module_trial 과 같은 뜻: 모듈마다 함수 수·안 선·나감·들어옴·남과 같이 쓰는 통로 마디,
    떼면 끊기는 것(경계를 넘는 부르기 + 같이 쓰는 통로), 옮길 후보(자기 모듈보다 다른 한 모듈과 두 배 넘게,
    바깥 이웃의 60% 이상을 잇는 함수)."""
    mod = lambda n: U.nodes.get(n, {}).get("module") or "?"
    out = {}

    def m_(name):
        return out.setdefault(name, {"fn": 0, "inner": 0, "out": collections.Counter(), "in": collections.Counter(),
                                     "shared": set(), "move": []})
    for n, v in U.nodes.items():
        if v.get("kind") not in ("file", "channel"):
            m_(mod(n))["fn"] += 1
    per_fn = collections.defaultdict(collections.Counter)
    for (a, b, k) in U.edges:
        if k in NOT_A_CALL or a == b or a not in U.nodes or b not in U.nodes:
            continue
        ma, mb = mod(a), mod(b)
        if ma == mb:
            m_(ma)["inner"] += 1
        else:
            m_(ma)["out"][mb] += 1
            m_(mb)["in"][ma] += 1
        per_fn[a][mb] += 1
        per_fn[b][ma] += 1
    hub_mods = collections.defaultdict(set)
    hub_fns = collections.defaultdict(set)
    for (a, b, k) in U.chan_edges:
        hub, fn = (b, a) if b.startswith("통로:") else (a, b)
        hub_mods[hub].add(mod(fn))
        hub_fns[hub].add(fn)
    for h, ms in hub_mods.items():
        if len(ms) > 1:
            for m in ms:
                m_(m)["shared"].add(h)
            for fn in hub_fns[h]:
                for m in ms - {mod(fn)}:
                    per_fn[fn][m] += 1
    for fn, nb in per_fn.items():
        nm = U.nodes[fn].get("name") or ""
        last = re.split(r"::|\.", nm)[-1]
        parts = nm.split("::")
        if U.nodes[fn].get("kind") in ("file", "channel") or U.nodes[fn].get("virtual") or nm == "main" or \
                last.startswith("~") or (len(parts) >= 2 and parts[-1].split("<")[0] == parts[-2].split("<")[0]) or \
                ENTRY_NAMES.search(nm) or re.search(r"(^|\.)(default\.)?(mount|unmount)$", nm):
            continue  # 가상 메서드(틀이 부르는 인터페이스 구현)·main·생성자·소멸자·패널 mount 같은 진입점은 옮길 것이 아니다
        own = mod(fn)
        outside = {m: c for m, c in nb.items() if m != own}
        if not outside:
            continue
        top, c = max(outside.items(), key=lambda x: x[1])
        if c > 2 * nb.get(own, 0) and c >= 0.6 * sum(outside.values()) and c >= 2:
            m_(own)["move"].append((fn, top, c, nb.get(own, 0)))
    return out


def trial_report(U, verbose=False):
    t = module_trial(U)
    rows = ["| 모듈 | 함수 | 안 선 | 나감 | 들어옴 | 같이 쓰는 통로 | 떼면 끊기는 것 | 옮길 후보 |", "|---|---|---|---|---|---|---|---|"]
    for m, v in sorted(t.items(), key=lambda x: -x[1]["fn"]):
        cut = sum(v["out"].values()) + sum(v["in"].values()) + len(v["shared"])
        rows.append(f"| {m} | {v['fn']} | {v['inner']} | {sum(v['out'].values())} | {sum(v['in'].values())} | "
                    f"{len(v['shared'])} | {cut} | {len(v['move'])} |")
    if verbose:
        for m, v in sorted(t.items()):
            if v["move"]:
                rows.append(f"\n{m} 옮길 후보:")
                for fn, top, c, own in sorted(v["move"], key=lambda x: -x[2])[:15]:
                    rows.append(f"  {U.nodes[fn].get('name')} ({U.nodes[fn].get('file')}) → {top}: 그쪽 {c} · 자기 {own}")
    return "\n".join(rows)
