"""두 번째 방법 대조(JS), 맥 쪽: js_defcheck.js(TypeScript 형 검사기) 결과 ↔ 정적 지도(js_ast.js).

  python3 dev/map/ws_map.py jsdef <jsdef.json> [-v]
짝 = (부르는 자리를 품은 가장 안쪽 함수 노드, 검사기가 간 선언의 함수 노드). 그 짝이 지도 선에 있는지 본다.
'못 이은 자리' 칸마다 검사기 결과도 센다: outside(lib.*.d.ts 로 감)·ours·value(함수 아닌 값)·param·unknown(형이 any).
"""
import collections
import json

import inventory


def _inside(v, line, col):
    if not (v["line"] <= line <= v["end"]):
        return False
    if v.get("col") is None:
        return True
    if line == v["line"] and col < v["col"]:
        return False
    if line == v["end"] and col > v["end_col"]:
        return False
    return True


def compare(data, U=None, inv=None):
    import mapview
    inv = inv or inventory.Inventory()
    U = U or mapview.load(with_observed=False)
    js = {n: v for n, v in U.nodes.items() if v.get("lang") == "js"}
    by_file = collections.defaultdict(list)
    for n, v in js.items():
        by_file[v["file"]].append(n)

    def at(f, line, col):
        best = None
        for n in by_file.get(f, ()):
            v = js[n]
            if _inside(v, line, col):
                size = (v["end"] - v["line"]) * 100000 + ((v.get("end_col") or 0) - (v.get("col") or 0))
                if v.get("kind") == "file" or n.endswith("::<module>"):
                    size = 10 ** 12
                if best is None or size < best[0]:
                    best = (size, n)
        return best[1] if best else None
    edges = collections.defaultdict(set)
    for (a, b, k) in U.edges:
        if k != "defines" and a in js:
            edges[a].add(b)
    miss_shape = {}
    for shape, items in U.miss.items():
        if shape.startswith("js."):
            for f, ln, what in items:
                miss_shape.setdefault((f, ln, str(what).rsplit(".", 1)[-1].split("(")[0].strip()), shape)
    canon = lambda p: inv.files[p].canon if p in inv.files else p
    # 속성으로 묶인 함수 이름({ has() {} }·box.set = …·export default { update }) — x.이름() 이 닿을 수 있는 것은 이것뿐
    prop = collections.defaultdict(list)
    for n in js:
        parts = n.split("::", 1)[1].split(".")
        if len(parts) >= 2 and parts[-2] != "<locals>":
            prop[parts[-1]].append(n)
    verdict = collections.defaultdict(collections.Counter)
    collide = []
    pairs, missing = {}, {}
    per_file, files = collections.Counter(), set()
    shape_res = collections.defaultdict(collections.Counter)
    res = collections.Counter()
    for f, line, col, name, got in data["rows"]:
        f = canon(f)
        files.add(f)
        caller = at(f, line, col)
        ours = []
        kinds = {g[0] for g in got}
        for tf, tl, tc in got:
            if tf in ("ext", "param", "value", "!error"):
                continue
            t = at(canon(tf), tl, tc)
            if t and not t.endswith("::<module>"):
                ours.append(t)
        r = "ours" if ours else "outside" if "ext" in kinds else "param" if "param" in kinds else \
            "value" if "value" in kinds else "unknown"
        res[r] += 1
        shape = miss_shape.get((f, line, name))
        if shape:
            shape_res[shape][r] += 1
            if r in ("outside", "value", "param", "ours"):
                verdict[shape]["checker:" + r] += 1          # 검사기가 풂
            elif name not in prop:
                verdict[shape]["no_such_name"] += 1          # 저장소에 그 이름으로 묶인 함수가 없다 — 우리 것일 수 없다
            else:
                verdict[shape]["name_collision"] += 1        # 같은 이름의 우리 함수가 있어 밖이라고 못 박지 못함
                collide.append((f, line, name, caller))
        for t in ours:
            if caller is None or caller == t:
                continue
            pairs[(caller, t)] = f"{f}:{line}"
            per_file[f] += 1
            if t not in edges[caller]:
                missing[(caller, t)] = (f"{f}:{line}", shape or "")
    return {"sites": len(data["rows"]), "files": len(files), "res": dict(res), "pairs": len(pairs),
            "hit": len(pairs) - len(missing), "pair_list": sorted(pairs), "missing": sorted((a, b, w, s) for (a, b), (w, s) in missing.items()),
            "shape_res": {k: dict(v) for k, v in shape_res.items()},
            "verdict": {k: dict(v) for k, v in verdict.items()}, "collide": sorted(collide, key=str), "prop": dict(prop),
            "files_without_pairs": sorted(x for x in files if not per_file[x])}


def report(path, verbose=False):
    s = compare(json.load(open(path)))
    out = [f"TS 검사기 정의로 가기: 파일 {s['files']} · 부르는 자리 {s['sites']} · 결과 " +
           ", ".join(f"{k} {v}" for k, v in sorted(s["res"].items(), key=lambda x: -x[1])),
           f"저장소 안 함수로 간 짝 {s['pairs']} · 지도에 있음 {s['hit']} · 지도에 없음 {len(s['missing'])}",
           f"짝이 하나도 안 나온 파일 {len(s['files_without_pairs'])}: {', '.join(s['files_without_pairs'])}",
           "못 이은 자리 칸 × 검사기 결과:"]
    for k, v in sorted(s["shape_res"].items()):
        out.append(f"  {k:20} " + " · ".join(f"{a} {b}" for a, b in sorted(v.items(), key=lambda x: -x[1])))
    out.append("못 이은 자리 판정(검사기가 풂 / 그 이름 함수 없음 / 이름 겹침):")
    for k, v in sorted(s["verdict"].items()):
        out.append(f"  {k:20} " + " · ".join(f"{a} {b}" for a, b in sorted(v.items(), key=lambda x: -x[1])))
    for f, line, name, caller in s["collide"]:
        out.append(f"  겹침 {f}:{line} .{name}()  in {caller}")
    for a, b, w, sh in s["missing"] if verbose else s["missing"][:40]:
        out.append(f"  없음 {w}  {a} → {b}  {sh}")
    return "\n".join(out)
