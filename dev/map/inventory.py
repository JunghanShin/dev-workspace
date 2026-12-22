"""저장소 파일 목록 → 우리 코드 / 사본 / 서드파티 / 실행 파일 / 문서로 가르고, 파일마다 모듈을 정한다.

다른 측정기(modmap·channels·callgraph)가 모두 이 판정을 쓴다. 표준 라이브러리만.

판정 규칙(위에서부터 처음 맞는 것):
  bin        ELF 실행 파일, 그 옆 bin/BUILD 기록, install/mediamtx/*.tar.gz(공식 배포본)
  third_party 경로에 /third_party/ 가 든 것(nlohmann json, cpp-httplib)
  copy       */lib/<라이브러리>/ 또는 */io/uses/ 아래이면서 같은 내용(blob)이 원본 자리에 있는 것.
             원본 = workers/_template/lib/... 가 있으면 그것, io/uses 는 같은 내용의 io/<정의>.json, 그 밖은 경로 순 첫째
  copy_diff  */lib/<틀 라이브러리>/ 아래인데 틀(workers/_template/lib/<라이브러리>/)의 같은 자리와 내용이 다르거나 틀에 없는 것
             (사본이 원본과 어긋남 — 결함 후보)
  doc        .md .svg 와 docs/
  ours       나머지(코드·설정·스크립트·시험)
"""
import collections
import os
import subprocess

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
TEMPLATE_LIB = "workers/_template/lib/"

# 모듈 = 가장 긴 접두사. 틀 라이브러리는 원본 자리(workers/_template/lib/<x>/)가 모듈 하나
MODULE_PREFIXES = [
    ("workers/_template/lib/libworker/", "libworker"),
    ("workers/_template/lib/libframebus/", "libframebus"),
    ("workers/_template/lib/libvideo/", "libvideo"),
    ("workers/_template/lib/peer/", "tpl.peer"),
    ("workers/_template/lib/ports/", "tpl.ports"),
    ("workers/_template/lib/processor/", "tpl.processor"),
    ("workers/_template/lib/source/", "tpl.source"),
    ("workers/_template/python/", "pyworker"),
    ("workers/_template/", "template"),
    ("workers/replay/", "replay"),
    ("gateway/", "gateway"),
    ("manager/", "manager"),
    ("managers/config/", "m.config"),
    ("managers/fault/", "m.fault"),
    ("managers/mission/", "m.mission"),
    ("managers/payload/", "m.payload"),
    ("managers/record/", "m.record"),
    ("managers/status/", "m.status"),
    ("managers/", "managers"),
    ("monitor/", "monitor"),
    ("ui/", "ui"),
    ("rest/", "rest"),
    ("logger/", "logger"),
    ("install/", "install"),
    ("dev/map/", "map"),
    ("dev/", "dev"),
    ("docs/", "docs"),
    (".github/", "ci"),
]
ROOT_FILES = {"workspace-start.sh": "start", "workspace-stop.sh": "start", "design.md": "docs", "README.md": "docs"}

LANG = {".cpp": "cpp", ".hpp": "cpp", ".h": "cpp", ".cc": "cpp", ".py": "py", ".js": "js", ".sh": "sh",
        ".json": "json", ".jsonl": "json", ".md": "md", ".svg": "svg", ".service": "conf", ".conf": "conf",
        ".yml": "conf", ".env": "conf", ".in": "cmake", ".css": "web", ".html": "web", ".example": "conf"}


def lang_of(path):
    b = os.path.basename(path)
    if b == "CMakeLists.txt" or b.endswith(".cmake"):
        return "cmake"
    ext = os.path.splitext(b)[1]
    if ext in LANG:
        return LANG[ext]
    if path.startswith("install/bin/"):
        return "sh"
    return "other"


def module_of(path):
    if path in ROOT_FILES:
        return ROOT_FILES[path]
    for pre, name in MODULE_PREFIXES:
        if path.startswith(pre):
            return name
    return "root"


def _git(*args, root=ROOT):
    return subprocess.check_output(["git", "-c", "safe.directory=*", "-C", root] + list(args)).decode("utf-8", "replace")


def _is_elf(full):
    try:
        with open(full, "rb") as f:
            return f.read(4) == b"\x7fELF"
    except OSError:
        return False


def lib_rel(path):
    """'<무엇>/lib/<라이브러리>/<나머지>' → (라이브러리, 나머지). 아니면 None"""
    parts = path.split("/")
    for i, p in enumerate(parts[:-2]):
        if p == "lib":
            return parts[i + 1], "/".join(parts[i + 2:])
    return None


class File:
    __slots__ = ("path", "blob", "kind", "module", "lang", "canon", "lines")

    def __init__(self, path, blob):
        self.path, self.blob = path, blob
        self.kind = "ours"
        self.module = module_of(path)
        self.lang = lang_of(path)
        self.canon = path  # 사본이면 원본 경로
        self.lines = 0


