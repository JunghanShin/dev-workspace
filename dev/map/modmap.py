"""모듈 사이 코드 선: C++ #include, CMake add_subdirectory, Python import, JS import.

선의 끝은 '원본 모듈'이다 — 매니저가 자기 lib/libworker 사본을 include 해도 선은 libworker 로 간다.
놓친 몫(못 이은 자리)을 모양별로 센다:
  cpp.system      <...> 인데 저장소에 없는 것(표준·OS 헤더) — 모듈 밖, 셈만
  cpp.missing     "..." 인데 저장소 어디에도 없는 것(생성 파일 등)
  cpp.ambiguous   같은 프로젝트 안에 같은 꼬리 경로가 둘 이상
  py.external     저장소에 없는 이름(표준 라이브러리)
  js.dynamic      import(`...${x}...`) 처럼 이름이 실행 때 정해지는 것
"""
import collections
import os
import re

import inventory

# 빌드 단위(자기 CMakeLists 를 가진 폴더). include 는 이 안에서 찾는다
PROJECTS = ["workers/_template/", "workers/replay/", "gateway/", "manager/", "monitor/",
            "managers/config/", "managers/fault/", "managers/mission/", "managers/payload/",
            "managers/record/", "managers/status/"]

INC_RE = re.compile(r'^\s*#\s*include\s*([<"])([^>"]+)[>"]', re.M)
PY_IMP_RE = re.compile(r'^\s*(?:import\s+([\w.]+)(?:\s+as\s+\w+)?|from\s+([\w.]+)\s+import\b)', re.M)
JS_IMP_RE = re.compile(r'''(?:^\s*import\s[^'"`;]*?from\s*|^\s*import\s*|\bimport\s*\(\s*)(['"`])([^'"`]+)\1''', re.M)
HTML_SRC_RE = re.compile(r'''<script[^>]*\bsrc=["']([^"']+)["']''')
CMAKE_SUB_RE = re.compile(r'^\s*add_subdirectory\(\s*([^\s)]+)', re.M)

Edge = collections.namedtuple("Edge", "src dst kind path line target")


def project_of(path):
    best = ""
    for p in PROJECTS:
        if path.startswith(p) and len(p) > len(best):
            best = p
    return best


def strip_comments_cpp(text):
    # 줄 수는 지키며 주석만 지운다(문자열 속 // 는 드물어 무시)
    text = re.sub(r"/\*.*?\*/", lambda m: "\n" * m.group(0).count("\n"), text, flags=re.S)
    return re.sub(r"//[^\n]*", "", text)


class Graph:
    def __init__(self):
        self.edges = []          # 모듈이 다른 선
        self.internal = 0        # 같은 모듈 안 선
        self.misses = collections.defaultdict(list)  # 칸 → [(path, line, what)]
        self.file_edges = []     # (src_path, dst_path, kind) 파일 단위(같은 모듈 포함)


def _line(text, pos):
    return text.count("\n", 0, pos) + 1


