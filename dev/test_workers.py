"""워커 폴더 구조 검사(표준 라이브러리만, 워크스페이스 design.md 3장 "단계"와 6.6). 템플릿과 모든 워커를 본다:
  - 공용 라이브러리 사본(lib/lib*)이 틀(workers/_template)의 원본과 같은지(틀로 만든 플랫폼 블록 monitor/ 포함)
  - 폴더 구성: 워커(CMake·README·design·main·workspace/), 모듈(core/include·include·src·test·README·schema)
  - 층 규칙: 모듈 코어(① 유닛)가 libworker를 쓰지 않는지(쓰면 실패)
  - 패널 id 겹침, Python 도우미 사본
  - 입출력 정의(design.md 6.6.7.1~6.6.7.2): io.json·io/<역할>.json 형식, 가리키는 파일, uses가 쓰는 항목, 사본(io/uses/)이 원본과 같은지·호환되는지,
    공통 정의(틀 lib/libworker/io/common.json)·워커 정의(io/self.json + include 조각) 형식, 지표 이름 규칙, check(출력 대조 방법)
    (실제 출력 대조는 dev/test_io_output.py)
  - 미준수 목록(실패가 아니라 알림): 유닛 시험이 없는 모듈, ICD(설계서 3장)가 없는 워커, 입출력 정의가 없는 워커 → 워커 고도화 때 하나씩 없앤다

    python3 -m unittest dev/test_workers.py -v      (워크스페이스 폴더에서)

사본이 원본과 다르면: 원본을 고친 것이면 그 워커에 덮어쓰고 그 워커를 시험한다. 워커 쪽만 고친 것이면 원본(틀)에 먼저 반영한다.
"""
import filecmp
import glob
import json
import os
import re
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import io_contract as ic  # noqa: E402

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
TEMPLATE = os.path.join(ROOT, "workers", "_template")
# 공용 라이브러리 = 틀에 있는 lib/lib*(원본). 워커는 쓰는 것만 사본으로 둔다. 틀의 예제 모듈(source 등)은 출발점이라 비교하지 않는다
COPIED_LIBS = tuple(sorted(os.path.basename(d) for d in glob.glob(os.path.join(TEMPLATE, "lib", "lib*")) if os.path.isdir(d)))
SKIP_DIRS = {"build", ".git", "__pycache__"}
# 워커 틀로 만든 플랫폼 블록(워커 폴더가 아님): 시스템 모니터 sysmon(C++), 매니저(managers/*, docs/managers.md).
# 사본 라이브러리·코어 층 규칙만 같이 본다
PLATFORM_WORKERS = (os.path.join(ROOT, "monitor"),) + tuple(
    sorted(d for d in glob.glob(os.path.join(ROOT, "managers", "*")) if os.path.isfile(os.path.join(d, "CMakeLists.txt"))))


def workers(with_template=False):
    return sorted(d for d in glob.glob(os.path.join(ROOT, "workers", "*"))
                  if os.path.isdir(d) and (with_template or not os.path.basename(d).startswith("_")))


def modules(w):
    """워커의 모듈 폴더(lib/<모듈>/schema.json이 있는 것)"""
    return sorted(d for d in glob.glob(os.path.join(w, "lib", "*")) if os.path.exists(os.path.join(d, "schema.json")))


def sources(top):
    for dirpath, dirnames, filenames in os.walk(top):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS and not d.startswith("build")]
        for f in filenames:
            if f.endswith((".cpp", ".hpp", ".h", ".cc")):
                yield os.path.join(dirpath, f)


def read(path):
    with open(path, encoding="utf-8", errors="replace") as f:
        return f.read()


def files(top):
    out = set()
    for dirpath, dirnames, filenames in os.walk(top):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS and not d.startswith("build")]
        for f in filenames:
            out.add(os.path.relpath(os.path.join(dirpath, f), top))
    return out


class LibCopies(unittest.TestCase):
    def test_copies_match_template(self):
        for w in workers() + list(PLATFORM_WORKERS):
            for lib in COPIED_LIBS:
                copy = os.path.join(w, "lib", lib)
                if not os.path.isdir(copy):
                    continue  # 그 라이브러리를 쓰지 않는 워커
                orig = os.path.join(TEMPLATE, "lib", lib)
                with self.subTest(worker=os.path.basename(w), lib=lib):
                    a, b = files(orig), files(copy)
                    self.assertEqual(sorted(a - b), [], "사본에 없는 파일")
                    self.assertEqual(sorted(b - a), [], "원본에 없는 파일")
                    _, diff, err = filecmp.cmpfiles(orig, copy, sorted(a), shallow=False)
                    self.assertEqual(diff + err, [], "내용이 다른 파일")

    def test_partial_copies_match_template(self):
        # 게이트웨이·Manager 는 libworker 중 스레드·큐·잠금만 가져다 쓴다(부분 사본) — 가져온 파일은 원본과 같아야 한다
        orig = os.path.join(TEMPLATE, "lib", "libworker")
        for top in ("gateway", "manager"):
            copy = os.path.join(ROOT, top, "lib", "libworker")
            got = sorted(files(copy))
            with self.subTest(copy=top):
                self.assertTrue(got, "부분 사본이 비었다")
                self.assertEqual([f for f in got if not os.path.exists(os.path.join(orig, f))], [], "원본에 없는 파일")
                _, diff, err = filecmp.cmpfiles(orig, copy, got, shallow=False)
                self.assertEqual(diff + err, [], "내용이 다른 파일")


