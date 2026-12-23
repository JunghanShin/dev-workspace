"""두 번째 방법 대조(Python): 부르는 자리마다 jedi 의 '정의로 가기' ↔ 정적 지도(pygraph.py).

  ① 리눅스(jedi 가 있는 곳): python3 /src/dev/map/py_defcheck.py scan /src <파일 목록> <결과 JSON>
  ② 맥: python3 dev/map/ws_map.py pydef <결과 JSON> [-v]
pygraph 의 규칙과 독립된 분석기로 모든 부르기(`f()`·`a.b()`)를 다시 푼다. jedi 가 저장소 안 def/class 로 가면 짝
(부르는 함수, 정의)이 되고, 그 짝이 지도에 있는지 본다. '못 이은 자리' 칸마다 jedi 가 어디로 갔는지도 센다:
  outside   라이브러리·내장으로 감(밖임이 확인됨)
  ours      저장소 안 정의로 감 — 지도에 그 짝이 없으면 놓침
  unknown   jedi 도 못 감
파일 20개씩 새 프로세스에서 푼다(한 프로세스에서 이어 풀면 jedi 가 오류 없이 뒤 파일을 못 푼다 — 스튜디오 실측).
ast 의 칸은 UTF-8 바이트, jedi 는 글자라 한글 줄에서 칸을 바꾼다.
"""
import ast
import collections
import json
import os
import sys

CHUNK = 20


def call_sites(src):
    """[(부르기 줄, 이름 줄, 이름 칸(바이트), 속성인가, 이름)] — 이름·속성 부르기만(값 부르기 f()() 는 jedi 도 자리가 없다)"""
    out = []
    for n in ast.walk(ast.parse(src)):
        if isinstance(n, ast.Call):
            fn = n.func
            if isinstance(fn, ast.Name):
                out.append((n.lineno, fn.lineno, fn.col_offset, False, fn.id))
            elif isinstance(fn, ast.Attribute) and fn.end_lineno is not None:
                out.append((n.lineno, fn.end_lineno, fn.end_col_offset - len(fn.attr.encode()), True, fn.attr))
    return out


def _scan_chunk(args):
    import jedi
    root, files = args
    rows, fails = [], []
    for p in files:
        full = os.path.join(root, p)
        try:
            src = open(full, encoding="utf-8").read()
            sites = call_sites(src)
            proj = jedi.Project(root, added_sys_path=[os.path.dirname(full), root], smart_sys_path=False)
            script = jedi.Script(src, path=full, project=proj)
        except Exception as e:  # jedi·ast 가 그 파일을 못 읽으면 그 파일 자리는 대조 밖 — 센다
            fails.append((p, 0, repr(e)[:200]))
            continue
        lines = src.splitlines()
        for at, line, bcol, is_attr, name in sites:
            text = lines[line - 1] if 0 < line <= len(lines) else ""
            col = len(text.encode("utf-8")[:bcol].decode("utf-8", errors="ignore"))
            try:
                names = script.goto(line, col, follow_imports=True)
                if not names:
                    names = script.infer(line, col)
            except Exception as e:  # jedi 내부 실패는 '못 감'으로 센다(조용히 빠지면 대조 범위가 준 것을 모른다)
                fails.append((p, at, repr(e)[:200]))
                continue
            got = []
            for nm in names:
                if nm.type == "param":
                    got.append(["param", 0, "param"])  # 매개변수로 받은 것을 부름 — 정의가 아니다
                    continue
                mp = str(nm.module_path) if nm.module_path else ""
                if mp.startswith(root + "/") and nm.line:
                    got.append([os.path.relpath(os.path.realpath(mp), os.path.realpath(root)), nm.line, nm.type])
                else:
                    got.append(["ext:" + (nm.module_name or "?"), 0, nm.type])
            rows.append([p, at, name, is_attr, got])
    return rows, fails