def build(inv):
    g = Graph()
    allp = set(inv.files)
    # 꼬리 경로 → 후보(프로젝트별)
    tails = collections.defaultdict(list)
    for p in allp:
        parts = p.split("/")
        for i in range(len(parts)):
            tails["/".join(parts[i:])].append(p)

    def add(src, dstpath, kind, line, target):
        sm, dm = inv.canon_module(src), inv.canon_module(dstpath)
        g.file_edges.append((src, inv.files[dstpath].canon if dstpath in inv.files else dstpath, kind))
        if sm == dm:
            g.internal += 1
        else:
            g.edges.append(Edge(sm, dm, kind, src, line, target))

    for f in inv.ours({"cpp"}):
        text = strip_comments_cpp(inv.read(f.path))
        proj = project_of(f.path)
        here = os.path.dirname(f.path)
        for m in INC_RE.finditer(text):
            br, inc = m.group(1), m.group(2)
            ln = _line(text, m.start())
            rel = os.path.normpath(os.path.join(here, inc))
            if br == '"' and rel in allp:
                add(f.path, rel, "include", ln, inc)
                continue
            cands = [c for c in tails.get(inc, []) if project_of(c) == proj]
            if not cands:
                cands = [c for c in tails.get(inc, []) if c.startswith(f.path.split("/")[0] + "/")]
            # 사본·원본이 겹치면 원본 하나로
            canon = sorted({inv.files[c].canon for c in cands})
            if len(canon) == 1:
                add(f.path, cands[0], "include", ln, inc)
            elif len(canon) > 1:
                g.misses["cpp.ambiguous"].append((f.path, ln, inc + " → " + ", ".join(canon[:3])))
            elif br == "<":
                g.misses["cpp.system"].append((f.path, ln, inc))
            else:
                g.misses["cpp.missing"].append((f.path, ln, inc))

    for f in inv.ours({"cmake"}):
        text = re.sub(r"#[^\n]*", "", inv.read(f.path))
        here = os.path.dirname(f.path)
        for m in CMAKE_SUB_RE.finditer(text):
            d = os.path.normpath(os.path.join(here, m.group(1)))
            cm = d + "/CMakeLists.txt"
            if cm in allp:
                add(f.path, cm, "cmake", _line(text, m.start()), m.group(1))
            else:
                g.misses["cmake.missing"].append((f.path, _line(text, m.start()), m.group(1)))

    py_by_name = collections.defaultdict(list)
    for f in inv.files.values():
        if f.lang == "py" and f.kind in ("ours", "copy"):
            py_by_name[os.path.splitext(os.path.basename(f.path))[0]].append(f.path)
    for f in inv.ours({"py"}):
        text = inv.read(f.path)
        for m in PY_IMP_RE.finditer(text):
            name = (m.group(1) or m.group(2)).split(".")[0]
            ln = _line(text, m.start())
            c = py_by_name.get(name, [])
            same_dir = [x for x in c if os.path.dirname(x) == os.path.dirname(f.path)]
            if len(c) == 1 or len(same_dir) == 1:
                add(f.path, (same_dir or c)[0], "import", ln, name)
            elif c:
                g.misses["py.ambiguous"].append((f.path, ln, name))
            else:
                g.misses["py.external"].append((f.path, ln, name))

    # JS: 화면 주소 "/x.js" 는 ui/web/x.js 로, 워커 패널은 게이트웨이가 /panels/<id>/ 로 내준다
    for f in inv.ours({"js", "web"}):
        text = inv.read(f.path)
        found = [(m.group(2), m.start()) for m in JS_IMP_RE.finditer(text)]
        found += [(m.group(1), m.start()) for m in HTML_SRC_RE.finditer(text)]
        for spec, pos in found:
            ln = _line(text, pos)
            if "${" in spec:
                g.misses["js.dynamic"].append((f.path, ln, spec))
                continue
            if spec.startswith("/"):
                tgt = "ui/web" + spec
            else:
                tgt = os.path.normpath(os.path.join(os.path.dirname(f.path), spec))
            if tgt in allp:
                add(f.path, tgt, "import", ln, spec)
            else:
                g.misses["js.missing"].append((f.path, ln, spec))
    return g


def report(g, verbose=False):
    out = []
    pairs = collections.Counter((e.src, e.dst, e.kind) for e in g.edges)
    mods = collections.Counter()
    for (s, d, k), n in pairs.items():
        mods[(s, d)] += n
    out.append(f"모듈 사이 선: 자리 {len(g.edges)}, 모듈 짝 {len(mods)} (같은 모듈 안 {g.internal})")
    by_kind = collections.Counter(e.kind for e in g.edges)
    out.append("  종류별: " + ", ".join(f"{k} {v}" for k, v in sorted(by_kind.items())))
    out.append("\n| 쓰는 모듈 | 쓰이는 모듈 | 자리 | 종류 |")
    out.append("|---|---|---|---|")
    for (s, d), n in sorted(mods.items()):
        kinds = sorted({k for (a, b, k) in pairs if a == s and b == d})
        out.append(f"| {s} | {d} | {n} | {'·'.join(kinds)} |")
    out.append("\n못 이은 자리(칸별):")
    for k in sorted(g.misses):
        out.append(f"  {k:16} {len(g.misses[k])}")
        if verbose or k in ("cpp.missing", "cpp.ambiguous", "js.dynamic", "js.missing", "py.ambiguous", "cmake.missing"):
            seen = collections.Counter(w for _, _, w in g.misses[k])
            if k in ("cpp.system", "py.external") and not verbose:
                continue
            for p, ln, w in g.misses[k][: (200 if verbose else 12)]:
                out.append(f"      {p}:{ln}  {w}")
    return "\n".join(out)


def detach(inv, module, g, ch):
    """모듈 하나를 떼면 끊기는 선: 코드 선(modmap) + 통로(channels)"""
    out = [f"'{module}' 떼기"]
    ins = [e for e in g.edges if e.dst == module]
    outs = [e for e in g.edges if e.src == module]
    out.append(f"  코드 선: 이 모듈을 쓰는 자리 {len(ins)} (모듈 {len({e.src for e in ins})}), 이 모듈이 쓰는 자리 {len(outs)}")
    for m, n in collections.Counter(e.src for e in ins).most_common():
        out.append(f"    ← {m} {n}")
    out.append(ch.detach_report(module))
    return "\n".join(out)