class RealtimePath(unittest.TestCase):
    """실시간 경로 금지 목록(아키텍처 기준 R2) — 단계 큐는 실시간 스레드와 보통 스레드가 같이 쓴다.
    할당·보통 잠금·조건 변수·로그가 들어오면 실패. 할당 0 은 libworker 단위 시험(realtime_path_allocates_nothing)이 잰다"""
    FORBIDDEN = {
        "std::mutex": "보통 잠금(우선순위 뒤집힘) — worker::Mutex",
        "condition_variable": "조건 변수(std::mutex 를 쥐거나 안쪽에 보통 잠금) — eventfd 로 깨운다",
        "std::deque": "push 마다 할당 — 미리 잡은 고리",
        "std::list": "push 마다 할당",
        "make_shared": "할당", "make_unique": "할당", "malloc(": "할당", " new ": "할당",
        "printf": "로그", "std::cout": "로그", "std::cerr": "로그",
    }

    def test_stage_queue_has_no_forbidden_calls(self):
        path = os.path.join(TEMPLATE, "lib", "libworker", "include", "worker", "queue.hpp")
        code = "\n".join(line.split("//", 1)[0] for line in read(path).splitlines())  # 주석은 뺀다
        found = [f"{k}: {why}" for k, why in self.FORBIDDEN.items() if k in code]
        self.assertEqual(found, [], "queue.hpp 실시간 경로 금지 호출")

    def test_shared_locks_are_priority_inheriting(self):
        # 실시간 단계 스레드와 호스트 루프가 같이 쥐는 잠금 목록: 큐 잠금, 단계 오류 잠금
        lw = os.path.join(TEMPLATE, "lib", "libworker", "include", "worker")
        self.assertTrue("mutable Mutex mu_;" in read(os.path.join(lw, "queue.hpp")), "queue.hpp 잠금이 worker::Mutex 가 아니다")
        stage = read(os.path.join(lw, "stage.hpp"))
        self.assertTrue("mutable Mutex err_mu_;" in stage, "stage.hpp 오류 잠금이 worker::Mutex 가 아니다")
        self.assertNotIn("std::mutex", "\n".join(l.split("//", 1)[0] for l in stage.splitlines()))


class AtomicWrites(unittest.TestCase):
    """파일을 바꿔 끼우는(rename) 곳은 fsync 도 한다(아키텍처 기준 A7·D4 — 전원이 끊기면 빈 파일이 남는다).
    libworker·게이트웨이·Manager 는 worker::write_file_atomic 을 쓰고, 모듈 코어(① 유닛)는 같은 순서를 손으로 지킨다"""

    def test_rename_sites_also_fsync(self):
        bad = []
        tops = [os.path.join(ROOT, t) for t in ("gateway", "manager", "monitor")] + workers(with_template=True) + list(PLATFORM_WORKERS)
        seen = set()
        for top in tops:
            for path in sources(top):
                rel = os.path.relpath(path, ROOT)
                if rel in seen or "/third_party/" in rel or "/test/" in rel or "/lib/libworker/" in rel:
                    continue
                seen.add(rel)
                code = "\n".join(line.split("//", 1)[0] for line in read(path).splitlines())  # 주석은 뺀다
                if re.search(r"\brename\(", code) and not re.search(r"\b(f|fdata)sync\(", code) and "write_file_atomic" not in code:
                    bad.append(rel)
        self.assertEqual(bad, [], "rename 하는데 fsync 가 없는 파일")


class Layout(unittest.TestCase):
    def test_worker_folders_follow_template(self):
        for w in workers(with_template=True):
            name = os.path.basename(w)
            with self.subTest(worker=name):
                need = ("CMakeLists.txt", "README.md", "src/main.cpp", "lib/libworker")
                need += ("new/design.md",) if name == "_template" else ("design.md",)
                for rel in need:
                    self.assertTrue(os.path.exists(os.path.join(w, rel)), rel)
                mods = [d for d in glob.glob(os.path.join(w, "lib", "*"))
                        if os.path.exists(os.path.join(d, "schema.json"))]
                self.assertTrue(mods, "lib/<모듈>/schema.json이 있는 모듈이 하나 이상")
                for m in mods:
                    rel = os.path.relpath(m, w)
                    for part in ("CMakeLists.txt", "README.md", "core/include", "include", "src", "test"):  # core/src는 헤더만인 유닛이면 없어도 됨
                        self.assertTrue(os.path.exists(os.path.join(m, part)), f"{rel}/{part}")
                ws = os.path.join(w, "workspace")
                if os.path.isdir(ws):  # 워크스페이스 연동(③)
                    for rel in ("worker-types.json", "prepare.sh", "panel/panel.json", "panel/panel.js",
                                "config.json", "presets/default.json"):
                        self.assertTrue(os.path.exists(os.path.join(ws, rel)), f"workspace/{rel}")



class Layers(unittest.TestCase):
    def test_core_does_not_use_libworker(self):
        """① 유닛(모듈 코어)은 libworker를 모른다: 다른 프로그램에 core/만 가져가 쓸 수 있어야 한다(design.md 6.6.4)"""
        platform = [d for w in PLATFORM_WORKERS for d in sorted(glob.glob(os.path.join(w, "lib", "*")))
                    if os.path.isdir(os.path.join(d, "core"))]  # 플랫폼 블록 모듈(schema.json 없음)
        self.assertTrue(platform, "monitor/lib/<모듈>/core")
        for m in [m for w in workers(with_template=True) for m in modules(w)] + platform:
            for f in sources(os.path.join(m, "core")):
                text = read(f)
                with self.subTest(file=os.path.relpath(f, ROOT)):
                    self.assertNotIn('#include "worker/', text)
                    self.assertNotIn("#include <worker/", text)