class Inventory:
    def __init__(self, root=ROOT, files=None):
        self.root = root
        if files is None:
            files = [l.split(None, 3)[1:4:2] for l in _git("ls-files", "-s", root=root).splitlines()]
        self.files = {p: File(p, h) for h, p in files}
        self._classify()

    def full(self, path):
        return os.path.join(self.root, path)

    def _classify(self):
        by_blob = collections.defaultdict(list)
        for f in self.files.values():
            by_blob[f.blob].append(f.path)
        tpl_libs = {p.split("/")[3] for p in self.files if p.startswith(TEMPLATE_LIB) and p.count("/") > 4}
        elf_dirs = set()
        for f in self.files.values():
            full = self.full(f.path)
            if _is_elf(full):
                f.kind = "bin"
                elf_dirs.add(os.path.dirname(f.path))
            elif f.path.endswith(".tar.gz"):
                f.kind = "bin"
        for f in self.files.values():
            if f.kind == "bin":
                continue
            if os.path.dirname(f.path) in elf_dirs and os.path.basename(f.path) == "BUILD":
                f.kind = "bin"
            elif "/third_party/" in f.path:
                f.kind = "third_party"
            elif f.path.startswith("dev/map/"):
                f.kind = "tool"  # 이 지도 측정기 자신 — 재는 대상에서 뺀다
        for blob, paths in by_blob.items():
            cands = [p for p in paths if self.files[p].kind == "ours"]
            if len(cands) < 2:
                continue
            copyish = [p for p in cands if "/lib/" in p or "/io/uses/" in p]
            if not copyish:
                continue

            def pri(p):
                return (0 if p.startswith(TEMPLATE_LIB) else 1, 1 if "/io/uses/" in p else 0, p)
            canon = sorted(cands, key=pri)[0]
            for p in copyish:
                if p != canon:
                    self.files[p].kind = "copy"
                    self.files[p].canon = canon
        # 틀 라이브러리 사본 자리인데 원본과 다른 것
        for f in self.files.values():
            if f.kind != "ours" or f.path.startswith(TEMPLATE_LIB):
                continue
            lr = lib_rel(f.path)
            if lr and lr[0] in tpl_libs:
                f.kind = "copy_diff"
                tpl = TEMPLATE_LIB + lr[0] + "/" + lr[1]
                f.canon = tpl if tpl in self.files else f.path
        for f in self.files.values():
            if f.kind == "ours" and (f.lang in ("md", "svg") or f.module == "docs"):
                f.kind = "doc"
            if f.kind != "bin":
                try:
                    with open(self.full(f.path), "rb") as fh:
                        f.lines = fh.read().count(b"\n")
                except OSError:
                    f.lines = 0

    # 사본은 원본의 모듈로 본다(include 가 사본을 가리켜도 원본 모듈로 이어짐)
    def canon_module(self, path):
        f = self.files.get(path)
        if not f:
            return module_of(path)
        return module_of(f.canon)

    def ours(self, langs=None):
        for f in self.files.values():
            if f.kind == "ours" and (langs is None or f.lang in langs):
                yield f

    def read(self, path):
        with open(self.full(path), encoding="utf-8", errors="replace") as fh:
            return fh.read()


def scale(inv, detail=False):
    """모듈 × 종류 줄 수 표(우리 코드만 언어별, 나머지는 칸으로)"""
    langs = ["cpp", "py", "js", "sh", "cmake", "json", "conf", "web", "other"]
    rows = collections.defaultdict(lambda: collections.Counter())
    files = collections.defaultdict(lambda: collections.Counter())
    for f in inv.files.values():
        m = f.module
        if f.kind == "ours":
            rows[m][f.lang] += f.lines
            files[m][f.lang] += 1
        else:
            rows[m]["_" + f.kind] += f.lines
            files[m]["_" + f.kind] += 1
    out = []
    head = ["모듈", "파일"] + langs + ["우리 계", "사본", "사본(다름)", "서드파티", "문서", "실행파일(개)"]
    out.append("| " + " | ".join(head) + " |")
    out.append("|" + "---|" * len(head))
    tot = collections.Counter()
    tfiles = collections.Counter()
    for m in sorted(rows):
        r, fc = rows[m], files[m]
        ours = sum(r[l] for l in langs)
        nfiles = sum(v for k, v in fc.items() if not k.startswith("_"))
        cells = [m, str(nfiles)] + [str(r[l] or "") for l in langs] + [
            str(ours), str(r["_copy"] or ""), str(r["_copy_diff"] or ""), str(r["_third_party"] or ""),
            str(r["_doc"] or ""), str(fc["_bin"] or "")]
        out.append("| " + " | ".join(cells) + " |")
        tot.update(r)
        tfiles.update(fc)
    ours = sum(tot[l] for l in langs)
    out.append("| **계** | " + str(sum(v for k, v in tfiles.items() if not k.startswith("_"))) + " | " +
               " | ".join(str(tot[l]) for l in langs) +
               f" | **{ours}** | {tot['_copy']} | {tot['_copy_diff']} | {tot['_third_party']} | {tot['_doc']} | {tfiles['_bin']} |")
    kinds = collections.Counter(f.kind for f in inv.files.values())
    out.append("")
    if kinds.get("tool"):
        out.append(f"측정기 자신(dev/map, 표에서 뺌): 파일 {kinds['tool']}, 줄 {tot['_tool']}")
    out.append("파일 수: " + ", ".join(f"{k} {v}" for k, v in sorted(kinds.items())) + f" (계 {len(inv.files)})")
    if detail:
        diff = sorted(f.path for f in inv.files.values() if f.kind == "copy_diff")
        out.append(f"\n사본(다름) {len(diff)}:")
        out += ["  " + p + ("  (틀에 없음)" if inv.files[p].canon == p else "") for p in diff]
        groups = collections.Counter((inv.files[f.canon].module if f.canon in inv.files else "?", f.path.split("/lib/")[0])
                                     for f in inv.files.values() if f.kind == "copy" and "/lib/" in f.path)
        out.append("\n라이브러리 사본(원본 모듈, 사본이 사는 곳) 파일 수:")
        out += [f"  {a:12} {b:28} {n}" for (a, b), n in sorted(groups.items())]
    return "\n".join(out)
