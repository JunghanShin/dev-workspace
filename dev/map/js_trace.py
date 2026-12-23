"""화면 JS 실행 대조(dev/map): 계측 화면(trace/js_instr.js)이 모은 짝 ↔ 정적 JS 연결도(js_ast.js).

  python3 dev/map/ws_map.py jstrace <기록 JSON>
기록 JSON = {"rec": ["<부른 경로>:<줄>[:<열>]|<불린 경로>:<줄>", …], "ran": ["<경로>:<줄>", …], "shift": 계측 열 보정표}
(브라우저 __dwRec·__dwRan, shift 는 js_instr.js 가 만든 dwmap-shift.json). 열이 있으면 한 줄 여러 함수도 가른다.
부른 자리가 "url:/x.js:줄" 이면 게이트웨이 주소 규칙(/x → ui/web/x, /panels/<id>/… → 패널 파일)으로 돌린다.
칸(실행에만 있는 짝)
  same_node        람다·콜백이 품은 함수와 같은 노드(정적도 품은 함수로 봄)
  same_line_ambiguous 부른 줄에서 함수가 시작해 줄 번호로는 부른 함수를 못 가름(객체 글자 한 줄)
  via_outside      부른 쪽이 저장소 밖(브라우저 사건·Promise·setTimeout) — "-" 또는 계측 안 된 주소
  static_miss:<칸> 정적이 그 줄을 '못 이은 자리' 칸에 적어 둠
  lambda_callback  함수 안 람다를 내장(reduce·filter)이나 다른 함수가 대신 부름(정적은 품은 함수의 defines 로 봄)
  static_other_target 정적은 같은 이름의 다른 함수로 이음(Object.assign 으로 덮어쓴 메서드 등) — 정적 잘못 짚음
  not_in_any_miss  정적이 줄도 칸도 못 남긴 놓침
"""
import collections
import json
import os

import inventory


def _panel_dirs(inv):
    """워커 패널 id → 저장소 패널 폴더(게이트웨이 worker_panel_dirs 와 같은 규칙: panel.json 의 id, 없으면 워커 폴더 이름)"""
    if not hasattr(inv, "_dw_panel_dirs"):
        out = {}
        for p in inv.files:
            if p.startswith("workers/") and p.endswith("/workspace/panel/panel.json"):
                try:
                    pid = json.loads(inv.read(p)).get("id") or p.split("/")[1]
                except (ValueError, AttributeError):
                    pid = p.split("/")[1]
                out[pid] = p[: -len("panel.json")]
        inv._dw_panel_dirs = out
    return inv._dw_panel_dirs


def _url_file(inv, url):
    if url.startswith("/panels/"):
        parts = url.split("/")
        cand = "ui/web" + url
        if cand in inv.files:
            return cand
        d = _panel_dirs(inv).get(parts[2])
        if d and d + "/".join(parts[3:]) in inv.files:
            return d + "/".join(parts[3:])
        return "outside:" + url  # 저장소에 없는 패널(작업 사본에만 넣은 시험 패널 등) — 우리 노드가 아니다
    return "ui/web" + url


def _orig_col(shift, key, col):
    """계측 사본의 열 → 원본 열(넣은 글이 같은 줄 뒤쪽을 민 만큼 뺀다)."""
    ins = shift.get(key)
    if not ins:
        return col
    for c in range(col, 0, -1):
        if c + sum(n for c0, n in ins if c0 <= c) == col:
            return c
    return col


def _contains(v, line, col):
    if not (v["line"] <= line <= v["end"]):
        return False
    if v.get("col") is None:
        return True
    if line == v["line"] and col < v["col"]:
        return False
    if line == v["end"] and col > v["end_col"]:
        return False
    return True