class Compliance(unittest.TestCase):
    def test_report(self):
        """미준수 목록(실패하지 않음): 유닛 시험 = 모듈 test/에서 그 모듈 코어 헤더를 직접 쓰는 시험"""
        issues = []
        for w in workers(with_template=True):
            for m in modules(w):
                name = os.path.basename(m)
                core_headers = [os.path.relpath(h, os.path.join(m, "core", "include")).replace(os.sep, "/")
                                for h in sources(os.path.join(m, "core", "include"))]
                tests = [read(f) for f in sources(os.path.join(m, "test"))]
                if core_headers and not any(('"%s"' % h) in t or ("<%s>" % h) in t for h in core_headers for t in tests):
                    issues.append("%s/lib/%s: 유닛 시험 없음(test/에서 코어 헤더를 쓰는 시험)" % (os.path.basename(w), name))
            doc = os.path.join(w, "new" if os.path.basename(w) == "_template" else "", "design.md")
            if os.path.exists(doc) and "## 3. 인터페이스 명세 (ICD)" not in read(doc):
                issues.append("%s/design.md: 3장 인터페이스 명세(ICD) 없음(틀 new/design.md 형식)" % os.path.basename(w))
            if not os.path.exists(os.path.join(w, "io.json")):
                issues.append("%s: 입출력 정의(io.json, io/) 없음(design.md 6.6.7.1)" % os.path.basename(w))
            else:
                if not os.path.exists(os.path.join(w, "io", "self.json")):
                    issues.append("%s: 워커 정의(io/self.json) 없음(design.md 6.6.7.1)" % os.path.basename(w))
                if "check" not in load_json(os.path.join(w, "io.json")):
                    issues.append("%s: 출력 대조 방법(io.json check) 없음(design.md 6.6.7.2)" % os.path.basename(w))
        issues += IoDefinitions.notices()
        if issues:
            print("\n미준수(워커 고도화 대상):\n  " + "\n  ".join(issues))


IO_NAME = re.compile(r"^[a-z][a-z0-9_]*$")
IO_VERSION = re.compile(r"^(\d+)\.(\d+)$")
# 명령 정의의 칸(design.md 6.6.7.1, docs/command-path.md 3장)
CMD_KEYS = {"description", "args", "reply", "errors", "read", "operate", "lease_ms", "confirm"}
IO_ERRORS = {"bad_request", "unavailable", "timeout", "busy", "forbidden", "internal"}  # 9.6
SCHEMA_TYPES = {"object", "array", "string", "number", "integer", "boolean", "null"}


