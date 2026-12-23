"""셸 함수 실행 대조(dev/map): 통로 기록기(trace/chansh/bash_env.sh)가 남긴 fn 줄을 정적 셸 지도와 견준다.

기록 줄(k-<pid> 파일): fn  call  <함수>  <부른 쪽 함수|main|source>  <함수가 적힌 파일>  <부른 쪽이 적힌 파일>
  bash 의 DEBUG trap + functrace 가 함수 안 첫 명령에서 한 번 적는다(프로세스·짝마다 한 번).
정적: 셸 함수 노드(lang sh, kind function)와 그 함수로 가는 name 선(이름으로 부름). ref 선(이름을 값으로 넘김 —
  until_ok 5 api_ok · trap stop_all INT)은 받은 함수·bash 가 부르므로 부른 쪽이 다르다: 끝 함수가 돌았는지로만 본다.
판은 저장소 사본(/root/ws·/out/ws·/tmp/wsx …)에서 돌므로 파일은 경로 꼬리가 가장 길게 맞고 그 이름의 함수가 있는 저장소 파일로 접는다.
"""
import collections
import glob
import os


def load(dirs):
    """→ {(함수, 부른 쪽, 함수 파일, 부른 쪽 파일)}, 읽은 파일 수"""
    rows, n = set(), 0
    for d in dirs:
        for f in glob.glob(os.path.join(d, "k-*")):
            n += 1
            with open(f, errors="replace") as fh:
                for ln in fh:
                    if not ln.startswith("fn\tcall\t"):
                        continue
                    p = ln.rstrip("\n").split("\t")
                    if len(p) >= 6:
                        rows.add((p[2], p[3], p[4], p[5]))
    return rows, n


def _suffix(a, b):
    """두 경로의 끝에서부터 같은 마디 수"""
    x, y = a.strip("/").split("/"), b.strip("/").split("/")
    n = 0
    while n < len(x) and n < len(y) and x[-1 - n] == y[-1 - n]:
        n += 1
    return n


def compare(U, rows):
    funcs = {n: v for n, v in U.nodes.items() if v.get("lang") == "sh" and v.get("kind") == "function"}
    by_base = collections.defaultdict(set)  # 파일 이름 → 저장소 셸 파일
    for n, v in U.nodes.items():
        if v.get("lang") == "sh" and v.get("file"):
            by_base[os.path.basename(v["file"])].add(v["file"])
    has = collections.defaultdict(set)
    for n, v in funcs.items():
        has[v["file"]].add(v["name"])

    def repo_file(path, need=None):
        """실행 사본 경로 → 저장소 파일. need 가 있으면 그 이름의 함수를 가진 파일만. 꼬리가 가장 길게 맞는 하나, 같으면 모름"""
        c = [f for f in by_base.get(os.path.basename(path), ()) if need is None or need in has[f]]
        if len(c) <= 1:
            return c[0] if c else None
        whole = [f for f in c if _suffix(f, path) == len(f.split("/"))]  # 저장소 경로 전체가 실행 경로의 꼬리(사본 뿌리 밑 그대로)
        c = whole or c
        c.sort(key=lambda f: -_suffix(f, path))
        return c[0] if len(c) == 1 or _suffix(c[0], path) > _suffix(c[1], path) else None

    def file_node(f):
        return f + "::<module>"

    static = collections.defaultdict(set)
    for (a, b, k), _ in U.edges.items():
        if b in funcs and k in ("name", "ref"):
            static[(a, b)].add(k)
    name_pairs = {p for p, ks in static.items() if "name" in ks and p[0] != p[1]}
    ref_only = {p for p, ks in static.items() if ks == {"ref"}}
    ref_targets = {b for (a, b), ks in static.items() if "ref" in ks}
    ran, run, shapes = set(), set(), collections.Counter()
    unknown = set()
    for fn, caller, ff, cf in rows:
        f = repo_file(ff, fn)
        if f is None:
            shapes["callee.not_ours"] += 1  # 저장소 밖 셸 함수(시스템 스크립트·판 스크립트 자신)
            unknown.add((fn, ff))
            continue
        b = f"{f}::{fn}"
        ran.add(b)
        if caller in ("main", "source"):
            g = f if cf == ff else repo_file(cf)  # 같은 파일 맨 위에서 불렀으면 그 함수의 파일(풀린 제품 묶음의 install.sh 처럼 이름만 남은 경로)
            if g is None:
                shapes["site.not_ours"] += 1
                continue
            a = file_node(g)
        else:
            g = repo_file(cf, caller)
            if g is None and cf == ff and caller in has[f]:
                g = f
            if g is None:
                shapes["site.not_ours"] += 1
                continue
            a = f"{g}::{caller}"
            ran.add(a)
        if a != b:
            run.add((a, b))
    run_only = {}
    for p in run - name_pairs:
        a, b = p
        if p in ref_only:
            run_only[p] = "ref_called_here"  # 값으로 넘긴 자리와 부른 자리가 같은 함수 안
        elif b in ref_targets:
            run_only[p] = "via_value"  # 이름을 값으로 넘겨받은 쪽이 불렀다(until_ok → api_ok, trap)
        else:
            run_only[p] = "none"
    unrun_fn = {}
    callers = collections.defaultdict(set)
    for (a, b) in static:
        callers[b].add(a)
    for n in sorted(set(funcs) - ran):
        cs = callers.get(n, set())
        unrun_fn[n] = "no_caller" if not cs else "callers_unran" if all(c in funcs and c not in ran for c in cs) \
            else "none"
    unrun_edge = {}
    for p in sorted(name_pairs - run):
        a, b = p
        unrun_edge[p] = "end_node_unran" if b not in ran or (a in funcs and a not in ran) else "none"
    return {"funcs": len(funcs), "ran": len(ran & set(funcs)), "name_pairs": len(name_pairs),
            "seen": len(name_pairs & run), "run_pairs": len(run), "run_only": run_only, "unrun_fn": unrun_fn,
            "unrun_edge": unrun_edge, "shapes": dict(shapes), "unknown": sorted(unknown),
            "ref_only": len(ref_only), "ref_target_ran": len({b for (_, b) in ref_only} & ran),
            "ref_targets": len({b for (_, b) in ref_only})}