def compare(U, record, inv=None):
    inv = inv or inventory.Inventory()
    js_nodes = {n: v for n, v in U.nodes.items() if v.get("lang") == "js"}
    by_start = collections.defaultdict(list)  # (파일, 시작 줄) → 그 줄에서 시작하는 함수들(한 줄에 둘 이상일 수 있다)
    by_col = {}
    for n, v in js_nodes.items():
        if v.get("kind") != "file":
            by_start[(v["file"], v["line"])].append(n)
            by_col[(v["file"], v["line"], v.get("col"))] = n

    def outer(ns):
        return min(ns, key=lambda x: js_nodes[x].get("col") or 0)

    def callee_of(text, s=None):
        """불린 쪽 '<경로>:<줄>[:<열>]' → 노드. 열이 없는 옛 기록에서 한 줄에 둘 이상이면: 부른 쪽 자신·그 조상은 빼고,
        정적 선이 있는 쪽, 없으면 가장 바깥(먼저 시작하는) 함수"""
        parts = text.split(":")
        if len(parts) >= 3 and parts[-1].isdigit() and parts[-2].isdigit():
            return by_col.get((":".join(parts[:-2]), int(parts[-2]), int(parts[-1])))
        ns = by_start.get((":".join(parts[:-1]), int(parts[-1])), [])
        if len(ns) <= 1 or s is None:
            return (ns[0] if len(ns) == 1 else outer(ns)) if ns else None
        ok = [x for x in ns if x != s and not s.startswith(x + ".")] or ns  # 노드 id = <파일>::<이름>(안쪽은 .<locals>. 로 이어짐)
        st = [x for x in ok if (s, x) in static]
        return st[0] if st else outer(ok)
    static = {(a, b) for (a, b, k) in U.edges if k not in ("defines",) and a in js_nodes and b in js_nodes}
    defines = {(a, b) for (a, b, k) in U.edges if k == "defines" and a in js_nodes and b in js_nodes}
    miss_at = collections.defaultdict(list)
    for shape, items in U.miss.items():
        if shape.startswith("js."):
            for p, ln, what in items:
                miss_at[p].append((ln, shape))
    ran_nodes = set()
    for r in record.get("ran", []):
        n = callee_of(r)
        if n:
            ran_nodes.add(n)
    def line_cands(path, line):
        return [n for n in U._by_file.get(path, ()) if n in js_nodes and js_nodes[n].get("kind") != "file"
                and js_nodes[n]["line"] <= line <= js_nodes[n]["end"]]

    run = collections.Counter()
    shapes = collections.Counter()
    samples = collections.defaultdict(list)
    for r in record.get("rec", []):
        site, _, callee = r.partition("|")
        c = callee_of(callee)
        if c is None:
            shapes["callee.no_node"] += 1
            continue
        if site == "-":
            shapes["via_outside"] += 1
            continue
        scol = None
        parts = site.split(":")
        if len(parts) >= 3 and parts[-1].isdigit() and parts[-2].isdigit():
            scol = int(parts[-1])
            site = ":".join(parts[:-1])
        sf, _, sl = site.rpartition(":")
        if sf.startswith("url:"):
            sf = _url_file(inv, sf[4:])
        if sf not in inv.files:
            shapes["via_outside"] += 1
            continue
        s = U.node_at(sf, int(sl))
        if scol is not None:  # 열까지 있으면 그 자리를 품은 가장 안쪽 함수
            ocol = _orig_col(record.get("shift", {}), f"{sf}:{sl}", scol)
            inner = [x for x in line_cands(sf, int(sl)) if _contains(js_nodes[x], int(sl), ocol)]
            if inner:
                s = min(inner, key=lambda x: ((js_nodes[x]["end"] - js_nodes[x]["line"]) * 10000 +
                                              (js_nodes[x].get("end_col") or 0) - (js_nodes[x].get("col") or 0)))
        c = callee_of(callee, s)  # 부른 쪽을 안 뒤 다시(열 없는 옛 기록의 한 줄 둘)
        # 한 줄에 함수가 여럿이면(객체 글자 {onClick: () => …}) 줄만으로는 부른 함수를 못 가른다:
        # 그 줄을 품은 함수들 가운데 정적 선이 있는 쪽을 부른 쪽으로 본다
        cands = line_cands(sf, int(sl))
        hit_static = [x for x in cands if (x, c) in static]
        if scol is None and hit_static and (s, c) not in static:
            s = hit_static[0]
        elif c in cands and s != c:
            s = c if len(cands) == 1 else s
        if s == c and (s, c) not in static:
            shapes["same_node"] += 1
            continue  # 자기 안 람다·객체 글자 처리기와 같은 노드. 자기 선이 정적에 있으면 재귀(flatten → flatten) — 짝으로 센다
        run[(s, c)] += 1
        if (s, c) in static:
            continue
        if scol is None and len(cands) > 1 and any(U.nodes[x]["line"] == int(sl) for x in cands):
            shapes["same_line_ambiguous"] += 1
            samples["same_line_ambiguous"].append((s, c, f"{sf}:{sl}"))
            continue
        hit = [sh for ln, sh in miss_at.get(sf, ()) if ln == int(sl)]
        last = c.rsplit(".", 1)[-1].rsplit("::", 1)[-1]
        par = c.rsplit(".<locals>.", 1)[0] if ".<locals>.λ@" in c else None
        own = c.rsplit(".<locals>.", 1)[0] if ".<locals>." in c else None  # 람다·객체 글자 속 처리기({ onchange: () => … })
        if own is not None and own == s and (s, c) in defines:
            k = "own_lambda_via_builtin"  # 자기 안 람다를 내장(map·then·addEventListener·h() 의 on… 칸)에 넘김 — 지도에는 정의 선으로 있음
        elif hit:
            k = "static_miss:" + hit[0]
        elif par is not None and par != s:
            k = "lambda_callback"  # 함수 안 람다를 내장(reduce·filter·map)·다른 함수가 대신 부름
        elif any(a == s and b.rsplit(".", 1)[-1].rsplit("::", 1)[-1] == last for (a, b) in static):
            k = "static_other_target"  # 정적은 같은 이름의 다른 함수로 이음(덮어쓴 객체 메서드)
        else:
            k = "not_in_any_miss"
        shapes[k] += 1
        samples[k].append((s, c, f"{sf}:{sl}"))
    fn_nodes = [n for n, v in js_nodes.items() if v.get("kind") != "file"]
    return {"nodes": len(fn_nodes), "ran": len(ran_nodes & set(fn_nodes)), "static": len(static),
            "static_seen": len(static & set(run)), "run": len(run), "run_only": sum(1 for p in run if p not in static),
            "shapes": dict(shapes), "samples": {k: v[:12] for k, v in samples.items()},
            "unran": sorted(set(fn_nodes) - ran_nodes), "ran_nodes": ran_nodes,
            "static_unseen": sorted(static - set(run)), "run_pairs": set(run)}