def load_json(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def role_files(w):
    """워커의 역할 정의 원본(io/<역할>.json, 워커 정의 self·공통 정의 common은 빼고)"""
    return sorted(p for p in glob.glob(os.path.join(w, "io", "*.json"))
                  if os.path.splitext(os.path.basename(p))[0] not in ic.NOT_ROLES)


def io_originals():
    """정의 이름 → 원본 파일들(workers/*/io/<역할>.json, 사본 io/uses/는 빼고)"""
    out = {}
    for w in workers(with_template=True):
        for p in role_files(w):
            out.setdefault(os.path.splitext(os.path.basename(p))[0], []).append(p)
    return out


def version_tuple(v):
    m = IO_VERSION.match(v or "")
    return (int(m.group(1)), int(m.group(2))) if m else None


class IoDefinitions(unittest.TestCase):
    """입출력 정의(design.md 6.6.7.1~6.6.7.2). io.json이 있는 워커만 본다(없는 워커는 미준수 목록에 알림)"""

    def check_schema(self, s, where, defs=None):
        self.assertIsInstance(s, dict, "%s: JSON Schema(객체)여야 함" % where)
        if "$ref" in s:  # 정의 파일 안의 공용 모양만: {"$ref": "#/definitions/<이름>"}
            ref = s["$ref"]
            self.assertTrue(isinstance(ref, str) and ref.startswith("#/definitions/") and
                            ref[len("#/definitions/"):] in (defs or {}), "%s: $ref %s가 definitions에 없음" % (where, ref))
            return
        t = s.get("type")
        types = t if isinstance(t, list) else [t]
        self.assertTrue(t is not None and all(x in SCHEMA_TYPES for x in types), "%s: type이 %s 중 하나" % (where, sorted(SCHEMA_TYPES)))
        props = s.get("properties", {})
        self.assertIsInstance(props, dict, "%s: properties는 객체" % where)
        for k, sub in props.items():
            self.check_schema(sub, "%s.%s" % (where, k), defs)
        for k in s.get("required", []):
            self.assertIn(k, props, "%s: required의 %s가 properties에 없음" % (where, k))
        if "items" in s:
            self.check_schema(s["items"], where + "[]", defs)

    def check_definition(self, path):
        d = load_json(path)
        stem = os.path.splitext(os.path.basename(path))[0]
        rel = os.path.relpath(path, ROOT)
        self.assertEqual(sorted(set(d) - {"name", "version", "description", "commands", "topics", "data", "definitions", "safe_state"}), [],
                         rel + ": 모르는 항목")
        defs = d.get("definitions", {})
        self.assertIsInstance(defs, dict, rel + ": definitions는 객체")
        for k, sub in defs.items():
            self.check_schema(sub, "%s: definitions.%s" % (rel, k), defs)
        self.assertEqual(d.get("name"), stem, rel + ": name은 파일 이름과 같아야 함")
        self.assertRegex(stem, IO_NAME, rel + ": 정의 이름 형식")
        self.assertIsNotNone(version_tuple(d.get("version")), rel + ": version은 '큰.작은'")
        for name, c in d.get("commands", {}).items():
            where = "%s: commands.%s" % (rel, name)
            self.assertEqual(sorted(set(c) - CMD_KEYS), [], where + ": 모르는 항목")
            self.check_cmd_flags(c, where)
            self.check_schema(c.get("args"), where + ".args", defs)
            self.check_schema(c.get("reply"), where + ".reply", defs)
            self.assertEqual(sorted(set(c.get("errors", [])) - IO_ERRORS), [], where + ".errors는 9.6 code만")
        # 명령 임대(docs/command-lease.md): lease_ms는 100 이상 정수, 있으면 safe_state가 있어야 하고 그 명령은 같은 정의의 임대 없는 명령
        leased = [n for n, c in d.get("commands", {}).items() if "lease_ms" in c]
        for n in leased:
            v = d["commands"][n]["lease_ms"]
            self.assertTrue(isinstance(v, int) and not isinstance(v, bool) and v >= 100, "%s: commands.%s.lease_ms는 100 이상 정수" % (rel, n))
            self.assertFalse(d["commands"][n].get("read"), "%s: commands.%s: 읽기 명령에는 임대를 붙이지 않음" % (rel, n))
        if leased or "safe_state" in d:
            ss = d.get("safe_state")
            self.assertIsInstance(ss, dict, rel + ": lease_ms가 있으면 safe_state {\"cmd\", \"args\"?}가 있어야 함")
            self.assertEqual(sorted(set(ss) - {"cmd", "args"}), [], rel + ": safe_state: 모르는 항목")
            self.assertIn(ss.get("cmd"), d.get("commands", {}), rel + ": safe_state.cmd는 이 정의의 명령")
            self.assertNotIn("lease_ms", d["commands"][ss["cmd"]], rel + ": safe_state 명령에는 임대를 붙이지 않음")
            if "args" in ss:
                self.assertIsInstance(ss["args"], dict, rel + ": safe_state.args는 객체")
        for name, t in d.get("topics", {}).items():
            where = "%s: topics.%s" % (rel, name)
            self.assertEqual(sorted(set(t) - {"description", "every_ms", "schema"}), [], where + ": 모르는 항목")
            self.assertTrue(isinstance(t.get("every_ms"), (int, float)) and t["every_ms"] > 0, where + ".every_ms > 0")
            self.check_schema(t.get("schema"), where + ".schema", defs)
        for name, b in d.get("data", {}).items():
            where = "%s: data.%s" % (rel, name)
            self.assertEqual(sorted(set(b) - {"description", "format"}), [], where + ": 모르는 항목")
            self.assertIsInstance(b.get("format"), str, where + ".format")
        return d

    def test_io_files(self):
        for w in workers(with_template=True):
            index = os.path.join(w, "io.json")
            if not os.path.exists(index):
                continue
            name = os.path.basename(w)
            with self.subTest(worker=name):
                io = load_json(index)
                self.assertEqual(sorted(set(io) - {"provides", "uses", "check"}), [], "io.json: 모르는 항목")
                for p in sorted(role_files(w) + glob.glob(os.path.join(w, "io", "uses", "*.json"))):
                    self.check_definition(p)
                for d in io.get("provides", []):
                    self.assertTrue(os.path.exists(os.path.join(w, "io", d + ".json")) or
                                    os.path.exists(os.path.join(w, "io", "uses", d + ".json")),
                                    "provides %s: io/%s.json(원본) 또는 io/uses/%s.json(사본)이 없음" % (d, d, d))
                for inp, u in io.get("uses", {}).items():
                    where = "uses.%s" % inp
                    self.assertEqual(sorted(set(u) - {"description", "from", "version", "topics", "commands", "data", "required"}), [],
                                     where + ": 모르는 항목")
                    self.assertIsInstance(u.get("required"), bool, where + ".required(true/false)")
                    copy = os.path.join(w, "io", "uses", "%s.json" % u.get("from"))
                    self.assertTrue(os.path.exists(copy), "%s: 사본 io/uses/%s.json이 없음" % (where, u.get("from")))
                    if not os.path.exists(copy):
                        continue
                    d = load_json(copy)
                    self.assertEqual(u.get("version"), d.get("version"), where + ".version은 가져온 사본의 버전")
                    for kind in ("topics", "commands", "data"):
                        for item in u.get(kind, []):
                            self.assertIn(item, d.get(kind, {}), "%s: %s %s가 정의 %s에 없음" % (where, kind, item, u.get("from")))

    def check_cmd_flags(self, c, where):
        """명령 표시(docs/command-path.md 3장): read(읽기, 늘 됨)·operate(워커 전용이지만 운용 모드에서도 됨)는 true만, 둘을 같이 쓰지 않음"""
        for k in ("read", "operate"):
            if k in c:
                self.assertIs(c[k], True, where + "." + k + "는 true만(없으면 아님)")
        self.assertFalse(c.get("read") and c.get("operate"), where + ": read와 operate를 같이 쓰지 않음")
        # 두 번 확인(docs/command-confirm.md): 화면이 보내기 전에 물을 문구. 읽기 명령에는 쓰지 않음
        if "confirm" in c:
            self.assertTrue(isinstance(c["confirm"], str) and c["confirm"].strip(), where + ".confirm은 비지 않은 글")
            self.assertFalse(c.get("read"), where + ": 읽기 명령에는 confirm을 쓰지 않음")

    def check_parts(self, d, where, defs, allowed):
        """워커 정의·조각·공통 정의의 status·metrics·commands·topics 형식"""
        self.assertEqual(sorted(set(d) - allowed), [], where + ": 모르는 항목")
        for k, sub in d.get("status", {}).items():
            self.check_schema(sub, "%s: status.%s" % (where, k), defs)
        for k, m in d.get("metrics", {}).items():
            self.assertTrue(m.get("type") in ("integer", "number", "string"), "%s: metrics.%s.type은 integer·number·string" % (where, k))
        for name, c in d.get("commands", {}).items():
            self.assertEqual(sorted(set(c) - CMD_KEYS), [], "%s: commands.%s: 모르는 항목" % (where, name))
            self.check_cmd_flags(c, "%s: commands.%s" % (where, name))
            self.check_schema(c.get("args"), "%s: commands.%s.args" % (where, name), defs)
            self.check_schema(c.get("reply"), "%s: commands.%s.reply" % (where, name), defs)
            self.assertEqual(sorted(set(c.get("errors", [])) - IO_ERRORS), [], "%s: commands.%s.errors는 9.6 code만" % (where, name))
        for name, t in d.get("topics", {}).items():
            self.check_schema(t.get("schema"), "%s: topics.%s.schema" % (where, name), defs)

    def test_common_definition(self):
        d = load_json(os.path.join(TEMPLATE, "lib", "libworker", "io", "common.json"))
        self.assertEqual(d.get("name"), "common")
        self.assertEqual(sorted(set(d.get("errors", [])) ^ IO_ERRORS), [], "common.json errors = 9.6 code")
        self.check_parts(d, "common.json", d.get("definitions", {}),
                         {"name", "version", "description", "errors", "status", "metrics", "commands", "definitions", "stream"})
        self.check_schema(d.get("stream"), "common.json: stream", d.get("definitions", {}))
        for k in ("id", "config_version", "runtime"):
            self.assertIn(k, d.get("status", {}), "common.json status." + k)

    def test_library_fragments(self):
        """라이브러리 조각(lib/<라이브러리>/io/<모듈>.json): 형식, 지표 이름은 그 조각의 status 모듈로 시작"""
        allowed = {"name", "version", "description", "status", "metrics", "commands", "topics", "definitions"}
        for p in sorted(glob.glob(os.path.join(ROOT, "workers", "*", "lib", "*", "io", "*.json"))):
            if p.replace(os.sep, "/").endswith("/lib/libworker/io/common.json"):
                continue  # 공통 정의(libworker 안, test_common_definition이 봄)
            rel = os.path.relpath(p, ROOT)
            with self.subTest(fragment=rel):
                d = load_json(p)
                self.assertEqual(d.get("name"), os.path.splitext(os.path.basename(p))[0], rel + ": name은 파일 이름")
                self.assertIsNotNone(version_tuple(d.get("version")), rel + ": version은 '큰.작은'")
                self.check_parts(d, rel, d.get("definitions", {}), allowed)
                for m in d.get("metrics", {}):
                    self.assertTrue(any(m.startswith(k + "_") for k in d.get("status", {})), "%s: 지표 %s는 <모듈>_" % (rel, m))

    def test_self_definitions(self):
        """워커 정의(io/self.json)와 include 조각. 없는 워커는 미준수 목록(알림)"""
        allowed = {"name", "version", "description", "include", "status", "metrics", "commands", "topics", "definitions",
                   "lease_safe_state"}
        for w in workers(with_template=True):
            path = os.path.join(w, "io", "self.json")
            if not os.path.exists(os.path.join(w, "io.json")) or not os.path.exists(path):
                continue
            name = os.path.basename(w)
            with self.subTest(worker=name):
                d = load_json(path)
                self.assertEqual(d.get("name"), "self", name + "/io/self.json: name은 self")
                self.assertIsNotNone(version_tuple(d.get("version")), name + "/io/self.json: version은 '큰.작은'")
                self.check_parts(d, name + "/io/self.json", d.get("definitions", {}), allowed)
                parts = [d]
                for inc in d.get("include", []):
                    p = os.path.join(w, inc)
                    self.assertTrue(os.path.exists(p), "%s/io/self.json include %s: 파일 없음" % (name, inc))
                    if os.path.exists(p):
                        f = load_json(p)
                        self.check_parts(f, "%s/%s" % (name, inc), f.get("definitions", {}), allowed - {"include"})
                        parts.append(f)
                try:
                    c = ic.Contract(w)
                except ic.ContractError as e:
                    self.fail("%s: %s" % (name, e))
                modules_in_status = set(k for f in parts for k in f.get("status", {}))
                for f in parts:
                    for m in f.get("metrics", {}):
                        self.assertTrue(any(m.startswith(mod + "_") for mod in modules_in_status),
                                        "%s: 지표 %s는 <모듈>_<이름>(모듈은 status에 있는 것)" % (name, m))
                check = c.io.get("check")
                if check:
                    self.assertTrue(os.path.exists(os.path.join(w, "workspace", "presets", "%s.json" % check.get("preset"))),
                                    "%s: io.json check.preset %s 프리셋 없음" % (name, check.get("preset")))
                    self.assertTrue(isinstance(check.get("listen_s"), (int, float)) and check["listen_s"] > 0,
                                    name + ": check.listen_s > 0")
                    for call in check.get("calls", []):
                        self.assertIsNotNone(c.commands.find(call.get("cmd"))[1],
                                             "%s: check.calls %s가 정의에 없음" % (name, call.get("cmd")))

    def test_one_original_per_definition(self):
        for d, paths in io_originals().items():
            with self.subTest(definition=d):
                self.assertEqual(len(paths), 1, "정의 원본은 하나(나머지 워커는 io/uses/ 사본): %s" % [os.path.relpath(p, ROOT) for p in paths])

    def test_copies_match_original(self):
        """사본이 원본과 다르면: 큰 버전이 같고 원본이 더 새것이면 알림(notices), 그 밖에는 실패"""
        originals = io_originals()
        for w in workers(with_template=True):
            for copy in sorted(glob.glob(os.path.join(w, "io", "uses", "*.json"))):
                d = os.path.splitext(os.path.basename(copy))[0]
                if len(originals.get(d, [])) != 1:
                    continue  # 원본이 다른 저장소에 있음
                orig = originals[d][0]
                if filecmp.cmp(orig, copy, shallow=False):
                    continue
                vo, vc = version_tuple(load_json(orig).get("version")), version_tuple(load_json(copy).get("version"))
                with self.subTest(copy=os.path.relpath(copy, ROOT)):
                    self.assertTrue(vo and vc and vo[0] == vc[0] and vo > vc,
                                    "원본 %s(%s)과 다름: 같은 버전이면 내용이 같아야 하고, 큰 버전이 다르면 이어지지 않음" %
                                    (os.path.relpath(orig, ROOT), load_json(orig).get("version")))

    @staticmethod
    def notices():
        out = []
        originals = io_originals()
        for w in workers(with_template=True):
            for copy in sorted(glob.glob(os.path.join(w, "io", "uses", "*.json"))):
                d = os.path.splitext(os.path.basename(copy))[0]
                if len(originals.get(d, [])) == 1 and not filecmp.cmp(originals[d][0], copy, shallow=False):
                    out.append("%s: 원본(%s)이 더 새것, 사본을 새로 가져오기" % (os.path.relpath(copy, ROOT), os.path.relpath(originals[d][0], ROOT)))
        return out


class Panels(unittest.TestCase):
    def test_panel_ids_unique(self):
        """화면 패널 id가 겹치면 하나가 가려진다: 공용 패널(ui/web/panels/<폴더>)과 워커 패널(panel.json "id")"""
        seen = {}
        for d in sorted(glob.glob(os.path.join(ROOT, "ui", "web", "panels", "*"))):
            if os.path.isfile(os.path.join(d, "panel.json")):
                seen[os.path.basename(d)] = os.path.relpath(d, ROOT)
        for w in workers():
            manifest = os.path.join(w, "workspace", "panel", "panel.json")
            if not os.path.isfile(manifest):
                continue
            with open(manifest, encoding="utf-8") as f:
                pid = json.load(f).get("id") or os.path.basename(w)
            with self.subTest(panel=pid, worker=os.path.basename(w)):
                self.assertNotIn(pid, seen, "패널 id가 %s와 겹침" % seen.get(pid))
            seen[pid] = os.path.relpath(manifest, ROOT)


    def test_panel_groups_fixed(self):
        """왼쪽 목록 묶음은 플랫폼이 정한 것만(ui/workspace-screen.md): 공용 패널은 맨 위(group 없음), 워커 패널은 페이로드·개발 도구"""
        for d in sorted(glob.glob(os.path.join(ROOT, "ui", "web", "panels", "*", "panel.json"))):
            with open(d, encoding="utf-8") as f:
                g = json.load(f).get("group")
            with self.subTest(panel=os.path.relpath(d, ROOT)):
                self.assertIn(g, (None, ""), "공용 패널은 맨 위(group 없음, ui/workspace-screen.md)")
        for w in workers():
            manifest = os.path.join(w, "workspace", "panel", "panel.json")
            if not os.path.isfile(manifest):
                continue
            with open(manifest, encoding="utf-8") as f:
                g = json.load(f).get("group")
            with self.subTest(worker=os.path.basename(w)):
                self.assertIn(g, ("페이로드", "개발 도구"), "워커 패널 group은 페이로드 또는 개발 도구")


LIB_VERSION = re.compile(r'project\(\s*(lib\w+)\s+VERSION\s+(\d+\.\d+\.\d+)')
# 문서에서 "지금 버전"을 말하는 꼴: 예시 줄("libworker": "x", libworker=x)과 "<라이브러리> … 지금 x"
DOC_CURRENT = (re.compile(r'"(libworker|libvideo|libframebus)":\s*"(\d+\.\d+(?:\.\d+)?)"'),
               re.compile(r'\b(libworker|libvideo|libframebus)=(\d+\.\d+(?:\.\d+)?)'),
               re.compile(r'\b(libworker|libvideo|libframebus)\b[^|\n]{0,30}?지금 (\d+\.\d+(?:\.\d+)?)'))
CHANGE_ROW = re.compile(r"^\| \d+\.\d+ \|")
DOC_ANY = re.compile(r'\b(libworker|libvideo|libframebus) (\d+\.\d+(?:\.\d+)?)\b')


def lib_versions():
    out = {}
    for name in COPIED_LIBS:
        m = LIB_VERSION.search(read(os.path.join(TEMPLATE, "lib", name, "CMakeLists.txt")))
        if m:
            out[m.group(1)] = m.group(2)
    return out


def vt(v):
    return tuple(int(x) for x in v.split("."))


class DocVersions(unittest.TestCase):
    def test_docs_match_library_versions(self):
        """문서의 공용 라이브러리 버전이 실제(틀 lib/<라이브러리>/CMakeLists.txt VERSION)와 어긋나지 않아야 한다.
        ① 지금 버전을 말하는 곳(예시 줄, "지금 x")은 실제와 같아야 하고 ② 어디서든 실제보다 높은 버전은 없어야 한다.
        "x부터"·바뀐 기록처럼 지난 버전을 적는 것은 그대로 둔다. 날짜가 박힌 검토 보고서(docs/review-*.md)와 변경 기록 줄(| 0.88 | …)은 그때 기록이라 뺀다"""
        cur = lib_versions()
        self.assertIn("libworker", cur)
        bad = []
        for dirpath, dirnames, filenames in os.walk(ROOT):
            dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS and not d.startswith("build")]
            for f in filenames:
                if not f.endswith(".md") or (f.startswith("review-") and os.path.basename(dirpath) == "docs"):
                    continue
                p = os.path.join(dirpath, f)
                rel = os.path.relpath(p, ROOT).replace(os.sep, "/")
                for n, line in enumerate(read(p).split("\n"), 1):
                    if CHANGE_ROW.match(line):  # 변경 기록 줄은 그때 기록
                        continue
                    for rx in DOC_CURRENT:
                        for m in rx.finditer(line):
                            if not cur.get(m.group(1), "").startswith(m.group(2)):
                                bad.append("%s:%d %s %s (지금 %s)" % (rel, n, m.group(1), m.group(2), cur.get(m.group(1))))
                    for m in DOC_ANY.finditer(line):
                        if m.group(1) in cur and vt(m.group(2)) > vt(cur[m.group(1)])[:len(vt(m.group(2)))]:
                            bad.append("%s:%d %s %s 는 실제(%s)보다 높음" % (rel, n, m.group(1), m.group(2), cur[m.group(1)]))
        self.assertEqual(bad, [], "\n".join(bad))