def scan(root, list_file, out_file):
    import multiprocessing as mp
    files = [x for x in open(list_file).read().split("\n") if x]
    chunks = [(root, files[i:i + CHUNK]) for i in range(0, len(files), CHUNK)]
    rows, fails = [], []
    with mp.get_context("spawn").Pool(2, maxtasksperchild=1) as pool:
        for r, f in pool.imap(_scan_chunk, chunks):
            rows += r
            fails += f
    json.dump({"rows": rows, "fails": fails, "files": files}, open(out_file, "w"), ensure_ascii=False)
    print(f"파일 {len(files)} · 부르는 자리 {len(rows)} · jedi 실패 {len(fails)}")


def compare(data, g=None, inv=None):
    import callgraph
    import inventory
    inv = inv or inventory.Inventory()
    g = g or callgraph.build(inv)
    py = {k: v for k, v in g.nodes.items() if v.get("lang") == "py"}
    by_file = collections.defaultdict(list)
    for k, v in py.items():
        by_file[v["file"]].append((v["line"], v["end"], k))

    def at(f, line):
        best = None
        for a, b, k in by_file.get(f, ()):
            if a <= line <= b and (best is None or b - a < best[0]):
                best = (b - a, k)
        return best[1] if best else None
    edges = collections.defaultdict(set)
    for (a, b, k) in g.edges:
        if k != "defines":
            edges[a].add(b)
    miss_shape = {}
    for shape, items in g.miss.items():
        if shape.startswith("py."):
            for f, ln, what in items:  # 같은 줄의 다른 부르기와 섞이지 않게 이름까지 맞춘다
                miss_shape.setdefault((f, ln, what.rsplit(".", 1)[-1].split("(")[0]), shape)
    canon = lambda p: inv.files[p].canon if p in inv.files else p
    meth = collections.defaultdict(list)  # 메서드 이름 → 노드(x.이름() 이 닿을 수 있는 것은 클래스 메서드뿐)
    for k in py:
        parts = k.split("::", 1)[1].split(".")
        if len(parts) >= 2 and parts[-2] != "<locals>":
            meth[parts[-1]].append(k)
    verdict = collections.defaultdict(collections.Counter)
    collide = []
    pairs, missing, per_file = {}, {}, collections.Counter()
    shape_res = collections.defaultdict(collections.Counter)
    files_seen = set()
    for f, line, name, is_attr, got in data["rows"]:
        f = canon(f)
        files_seen.add(f)
        caller = at(f, line)
        ours, outside = [], False
        for tf, tl, ty in got:
            if tf.startswith("ext:"):
                outside = True
            elif tf != "param" and ty in ("function", "class"):
                t = at(canon(tf), tl)
                if t and py[t]["line"] <= tl <= py[t]["line"] + 30 and not t.endswith("::<module>"):
                    ours.append((t, ty))
                elif ty == "class":
                    ours.append((f"{canon(tf)}::{name}", "class"))  # __init__ 없는 클래스 — 노드가 없다
        shape = miss_shape.get((f, line, name))
        if shape:
            r = "ours" if ours else "outside" if outside else "param" if any(t[0] == "param" for t in got) else "unknown"
            shape_res[shape][r] += 1
            if r != "unknown":
                verdict[shape]["jedi:" + r] += 1
            elif name not in meth:
                verdict[shape]["no_such_name"] += 1
            else:
                verdict[shape]["name_collision"] += 1
                collide.append((f, line, name, caller))
        for t, ty in ours:
            if caller is None or t == caller:
                continue
            ok = t in edges[caller]
            if not ok and ty == "class":  # 클래스를 부르면 지도는 생성자(조상 포함)로 잇는다. 생성자가 없으면 선도 없다
                ok = any(b.startswith(t.rsplit("::", 1)[0] + "::") and b.endswith(".__init__") for b in edges[caller]) \
                    or t not in py
            pairs[(caller, t)] = f"{f}:{line}"
            per_file[f] += 1
            if not ok:
                missing[(caller, t)] = (f"{f}:{line}", shape or "")
    return {"sites": len(data["rows"]), "fails": data["fails"], "files": len(files_seen), "pairs": len(pairs),
            "hit": len(pairs) - len(missing), "pair_list": sorted(pairs), "missing": sorted((a, b, w, s) for (a, b), (w, s) in missing.items()),
            "shape_res": {k: dict(v) for k, v in shape_res.items()},
            "verdict": {k: dict(v) for k, v in verdict.items()}, "collide": sorted(collide, key=str), "meth": dict(meth),
            "edges": {k: set(v) for k, v in edges.items()},
            "files_without_pairs": sorted(f for f in files_seen if not per_file[f])}


