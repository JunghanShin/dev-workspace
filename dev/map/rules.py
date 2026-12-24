"""기준 원칙 ↔ 검사 짝 재기(dev/map): 아키텍처 기준 문서의 원칙 번호마다 이 저장소에서 그것을 집행하는 검사가 있는가.

기준 문서 §0-2: '적용됨' = 그 원칙에 짝지어진 검사가 있고 그 검사가 양방향 사보타주를 거쳤다. 짝 없는 원칙은 '지켜지지 않음'.
§7-1: 짝은 검사 쪽 코드의 표시로 말한다(문서의 표는 근거이지 정본이 아니다).

원칙마다 칸 하나:
  check      검사 코드(시험 파일·점검 셸·CI)가 그 번호를 적었다("기준 A19", "아키텍처 기준 B5·B8", 짧게 "…대기(B5)")
  table      검사 코드에는 표시가 없고 요구↔시험 표(docs/requirements-tests.md)에만 있다 — 표의 시험 이름이 코드에 실제로 있으면
             table, 없으면 table_broken
  code_only  제품 코드 주석·문서만 그 번호를 말한다(검사 없음 — 미집행)
  none       저장소 어디에도 없다(미집행 또는 이 용도에 해당 없음 — 사람이 가른다)
이 도구는 '표시가 있나'까지만 잰다. 그 검사가 정말 그 원칙을 막는지(사보타주)는 재지 않는다.
"""
import collections
import os
import re
import subprocess

import inventory

ID = r"[A-Z]\d{1,2}"
ROW = re.compile(r"^\|\s*(" + ID + r")\s*\|\s*([^|]+)\|\s*([^|]*)\|\s*([^|]*)\|(?:[^|]*\|)*?\s*([^|]*)\|\s*$")
MARK = re.compile(r"기준\s*(?:\([^)]*\)\s*)?(" + ID + r"(?:\s*[·,/∙]\s*" + ID + r")*)")
PAREN = re.compile(r"(?<![A-Za-z0-9_\]])\((?:[^()\n]*,\s)?(" + ID + r"(?:\s*[·,]\s*" + ID + r")*)(?:,\s[^()\n]*)?\)")
# 검사 코드의 짧은 표시: "상한 없는 대기(B5)·감시 밖 스레드(B8) 장부", 설명이 붙은 꼴 "(Q3, docs/… 가 장부)"·"(docs/…, S19)"
TABLE_ROW = re.compile(r"^\|\s*(" + ID + r"(?:\s*[·,]\s*" + ID + r")*)\s*\|[^|]*\|(.*)\|\s*$")
TABLE = "docs/requirements-tests.md"
NA = os.path.join(os.path.dirname(os.path.abspath(__file__)), "rules_na.json")  # 이 저장소에 해당 없는 원칙 {번호: 이유}


def load_na():
    import json
    with open(NA, encoding="utf-8") as fh:
        return json.load(fh)


def load_standard(path):
    """기준 문서 §3 의 원칙 표 → {번호: {title, need(반드시/권장), prio, layer(기본/영역 팩)}} (적힌 순서)"""
    out = collections.OrderedDict()
    sect = ""
    with open(path, errors="replace") as fh:
        for ln in fh:
            if ln.startswith("## "):
                sect = ln.strip()
            if not sect.startswith("## 3. "):
                continue
            m = ROW.match(ln.rstrip("\n"))
            if m and m.group(1) not in out:
                out[m.group(1)] = {"title": m.group(2).strip(), "need": m.group(3).strip(), "prio": m.group(4).strip(),
                                   "layer": m.group(5).strip()}
    return out


def is_check_file(path):
    """검사 코드: 시험 파일, 점검 스크립트, CI 정의. 측정 도구(dev/map)는 검사가 아니다"""
    if path.startswith("docs/"):  # 측정 도구(dev/map)는 목록에서 이미 kind=tool 로 빠진다
        return False
    b = os.path.basename(path)
    return b.startswith("test_") or "/test/" in "/" + path or path.startswith(".github/") or \
        (path.startswith("dev/") and ("check" in b or b.startswith("e2e")))


def scan(root, ids):
    """저장소 추적 파일(사본·서드파티·실행 파일 뺌)에서 '기준 <번호>' 표시 → {번호: {"check": {(파일, 줄)}, "other": {...}}}"""
    inv = inventory.Inventory(root) if root != inventory.ROOT else inventory.Inventory()
    hits = {i: {"check": set(), "other": set()} for i in ids}
    for p, f in sorted(inv.files.items()):
        if f.kind not in ("ours", "doc") or p == TABLE or p.startswith("docs/audit/"):
            continue
        try:
            text = inv.read(p)
        except (OSError, UnicodeDecodeError):
            continue
        kind = "check" if is_check_file(p) else "other"
        if "기준" not in text and kind != "check":
            continue
        for n, ln in enumerate(text.split("\n"), 1):
            found = [m.group(1) for m in MARK.finditer(ln)]
            if kind == "check" and "(" in ln:
                found += [m.group(1) for m in PAREN.finditer(ln)]
            for grp in found:
                for i in re.findall(ID, grp):
                    if i in hits:
                        hits[i][kind].add((p, n))
    return hits, inv