class ProductDefaults(unittest.TestCase):
    def test_product_login_is_on_unless_turned_off(self):
        """제품 묶음은 로그인을 넣는 것이 기본이다(docs/modes.md, 기준 S4). 빼는 것은 명시한 false 만"""
        import build_product as bp  # noqa: PLC0415
        self.assertEqual(bp.login_of({}), "on")
        self.assertEqual(bp.login_of({"login": True}), "on")
        self.assertEqual(bp.login_of({"login": None}), "on")
        self.assertEqual(bp.login_of({"login": False}), "off")


class BuildOrphans(unittest.TestCase):
    """게이트웨이가 갑자기 죽으면(SIGKILL) 그것이 띄운 제품 빌드와 그 자식(Nuitka·gcc 자리)이 스스로 끝난다(기준 B10)"""

    CHILD = """
import os, signal, subprocess, sys, time
sys.path.insert(0, %r)
import build_product as b
signal.signal(signal.SIGTERM, b.on_term)
b.watch_parent(os.environ["WORKSPACE_BUILD_PARENT"])
g = subprocess.Popen(["sleep", "60"])
print(os.getpid(), g.pid, flush=True)
time.sleep(60)
"""
    PARENT = """
import os, subprocess, sys, time
env = dict(os.environ, WORKSPACE_BUILD_PARENT=str(os.getpid()))
subprocess.Popen([sys.executable, "-c", sys.argv[1]], env=env, start_new_session=True)
time.sleep(60)
"""

    @staticmethod
    def alive(pid):
        import subprocess
        st = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()
        return bool(st) and not st.startswith("Z")

    def test_build_stops_when_the_gateway_dies(self):
        import signal
        import subprocess
        import time
        parent = subprocess.Popen([sys.executable, "-c", self.PARENT, self.CHILD % os.path.dirname(os.path.abspath(__file__))],
                                  stdout=subprocess.PIPE, text=True)
        self.addCleanup(lambda: parent.poll() is None and parent.kill())
        build, grandchild = map(int, parent.stdout.readline().split())
        self.assertTrue(self.alive(build) and self.alive(grandchild))
        time.sleep(1.2)  # 살아 있는 동안은 그대로
        self.assertTrue(self.alive(build) and self.alive(grandchild))
        parent.kill()  # 게이트웨이 SIGKILL
        parent.wait()
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and (self.alive(build) or self.alive(grandchild)):
            time.sleep(0.1)
        left = {pid: self.alive(pid) for pid in (build, grandchild)}
        for pid, up in left.items():
            if up:
                os.kill(pid, signal.SIGKILL)  # 시험이 고아를 남기지 않게(판정은 위에서 잰 값으로)
        self.assertFalse(left[build], "빌드가 고아로 남았다")
        self.assertFalse(left[grandchild], "빌드의 자식(컴파일러 자리)이 고아로 남았다")