VALUE_KINDS = {"ref", "callback", "stored", "value", "returned", "param_value", "table", "obj"}  # 함수를 값으로 넘김·담음
FAN_KINDS = {"factory", "ctx"}  # 만든 값의 메서드·ctx 도구: 이름이 같은 후보 모두로 펼친 선


def unrun_why(U, s, evidence=None):
    """실행이 안 지난 JS 정적 선마다 이유 칸 하나 → ({짝: 칸}, 쓰인 근거 번호)
    module_load          import 로 그 모듈을 읽음(모듈 맨 위 코드는 기록기가 안 본다) — 읽는 쪽 파일의 함수가 돌았으면 읽힌 것
    end_node_unran       부르는 쪽 함수가 안 돎(그 함수의 이유는 노드 쪽에서)
    value_called_elsewhere 함수를 값으로 넘기거나 담은 선 — 불린 쪽은 돌았다(받은 쪽·브라우저가 부름)
    fan_other_target     펼친 선(factory·ctx) — 같은 이름의 다른 후보로 간 실행 짝이 있다
    evidence:<칸>        근거 장부(docs/audit/unrun_evidence.json 의 js_edges: 부르는 쪽·불린 쪽·자리·칸·왜)
    none                 이유 없음
    짝 단위다: JS 기록에는 '그 줄까지 갔나'가 없다(함수 들어감만 적는다)."""
    js = {n: v for n, v in U.nodes.items() if v.get("lang") == "js"}
    kinds = collections.defaultdict(set)
    for (a, b, k) in U.edges:
        if k != "defines" and a in js and b in js:
            kinds[(a, b)].add(k)
    ran = s["ran_nodes"]
    ran_files = {js[n]["file"] for n in ran if n in js}
    last = lambda n: n.rsplit(".", 1)[-1].rsplit("::", 1)[-1]
    by_caller = collections.defaultdict(set)
    for a, b in s["run_pairs"]:
        by_caller[a].add(b)
    ev = (evidence or {}).get("js_edges", [])
    out, used = {}, set()
    for a, b in s["static_unseen"]:
        ks = kinds[(a, b)]
        mod = a.endswith("::<module>")
        if b.endswith("::<module>"):
            out[(a, b)] = "module_load" if js[a]["file"] in ran_files else "none"
            continue
        if not mod and a not in ran:
            out[(a, b)] = "end_node_unran"
            continue
        if ks <= VALUE_KINDS and b in ran:
            out[(a, b)] = "value_called_elsewhere"
            continue
        if ks & FAN_KINDS and ks <= FAN_KINDS | VALUE_KINDS and any(last(x) == last(b) and x != b for x in by_caller[a]):
            out[(a, b)] = "fan_other_target"
            continue
        hit = None
        for i, e in enumerate(ev):
            f, _, ln = str(e.get("at", "")).rpartition(":")
            if not ln.isdigit() or not e.get("class"):
                raise ValueError(f"js_edges 근거 칸에 자리(파일:줄)·칸이 없다: {e}")
            if a.split("::", 1)[1] == e["caller"] and b.split("::", 1)[1] == e["callee"] and js[a]["file"] == f and \
                    js[a]["line"] <= int(ln) <= js[a]["end"]:
                hit = i
                break
        if hit is not None:
            used.add(hit)
            out[(a, b)] = "evidence:" + ev[hit]["class"]
        else:
            out[(a, b)] = "none"
    return out, used