def collisions_vs_run(s, trace_dir):
    """이름 겹침 자리를 실행 기록에 댄다 → {칸: 수}
    ran_to_ours   그 함수에서 그 이름의 우리 메서드로 간 실행 짝이 있다(정적이 놓친 선 — 실행 대조의 '실행에만' 에도 나온다)
    ran_not_ours  그 함수는 돌았는데 그 이름의 우리 메서드로 간 짝이 없다
    caller_unran  그 함수가 안 돎(판정 못 함)"""
    import trace_cmp
    py = next(x for x in trace_cmp.compare_all(trace_dir) if x[0] == "Python")[1]
    out = collections.Counter()
    rows = []
    for f, line, name, caller in s["collide"]:
        cands = s["meth"].get(name, ())
        hit = [c for c in cands if (caller, c) in py["run_set"]]
        k = "caller_unran" if caller not in py["ran_set"] else "ran_not_ours" if not hit else \
            "ran_linked" if all(c in s["edges"].get(caller, ()) for c in hit) else "ran_to_ours"
        out[k] += 1
        rows.append((k, f, line, name, caller))
    return dict(out), rows


def report(path, verbose=False, trace_dir=None):
    s = compare(json.load(open(path)))
    out = [f"jedi 정의로 가기: 파일 {s['files']} · 부르는 자리 {s['sites']} · jedi 실패 {len(s['fails'])}",
           f"저장소 안 정의로 간 짝 {s['pairs']} · 지도에 있음 {s['hit']} · 지도에 없음 {len(s['missing'])}",
           f"짝이 하나도 안 나온 파일 {len(s['files_without_pairs'])}: {', '.join(s['files_without_pairs'][:12])}",
           "못 이은 자리 칸 × jedi 결과:"]
    for k, v in sorted(s["shape_res"].items()):
        out.append(f"  {k:24} " + " · ".join(f"{a} {b}" for a, b in sorted(v.items(), key=lambda x: -x[1])))
    out.append("못 이은 자리 판정(jedi 가 풂 / 그 이름 메서드 없음 / 이름 겹침):")
    for k, v in sorted(s["verdict"].items()):
        out.append(f"  {k:24} " + " · ".join(f"{a} {b}" for a, b in sorted(v.items(), key=lambda x: -x[1])))
    if trace_dir:
        c, rows = collisions_vs_run(s, trace_dir)
        out.append("이름 겹침 자리 × 실행 기록: " + " · ".join(f"{k} {v}" for k, v in sorted(c.items())))
        for k, f, line, name, caller in rows:
            if verbose or k != "ran_not_ours":
                out.append(f"  {k} {f}:{line} .{name}()  in {caller}")
    elif verbose:
        for f, line, name, caller in s["collide"]:
            out.append(f"  겹침 {f}:{line} .{name}()  in {caller}")
    for a, b, w, sh in s["missing"] if verbose else s["missing"][:40]:
        out.append(f"  없음 {w}  {a} → {b}  {sh}")
    return "\n".join(out)


if __name__ == "__main__":
    if len(sys.argv) == 5 and sys.argv[1] == "scan":
        scan(os.path.realpath(sys.argv[2]), sys.argv[3], sys.argv[4])
    else:
        print(__doc__)
        sys.exit(2)
