"""교차 확인(dev/map): 통로 측정기와 다른 방법(넓은 git grep)으로 이름을 모아 서로 빠진 것을 본다.

측정기는 '주는 자리·받는 자리' 모양을 좁게 읽고, 여기서는 모양을 따지지 않고 이름처럼 생긴 글을 넓게 줍는다.
  grep 에만 있는 이름  = 측정기가 놓쳤을 수 있는 이름(손으로 보고 칸을 판정)
  측정기에만 있는 이름 = 측정기가 글자 그대로가 아닌 데서 만든 이름(접두 붙이기·틀 펼치기 등)
  python3 dev/map/ws_map.py cross
"""
import collections
import re
import subprocess

import channels
import inventory

# 통로 → (git grep -E 정규식, 이름 뽑기 정규식, 고를 파일 꼬리)
GREPS = {
    "env": (r"(WORKSPACE|WORKER|MEDIA|REST|MANAGER)_[A-Z0-9_]+",
            r"\b((?:WORKSPACE|WORKER|MEDIA|REST|MANAGER)_[A-Z0-9_]+)\b", None),
    "op": (r"[^a-z_]op[^a-z_]", r"\bop\b[^\n]{0,12}?[\"']([a-z_]{2,})[\"']", None),
    "rest": (r"/api/", r"[\"'`](/api/[A-Za-z0-9_/:{}$.-]*)", None),
    "event": (r"\"code\"", r"\"code\"\s*[:,]\s*\"([a-z][a-z0-9_.]+)\"", None),
    "signal": (r"SIG[A-Z]+", r"\b(SIG[A-Z]{3,})\b", None),
    "path": (r"\.(json|jsonl|sock|conf)[\"']",
             r"[\"'/]([A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)?\.(?:json|jsonl|sock|conf))[\"']", None),
    "launch": (r"[a-z0-9_-]+\.sh", r"(?<![\w.-])([a-z0-9_-]+\.sh)\b", None),
    "errcode": (r"\"(code|error)\"", r"\"(?:code|error)\"\s*[:,]\s*\"([a-z][a-z0-9_]+)\"", None),
}
# 이름 앞마디가 정해진 통로: 측정기가 본 앞마디로 넓게 줍는다(앞마디 자체를 놓친 건 못 봄 — 그건 '실재' 칸이 아니라 측정기 몫)
PREFIXED = {"i18n": r"[\"'`]({p})\.([a-z0-9_]+(?:\.[a-z0-9_]+)*)[\"'`]",
            "cmd": r"[\"']({p})\.([a-z_]+)[\"']"}
# 넓은 모양이 없는 통로(이름이 흔한 낱말): 측정기 이름이 저장소 글에 실제로 있나만 본다
EXIST_ONLY = ("sub", "topic", "metric", "data")


def _grep(inv, pattern):
    out = subprocess.run(["git", "-c", "safe.directory=*", "-C", inv.root, "grep", "-nIE", pattern],
                         capture_output=True, text=True).stdout
    for ln in out.splitlines():
        path, _, rest = ln.partition(":")
        line, _, text = rest.partition(":")
        f = inv.files.get(path)
        if f is None or f.kind != "ours" or f.module in ("map", "docs") or path.endswith(".md"):
            continue
        yield path, int(line), text


def _norm_rest(n):
    n = re.sub(r"\$\{[^}]*\}|\{[^}]*\}|:[a-z_]+", "*", n.split("?")[0])
    return n.rstrip("/") or "/"


def check(inv=None):
    inv = inv or inventory.Inventory()
    C = channels.build(inv)
    rows = []
    detail = {}
    greps = dict(GREPS)
    for key, form in PREFIXED.items():
        pre = sorted({n.split(".")[0] for n in C.ch[key].names("give") | C.ch[key].names("take") | C.ch[key].names("decl")
                      if "." in n})
        alt = "|".join(re.escape(x) for x in pre)
        greps[key] = ("(" + alt + r")\.[a-z0-9_]", form.format(p=alt), "prefixed")
    for key, (pat, take, how) in greps.items():
        ch = C.ch[key]
        meas = {s.name for s in ch.sites}
        unk_text = " ".join(snip for items in list(ch.unknown.values()) + list(ch.generic.values()) for _, _, snip in items)
        found = collections.defaultdict(list)
        for path, line, text in _grep(inv, pat):
            for m in re.finditer(take, text):
                name = m.group(1) + "." + m.group(2) if how == "prefixed" else m.group(1)
                found[name].append(f"{path}:{line}")
        if key == "rest":
            meas_n = {_norm_rest(n) for n in meas}
            only_grep = {n for n in found if _norm_rest(n) not in meas_n and not any(
                _norm_rest(n).startswith(x.rstrip("*")) for x in meas_n if x.endswith("*"))}
            only_meas = {n for n in meas if n.startswith("/api") and _norm_rest(n) not in {_norm_rest(x) for x in found}}
        elif key == "path":  # 측정기는 데이터 폴더 기준 꼬리, grep 은 앞 폴더 하나까지 — 끝 이름으로 맞춘다
            base = {n.rsplit("/", 1)[-1].lstrip("*") for n in meas}
            only_grep = {n for n in found if n.rsplit("/", 1)[-1].lstrip(".") not in {b.lstrip(".") for b in base}}
            only_meas = {n for n in meas if not any(x.rsplit("/", 1)[-1] == n.rsplit("/", 1)[-1].lstrip("*") for x in found)}
        else:
            only_grep = {n for n in found if n not in meas and n not in unk_text}
            only_meas = {n for n in meas if n not in found}
        rows.append((key, len(found), len(meas), len(only_grep), len(only_meas)))
        detail[key] = ({n: found[n][:3] for n in sorted(only_grep)}, sorted(only_meas))
    for key in EXIST_ONLY:
        meas = {s.name for s in C.ch[key].sites if re.fullmatch(r"[\w.-]+", s.name)}
        absent = []
        for n in sorted(meas):
            hit = subprocess.run(["git", "-c", "safe.directory=*", "-C", inv.root, "grep", "-qIF", n, "--", ".",
                                  ":!dev/map", ":!*.md"], capture_output=True)
            if hit.returncode != 0:
                absent.append(n)
        rows.append((key + " (실재만)", "-", len(meas), "-", len(absent)))
        detail[key] = ({}, absent)
    return rows, detail


def report(verbose=False):
    rows, detail = check()
    out = ["| 통로 | grep 이 본 이름 | 측정기 이름 | grep 에만 | 측정기에만 |", "|---|---|---|---|---|"]
    out += [f"| {k} | {a} | {b} | {c} | {d} |" for k, a, b, c, d in rows]
    if verbose:
        for k, (g, m) in detail.items():
            out.append(f"\n### {k}\n  grep 에만:")
            out += [f"    {n}  {', '.join(w)}" for n, w in g.items()]
            out.append("  측정기에만: " + ", ".join(m))
    return "\n".join(out)