def load_table(root, ids):
    """요구↔시험 표 → {번호: [시험 이름]}"""
    out = collections.defaultdict(list)
    path = os.path.join(root, TABLE)
    if not os.path.exists(path):
        return out
    with open(path, errors="replace") as fh:
        for ln in fh:
            m = TABLE_ROW.match(ln.rstrip("\n"))
            if not m:
                continue
            names = re.findall(r"`([^`]+)`", m.group(2))
            for i in re.findall(ID, m.group(1)):
                if i in ids:
                    out[i] += names
    return out


def names_in_code(root, names):
    """표에 적힌 시험 이름이 추적 파일(문서 밖)에 실제로 있는가 → 있는 이름 집합. 경로 모양(dev/e2e-product.sh)은 파일이 있으면 있음"""
    have = set()
    for n in sorted(set(names)):
        if "/" in n or n.endswith((".sh", ".py", ".cpp")):
            if os.path.exists(os.path.join(root, n.split("(")[0])):
                have.add(n)
            continue
        r = subprocess.run(["git", "-C", root, "grep", "-lF", "-e", n, "--", ":!docs", ":!*.md"], capture_output=True, text=True)
        if r.stdout.strip():
            have.add(n)
    return have


def compare(standard_path, root=None):
    root = root or inventory.ROOT
    std = load_standard(standard_path)
    hits, _ = scan(root, std)
    table = load_table(root, std)
    have = names_in_code(root, [n for ns in table.values() for n in ns])
    state = {}
    na = load_na()
    for i in std:
        if hits[i]["check"]:
            state[i] = "check"
        elif table.get(i):
            state[i] = "table" if any(n in have for n in table[i]) else "table_broken"
        elif i in na:
            state[i] = "na"  # 검사·표 짝이 있으면 그쪽이 먼저다 — 장부는 짝 없는 것만 '해당 없음'으로 옮긴다
        elif hits[i]["other"]:
            state[i] = "code_only"
        else:
            state[i] = "none"
    return {"std": std, "hits": hits, "table": dict(table), "have": have, "state": state, "na": na,
            "na_stale": sorted(i for i in na if i not in std or state.get(i) != "na")}  # 장부에 있는데 기준에 없거나 이미 짝이 있음


def report(standard_path, verbose=False):
    s = compare(standard_path)
    std, state = s["std"], s["state"]
    c = collections.Counter(state.values())
    out = [f"기준 원칙 {len(std)} ↔ 이 저장소의 검사 짝 (표시가 있나까지만 — 사보타주는 재지 않음)",
           "| 칸 | 원칙 수 | 뜻 |", "|---|---|---|",
           f"| check | {c['check']} | 검사 코드가 그 번호를 적음 |",
           f"| table | {c['table']} | 요구↔시험 표에만 있고 그 시험 이름은 코드에 있음 |",
           f"| table_broken | {c['table_broken']} | 표에 있으나 적힌 시험 이름이 코드에 없음 |",
           f"| code_only | {c['code_only']} | 제품 코드·문서만 말함(검사 없음) |",
           f"| none | {c['none']} | 저장소 어디에도 없음 |",
           f"| na | {c['na']} | 이 저장소에 해당 없음(rules_na.json 에 이유) |"]
    if s["na_stale"]:
        out.append("해당 없음 장부가 낡음(기준에 없거나 이미 짝이 있음): " + ", ".join(s["na_stale"]))
    by = collections.defaultdict(collections.Counter)
    for i, st in state.items():
        by[i[0]][st] += 1
    out.append("묶음별(check·table / 전체): " + " · ".join(
        f"{g} {by[g]['check'] + by[g]['table']}/{sum(by[g].values())}" for g in sorted(by)))
    unpaired = [i for i in std if state[i] in ("code_only", "none", "table_broken")]
    must = [i for i in unpaired if std[i]["need"].startswith("반드시")]
    out.append(f"짝 없는 원칙 {len(unpaired)} (그 가운데 '반드시' {len(must)} · 우선 '상' "
               f"{sum(1 for i in unpaired if std[i]['prio'].startswith('상'))})")
    for i in unpaired:
        v = std[i]
        where = sorted(s["hits"][i]["other"])[:2]
        out.append(f"   {i:4s} {state[i]:12s} {v['need'][:3]:3s} {v['prio'][:1]:1s} {v['layer'][:6]:6s} {v['title'][:60]}" +
                   ("  ← " + ", ".join(f"{f}:{n}" for f, n in where) if where else ""))
    if verbose:
        out.append("해당 없는 원칙:")
        for i in std:
            if state[i] == "na":
                out.append(f"   {i:4s} {s['na'][i]}")
        out.append("짝 있는 원칙:")
        for i in std:
            if state[i] in ("check", "table"):
                w = sorted(s["hits"][i]["check"])[:2]
                out.append(f"   {i:4s} {state[i]:6s} " + (", ".join(f"{f}:{n}" for f, n in w) if w else
                                                          "표: " + ", ".join(s["table"].get(i, [])[:3])))
    return "\n".join(out)
