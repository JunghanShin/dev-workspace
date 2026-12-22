"""관찰 선 장부(dev/map/observed.json) — 스튜디오 OBSERVED 와 같은 뜻.

정적 연결도가 못 그은 선 중 실행 기록(dev/map/trace/)이 실제로 지난 짝을 장부로 남겨 지도에 how="observed" 로 더한다.
  build <기록 폴더>  실행에만 있는 짝을 장부로 쓴다(칸·부른 자리 함께)
  check             장부 짝마다: 끝 노드가 사라졌으면 stale, 정적이 이제 그으면 now_static — 둘 다 장부에서 지울 것
  merge(U)          통합 연결도에 더한다(부르기 선, how=observed)
장부에 넣지 않는 칸: 정적이 일부러 다르게 세는 것(람다 몸·같은 노드) — 지도에서 이미 품은 함수로 보인다.
"""
import json
import os

import inventory

LEDGER = os.path.join(inventory.ROOT, "dev", "map", "observed.json")
SKIP = {"run_only.same_node", "run_only.lambda_callback", "run_only.import"}


def build(trace_dir, g=None, inv=None):
    import trace_cmp
    rows = []
    for lang, s, _ in trace_cmp.compare_all(trace_dir, g, inv):
        for (a, b), (k, path, line) in sorted(s["run_only_pairs"].items()):
            if k in SKIP:
                continue
            rows.append({"src": a, "dst": b, "lang": "cpp" if lang == "C++" else "py", "kind": k,
                         "at": f"{path}:{line}" if path else ""})
    return rows


def write(rows, path=LEDGER):
    with open(path, "w") as f:
        json.dump({"note": "실행 기록이 지난, 정적이 못 그은 선 — dev/map/observed.py", "edges": rows}, f,
                  ensure_ascii=False, indent=0, sort_keys=True)
        f.write("\n")


def load(path=LEDGER):
    if not os.path.exists(path):
        return []
    with open(path) as fh:
        return json.load(fh)["edges"]


def check(U, rows=None):
    rows = load() if rows is None else rows
    static = {(a, b) for (a, b, k) in U.edges if k != "defines"}
    stale = [r for r in rows if r["src"] not in U.nodes or r["dst"] not in U.nodes]
    now_static = [r for r in rows if (r["src"], r["dst"]) in static]
    return {"rows": len(rows), "stale": stale, "now_static": now_static}


def merge(U, rows=None):
    rows = load() if rows is None else rows
    n = 0
    for r in rows:
        if r["src"] in U.nodes and r["dst"] in U.nodes:
            U.edges[(r["src"], r["dst"], "observed")] += 1
            n += 1
    return n