def merge(records, inv=None):
    """기록 여럿 → 하나. 판마다 계측 사본이 달라 열 보정표(shift)도 다르다(계측 글 길이가 바뀌면 같은 줄의 밀림이 다름):
    부른 자리 열을 그 판의 표로 원본 열로 되돌려 적고, 합친 기록의 표는 비운다."""
    inv = inv or inventory.Inventory()
    rec, seen, ran = [], set(), set()
    for r in records:
        shift = r.get("shift", {})
        for x in r.get("rec", []):
            site, _, callee = x.partition("|")
            parts = site.split(":")
            if len(parts) >= 3 and parts[-1].isdigit() and parts[-2].isdigit():
                sf = ":".join(parts[:-2])
                if sf.startswith("url:"):
                    sf = _url_file(inv, sf[4:])
                site = f"{sf}:{parts[-2]}:{_orig_col(shift, f'{sf}:{parts[-2]}', int(parts[-1]))}"
            x = site + "|" + callee
            if x not in seen:
                seen.add(x)
                rec.append(x)
        ran |= set(r.get("ran", []))
    return {"rec": rec, "ran": sorted(ran), "shift": {}}


def report(record_paths, verbose=False):
    import mapview
    U = mapview.load(with_observed=False)
    if isinstance(record_paths, str):
        record_paths = [record_paths]
    recs = []
    for p in record_paths:
        with open(p) as fh:
            recs.append(json.load(fh))
    rec = recs[0] if len(recs) == 1 else merge(recs)
    s = compare(U, rec)
    out = ["| 언어 | 정적 노드(함수) | 실행된 노드(분모 대비) | 정적 선(짝) | 실행이 지난 정적 선 | 실행 선 | 실행에만 |",
           "|---|---|---|---|---|---|---|",
           f"| JS | {s['nodes']} | {s['ran']} ({100 * s['ran'] / max(1, s['nodes']):.0f}%) | {s['static']} | "
           f"{s['static_seen']} ({100 * s['static_seen'] / max(1, s['static']):.0f}%) | {s['run']} | {s['run_only']} |",
           "\nJS 실행 기록 칸:"]
    for k, v in sorted(s["shapes"].items(), key=lambda x: -x[1]):
        out.append(f"  {k:32} {v}")
    evf = os.path.join(inventory.ROOT, "docs/audit/unrun_evidence.json")
    evidence = json.load(open(evf)) if os.path.exists(evf) else {}
    why, used = unrun_why(U, s, evidence)
    out.append(f"\nJS 안 지난 정적 선 {len(why)} · 안 돈 함수 {len(s['unran'])} — 이유 칸(짝 단위):")
    for k, v in collections.Counter(why.values()).most_common():
        out.append(f"  {k:32} {v}")
    stale = [e for i, e in enumerate(evidence.get("js_edges", [])) if i not in used]
    out.append(f"  이유 없음 {sum(1 for v in why.values() if v == 'none')} · 쓰이지 않은 근거 {len(stale)}")
    for p, k in sorted(why.items()):
        if k == "none":
            out.append(f"     없음 {p[0]} → {p[1]}")
    for e in stale:
        out.append(f"     안 쓰임 {e}")
    if verbose:
        for k, v in s["samples"].items():
            out.append(f"  [{k}]")
            out += [f"     {x}" for x in v]
        by_file = collections.Counter(U.nodes[n]["file"] for n in s["unran"])
        out.append("  안 돈 함수(파일별): " + ", ".join(f"{os.path.basename(f)} {c}" for f, c in by_file.most_common(20)))
    return "\n".join(out)