def _root_runner():
    """시작 셸은 root 가 돌린다: root 면 그대로, 아니면 암호 없는 sudo(CI 러너), 둘 다 아니면 None(건너뜀)"""
    import shutil
    import subprocess
    if not sys.platform.startswith("linux") or not shutil.which("setpriv"):
        return None
    if os.geteuid() == 0:
        return []
    if shutil.which("sudo") and subprocess.run(["sudo", "-n", "true"], capture_output=True).returncode == 0:
        return ["sudo", "-n", "-E"]
    return None


@unittest.skipIf(_root_runner() is None, "needs Linux, setpriv and root (or passwordless sudo)")
class StartShellRestarts(unittest.TestCase):
    """시작 셸(workspace-start.sh)이 죽은 게이트웨이를 늘어나는 간격(2 → 4 s …)으로 다시 띄운다(기준 C1·C4).
    가짜 Manager·게이트웨이(WORKSPACE_MANAGER_BIN·WORKSPACE_GATEWAY_BIN)로, 워커 폴더 없는 임시 워크스페이스에서"""

    FAKE_MANAGER = """#!/usr/bin/env python3
import os, signal, socket, sys, time
data = sys.argv[sys.argv.index("--data") + 1]
s = socket.socket(socket.AF_UNIX)
s.bind(os.path.join(data, "run", "manager.sock"))
s.listen(4)
signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
while True:
    time.sleep(1)
"""
    FAKE_GATEWAY = """#!/usr/bin/env python3
import http.server, os, signal, sys
data = os.environ["WORKSPACE_DATA"]
with open(os.path.join(data, "run", "gw.starts"), "a") as f:
    f.write("%d\\n" % os.getpid())
class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200); self.end_headers(); self.wfile.write(b'{"ok": true}')
    def log_message(self, *a):
        pass
signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
http.server.HTTPServer(("127.0.0.1", int(os.environ["WORKSPACE_REST_PORT"])), H).serve_forever()
"""

    def setUp(self):
        import pwd
        import shutil
        import socket
        import tempfile
        self.top = tempfile.mkdtemp(prefix="wsstart")
        os.chmod(self.top, 0o755)
        self.addCleanup(shutil.rmtree, self.top, True)
        self.root = os.path.join(self.top, "ws")
        os.makedirs(os.path.join(self.root, "install"))
        shutil.copy(os.path.join(ROOT, "workspace-start.sh"), self.root)
        for d in ("bin", "config"):
            shutil.copytree(os.path.join(ROOT, "install", d), os.path.join(self.root, "install", d))
        self.data = os.path.join(self.top, "data")
        os.makedirs(os.path.join(self.data, "config"))
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            self.port = s.getsockname()[1]
        with open(os.path.join(self.data, "config", "workspace.env"), "w") as f:
            f.write("WORKSPACE_REST_PORT=%d\n" % self.port)
        self.bins = {}
        for name, text in (("manager", self.FAKE_MANAGER), ("gateway", self.FAKE_GATEWAY)):
            path = os.path.join(self.top, name)
            with open(path, "w") as f:
                f.write(text)
            os.chmod(path, 0o755)
            self.bins[name] = path
        owner = os.environ.get("SUDO_USER") or pwd.getpwuid(os.getuid()).pw_name
        if owner == "root":
            owner = "nobody"
        self.owner = owner

    def starts(self):
        try:
            with open(os.path.join(self.data, "run", "gw.starts")) as f:
                return [int(x) for x in f.read().split()]
        except OSError:
            return []

    def health(self):
        import urllib.request
        try:
            return urllib.request.urlopen("http://127.0.0.1:%d/health" % self.port, timeout=0.5).status == 200
        except OSError:
            return False

    def wait(self, cond, timeout):
        import time
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if cond():
                return True
            time.sleep(0.1)
        return False

    def test_gateway_comes_back_with_growing_delay(self):
        import signal
        import subprocess
        import time
        env = dict(os.environ, WORKSPACE_DATA=self.data, WORKSPACE_OWNER=self.owner, WORKSPACE_NGINX="off",
                   WORKSPACE_MANAGER_BIN=self.bins["manager"], WORKSPACE_GATEWAY_BIN=self.bins["gateway"], PATH=os.environ["PATH"])
        sh = subprocess.Popen(_root_runner() + ["bash", os.path.join(self.root, "workspace-start.sh"), "--foreground"],
                              env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        def stop():
            if sh.poll() is None:
                subprocess.run(_root_runner() + ["kill", "-TERM", str(sh.pid)])
                try:
                    sh.wait(30)
                except subprocess.TimeoutExpired:
                    subprocess.run(_root_runner() + ["kill", "-KILL", str(sh.pid)])
            for pid in self.starts():
                subprocess.run(_root_runner() + ["kill", "-KILL", str(pid)], capture_output=True)
        self.addCleanup(stop)
        self.assertTrue(self.wait(lambda: self.health() and len(self.starts()) == 1, 20), "gateway did not start")
        # 첫 죽음: 2 s 뒤 다시
        t0 = time.monotonic()
        subprocess.run(_root_runner() + ["kill", "-KILL", str(self.starts()[-1])])
        self.assertTrue(self.wait(lambda: len(self.starts()) == 2 and self.health(), 6), "gateway not restarted")
        first = time.monotonic() - t0
        self.assertGreater(first, 1.5)
        # 곧바로 또 죽음(60 s 안): 간격이 4 s 로
        t1 = time.monotonic()
        subprocess.run(_root_runner() + ["kill", "-KILL", str(self.starts()[-1])])
        self.assertTrue(self.wait(lambda: len(self.starts()) == 3 and self.health(), 9), "gateway not restarted twice")
        self.assertGreater(time.monotonic() - t1, 3.5, "delay did not grow")
        stop()
        out = sh.stdout.read()
        sh.stdout.close()
        self.assertIn("starting again in 2s", out)
        self.assertIn("starting again in 4s", out)
        self.assertEqual(sh.returncode, 0, out[-2000:])
        alive = [p for p in self.starts() if subprocess.run(["kill", "-0", str(p)], capture_output=True).returncode == 0
                 and subprocess.run(["ps", "-o", "stat=", "-p", str(p)], capture_output=True, text=True).stdout.strip()[:1] not in ("", "Z")]
        self.assertEqual(alive, [], "a gateway outlived the start shell")


@unittest.skipUnless(__import__("shutil").which("openssl"), "openssl")
class BundleSigning(unittest.TestCase):
    """제품 묶음 서명(기준 S16, install/product/verify-bundle.sh): 장비에 고정한 키가 서명한 묶음만 받는다"""

    VERIFY = os.path.join(ROOT, "install", "product", "verify-bundle.sh")

    def setUp(self):
        import shutil
        import tempfile
        import build_product as bp  # noqa: PLC0415
        self.bp, self.tmp = bp, tempfile.mkdtemp(prefix="bundle")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.key = os.path.join(self.tmp, "keys", "release.pem")
        os.environ["WORKSPACE_RELEASE_KEY"] = self.key
        self.addCleanup(os.environ.pop, "WORKSPACE_RELEASE_KEY", None)
        self.stage = self.bundle(self.bp.signing_key())
        self.pinned = os.path.join(self.tmp, "device", "release.pub")

    def bundle(self, key, name="b"):
        stage = os.path.join(self.tmp, name)
        os.makedirs(os.path.join(stage, "bin"))
        with open(os.path.join(stage, "bin", "worker"), "wb") as f:
            f.write(b"\x7fELF-worker")
        self.bp.write_public_key(stage, key)
        self.bp.sums(stage)
        self.bp.sign(stage, key)
        return stage

    def verify(self, stage):
        import subprocess
        return subprocess.run(["bash", self.VERIFY, stage, self.pinned], capture_output=True, text=True)

    def pin(self):
        os.makedirs(os.path.dirname(self.pinned), exist_ok=True)
        __import__("shutil").copy(os.path.join(self.stage, "release.pub"), self.pinned)

    def test_signed_bundle_passes_first_install_and_update(self):
        r = self.verify(self.stage)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("first install", r.stdout)
        self.pin()
        r = self.verify(self.stage)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("first install", r.stdout)

    def test_changed_byte_is_refused_even_with_new_sums(self):
        self.pin()
        with open(os.path.join(self.stage, "bin", "worker"), "ab") as f:
            f.write(b"!")
        self.assertIn("checksum mismatch", self.verify(self.stage).stderr)
        self.bp.sums(self.stage)  # 바꾼 사람이 합계도 다시 만든다 — 서명은 못 만든다
        self.assertIn("signature does not match", self.verify(self.stage).stderr)

    def test_bundle_re_signed_by_another_key_is_refused(self):
        self.pin()
        other = os.path.join(self.tmp, "other.pem")
        __import__("subprocess").run(["openssl", "ecparam", "-name", "prime256v1", "-genkey", "-noout", "-out", other],
                                     check=True, capture_output=True)
        evil = self.bundle(other, name="evil")
        r = self.verify(evil)
        self.assertEqual(r.returncode, 1)
        self.assertIn("different key", r.stderr)

    def test_unsigned_bundle_is_refused(self):
        os.remove(os.path.join(self.stage, "SHA256SUMS.sig"))
        self.assertIn("unsigned bundle", self.verify(self.stage).stderr)


class PythonHelper(unittest.TestCase):
    def test_python_helper_copies_match_template(self):
        """Python 워커 도우미(workspace_worker.py)의 사본은 원본(workers/_template/python/)과 같아야 한다"""
        orig = os.path.join(TEMPLATE, "python", "workspace_worker.py")
        copies = [p for p in glob.glob(os.path.join(ROOT, "**", "workspace_worker.py"), recursive=True)
                  if os.path.abspath(p) != os.path.abspath(orig) and "build" not in p.split(os.sep)]
        # 사본이 없어도 된다(시스템 모니터가 C++로 바뀌어 지금은 Python 워커가 없음)
        for p in copies:
            with self.subTest(copy=os.path.relpath(p, ROOT)):
                self.assertTrue(filecmp.cmp(orig, p, shallow=False))


if __name__ == "__main__":
    unittest.main()