def evidence_apply(s, evidence):
    """근거 장부(docs/audit/unrun_evidence.json 의 sh_funcs·sh_edges)로 'none' 을 채운다. 쓰이지 않은 칸을 돌려준다"""
    used = set()
    for i, e in enumerate(evidence.get("sh_funcs", [])):
        nid = f"{e['file']}::{e['func']}"
        if s["unrun_fn"].get(nid) in ("none", "no_caller", "callers_unran"):
            s["unrun_fn"][nid] = "evidence:" + e.get("class", "why")
            used.add(("f", i))
    for i, e in enumerate(evidence.get("sh_edges", [])):
        for (a, b), k in list(s["unrun_edge"].items()):
            if k == "none" and a.endswith(e["caller"]) and b == f"{e['file']}::{e['callee']}":
                s["unrun_edge"][(a, b)] = "evidence:" + e.get("class", "why")
                used.add(("e", i))
    return [e for i, e in enumerate(evidence.get("sh_funcs", [])) if ("f", i) not in used] + \
           [e for i, e in enumerate(evidence.get("sh_edges", [])) if ("e", i) not in used]


def report(dirs, verbose=False):
    import json
    import inventory
    import mapview
    U = mapview.load(with_observed=False)
    rows, nfiles = load(dirs)
    s = compare(U, rows)
    evf = os.path.join(inventory.ROOT, "docs", "audit", "unrun_evidence.json")
    stale = evidence_apply(s, json.load(open(evf)) if os.path.exists(evf) else {})
    out = [f"셸 함수 실행 기록: 기록 파일 {nfiles} · fn 줄(서로 다른) {len(rows)}",
           "| 언어 | 정적 함수 | 돈 함수 | 이름 부르기 선(짝) | 실행이 지난 선 | 실행 선 | 실행에만 |", "|---|---|---|---|---|---|---|",
           f"| 셸 | {s['funcs']} | {s['ran']} ({100 * s['ran'] // max(1, s['funcs'])}%) | {s['name_pairs']} | "
           f"{s['seen']} ({100 * s['seen'] // max(1, s['name_pairs'])}%) | {s['run_pairs']} | {len(s['run_only'])} |",
           f"값으로 넘긴 이름(ref 만 있는 짝) {s['ref_only']} — 끝 함수 {s['ref_targets']} 가운데 돈 것 {s['ref_target_ran']}",
           "기록 칸: " + (" · ".join(f"{k} {v}" for k, v in sorted(s["shapes"].items())) or "없음")]
    for title, d in (("실행에만", s["run_only"]), ("안 돈 함수", s["unrun_fn"]), ("안 지난 선", s["unrun_edge"])):
        c = collections.Counter(d.values())
        out.append(f"{title} {len(d)}: " + (" · ".join(f"{k} {v}" for k, v in c.most_common()) or "없음"))
        for k, v in sorted(d.items(), key=lambda x: str(x)):
            if verbose or v == "none":
                out.append(f"   {v:18s} {k if isinstance(k, str) else ' → '.join(k)}")
    out.append(f"이유 없음: 함수 {sum(1 for v in s['unrun_fn'].values() if v == 'none')} · "
               f"선 {sum(1 for v in s['unrun_edge'].values() if v == 'none')} · "
               f"실행에만 {sum(1 for v in s['run_only'].values() if v == 'none')} · 쓰이지 않은 근거 {len(stale)}")
    if verbose and s["unknown"]:
        out.append("저장소 밖 셸 함수: " + ", ".join(f"{a}({os.path.basename(b)})" for a, b in s["unknown"][:30]))
    return "\n".join(out)
