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


def template_copy(rel):
    """워커·매니저·플랫폼 폴더의 파일이 틀(workers/_template)의 같은 자리 파일과 바이트까지 같으면 사본이다 — 장부 검사는
    원본에서 한 번만 센다(사본·원본이 같은지는 LibCopies 가 본다). 틀에서 바꾼 파일은 그 워커의 것으로 센다"""
    parts = rel.split("/")
    if parts[0] in ("workers", "managers") and len(parts) > 2 and not (parts[0] == "workers" and parts[1] == "_template"):
        rest = "/".join(parts[2:])
    elif parts[0] in ("monitor", "gateway", "manager") and len(parts) > 1:
        rest = "/".join(parts[1:])
    else:
        return False
    t = os.path.join(TEMPLATE, rest)
    f = os.path.join(ROOT, rel)
    return os.path.isfile(t) and os.path.isfile(f) and filecmp.cmp(t, f, shallow=False)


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

    def test_third_party_copies_match(self):
        """바깥 라이브러리 사본(third_party)은 같은 판 하나(A11): 원본 = 틀 lib/libworker/third_party"""
        orig = os.path.join(TEMPLATE, "lib", "libworker", "third_party")
        for path in glob.glob(os.path.join(ROOT, "**", "third_party", "nlohmann", "*"), recursive=True):
            if "/build" in path:
                continue
            rel = os.path.relpath(path, ROOT)
            with self.subTest(copy=rel):
                self.assertTrue(filecmp.cmp(path, os.path.join(orig, "nlohmann", os.path.basename(path)), shallow=False), "판이 다르다")


class Swallowing(unittest.TestCase):
    """이유 없이 실패를 삼키지 않는다(아키텍처 기준 C11): 셸의 `|| true` 는 값 받기 `$(…)` 안이거나 같은 줄에 이유(#),
    C++ 빈 catch 는 안에 이유 주석"""

    def shell_files(self):
        out = []
        for path in glob.glob(os.path.join(ROOT, "**", "*.sh"), recursive=True) + glob.glob(os.path.join(ROOT, "install", "bin", "*")):
            rel = os.path.relpath(path, ROOT)
            if rel.startswith(("build", ".git")) or "/build" in rel or not os.path.isfile(path):
                continue
            out.append(path)
        return sorted(set(out))

    def test_shell_or_true_has_a_reason(self):
        bad = []
        for path in self.shell_files():
            for n, line in enumerate(read(path).splitlines(), 1):
                code = line.split(" #", 1)[0]
                if not re.search(r"\|\|\s*(true|:)\b", code) or line.lstrip().startswith("#"):
                    continue
                inside_capture = re.search(r"\$\([^)]*\|\|\s*(true|:)", code)
                if not inside_capture and " #" not in line:
                    bad.append("%s:%d" % (os.path.relpath(path, ROOT), n))
        self.assertEqual(bad, [], "`|| true` 에 이유가 없다(같은 줄 # 이유)")

    def test_cpp_empty_catch_has_a_reason(self):
        bad = []
        tops = [os.path.join(ROOT, t) for t in ("gateway", "manager", "monitor")] + workers(with_template=True) + list(PLATFORM_WORKERS)
        seen = set()
        for top in tops:
            for path in sources(top):
                rel = os.path.relpath(path, ROOT)
                if rel in seen or "/third_party/" in rel or "/test/" in rel or ("/lib/libworker/" in rel and not rel.startswith("workers/_template/")):
                    continue
                seen.add(rel)
                for m in re.finditer(r"catch\s*\([^)]*\)\s*\{\s*\}", read(path)):
                    bad.append("%s:%d" % (rel, read(path)[:m.start()].count("\n") + 1))
        self.assertEqual(bad, [], "빈 catch — 왜 삼켜도 되는지 안에 적는다")


class ShellNumbers(unittest.TestCase):
    """상한은 실제로 걸린다(아키텍처 기준 C7·C8): 셸이 awk 에게 곱하기를 시켜 받은 수로 계산하지 않는다 — Ubuntu 기본 awk(mawk)는
    2^31 이상을 `8.21673e+09` 꼴로 찍어 뒤의 `$(( … ))` 가 문법 오류로 죽고, 그 함수가 하던 일(워커 메모리 상한)이 통째로 빠진다.
    곱하기는 셸(64비트)에서. 커널에서 실제로 걸리는지는 dev/cgroup-check.sh(권한 있는 컨테이너)"""
    MULT = re.compile(r"awk\b[^\n]*?print[^\n'}]*\$[0-9]+\s*\*|awk\b[^\n]*?print[^\n'}]*\*\s*\$[0-9]+")

    def test_awk_does_not_multiply_for_the_shell(self):
        bad = []
        for path in Swallowing.shell_files(self):
            for n, line in enumerate(read(path).splitlines(), 1):
                if not line.lstrip().startswith("#") and self.MULT.search(line.split(" #", 1)[0]):
                    bad.append("%s:%d" % (os.path.relpath(path, ROOT), n))
        self.assertEqual(bad, [], "awk 가 곱한 수를 셸이 받는다 — 필드만 받고 곱하기는 $(( )) 에서")

    def test_the_pattern_sees_the_old_line(self):
        self.assertTrue(self.MULT.search("total=$(awk '/^MemTotal:/ {print $2 * 1024}' /proc/meminfo)"))
        self.assertTrue(self.MULT.search("x=$(awk '{print 1024*$2}' f)"))
        self.assertFalse(self.MULT.search("total_kb=$(awk '/^MemTotal:/ {print $2}' /proc/meminfo)"))
        self.assertFalse(self.MULT.search("rss=$(ps -o rss= | awk '{s+=$1} END {print s}')"))


class ReplyShape(unittest.TestCase):
    """받은 답·사건은 읽기 전에 모양을 본다(아키텍처 기준 Q7 의 정적 짝): 매니저·모니터 모듈이 `x["data"]` 를 읽으려면
    같은 줄이나 바로 앞 두 줄에 `x.contains("data")` 가 있어야 한다(없는 키를 const Json 에서 읽으면 정의되지 않은 동작,
    null 의 value() 는 예외 → 그 매니저가 죽는다). 깨진 답을 실제로 보내 보는 것은 각 매니저 test_worker 의 가짜 process-manager"""
    READ = re.compile(r'([A-Za-z_][\w>.-]*)\["data"\](?!\s*=[^=])')

    @classmethod
    def unguarded(cls, text):
        lines = text.split("\n")
        bad = []
        for n, line in enumerate(lines):
            code = line.split("//", 1)[0]
            for m in cls.READ.finditer(code):
                near = "\n".join(lines[max(0, n - 2):n + 1])
                if '%s.contains("data")' % m.group(1) not in near:
                    bad.append(n + 1)
        return bad

    def test_data_is_checked_before_reading(self):
        bad = []
        for top in PLATFORM_WORKERS:
            for path in sources(top):
                rel = os.path.relpath(path, ROOT)
                if "/test/" in rel or "/third_party/" in rel or "/lib/libworker/" in rel:
                    continue
                bad += ["%s:%d" % (rel, n) for n in self.unguarded(read(path))]
        self.assertEqual(bad, [], '답의 data 칸을 확인 없이 읽는다 — 앞에 x.contains("data") 를 두거나 모양을 보는 도우미로')

    def test_the_rule_sees_the_old_line(self):
        self.assertEqual(self.unguarded('const Json list = pm(q);\nfor (const auto& w : list["data"]) {}'), [2])
        self.assertEqual(self.unguarded('if (r.contains("data") && r["data"].is_object()) use(r["data"]);'), [])
        self.assertEqual(self.unguarded('obj["data"] = st;'), [])
        self.assertEqual(self.unguarded('if (e == "x" && ev->msg.contains("data")) {\n    const auto& d = ev->msg["data"];'), [])


class ShellDeadCode(unittest.TestCase):
    """실린 코드는 쓰인다(아키텍처 기준 A13, 셸): 셸 파일에 정의한 함수는 그 파일의 명령 자리(줄 처음, `;`·`&&`·`|`·`$(` 뒤, then·do·trap 뒤,
    따옴표로 넘긴 명령)에서 불린다. 이름을 만들어 부르는 것(표의 번호로)은 장부에"""
    DYNAMIC = {r"fault_F\d+": "dev/e2e-product.sh 가 docs/fault-matrix.md 의 번호로 부른다(`fault_$id`)"}

    @classmethod
    def uncalled(cls, text):
        code = "\n".join(re.sub(r"(^|\s)#.*", "", line) for line in text.splitlines())
        out = []
        for n in re.findall(r"^\s*(?:function\s+)?([A-Za-z_]\w*)\s*\(\)\s*\{", code, re.M):
            if any(re.fullmatch(p, n) for p in cls.DYNAMIC):
                continue
            call = re.compile(r"(?:^|[;&|({!`]|\$\(|\b(?:then|do|else|elif|if|while|until|exec|trap|xargs|time)\s|['\"])\s*%s(?=$|[\s;)|&'\"`])"
                              % re.escape(n), re.M)
            if not any(not re.match(r"\s*\(\)", code[m.end():]) for m in call.finditer(code)):
                out.append(n)
        return out

    def test_shell_functions_are_called(self):
        bad = []
        for path in Swallowing.shell_files(self):
            bad += ["%s: %s" % (os.path.relpath(path, ROOT), n) for n in self.uncalled(read(path))]
        self.assertEqual(bad, [], "부르는 곳 없는 셸 함수 — 지운다")

    def test_the_rule_sees_an_unused_function(self):
        sh = ('log() { echo "$*"; }\nstart() {  # start <모듈>\n  run "$1" &\n}\nstop_all() { :; }\ntrap stop_all EXIT\n'
              'x="$(pick a)"\npick() { echo "$1"; }\nlog "manager did not start"  # workspace-start.sh 와 같다\n')
        self.assertEqual(self.uncalled(sh), ["start"])
        self.assertEqual(self.uncalled(sh + "start a\n"), [])


class SizeRatchet(unittest.TestCase):
    """파일 크기 래칫(아키텍처 기준 A19): 새 파일은 LIMIT 줄까지, 이미 넘은 파일은 장부의 줄 수를 넘지 못한다.
    줄면 장부를 낮춘다(50줄 넘게 줄었는데 장부가 그대로면 실패 — 줄기만)"""
    LIMIT = 800
    OVER = {
        "gateway/src/server.cpp": 1348,
        "manager/core/supervisor.cpp": 1273,
        "ui/web/kit.js": 906,
        "manager/src/app.cpp": 960,
        "workers/_template/lib/libworker/src/host.cpp": 955,
    }

    def test_sizes(self):
        import subprocess
        files = subprocess.run(["git", "-C", ROOT, "ls-files", "--cached", "--others", "--exclude-standard", "*.cpp", "*.hpp", "*.py", "*.js", "*.sh"],
                               capture_output=True, text=True).stdout.split()
        grown, stale = [], []
        for rel in files:
            if "third_party/" in rel or "/test/" in rel or os.path.basename(rel).startswith("test_"):
                continue
            if "/lib/libworker/" in rel and not rel.startswith("workers/_template/"):
                continue  # 사본(원본과 같음 검사)
            path = os.path.join(ROOT, rel)
            if not os.path.exists(path):
                continue
            with open(path, encoding="utf-8", errors="replace") as fh:
                n = sum(1 for _ in fh)
            cap = self.OVER.get(rel, self.LIMIT)
            if n > cap:
                grown.append("%s: %d > %d" % (rel, n, cap))
            elif rel in self.OVER and n + 50 < cap:
                stale.append("%s: %d (장부 %d)" % (rel, n, cap))
        self.assertEqual(grown, [], "파일이 상한을 넘었다 — 나눈다")
        self.assertEqual(stale, [], "줄어든 파일의 장부를 낮춘다")


class WaitsAndThreads(unittest.TestCase):
    """상한 없는 대기(B5)·감시 밖 스레드(B8) 장부. 새로 생기면 실패 — 상한을 두거나, 정말 필요하면 이유와 함께 장부에"""
    RAW_WAITS = {  # 파일 → 개수(이유)
        "gateway/src/server.cpp": 1,                     # HTTP 풀 쉬는 스레드: 일이 오거나 멈출 때만 깸(1 s 마다 깨면 48개가 CPU 0.5 %)
        "gateway/src/proc.cpp": 1,                       # SIGKILL 뒤 회수(바로 끝난다)
        "manager/src/spawner.cpp": 1,                    # exec 실패 자식 회수(이미 끝남)
        "workers/_template/lib/libworker/src/child.cpp": 1,  # SIGKILL 뒤 회수
    }
    UNWATCHED_THREADS = {  # ThreadWatch(beat) 밖에서 도는 스레드를 만드는 파일(이유)
        "gateway/src/productbuild.cpp": "빌드 출력 읽기 — 빌드가 끝나면 끝남, 멈춰도 요청을 막지 않음",
        "gateway/src/recorder.cpp": "명령 기록 쓰기 — 큐가 차면 버림(요청을 막지 않음)",
        "gateway/src/server.hpp": "HTTP 받기(gw.listen) — 받기는 httplib 안, 풀 스레드가 beat",
        "manager/src/store.cpp": "파일 쓰기 작업 — 상한 있는 큐, 결과는 루프가 시간 상한으로 기다림",
        "workers/_template/lib/libframebus/src/framebus.cpp": "프레임 버스 연결 받기 — 쓰는 쪽 루프와 따로",
        "workers/_template/lib/libvideo/src/feeder.cpp": "영상 넣기 — 외부 파이프라인 속도",
        "workers/_template/lib/libvideo/src/tap.cpp": "영상 자식 출력 읽기",
    }
    WATCHED_THREADS = {"gateway/src/hub.cpp", "gateway/src/mgr_cache.cpp", "workers/_template/lib/libworker/src/thread.cpp"}

    def scan(self, pattern):
        import subprocess
        got = {}
        for rel in subprocess.run(["git", "-C", ROOT, "ls-files", "--cached", "--others", "--exclude-standard", "*.cpp", "*.hpp"], capture_output=True, text=True).stdout.split():
            if "third_party/" in rel or "/test/" in rel or re.match(r"(managers/[a-z]+|monitor|workers/replay|gateway|manager)/lib/", rel) \
                    or template_copy(rel):
                continue
            path = os.path.join(ROOT, rel)
            if not os.path.exists(path):
                continue
            with open(path, encoding="utf-8", errors="replace") as fh:
                n = sum(len(re.findall(pattern, l.split("//", 1)[0])) for l in fh)
            if n:
                got[rel] = n
        return got

    # 벽시계 장부(기준 B15): 벽시계는 찍어 두는 시각(로그·기록·화면 표시)에만. 기간·마감은 단조 시계 — 새로 쓰면 실패
    WALL_CLOCK = {
        "gateway/src/auth.cpp": 1,  # TOTP(RFC 6238): 코드 칸 자체가 벽시계 30 s(기준 S14)
        "gateway/src/productbuild.cpp": 2, "gateway/src/reads.cpp": 1, "gateway/src/recorder.cpp": 2,
        "gateway/src/sys.cpp": 2, "gateway/src/sys.hpp": 1, "gateway/src/ui.cpp": 1,
        "manager/src/app.cpp": 1, "manager/src/steady_clock.hpp": 1, "workers/_template/lib/libworker/include/worker/logline.hpp": 1, "workers/_template/lib/libworker/src/host.cpp": 1,
        "workers/_template/lib/libworker/src/stream.cpp": 1,
        "workers/_template/lib/libworker/include/worker/clock.hpp": 1,  # unix_s(): 매니저 5벌 손 사본을 모은 것(이벤트 t_unix)
    }

    def test_wall_clock_only_for_timestamps(self):
        got = self.scan(r"system_clock::now\(\)|\bwall_now\(\)|\btime\((?:nullptr|NULL)\)|gettimeofday\(|CLOCK_REALTIME")
        self.assertEqual(got, self.WALL_CLOCK, "벽시계를 새로 쓴다 — 기간·마감이면 단조 시계, 찍는 시각이면 장부에")

    def test_raw_waits_are_ledgered(self):
        got = self.scan(r"\.wait\(\s*(?:lock|lk|l)\s*[,)]|waitpid\([^;]*,\s*0\s*\)|\bpoll\([^;]*,\s*-1\s*\)")
        self.assertEqual(got, self.RAW_WAITS, "상한 없는 대기가 장부와 다르다")

    def test_python_command_replies_are_bounded(self):
        """Python CommandClient 응답 큐도 상한(B6): 꺼내지 않으면 오래된 답부터 버리고 센다"""
        import time
        sys.path.insert(0, os.path.join(TEMPLATE, "python"))
        try:
            import workspace_worker as ww
        finally:
            sys.path.pop(0)
        c = ww.CommandClient("nobody", socket_path="/nonexistent/x.sock", timeout=0.1, queue_size=2)
        c.start()
        try:
            for _ in range(5):  # 보내는 큐도 2칸이라 하나씩(답이 쌓이는 쪽을 본다)
                self.assertNotEqual(c.send("x.y"), 0)
                end = time.monotonic() + 2
                while time.monotonic() < end and not c._req.empty():
                    time.sleep(0.01)
                time.sleep(0.05)
            end = time.monotonic() + 5
            while time.monotonic() < end and c.dropped_replies < 3:
                time.sleep(0.02)
            got = [c.next(), c.next(), c.next()]
            self.assertEqual(c.dropped_replies, 3)
            self.assertEqual([g[0] for g in got if g], [4, 5])
        finally:
            c.stop()

    def test_threads_are_watched_or_ledgered(self):
        got = set(self.scan(r"std::thread\s*\(|std::thread\s*>|pthread_create"))
        self.assertEqual(sorted(got - set(self.UNWATCHED_THREADS) - self.WATCHED_THREADS), [], "새 스레드: WorkerThread·beat 로 감시하거나 장부에")
        self.assertEqual(sorted((set(self.UNWATCHED_THREADS) | self.WATCHED_THREADS) - got), [], "장부에 있는데 스레드를 더 만들지 않는다 — 지운다")


class EntryPoints(unittest.TestCase):
    """입구 표(docs/entrypoints.md, 기준 S1·S8)와 설정이 같다: 열린 포트 집합, 닫아 둔 MediaMTX 기능"""

    def documented(self):
        return {int(p) for p in re.findall(r"^\| `:(\d+)` \|", read(os.path.join(ROOT, "docs", "entrypoints.md")), re.M)}

    def configured(self):
        ports = set()
        mtx = read(os.path.join(ROOT, "install", "config", "mediamtx.yml"))
        on = {k for k, v in re.findall(r"^(\w+):\s*(true|yes)\s*$", mtx, re.M)}
        for key, port in re.findall(r"^(\w+?)(?:Local\w*)?Address:\s*:(\d+)\s*$", mtx, re.M):
            proto = "rtsp" if key in ("rtp", "rtcp") else key
            if proto in on:
                ports.add(int(port))
        env = read(os.path.join(ROOT, "install", "config", "workspace.env"))
        ports.add(int(re.search(r"^WORKSPACE_REST_PORT=(\d+)", env, re.M).group(1)))
        ports.add(int(re.search(r"^#?WORKSPACE_HTTPS_PORT=(\d+)", env, re.M).group(1)))
        main = read(os.path.join(ROOT, "gateway", "src", "main.cpp"))
        ports.add(int(re.search(r'map_text\.empty\(\) \? "(\d+)"', main).group(1)))  # 영상 로그인 판정
        return ports

    def test_ports_match_the_table(self):
        self.assertEqual(sorted(self.configured()), sorted(self.documented()))

    def test_mediamtx_extras_stay_off(self):
        mtx = read(os.path.join(ROOT, "install", "config", "mediamtx.yml"))
        for key in ("api", "metrics", "pprof", "playback", "rtmp", "moq"):
            with self.subTest(key=key):
                self.assertRegex(mtx, r"(?m)^%s:\s*(false|no)\s*$" % key)


class Accessibility(unittest.TestCase):
    """화면 접근성(아키텍처 기준 I7, 워크스페이스 웹 셸은 권장): 공통 부품이 이름을 기본으로 준다 — 아이콘 버튼은 title 이나
    label 이 있어야 하고(이름 없는 아이콘 버튼 0), 버튼은 공통 부품(iconButton)으로만 만들고, 폼 칸 이름은 입력에 이어진다"""

    def js_files(self):
        import subprocess
        out = subprocess.run(["git", "-C", ROOT, "ls-files", "--cached", "--others", "--exclude-standard", "*.js"],
                             capture_output=True, text=True).stdout.split()
        return [f for f in out if "third_party/" not in f and os.path.exists(os.path.join(ROOT, f))]

    def test_icon_buttons_have_names(self):
        bad = []
        for rel in self.js_files():
            s = read(os.path.join(ROOT, rel))
            for m in re.finditer(r"\b(iconButton|holdButton|tapHoldButton)\(\s*\{", s):
                i, d = m.end(), 1
                while d and i < len(s):
                    d += s[i] == "{"
                    d -= s[i] == "}"
                    i += 1
                body = s[m.end():i - 1]
                if not re.search(r"\b(title|label)\b|\.\.\.", body):
                    bad.append("%s:%d" % (rel, s[:m.start()].count("\n") + 1))
        self.assertEqual(bad, [], "이름 없는 아이콘 버튼 — title(아이콘만) 또는 label(보이는 글자)")

    def test_buttons_come_from_the_kit(self):
        bad = []
        for rel in self.js_files():
            if rel == "ui/web/kit.js":
                continue
            for n, line in enumerate(read(os.path.join(ROOT, rel)).splitlines(), 1):
                if re.search(r"""\b(?:h|el)\(\s*["']button["']|createElement\(\s*["']button["']|<button\b|<img\b""", line):
                    bad.append("%s:%d" % (rel, n))
        self.assertEqual(bad, [], "버튼·그림을 직접 만든다 — ui.iconButton(이름을 주는 공통 부품)으로")

    def test_form_rows_label_their_inputs(self):
        kit = read(os.path.join(ROOT, "ui", "web", "kit.js"))
        body = kit[kit.index("export function formRows"):kit.index("export function block")]
        self.assertIn("htmlFor", body, "formRows 가 칸 이름을 입력에 잇지 않는다")


class ManagerEvents(unittest.TestCase):
    """받는 사건은 누군가 낸다(아키텍처 기준 A13 — 실린 코드는 쓰인다, 구독 쪽): process-manager 구독자(매니저·게이트웨이)가 이름으로 받는
    사건은 process-manager 가 실제로 내는 사건이다. 내는 곳 없는 사건을 받는 갈래는 죽은 코드 — 지우거나, 이유와 함께 장부에"""
    NEVER_SENT = {}  # 받는데 내는 곳 없는 사건(이유) — 지금 없음

    @staticmethod
    def sent(text):
        return set(re.findall(r'"event"\]?\s*[,=]\s*"([a-z_]+)"', re.sub(r"//[^\n]*", "", text)))

    @staticmethod
    def handled(text):
        text = re.sub(r"//[^\n]*", "", text)
        return (set(re.findall(r'\b(?:e|ev|event)\s*[!=]=\s*"([a-z_]+)"', text))
                | set(re.findall(r'value\("event",\s*""\)\s*[!=]=\s*"([a-z_]+)"', text)))

    def test_handled_events_are_sent(self):
        sent = set()
        for top in ("src", "core"):
            for path in sources(os.path.join(ROOT, "manager", top)):
                sent |= self.sent(read(path))
        self.assertTrue({"worker_status", "manager_status"} <= sent, "process-manager 가 내는 사건을 못 찾았다(찾는 식이 낡음)")
        handled = {}
        tops = [os.path.join(ROOT, "gateway", "src")] + [d for m in PLATFORM_WORKERS for d in glob.glob(os.path.join(m, "lib", "*"))
                                                           if not os.path.basename(d).startswith("lib")]
        for top in tops:
            for path in sources(top):
                if "/test/" in path:
                    continue
                for e in self.handled(read(path)):
                    handled.setdefault(e, set()).add(os.path.relpath(path, ROOT))
        self.assertTrue(len(handled) >= 3)
        self.assertEqual(sorted(e for e in handled if e not in sent), sorted(self.NEVER_SENT),
                         "내는 곳 없는 사건을 받는다(또는 장부가 남았다): %s" % {e: sorted(v) for e, v in handled.items() if e not in sent})
        self.assertEqual(self.sent('obj["event"] = "worker_status";  // {"event", "old_one"}\nJson{{"event", "manager_status"}}'),
                         {"worker_status", "manager_status"})
        self.assertEqual(self.handled('if (e == "worker_status") {} else if (ev->msg.value("event", "") != "gone") {}'), {"worker_status", "gone"})


class RoutesAreTested(unittest.TestCase):
    """실린 입구는 시험이 지난다(아키텍처 기준 A13 — 실린 코드는 쓰인다, 그 입구 쪽): 게이트웨이 주소 표(gateway/core/routes.cpp)의
    줄마다 수락 시험(rest/test_*.py)에 같은 메서드·주소의 요청이 있다. 주소를 더하고 시험을 안 더하면 실패"""

    @staticmethod
    def routes(text):
        out = [(m.group(1), re.findall(r'"([^"]+)"', m.group(2))) for m in re.finditer(r'\{"(GET|PUT|POST|DELETE)",\s*\{([^}]*)\}', text)]
        tail = text[text.index("read_routes()"):] if "read_routes()" in text else ""
        out += [("GET", re.findall(r'"([^"]+)"', m.group(1))) for m in re.finditer(r'\{\{([^}]*)\},\s*"[a-z_]+"\}', tail)]
        return out

    @staticmethod
    def untested(routes, tests):
        out = []
        for method, pat in routes:
            path = "/".join(r"[^/\"'? ]+" if p.startswith(":") else re.escape(p) for p in pat)
            if not re.search(r"""["']%s["'],\s*(?:f|path \+ )?["'](?:/api/board)?/%s["'?]""" % (method, path), tests):
                out.append("%s /%s" % (method, "/".join(pat)))
        return out

    def test_every_route_has_a_request_in_the_accept_tests(self):
        routes = self.routes(read(os.path.join(ROOT, "gateway", "core", "routes.cpp")))
        self.assertTrue(len(routes) >= 25, "주소 표를 못 읽었다(찾는 식이 낡음)")
        tests = "".join(read(p) for p in sorted(glob.glob(os.path.join(ROOT, "rest", "test_*.py"))))
        self.assertEqual(self.untested(routes, tests), [], "수락 시험이 한 번도 안 부르는 주소 — rest/test_rest_accept.py 에 요청을")
        table = '{"GET", {"integration"}, "get_integration", 200, "", false},\n{"PUT", {"workers", ":id", "x"}, "set_x", 202, "x", false},'
        self.assertEqual(self.untested(self.routes(table), '("GET", "/workers/w1/x", None), ("PUT", "/api/board/workers/w1/x", {})'),
                         ["GET /integration"])


class KitOneVersion(unittest.TestCase):
    """공용 부품은 한 벌이다(아키텍처 기준 A2 — 판단은 한 곳): 패널이 킷(ui)을 복사해 일부를 바꿔 끼운 판을 만들지 않는다.
    그렇게 하면 킷 원판을 고쳐도 그 패널에는 반영되지 않는 두 번째 길이 생긴다. 다르게 그려야 하면 킷에 옵션을 더한다"""
    OVERRIDE = re.compile(r"Object\.assign\(\s*\{\s*\}\s*,\s*(?:ctx\.)?ui\b|\{\s*\.\.\.(?:ctx\.)?ui\b|\b(?:ctx\.)?ui\.[A-Za-z_]\w*\s*=[^=]"
                          r"|Object\.assign\(\s*(?:ctx\.)?ui\s*,")

    def test_panels_do_not_patch_the_kit(self):
        import subprocess
        bad = []
        for rel in subprocess.run(["git", "-C", ROOT, "ls-files", "--cached", "--others", "--exclude-standard", "*.js"],
                                  capture_output=True, text=True).stdout.split():
            if rel.startswith("dev/") or rel == "ui/web/kit.js" or not os.path.exists(os.path.join(ROOT, rel)):
                continue
            for n, line in enumerate(read(os.path.join(ROOT, rel)).splitlines(), 1):
                if self.OVERRIDE.search(line.split("//", 1)[0]):
                    bad.append("%s:%d" % (rel, n))
        self.assertEqual(bad, [], "패널이 킷을 바꿔 끼운다 — 킷에 옵션을 더한다")

    def test_the_pattern_sees_the_old_override(self):
        for line in ("  return Object.assign({}, ui, {", "const mine = { ...ctx.ui, panelHead: head };", "  ui.panelHead = head;",
                     "Object.assign(ctx.ui, { panelHead: head });"):
            self.assertTrue(self.OVERRIDE.search(line), line)
        for line in ("const tctx = { ...ctx, tab: want };", "if (ui.ready === true) go();", "Object.assign(input, { type: 'range' });",
                     "const { h, ui } = ctx;"):
            self.assertFalse(self.OVERRIDE.search(line), line)


class ScreenExports(unittest.TestCase):
    """실린 코드는 쓰인다(아키텍처 기준 A13, 화면): 화면 공용 모듈(ui/web/*.js)이 내보낸 이름은 다른 파일이 쓰거나, 그 모듈 안에서 쓰거나,
    패널 작성자용으로 적혀 있다(ui/README.md 또는 그 모듈 맨 위 설명 주석). 셋 다 아니면 지운다"""

    @staticmethod
    def unused(src, readme):
        """src: {경로: 글}. 돌려주는 것: '경로: 이름'"""
        strip = lambda t: re.sub(r"//[^\n]*", "", t)
        out = []
        for mod, text in sorted(src.items()):
            if not re.fullmatch(r"ui/web/[^/]+\.js", mod):
                continue
            head = "\n".join(re.match(r"(?:[ \t]*//[^\n]*\n|[ \t]*\n)*", text).group(0).splitlines())
            others = "\n".join(strip(t) for r, t in src.items() if r != mod)
            own = strip(text)
            for n in re.findall(r"^export (?:async )?(?:const|function|let|class) ([A-Za-z_$][\w$]*)", text, re.M):
                word = r"\b%s\b" % re.escape(n)
                if not (re.search(word, others) or len(re.findall(word, own)) > 1 or re.search(word, readme) or re.search(word, head)):
                    out.append("%s: %s" % (mod, n))
        return out

    def test_exports_are_used_or_documented(self):
        import subprocess
        rels = subprocess.run(["git", "-C", ROOT, "ls-files", "--cached", "--others", "--exclude-standard", "*.js"],
                              capture_output=True, text=True).stdout.split()
        src = {r: read(os.path.join(ROOT, r)) for r in rels if not r.startswith("dev/") and os.path.exists(os.path.join(ROOT, r))}
        self.assertEqual(self.unused(src, read(os.path.join(ROOT, "ui", "README.md"))), [], "쓰는 곳도 설명도 없는 화면 export — 지운다")
        mod = "// 킷\n//   shown()   패널 작성자용\n\nexport function shown() {}\nexport function used() {}\nexport function stats() {}\n"
        self.assertEqual(self.unused({"ui/web/a.js": mod, "ui/web/panels/p.js": "ui.used();"}, ""), ["ui/web/a.js: stats"])


class Outbound(unittest.TestCase):
    """바깥으로 나가는 주소는 통제한다(아키텍처 기준 S10). 플랫폼 C++ 에는 HTTP·이름 풀이 클라이언트가 없고(사용자가 준 URL 로
    요청할 길이 없다), nginx 가 넘기는 곳은 게이트웨이·보드 안 MediaMTX·지도 타일(고정 목록, render.sh 가 사설망·메타데이터 거절)뿐"""
    PROXY_TARGETS = {"http://gateway;", "http://gateway/api/auth/check;", "http://$media/;", "$up;"}

    def test_no_outbound_client_in_platform(self):
        got = WaitsAndThreads.scan(self, r"httplib::(?:SSL)?Client|curl_easy|getaddrinfo\(|gethostbyname")
        self.assertEqual(got, {}, "플랫폼이 바깥으로 요청한다 — 주소를 통제하고(허용 목록·사설망 거절) 이 검사에 이유와 함께")

    def test_proxy_targets_are_fixed(self):
        seen = set()
        for rel in ("gateway/nginx/render.sh", "gateway/nginx/nginx.conf.in"):
            seen |= set(re.findall(r"^\s*proxy_pass\s+(\S+)", read(os.path.join(ROOT, rel)), re.M))
        self.assertEqual(seen - self.PROXY_TARGETS, set(), "nginx 가 새 곳으로 넘긴다 — 요청 값($arg_·$http_)으로 주소를 만들지 않는다")


class SupplyChain(unittest.TestCase):
    """공급망 고정(아키텍처 기준 O11): 바깥 액션은 커밋 해시, 사본 라이브러리 판 = SBOM 에 적는 판, 장부 문서에 같은 판"""

    def test_actions_pinned_by_commit(self):
        wf = read(os.path.join(ROOT, ".github", "workflows", "check.yml"))
        uses = re.findall(r"uses:\s*(\S+)", wf)
        self.assertTrue(uses)
        self.assertEqual([u for u in uses if not re.search(r"@[0-9a-f]{40}$", u)], [], "태그로 쓴 액션 — 커밋 해시로")

    def test_third_party_versions_agree(self):
        bp = read(os.path.join(ROOT, "dev", "build_product.py"))
        listed = dict(re.findall(r'"name": "([a-z-]+)", "version": "([0-9.]+)"', bp))
        httplib = re.search(r'CPPHTTPLIB_VERSION "([0-9.]+)"', read(os.path.join(ROOT, "gateway/lib/third_party/httplib/httplib.h"))).group(1)
        js = read(os.path.join(ROOT, "workers/_template/lib/libworker/third_party/nlohmann/json.hpp"))
        nl = ".".join(re.search(r"#define NLOHMANN_JSON_VERSION_%s (\d+)" % k, js).group(1) for k in ("MAJOR", "MINOR", "PATCH"))
        self.assertEqual(listed, {"nlohmann-json": nl, "cpp-httplib": httplib}, "THIRD_PARTY 판이 사본과 다르다")
        doc = read(os.path.join(ROOT, "docs", "supply-chain.md"))
        for name, ver in listed.items():
            self.assertIn("%s %s" % (name, ver), doc, "docs/supply-chain.md 에 판이 없다")


class FunctionLength(unittest.TestCase):
    """읽을 수 있는 크기(아키텍처 기준 A19, 복잡도 래칫): 120줄 넘는 함수는 파일마다 개수 장부 — 새로 생기면 실패(나눈다),
    줄면 장부를 낮춘다. 함수 시작은 줄 끝 '{' 로 끝나는 정의 줄, 끝은 중괄호 짝(머리 파일 인라인·람다 안은 놓친다)"""
    MAX_LINES = 120
    LEDGER = {
        "gateway/src/main.cpp": 1, "gateway/src/server.cpp": 2, "manager/core/supervisor.cpp": 1, "manager/src/main.cpp": 1,
        "managers/config/lib/config/src/module.cpp": 1, "managers/mission/lib/mission/src/module.cpp": 1,
        "workers/_template/lib/libworker/src/host.cpp": 1,
    }
    START = re.compile(r"^(?:[A-Za-z_][\w:<>,\*&~ ]*\s)?[~A-Za-z_][\w:]*\([^;]*\)\s*(?:const)?\s*(?:noexcept)?\s*(?:override)?\s*\{\s*$")

    def test_long_functions_do_not_grow(self):
        got = {}
        for rel in DeadCode.platform_sources(self):
            if not rel.endswith(".cpp") or "/test/" in rel or os.path.basename(rel).startswith("test_"):
                continue
            lines = read(os.path.join(ROOT, rel)).split("\n")
            i, n = 0, 0
            while i < len(lines):
                if self.START.match(lines[i]):
                    depth, j = 0, i
                    while j < len(lines):
                        depth += lines[j].count("{") - lines[j].count("}")
                        if depth <= 0 and j > i:
                            break
                        j += 1
                    n += (j - i + 1) > self.MAX_LINES
                    i = j + 1
                else:
                    i += 1
            if n:
                got[rel] = n
        self.assertEqual(got, self.LEDGER, "%d줄 넘는 함수가 바뀌었다 — 늘었으면 나누고, 줄었으면 장부를 낮춘다" % self.MAX_LINES)


class Stability(unittest.TestCase):
    """의존은 더 안정적인 쪽으로만(아키텍처 기준 A16). CMake 라이브러리 그래프에서 불안정도 I = Ce/(Ca+Ce)를 재고,
    낮은 I → 높은 I 로 가는 링크는 이유 적은 장부에(지금 0)"""
    LEDGER = {}

    def test_dependencies_point_to_stability(self):
        import collections
        import subprocess
        rels = subprocess.run(["git", "-C", ROOT, "ls-files", "--cached", "--others", "--exclude-standard", "*CMakeLists.txt"],
                              capture_output=True, text=True).stdout.split()
        txt = {r: read(os.path.join(ROOT, r)) for r in rels if "third_party" not in r and os.path.exists(os.path.join(ROOT, r))
               and not re.match(r"(managers/[a-z]+|monitor|workers/replay|gateway|manager)/lib/libworker/", r) and not template_copy(r)}
        libs = {n for t in txt.values() for n in re.findall(r"add_library\((\w+)", t)}
        edges = collections.defaultdict(set)
        for t in txt.values():
            for m in re.finditer(r"target_link_libraries\((\w+)\s+([^)]*)\)", t):
                if m.group(1) in libs:
                    edges[m.group(1)] |= {b for b in re.findall(r"[\w:]+", m.group(2)) if b in libs and b != m.group(1)}
        ca = collections.Counter(b for a in list(edges) for b in edges[a])
        inst = {l: (len(edges[l]) / (len(edges[l]) + ca[l]) if len(edges[l]) + ca[l] else 0.0) for l in libs}
        bad = {"%s -> %s" % (a, b): "I %.2f -> %.2f" % (inst[a], inst[b]) for a in list(edges) for b in edges[a] if inst[a] < inst[b]}
        self.assertGreater(len(libs), 20)  # 그래프가 실제로 읽혔는지
        self.assertEqual(sorted(bad), sorted(self.LEDGER), "덜 안정적인 쪽으로 의존한다: %s" % bad)


class StateOwners(unittest.TestCase):
    """상태·데이터는 주인 하나만 직접 쓴다(아키텍처 기준 A12). 데이터 폴더 파일마다 주인(쓰는 쪽)과 이유 있는 읽는 쪽 장부.
    코드(주석 빼고)에 그 이름이 나오는 모듈 = 장부 — 새로 나오면 실패(주인에게 API 로 묻는다), 빠지면 장부를 줄인다"""
    OWNERS = {
        "users.json": {"gateway": "주인(설정 명령·다시 읽기)"},
        "peers.json": {"manager": "주인(연결 선언으로 만듦). 워커는 경로를 환경 변수로만 받는다"},
        "workspace.env": {"gateway": "주인(설정 탭 쓰기)", "workspace-start.sh": "시작할 때 읽음", "install": "처음 설치·포트 선언",
                          "managers/config": "설정 스냅숏(읽기만, 기록)", "ui": "관리 탭 파일 이름 글(내용 아님)"},
        "network.conf": {"workspace-start.sh": "주인 없음 — 사람이 쓰고 시작할 때 적용", "install": "처음 설치(프로필)",
                         "managers/config": "설정 스냅숏(읽기만)", "ui": "관리 탭 파일 이름 글"},
        "mediamtx.yml": {"gateway": "주인(영상 인증 설정 바로 적용)", "workspace-start.sh": "처음 씨앗", "install": "MediaMTX 설치",
                         "managers/config": "설정 스냅숏(읽기만)", "ui": "관리 탭 파일 이름 글"},
        "payload.env": {"workspace-start.sh": "주인(시작할 때 만듦)"},
        "records/framebus": {"workers/replay": "주인(녹화 폴더)"},
        "worker-types.d": {"manager": "읽는 쪽(형식 선언 모음)", "workers/_template": "틀의 prepare.sh(원본)",
                           "workers/*": "워커 준비(prepare.sh)가 자기 선언을 놓음(모든 워커)", "workspace-start.sh": "폴더를 만듦"},
        # 실행 중 생기는 자리(run/)와 설치 기록 — 둘 이상 모듈이 다루는데 장부 밖이던 것
        "manager.sock": {"manager": "주인(Manager API 소켓을 엶)", "workers/_template": "libworker 가 붙는 기본 경로(WORKSPACE_MANAGER_SOCKET 없을 때)",
                         "workspace-start.sh": "옛 소켓을 지우고 뜰 때까지 기다림"},
        ".stream.sock": {"workers/_template": "주인(워커 자신 — libworker·Python 도우미가 자기 스트림 소켓 기본 경로를 정함)"},
        "profile.json": {"install": "주인(어느 프로필을 언제 넣었는지 기록)", "managers/config": "버전 상태에 실음(읽기만)",
                         "gateway": "화면 워크스페이스 정보(읽기만)"},
        "run/nginx": {"gateway": "주인(nginx/apply.sh 가 설정을 만들고 바꿈)", "workspace-start.sh": "그 설정으로 nginx 를 띄움"},
        "tegrastats.line": {"workspace-start.sh": "주인(수집기를 띄우고 시작할 때 지움)", "monitor": "읽기만(없거나 낡으면 직접 실행)"},
        "workers.json.moved": {"manager": "주인(옛 workers.json 을 워커 폴더로 옮긴 뒤 이름을 바꿔 둠)", "workspace-start.sh": "다음 시작 때 지움"},
        # 기록 폴더 <데이터>/records: 코드가 이름을 이어 붙여 만들므로 폴더 이름 글자("records", /records")로 본다
        '"records"': {"managers/record": "주인(기록 줄을 씀 — records/*.jsonl)",
                      "gateway": "자기 명령 기록 폴더 records/gateway 의 주인. 지표 이력(/history)은 기록 파일을 직접 읽는다(읽기만) — "
                                 "주인에게 묻는 길(record-manager find)로 바꿀 후보",
                      "logger": "기록에서 지표를 뽑는 손 도구(읽기만)"},
        '/records"': {"managers/record": "주인(기록 폴더 기본 경로)", "workspace-start.sh": "폴더를 만듦",
                      "gateway": "파일이 아니라 주소 앞머리 글자(/records/commands)"},
        # 더 이상 쓰지 않는 파일: 만드는 곳이 없고 시작 셸이 지우기만 한다(같은 목록이 dev/workspace-dev.sh 에도 — ObsoleteDataFiles 가 맞춘다)
        "config/mode": {"workspace-start.sh": "폐기 — 지우기만"},
        "workers.json.bak": {"workspace-start.sh": "폐기 — 지우기만"},
    }

    def test_data_files_have_one_owner(self):
        import collections
        import subprocess
        rels = subprocess.run(["git", "-C", ROOT, "ls-files", "--cached", "--others", "--exclude-standard",
                               "*.cpp", "*.hpp", "*.py", "*.sh", "*.js", "workspace-start.sh"], capture_output=True, text=True).stdout.split()
        got = collections.defaultdict(set)
        for rel in rels:
            if ("third_party/" in rel or "/test/" in rel or os.path.basename(rel).startswith("test_") or rel.startswith(("dev/", "rest/"))
                    or re.match(r"(managers/[a-z]+|monitor|workers/replay|gateway|manager)/lib/libworker/", rel) or template_copy(rel)
                    or not os.path.exists(os.path.join(ROOT, rel))):
                continue
            parts = rel.split("/")
            mod = "/".join(parts[:2]) if parts[0] in ("managers", "workers") else parts[0]
            if parts[0] == "workers" and parts[1] != "_template" and rel.endswith("workspace/prepare.sh"):
                mod = "workers/*"  # 워커 준비(prepare.sh)가 자기 형식 선언을 worker-types.d 에 놓는 것은 모든 워커의 약속
            for line in read(os.path.join(ROOT, rel)).splitlines():
                code = re.sub(r"//.*", "", line) if rel.endswith((".js", ".cpp", ".hpp")) else re.sub(r"(^|\s)#.*", "", line)
                for name in self.OWNERS:
                    if name in code:
                        got[name].add(mod)
        self.assertEqual({k: sorted(v) for k, v in got.items()}, {k: sorted(v) for k, v in self.OWNERS.items()},
                         "데이터 파일을 장부 밖 모듈이 직접 다룬다(또는 장부가 남았다)")


class MonitorContract(unittest.TestCase):
    """시스템 모니터(monitor/)의 지표 이름은 계약(monitor/io/self.json, 기준 I1)이 정본이다 — 이름으로 기대는 곳은 계약에 있는 이름만 쓴다.
    fault 규칙(프리셋의 when.metric.worker = system-monitor)과 화면 보드 패널(m.<지표>)을 계약과 맞댄다. 실제 출력 대조는 dev/test_io_output.py"""

    def contract(self):
        return ic.Contract(os.path.join(ROOT, "monitor"))

    def test_fault_rules_name_contract_metrics(self):
        c = self.contract()
        seen = 0

        def walk(node, where):
            nonlocal seen
            if isinstance(node, dict):
                m = node.get("metric")
                if isinstance(m, dict) and m.get("worker") == "system-monitor":
                    seen += 1
                    self.assertIsNotNone(c.metrics.find(m.get("name", ""))[1], "%s: 지표 %r 가 monitor 계약에 없음" % (where, m.get("name")))
                for v in node.values():
                    walk(v, where)
            elif isinstance(node, list):
                for v in node:
                    walk(v, where)
        for path in sorted(glob.glob(os.path.join(ROOT, "managers", "fault", "presets", "*.json")) +
                           glob.glob(os.path.join(ROOT, "install", "profiles", "*", "**", "*.json"), recursive=True)):
            walk(json.loads(read(path)), os.path.relpath(path, ROOT))
        self.assertGreaterEqual(seen, 1, "fault 기본 규칙에 system-monitor 지표 조건이 하나도 없다(board_hot)")

    def test_board_panel_reads_contract_metrics(self):
        c = self.contract()
        src = read(os.path.join(ROOT, "ui", "web", "panels", "board", "panel.js"))
        names = set(re.findall(r"(?<![.\w])m\.([a-z][a-z0-9_]*)\b(?!\s*\()", src)) | set(re.findall(r'^\s*\[[^\]\n]*?"([a-z][a-z0-9_]*_(?:pct|c|mb|mhz|gb|kbps|rpm|s))"', src, re.M))
        self.assertGreaterEqual(len(names), 8, sorted(names))
        self.assertEqual(sorted(n for n in names if c.metrics.find(n)[1] is None), [], "보드 패널이 계약에 없는 지표 이름을 읽는다")


class ObsoleteDataFiles(unittest.TestCase):
    """시작할 때 지우는 '더 이상 쓰지 않는 데이터 파일' 목록은 시작 셸과 개발 시작 셸 두 곳에 있다 — 같은 목록이어야 한다
    (한쪽만 고치면 개발 판과 제품 판의 데이터 폴더가 달라진다)"""

    def lists(self):
        out = {}
        for rel in ("workspace-start.sh", "dev/workspace-dev.sh"):
            m = re.search(r"^for f in ((?:(?:config|state|run)/\S+ ?)+); do\n\s+if \[\[ -e \"\$DATA/\$f\" \]\]; then rm -f", read(os.path.join(ROOT, rel)), re.M)
            self.assertIsNotNone(m, rel + ": 폐기 파일 정리 줄을 못 찾음")
            out[rel] = m.group(1).split()
        return out

    def test_both_start_shells_remove_the_same_files(self):
        got = self.lists()
        self.assertEqual(got["workspace-start.sh"], got["dev/workspace-dev.sh"])
        self.assertEqual(len(got["workspace-start.sh"]), 3)


class EngineAndRules(unittest.TestCase):
    """엔진과 규칙을 나눈다(아키텍처 기준 A9): 장비마다 다른 값(주소·포트)은 코드 상수가 아니라 설정·프리셋·프로필에.
    코드에 남은 것은 이유 적은 예외 장부(파일마다 줄 수, 줄기만)"""
    LEDGER = {
        "gateway/core/ui_rules.cpp": (1, "주소를 모를 때 보드 안(127.0.0.1) — 장비 값 아님"),
        "gateway/src/main.cpp": (4, "설정 키 기본값(WORKSPACE_REST_BIND·REST_PORT·MEDIA_AUTH_PORT·UI_REFRESH_MS 가 덮음)"),
        "gateway/src/server.cpp": (2, "영상 인증 소켓은 늘 보드 안(루프백)"),
        "gateway/src/server.hpp": (1, "기본값(시작 셸이 설정으로 덮음)"),
        "manager/core/schema.cpp": (2, "오류 글의 보기"),
        "workers/_template/lib/libvideo/src/pipeline.cpp": (1, "ffmpeg 인자(장비 값 아님)"),
    }
    PAT = re.compile(r'"[^"\n]*?(?:\b(?:\d{1,3}\.){3}\d{1,3}\b|[a-z}]:\d{3,5}\b)[^"\n]*"|"\d{4,5}"')

    def test_device_values_are_not_constants(self):
        got = {}
        for rel in DeadCode.platform_sources(self):
            if "/test/" in rel or os.path.basename(rel).startswith("test_"):
                continue
            n = sum(1 for l in read(os.path.join(ROOT, rel)).splitlines() if self.PAT.search(l.split("//", 1)[0]))
            if n:
                got[rel] = n
        self.assertEqual(got, {k: v[0] for k, v in self.LEDGER.items()}, "주소·포트 같은 장비 값을 코드에 — 설정으로 빼거나 이유와 함께 장부에")


class Dependencies(unittest.TestCase):
    """의존은 순환하지 않고 선언과 실제가 같다(아키텍처 기준 A5). 그래프 = 계약 io.json uses(명령을 보내는 쪽 → 그 역할을
    내는 쪽). 같은 형식끼리(틀 example → example, 인스턴스가 다름)는 뺀다. 코드의 host.uses("이름")는 선언한 uses 안에서만"""

    def components(self):
        out = {}
        for io in glob.glob(os.path.join(ROOT, "managers", "*", "io.json")) + glob.glob(os.path.join(ROOT, "workers", "*", "io.json")):
            out[os.path.relpath(os.path.dirname(io), ROOT)] = load_json(io)
        return out

    def test_command_graph_has_no_cycle(self):
        comps = self.components()
        providers = {}
        for c, d in comps.items():
            for role in d.get("provides", []):
                providers.setdefault(role, set()).add(c)
        edges = {c: set() for c in comps}
        for c, d in comps.items():
            for u in d.get("uses", {}).values():
                if u.get("commands") and u.get("from") not in (None, "*"):
                    edges[c] |= providers.get(u["from"], set()) - {c}
        state = {}

        def visit(n, path):
            if state.get(n) == 1:
                self.fail("의존 순환: " + " → ".join(path + [n]))
            if state.get(n) == 2:
                return
            state[n] = 1
            for m in sorted(edges[n]):
                visit(m, path + [n])
            state[n] = 2
        for n in sorted(edges):
            visit(n, [])
        self.assertIn("managers/mission", edges["managers/fault"])  # 그래프가 실제로 만들어졌는지(fault → mission)

    def test_code_uses_only_declared_inputs(self):
        bad = []
        for c, d in self.components().items():
            declared = set(d.get("uses", {}))
            for f in glob.glob(os.path.join(ROOT, c, "lib", "*", "src", "*.cpp")):
                if "/libworker/" in f:
                    continue
                for name in re.findall(r'uses\("([a-z_]+)"\)', read(f)):
                    if name not in declared:
                        bad.append("%s: uses(%s)" % (os.path.relpath(f, ROOT), name))
        self.assertEqual(bad, [], "계약에 선언하지 않은 입력을 코드가 쓴다(io.json uses)")


class PublicEntrances(unittest.TestCase):
    """모듈 밖은 공개 입구만(아키텍처 기준 A3): 다른 모듈의 내부(src/·상대 경로 ../)를 include 하지 않고, CMake include 경로도
    자기 폴더 안(include/·core/include/)만 연다 — 남의 헤더는 그 모듈 라이브러리를 링크해 공개 include 로 받는다"""

    def test_no_internal_includes(self):
        import subprocess
        rels = subprocess.run(["git", "-C", ROOT, "ls-files", "--cached", "--others", "--exclude-standard", "*.cpp", "*.hpp", "*.h"],
                              capture_output=True, text=True).stdout.split()
        bad = []
        for rel in rels:
            if "third_party/" in rel or not os.path.exists(os.path.join(ROOT, rel)):
                continue
            for n, line in enumerate(read(os.path.join(ROOT, rel)).splitlines(), 1):
                if re.match(r'\s*#include\s+"(?:\.\./|[^"]*/src/)', line):
                    bad.append("%s:%d" % (rel, n))
        self.assertEqual(bad, [], "다른 모듈 내부를 include 한다 — 공개 include/ 로")

    def test_cmake_include_dirs_stay_home(self):
        import subprocess
        rels = subprocess.run(["git", "-C", ROOT, "ls-files", "--cached", "--others", "--exclude-standard", "*CMakeLists.txt"],
                              capture_output=True, text=True).stdout.split()
        bad = []
        for rel in rels:
            s = read(os.path.join(ROOT, rel))
            for m in re.finditer(r"(?:target_)?include_directories\(([^)]*)\)", s):
                if re.search(r"\.\./|\$\{CMAKE_SOURCE_DIR\}/(?!lib/)|/src\b", m.group(1)):
                    bad.append("%s: %s" % (rel, " ".join(m.group(1).split())))
        self.assertEqual(bad, [], "CMake 가 다른 모듈 폴더나 src/ 를 include 경로로 연다")


class ThirdPartyCopies(unittest.TestCase):
    """바깥 라이브러리 사본도 원본 하나와 같다(아키텍처 기준 A7): 게이트웨이·Manager 의 nlohmann 은 libworker 틀의 것과 바이트까지"""

    def test_json_copies_match(self):
        orig = os.path.join(ROOT, "workers", "_template", "lib", "libworker", "third_party", "nlohmann")
        for copy in ("gateway/lib/third_party/nlohmann", "manager/lib/third_party/nlohmann"):
            d = os.path.join(ROOT, copy)
            self.assertEqual(files(d), files(orig), copy)
            for f in files(orig):
                with open(os.path.join(d, f), "rb") as a, open(os.path.join(orig, f), "rb") as b:
                    self.assertEqual(a.read(), b.read(), copy + "/" + f)


class PortSize(unittest.TestCase):
    """작은 단위를 좁은 입구로(아키텍처 기준 A14): 포트(순수 가상 인터페이스)의 연산 수 상한(래칫 — 줄면 낮춘다, 8 넘으면 나눈다).
    네트워크 경계는 docs/network-boundaries.md 목록에만"""
    CAPS = {
        "manager/core/ports.hpp": {"Clock": 2, "Spawner": 4, "Store": 1, "FileSystem": 5},
        "gateway/core/pipeline.hpp": {"Auth": 3, "Recorder": 1},
    }

    def test_ports_stay_narrow(self):
        got = {}
        for rel in self.CAPS:
            s = read(os.path.join(ROOT, rel))
            for m in re.finditer(r"^(?:struct|class) (\w+)\s*\{(.*?)^\};", s, re.M | re.S):
                n = len(re.findall(r"virtual [^;]*= 0;", m.group(2)))
                if n:
                    got.setdefault(rel, {})[m.group(1)] = n
        self.assertEqual(got, self.CAPS, "포트 연산 수가 바뀌었다 — 늘었으면 나누고, 줄었으면 상한을 낮춘다")
        self.assertTrue(all(n <= 8 for caps in self.CAPS.values() for n in caps.values()))
        doc = read(os.path.join(ROOT, "docs", "network-boundaries.md"))
        for name in ("Manager API", "워커 명령 소켓", "데이터 버스"):
            self.assertIn(name, doc)


class DeadCode(unittest.TestCase):
    """실린 코드는 쓰인다(아키텍처 기준 A13): 헤더에 선언한 공개 함수마다 시험 밖 부르는 자리를 센다. 선언·정의 말고 없으면
    이유 적은 장부에(줄기만). 보는 것: 한 줄 선언(`…;`)과 **헤더에 몸을 둔 함수**(`… { return x; }`), 인자 없는 판과 있는 판이
    같은 이름이면 따로 센다(`shutdown_begin()` 과 `shutdown_begin(int)`). 못 보는 것(이름으로 세는 한계): 다른 클래스에
    같은 이름이 쓰이는 흔한 이름(`path`·`size`·`peer` 등), 템플릿·여러 줄 선언 — 이것은 지도 도구가 본다
    (`python3 dev/map/ws_map.py graph --orphans`, 컴파일러가 본 부르기)"""
    TEST_ONLY = "시험이 안쪽 상태를 보는 입구(제품 코드는 안 부른다)"
    AUTHOR_API = "새 워커 작성자용 libworker·libframebus 공개 입구(이 저장소 워커는 안 쓴다)"
    LEDGER = {
        "call_module": "모듈 단위 시험의 공개 입구(워커 저장소의 시험이 부른다 — 바깥 워커 포함)",
        "hmac_sha256": "공개 벡터(RFC 4231)로 시험하는 원시 함수 — PBKDF2 는 같은 계산을 블록 안에서",
        "io_file_count": "워커 진단(--io 로 넣은 계약 파일 수) — 바깥 워커가 쓰는 libworker 공개 입구",
        "register_io_files": "CMake worker_io() 가 만든 코드가 부른다(생성 코드는 검사 밖)",
        "abandoned": TEST_ONLY, "current": TEST_ONLY, "dropped_subscribers": TEST_ONLY, "early_count": TEST_ONLY,
        "full_scans": TEST_ONLY, "has_early": TEST_ONLY, "in_flight": TEST_ONLY, "is_module": TEST_ONLY,
        "sent_via_entry": TEST_ONLY, "declared": TEST_ONLY, "fan_pwm_path": TEST_ONLY, "fan_rpm_path": TEST_ONLY,
        "counts": "쪼개 세기(count_chunk → counts_merge)와 견주는, 한 번에 세는 기준 판 — 시험이 둘의 답이 같은지 본다",
        "try_lock": "std::unique_lock·std::scoped_lock 이 요구하는 잠금 모양(표준 헤더 안에서 부른다)",
        "pending": AUTHOR_API, "queue_stats": AUTHOR_API, "reconnects": AUTHOR_API,
        "thread_stall_default": AUTHOR_API, "thread_stall_sec": AUTHOR_API, "workspace_build": AUTHOR_API,
        "abandon()": AUTHOR_API, "alias": AUTHOR_API, "command_socket": AUTHOR_API, "config_version": AUTHOR_API,
        "options": AUTHOR_API, "output": AUTHOR_API, "peer": AUTHOR_API, "priority_inherit": AUTHOR_API, "program": AUTHOR_API,
    }
    QUAL = r"(?:(?:virtual|static|inline|explicit|constexpr|const)[ \t]+)*"
    DECL = re.compile(r"^[ \t]{0,4}" + QUAL + r"(?!return\b|else\b|new\b|delete\b|throw\b|using\b|typedef\b|case\b)"
                      r"[A-Za-z_][\w:<>,]*(?:[ \t]*[\*&])?[ \t]+([a-z][a-z0-9_]*[a-z0-9])[ \t]*\(([^;{}\n]*)\)"
                      r"[ \t]*(?:const)?[ \t]*(?:noexcept)?[ \t]*(?:override)?[ \t]*(?:=[ \t]*0)?[ \t]*[;{]", re.M)

    def platform_sources(self):
        import subprocess
        rels = subprocess.run(["git", "-C", ROOT, "ls-files", "--cached", "--others", "--exclude-standard", "*.cpp", "*.hpp"],
                              capture_output=True, text=True).stdout.split()
        return [r for r in rels if "third_party/" not in r and not re.match(r"(managers/[a-z]+|monitor|workers/replay|gateway|manager)/lib/libworker/", r)
                and not template_copy(r)
                and os.path.exists(os.path.join(ROOT, r))]

    @classmethod
    def unused(cls, src):
        """src: {경로: 글}. 돌려주는 것: 시험 밖에서 선언·정의 말고 안 나오는 공개 함수 이름(인자 없는 판만 안 쓰이면 `이름()`)"""
        src = {r: re.sub(r"//[^\n]*", "", s) for r, s in src.items()}  # 주석 속 `이름()` 은 부르기가 아니다
        decl = {}
        for r, s in src.items():
            if r.endswith(".hpp") and "/test/" not in r:
                for m in cls.DECL.finditer(s):
                    decl.setdefault(m.group(1), []).append(not m.group(2).strip())
        import collections
        body = "\n".join(s for r, s in src.items() if "/test/" not in r and not os.path.basename(r).startswith("test_"))
        cpp = "\n".join(s for r, s in src.items() if r.endswith(".cpp") and "/test/" not in r and not os.path.basename(r).startswith("test_"))
        call = re.compile(r"\b([a-z][a-z0-9_]*[a-z0-9])\s*\((\s*\))?")
        calls = collections.Counter((m.group(1), bool(m.group(2))) for m in call.finditer(body))
        refs = collections.Counter(m.group(1) for m in re.finditer(r"[&:]([a-z][a-z0-9_]*[a-z0-9])\b(?!\s*\()", body))
        # 정의 자리(.cpp 만 — 헤더의 것은 DECL 이 셌다): 들여쓰지 않은 줄(이름공간 안 함수·`클래스::함수` 정의) 가운데 몸이 열리거나(`{`) `;` 가 없는 것
        defs = collections.Counter((m.group(1), bool(m.group(2))) for line in re.findall(r"^[A-Za-z_][^\n]*$", cpp, re.M)
                                   if "(" in line and ("{" in line or ";" not in line)
                                   for m in call.finditer(line.split("(")[0] + "(" + line.split("(", 1)[1][:3]))
        out = []
        for n, empties in decl.items():
            both = len(set(empties)) == 2
            for empty in sorted(set(empties)):
                kinds = (empty,) if both else (True, False)
                total = sum(calls[(n, k)] for k in kinds) + (0 if both else refs[n])
                sites = (empties.count(empty) if both else len(empties)) + sum(defs[(n, k)] for k in kinds)
                if total <= sites:
                    out.append(n + ("()" if both and empty else ""))
        return sorted(out)

    def test_public_functions_are_called(self):
        src = {r: read(os.path.join(ROOT, r)) for r in self.platform_sources()}
        self.assertEqual(self.unused(src), sorted(self.LEDGER), "부르는 곳 없는 공개 함수 — 지우거나 이유와 함께 장부에(장부에서 빠진 것은 장부를 줄인다)")

    def test_inline_bodies_and_overloads_are_seen(self):
        """정답 조각: 몸 붙은 접근자, 인자 없는 겹친 판, 쓰이는 것(안 잡아야 함)"""
        hpp = ("class A {\npublic:\n    int idle_s() const { return idle_; }\n    double stop(int order);\n    double stop();\n"
               "    int used() const { return 1; }\n    virtual void run() = 0;\n};\n")
        cpp = ("double A::stop(int order) { return order; }\ndouble A::stop() { return 0; }\n"
               "void f(A& a) { a.stop(3); a.used(); a.run(); }\n")
        self.assertEqual(self.unused({"x/a.hpp": hpp, "x/a.cpp": cpp}), ["idle_s", "stop()"])
        self.assertEqual(self.unused({"x/a.hpp": hpp, "x/a.cpp": cpp + "void g(A& a) { a.stop(); a.idle_s(); }\n"}), [])


class Secrets(unittest.TestCase):
    """저장소에 비밀값이 없다(아키텍처 기준 S3): 개인 키, 클라우드·깃허브·슬랙 키 모양, 코드에 박은 비밀번호·토큰 글자.
    자리 표시(@이름@, <이름>, ${…})는 비밀이 아니다"""
    PATTERNS = {
        "private key": r"-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----",
        "aws key": r"AKIA[0-9A-Z]{16}",
        "github token": r"gh[pousr]_[A-Za-z0-9]{36}",
        "slack token": r"xox[baprs]-[A-Za-z0-9-]{10,}",
        "hard-coded secret": r"(?i)\b(?:password|passwd|secret|api_key|token)\s*[:=]\s*['\"]([^'\"\s]{8,})['\"]",
    }

    def test_no_secrets_in_repo(self):
        import subprocess
        found = []
        for rel in subprocess.run(["git", "-C", ROOT, "ls-files", "--cached", "--others", "--exclude-standard"], capture_output=True, text=True).stdout.split():
            if rel.endswith((".png", ".jpg", ".gz", ".svg", ".ico")) or "/bin/" in rel or rel.startswith("install/mediamtx/"):
                continue
            path = os.path.join(ROOT, rel)
            if not os.path.isfile(path):
                continue
            text = read(path)
            for name, pat in self.PATTERNS.items():
                for m in re.finditer(pat, text):
                    value = m.group(1) if m.groups() else m.group(0)
                    if re.match(r"^(@\w+@|<[^>]+>|\$\{?\w+)", value):
                        continue
                    found.append("%s:%d %s" % (rel, text[:m.start()].count("\n") + 1, name))
        self.assertEqual(found, [], "비밀값처럼 보이는 글자 — 지우고(이미 올렸으면 바꾸고) 환경·파일로")


class RunUnits(unittest.TestCase):
    """설계서 4장 실행 단위 표(띄우는 쪽 = 시작 셸)와 시작 셸이 실제로 띄우는 것이 같다(아키텍처 기준 B11).
    시작 셸이 뒤로 띄우는 명령(`… &`)은 아래 표의 것뿐 — 새로 띄우면 설계서 표와 여기에 같이 적는다.
    장애 영향 표(아키텍처 기준 B1)는 실행 단위마다 수명·최대·소유자 칸이 차 있고 소유자가 표의 다른 실행 단위(또는 systemd)이며,
    소스에서 알 수 있는 실행 단위 — systemd 서비스 파일, 시작 셸이 띄우는 것, 매니저 폴더 — 를 빠짐없이 덮는다.
    덮는 곳: 표 ↔ 소스에서 읽히는 실행 단위까지. 띄운 뒤의 실제 프로세스 목록과 상한에서의 거절은 수락 시험·실기동 e2e 가 본다"""
    LAUNCHES = {  # 설계서 표 이름 → 시작 셸에서 그것을 띄우는 줄에 있는 글자
        "Manager": '"$MGR_BIN" --data "$DATA"',  # cgroup 칸에 넣고 exec 하는 하위 셸 `( … ) &` 안
        "게이트웨이(REST)": '--init-groups "$GW_BIN" &',
        "nginx": "\"$NGINX_BIN\" -p",
        "tegrastats 수집기": "workspace-tegrastats-collect",
    }
    TIMER = "sleep $(( next > SECONDS"  # 다시 띄울 때까지 깨우는 타이머(프로그램 아님)
    SUBSHELL = ") &"                     # Manager 를 cgroup 칸에 넣고 exec 하는 하위 셸의 끝

    def test_table_matches_start_shell(self):
        design = read(os.path.join(ROOT, "design.md"))
        rows = re.findall(r"^\| ([^|]+?) \| [^|]+ \| [^|]+ \| [^|]+ \| 시작 셸 \|$", design, re.M)
        self.assertEqual(sorted(r.strip() for r in rows), sorted(self.LAUNCHES), "설계서 4장 표(띄우는 쪽 시작 셸)")
        shell = read(os.path.join(ROOT, "workspace-start.sh"))
        for name, marker in self.LAUNCHES.items():
            with self.subTest(unit=name):
                self.assertIn(marker, shell)
        bg = [l.strip() for l in shell.splitlines()
              if re.search(r"[^&]&\s*(#.*)?$", l) and not l.lstrip().startswith("#")]
        unknown = [l for l in bg if self.TIMER not in l and l != self.SUBSHELL and not any(m in l for m in self.LAUNCHES.values())]
        self.assertEqual(shell.count("\n" + self.SUBSHELL + "\n"), 1, "하위 셸로 띄우는 것은 Manager 하나")
        self.assertEqual(unknown, [], "시작 셸이 표에 없는 것을 뒤로 띄운다")

    # 실행 단위 표(기준 B1)에서 systemd 가 소유자인 행 ↔ 저장소의 서비스 파일
    SERVICES = {"workspace.service": "시작 셸", "workspace-mediamtx.service": "MediaMTX"}

    @staticmethod
    def unit_rows(design):
        """설계서 4장 장애 영향 표 → {실행 단위: (수명, 최대, 소유자)}"""
        m = re.search(r"^\| 실행 단위 \| 수명 \| 최대 \| 소유자[^\n]*\n\|[-|]+\|\n((?:\|[^\n]*\n)+)", design, re.M)
        rows = {}
        for line in (m.group(1).splitlines() if m else []):
            c = [x.strip() for x in line.strip().strip("|").split("|")]
            rows[c[0]] = tuple(c[1:4])
        return rows

    @staticmethod
    def head(cell):
        return re.split(r"[(]", cell)[0].strip()

    @classmethod
    def table_gaps(cls, rows, managers, services, launched):
        """rows: unit_rows 결과. managers: 매니저 폴더 이름, services: {서비스 파일: 표 이름}, launched: 시작 셸이 띄우는 이름.
        돌려주는 것: 표가 덮지 못한 것·빈 칸·없는 소유자"""
        bad = []
        heads = {cls.head(n): n for n in rows}
        for name, cells in rows.items():
            for label, v in zip(("수명", "최대", "소유자"), cells):
                if v in ("", "—", "-"):
                    bad.append("%s: %s 칸이 비었다" % (name, label))
            owner = cls.head(cells[2])
            if owner != "systemd" and not any(owner.startswith(h) for h in heads if h != cls.head(name)):
                bad.append("%s: 소유자 '%s' 가 표의 실행 단위가 아니다" % (name, owner))
        by_systemd = sorted(cls.head(n) for n, c in rows.items() if cls.head(c[2]) == "systemd")
        if by_systemd != sorted(services.values()):
            bad.append("systemd 가 띄우는 행 %s ≠ 서비스 파일 %s" % (by_systemd, sorted(services.values())))
        by_shell = sorted(cls.head(n) for n, c in rows.items() if cls.head(c[2]) == "시작 셸")
        if by_shell != sorted(cls.head(n) for n in launched):
            bad.append("시작 셸이 띄우는 행 %s ≠ 시작 셸 표 %s" % (by_shell, sorted(cls.head(n) for n in launched)))
        listed = [m for n in rows for m in re.findall(r"^매니저 (\d+)개\(([^)]*)\)$", n)]
        if len(listed) != 1 or sorted(listed[0][1].split("·")) != sorted(managers) or int(listed[0][0]) != len(managers):
            bad.append("매니저 행 %s ≠ managers/ 폴더 %s" % (listed, sorted(managers)))
        return bad

    def test_fault_table_covers_the_known_units(self):
        rows = self.unit_rows(read(os.path.join(ROOT, "design.md")))
        self.assertGreater(len(rows), 8, "설계서 4장 장애 영향 표를 못 읽었다")
        services = sorted(os.path.basename(p) for p in glob.glob(os.path.join(ROOT, "install", "systemd", "*.service")))
        self.assertEqual(services, sorted(self.SERVICES), "서비스 파일이 늘거나 줄었다 — 실행 단위 표와 SERVICES 에")
        managers = [os.path.basename(d).replace("-manager", "") for d in PLATFORM_WORKERS if "/managers/" in d]
        self.assertEqual(self.table_gaps(rows, managers, self.SERVICES, self.LAUNCHES), [], "실행 단위 표(design.md 4장)")

    def test_the_rule_sees_a_missing_unit(self):
        ok = {"시작 셸": ("상시", "1", "systemd(서비스)"), "Manager": ("상시", "1", "시작 셸"),
              "매니저 2개(config·fault)": ("상시", "각 1", "Manager(기본 탑재)"), "워커 자식(ffmpeg)": ("필요할 때", "워커가 정함", "워커 호스트"),
              "워커": ("상시", "보드 자원", "Manager")}
        args = (["config", "fault"], {"a.service": "시작 셸"}, ["Manager"])
        self.assertEqual(self.table_gaps(ok, *args), [])
        self.assertEqual(len(self.table_gaps(ok, ["config", "fault", "mission"], *args[1:])), 1)        # 새 매니저가 표에 없다
        self.assertEqual(len(self.table_gaps(ok, args[0], {"a.service": "시작 셸", "b.service": "MediaMTX"}, args[2])), 1)  # 새 서비스
        self.assertEqual(len(self.table_gaps(ok, args[0], args[1], ["Manager", "nginx"])), 1)            # 시작 셸이 더 띄운다
        self.assertEqual(len(self.table_gaps(dict(ok, 수집기=("상시", "—", "크론")), *args)), 2)          # 빈 칸 + 없는 소유자


def product_files(*suffixes):
    """제품 소스(시험·서드파티·측정 도구·틀 밖 사본 라이브러리 뺌) → 저장소 기준 경로"""
    import subprocess
    out = []
    for rel in subprocess.run(["git", "-C", ROOT, "ls-files", "--cached", "--others", "--exclude-standard"],
                              capture_output=True, text=True).stdout.split("\n"):
        b = os.path.basename(rel)
        if not rel.endswith(suffixes) or "third_party/" in rel or "/test/" in rel or b.startswith("test_") or rel.startswith(("dev/", "rest/")) \
                or re.match(r"(managers/[a-z]+|monitor|workers/(?!_template/)[a-z_]+|gateway|manager)/lib/lib(worker|video|framebus)/", rel) \
                or not os.path.isfile(os.path.join(ROOT, rel)):
            continue
        out.append(rel)
    return out


class CommandGate(unittest.TestCase):
    """장치 명령의 관문은 mission 하나(아키텍처 기준 A20): 플랫폼 코드(게이트웨이·Manager·매니저·모니터)에서 워커 명령 소켓에 보내는
    자리는 아래 장부의 것뿐이고, 매니저 계약(io.json `uses`)이 명령을 쓰는 상대는 mission 뿐이다 — 새 매니저가 워커에 바로 명령하면
    판정·우선순위·임대를 비켜 간다. 덮는 곳: 명령이라는 관심사 하나에서 '관문 밖에서 명령 소켓에 보내는 자리 0'을 소스에서 세는
    것까지. 장부의 자리가 실제로 관문을 거치는지와 재시도·실패 길에서의 판정은 수락 시험(`test_role_matrix`·`guard_table`)이,
    워커끼리는 `command_guard` 가 본다. 권한·바깥 호출 관문은 저마다의 검사가 있고, 실행 기록으로 세는 것은 하지 않는다"""
    SENDERS = {  # 파일 → (보내는 자리 수, 이유)
        "managers/mission/lib/mission/src/module.cpp": (2, "관문 자신 — 판정한 명령을 대상 워커에(역할 길·대상 길)"),
        "managers/fault/lib/fault/src/module.cpp": (1, "비상 대응을 mission 입구로(계약 uses.mission, 아래 시험)"),
        "gateway/src/server.cpp": (2, "읽기가 아닌 명령은 mission 입구로, 읽기(`read`)만 워커에 바로"),
        "gateway/src/sys.cpp": (1, "게이트웨이 보내기 함수 worker_command 의 정의"),
        "gateway/src/sys.hpp": (1, "그 선언"),
    }
    SEND = re.compile(r"\bCommandClient>?\s*\(|\bsend_command\s*\(|\bworker_command\s*\(")

    @classmethod
    def sends(cls, text):
        return sum(len(cls.SEND.findall(l.split("//", 1)[0])) for l in text.split("\n"))

    @staticmethod
    def direct_commands(io, gate="mission"):
        """계약의 `uses` 가운데 명령을 쓰는데 상대가 관문이 아닌 입력 이름"""
        return sorted(k for k, u in (io.get("uses") or {}).items() if u.get("commands") and u.get("from") != gate)

    def test_command_senders_are_ledgered(self):
        got = {}
        for rel in product_files(".cpp", ".hpp"):
            if rel.startswith(("gateway/", "manager/", "managers/", "monitor/")):
                n = self.sends(read(os.path.join(ROOT, rel)))
                if n:
                    got[rel] = n
        self.assertEqual(got, {k: v[0] for k, v in self.SENDERS.items()},
                         "플랫폼 코드가 워커 명령 소켓에 새로 보낸다 — mission 을 거치게 하거나, 거치는 길이면 이유와 함께 장부에")

    def test_managers_command_only_through_mission(self):
        bad = []
        for top in PLATFORM_WORKERS:
            path = os.path.join(top, "io.json")
            if os.path.exists(path):
                bad += ["%s: uses.%s" % (os.path.relpath(path, ROOT), k) for k in self.direct_commands(load_json(path))]
        self.assertEqual(bad, [], "매니저·모니터가 mission 이 아닌 곳에 명령을 쓴다고 선언했다")

    def test_the_rule_sees_a_direct_sender(self):
        self.assertEqual(self.sends("auto c = std::make_unique<worker::CommandClient>(host.watch(), \"cam1\", o);"), 1)
        self.assertEqual(self.sends("const Json r = worker::send_command(path, \"gimbal.move\", args);"), 1)
        self.assertEqual(self.sends("std::unique_ptr<worker::CommandClient> mission_;  // CommandClient(…) 는 start 에서"), 0)
        self.assertEqual(self.direct_commands({"uses": {"cam": {"from": "camera", "commands": ["camera.zoom"]},
                                                        "m": {"from": "mission", "commands": ["mission.send"]},
                                                        "s": {"from": "system", "topics": ["system"]}}}), ["cam"])


class ChannelPromises(unittest.TestCase):
    """통로마다 전달 보장·순서가 적혀 있다(아키텍처 기준 B9): 제품 코드가 만드는 Unix 소켓 종류마다 docs/managers.md 「통로마다 약속」
    표에 행이 있고(코드에 새 소켓이 생기면 실패, 장부의 종류가 코드에서 없어져도 실패), 행마다 보장·순서 칸이 차 있으며, 같은 문서
    3장 흐름 표의 통로 칸이 약속 표의 행으로 읽힌다. 덮는 곳: 통로 목록 ↔ 약속 표까지. 적힌 약속을 코드가 지키는지
    (같은 요청 한 번·최신 우선·버전 겹침)는 저마다의 시험(`host_request_once`·`queue_drop_oldest`·`test_if_version_conflict`)이 본다"""
    KINDS = {  # 소켓 종류(코드) → 약속 표의 행
        "cmd": ["워커 명령 소켓"],
        "stream": ["워커 스트림 소켓", "게이트웨이 스트림 허브"],
        "manager": ["Manager API", "Manager 구독"],
        "notify": ["heartbeat 소켓"],
    }
    ELSEWHERE = {  # 이 표가 아닌 곳이 약속을 적는 종류(이유)
        "frames": "프레임 버스 — 표 아래 줄이 libframebus 설명으로 넘긴다(Latest·InOrder, 아래에서 그 설명이 있는지 본다)",
        "gateway": "nginx → 게이트웨이 HTTP 받는 소켓 — 요청·응답 약속은 docs/gateway.md, 프로세스끼리의 통로 표 밖",
    }
    FLOW = (("Manager API 구독", "Manager 구독"), ("Manager API", "Manager API"), ("명령 소켓", "워커 명령 소켓"), ("스트림 소켓", "워커 스트림 소켓"))

    @staticmethod
    def socket_kinds(text):
        code = "\n".join(l for l in text.split("\n") if not l.lstrip().startswith(("//", "#")))
        kinds = set(re.findall(r'["/]([a-z]+)(?:-[a-z]+)?\.sock\b', code))
        kinds |= set(re.findall(r'\bdefault_socket\([^,()]+,\s*"(\w+)"\)', code))
        kinds |= set(re.findall(r'\bsocket_path\([^()]*"(\w+)",\s*\w+\)', code))
        if "default_command_socket(" in code:
            kinds.add("cmd")
        if "default_stream_socket(" in code:
            kinds.add("stream")
        return kinds

    @staticmethod
    def promise_rows(doc):
        """약속 표 → {통로: (보장, 순서)}"""
        m = re.search(r"^\| 통로 \| 모양 \| 보장 \| 순서 \|[^\n]*\n\|[-|]+\|\n((?:\|[^\n]*\n)+)", doc, re.M)
        rows = {}
        for line in (m.group(1).splitlines() if m else []):
            c = [x.strip() for x in line.strip().strip("|").split("|")]
            rows[c[0]] = (c[2], c[3])
        return rows

    @classmethod
    def gaps(cls, kinds, rows, flow_cells):
        bad = sorted("소켓 종류 %s: 약속 표에 짝이 없다" % k for k in kinds - set(cls.KINDS) - set(cls.ELSEWHERE))
        bad += sorted("장부의 종류 %s: 코드에 없다" % k for k in (set(cls.KINDS) | set(cls.ELSEWHERE)) - kinds)
        named = {r for rs in cls.KINDS.values() for r in rs}
        bad += sorted("행 '%s': 표에 없다" % r for r in named - set(rows))
        bad += sorted("행 '%s': 어느 소켓 종류의 것인지 장부에 없다" % r for r in set(rows) - named)
        bad += sorted("행 '%s': 보장·순서 칸이 비었다" % r for r, cells in rows.items() if any(v in ("", "—", "-") for v in cells))
        for cell in flow_cells:
            if next((row for key, row in cls.FLOW if key in cell), None) not in rows:
                bad.append("흐름 표의 통로 '%s': 약속 표의 행으로 읽히지 않는다" % cell)
        return bad

    def test_every_socket_kind_has_a_promise_row(self):
        kinds = set()
        for rel in product_files(".cpp", ".hpp", ".py", ".sh"):
            kinds |= self.socket_kinds(read(os.path.join(ROOT, rel)))
        doc = read(os.path.join(ROOT, "docs", "managers.md"))
        flow = re.search(r"^\| # \| 출발 → 도착 \| 무엇 \| 통로 \|\n\|[-|]+\|\n((?:\|[^\n]*\n)+)", doc, re.M)
        cells = [l.strip().strip("|").split("|")[3].strip() for l in flow.group(1).splitlines()]
        self.assertGreater(len(cells), 5)
        self.assertEqual(self.gaps(kinds, self.promise_rows(doc), cells), [], "통로 ↔ 약속 표(docs/managers.md 3장)")
        self.assertIn("workers/_template/lib/libframebus", doc)
        bus = read(os.path.join(TEMPLATE, "lib", "libframebus", "README.md"))
        self.assertTrue("Mode::Latest" in bus and "Mode::InOrder" in bus, "프레임 버스 설명에 전달 방식(최신만·순서대로)이 없다")

    def test_the_rule_sees_a_new_socket(self):
        self.assertEqual(self.socket_kinds('const std::string p = run_dir + "/alarm.sock";  // 새 통로'), {"alarm"})
        self.assertEqual(self.socket_kinds('socks.emplace_back(cfg_.run_dir + "/manager-" + n + ".sock", n);\nGW_SOCK="$DATA/run/gateway.sock"'), {"gateway"})
        self.assertEqual(self.socket_kinds('// <id>.stream.sock\nself.sock.close()\nauto p = default_socket(id, "frames");'), {"frames"})
        rows = {r: ("많아야 한 번", "보낸 순서") for rs in self.KINDS.values() for r in rs}
        kinds = set(self.KINDS) | set(self.ELSEWHERE)
        self.assertEqual(self.gaps(kinds, rows, ["mission 명령 소켓(보낸 곳 그대로)", "Manager API 구독(읽기)"]), [])
        self.assertEqual(len(self.gaps(kinds | {"alarm"}, rows, [])), 1)
        self.assertEqual(len(self.gaps(kinds, dict(rows, **{"heartbeat 소켓": ("많아야 한 번", "—")}), [])), 1)
        self.assertEqual(len(self.gaps(kinds, {k: v for k, v in rows.items() if k != "Manager 구독"}, ["Manager API 구독(읽기)"])), 2)
        self.assertEqual(len(self.gaps(kinds, rows, ["공유 메모리"])), 1)


class HostEntry(unittest.TestCase):
    """공통 기반이 운영 기본을 준다 — 산출물이 몰래 빼지 못한다(아키텍처 기준 O6): 워커·매니저·모니터 실행 파일의 `main` 은 libworker
    호스트를 만들어 `host.run(argc, argv)` 로 도는 것뿐이다(워치독·스레드 감시·안전 상태·로그 예산·종료 절차가 호스트 안에 있다).
    호스트 없이 뜨는 `main` 은 이유와 함께 장부. 덮는 곳: 모든 산출물이 호스트로 뜬다까지 — 호스트가 주는 기본 하나하나가 도는지는
    libworker 시험이, 사본이 틀과 같은지는 LibCopies 가 본다. 도구(tools/)와 Python 워커(지금 없음, 도우미만)는 보지 않는다"""
    OWN_MAIN = {
        "manager/src/main.cpp": "감독자 자신 — 호스트가 기대는 쪽. 멈추면 systemd 워치독(SystemdWatchdog)",
        "gateway/src/main.cpp": "HTTP 서버 — libworker 를 쓰지 않는 플랫폼 실행 파일. 죽으면 시작 셸이 다시 띄우고 스레드는 WaitsAndThreads 장부",
    }

    @staticmethod
    def runs_on_host(text):
        m = re.search(r"\bworker::Host\s+(\w+)\s*\(", text)
        return bool(m and re.search(r"\b%s\.run\(\s*argc\s*,\s*argv\s*\)\s*;" % m.group(1), text))

    def test_every_main_runs_on_the_host(self):
        own, bad = set(), []
        for rel in product_files(".cpp"):
            text = read(os.path.join(ROOT, rel))
            if "/tools/" in rel or "/lib/lib" in rel or not re.search(r"^int main\s*\(", text, re.M):
                continue
            if rel in self.OWN_MAIN:
                own.add(rel)
            elif not self.runs_on_host(text):
                bad.append(rel)
        self.assertEqual(bad, [], "호스트 없이 뜨는 main — worker::Host 로 띄우거나 이유와 함께 장부에")
        self.assertEqual(sorted(own), sorted(self.OWN_MAIN), "장부의 main 이 없어졌다")
        for rel in self.OWN_MAIN:
            self.assertFalse(self.runs_on_host(read(os.path.join(ROOT, rel))), rel + ": 이제 호스트로 뜬다 — 장부에서 뺀다")

    def test_the_rule_sees_a_main_without_the_host(self):
        self.assertTrue(self.runs_on_host('int main(int argc, char** argv) {\n    worker::Host host("x");\n    host.add<x::Module>();\n    return host.run(argc, argv);\n}'))
        self.assertFalse(self.runs_on_host("int main(int argc, char** argv) {\n    x::Module m;\n    while (m.step()) {}\n    return 0;\n}"))
        self.assertFalse(self.runs_on_host('int main(int argc, char** argv) {\n    worker::Host host("x");\n    return my_loop(host);\n}'))


class AlertDocs(unittest.TestCase):
    """경보마다 문서가 있다(아키텍처 기준 O9, 이 저장소의 줄인 모양은 docs/operations.md): fault 기본 프리셋의 규칙마다
    docs/device-safety.md 3장에 행이 있고, 그 행의 심각도와 조건의 수(임계값·`for_s`)가 프리셋과 같다. 프리셋에 없는 행은 `(내장)`
    표시가 있어야 한다. 덮는 곳: 경보 규칙 ↔ 문서 행(조건·심각도·운용 범위)까지. 규칙이 실제로 올라오는지는 fault 코어 시험
    (`test_metric_event_system`)이 보고, 목표 파일·목표 소진 경보는 두지 않는다(이유는 operations.md 표)"""

    @staticmethod
    def numbers(v):
        if isinstance(v, bool):
            return []
        if isinstance(v, (int, float)):
            return ["%g" % v]
        if isinstance(v, dict):
            return [n for x in v.values() for n in AlertDocs.numbers(x)]
        if isinstance(v, list):
            return [n for x in v for n in AlertDocs.numbers(x)]
        return []

    @classmethod
    def gaps(cls, rules, doc):
        m = re.search(r"^\| 규칙 \| 조건 \| 심각도 \| 운용 범위 \|\n\|[-|]+\|\n((?:\|[^\n]*\n?)+)", doc, re.M)
        rows = {}
        for line in (m.group(1).splitlines() if m else []):
            c = [x.strip() for x in line.strip().strip("|").split("|")]
            rows[c[0]] = c[1:4]
        bad = []
        for r in rules:
            row = rows.get("`%s`" % r["id"])
            if row is None:
                bad.append("%s: 문서에 행이 없다" % r["id"])
                continue
            if row[1] != r.get("severity"):
                bad.append("%s: 심각도 %s ≠ 문서 %s" % (r["id"], r.get("severity"), row[1]))
            for n in cls.numbers(r.get("when")) + cls.numbers(r.get("for_s")):
                if not re.search(r"(?<![\d.])%s(?![\d.])" % re.escape(n), row[0]):
                    bad.append("%s: 조건의 수 %s 가 문서 행에 없다" % (r["id"], n))
            if row[2] in ("", "—", "-"):
                bad.append("%s: 운용 범위 칸이 비었다" % r["id"])
        ids = {"`%s`" % r["id"] for r in rules}
        bad += sorted("%s: 프리셋에 없는 행((내장) 표시도 없다)" % n for n in rows if n not in ids and not n.endswith("(내장)"))
        return bad

    def test_default_rules_have_doc_rows(self):
        rules = load_json(os.path.join(ROOT, "managers", "fault", "presets", "default.json"))["config"]["fault"]["rules"]
        self.assertGreater(len(rules), 0)
        self.assertEqual(self.gaps(rules, read(os.path.join(ROOT, "docs", "device-safety.md"))), [],
                         "fault 기본 규칙 ↔ docs/device-safety.md 3장")

    def test_the_rule_sees_a_drifted_row(self):
        doc = ("| 규칙 | 조건 | 심각도 | 운용 범위 |\n|---|---|---|---|\n| `hot` | `temp_max_c` > 85 ℃ 10 s | warning | 85 ℃ 아래 |\n"
               "| `lost`(내장) | 3 s 끊김 | warning | 1 s 마다 |\n")
        hot = {"id": "hot", "when": {"metric": {"name": "temp_max_c", "above": 85}}, "for_s": 10, "severity": "warning"}
        self.assertEqual(self.gaps([hot], doc), [])
        self.assertEqual(len(self.gaps([dict(hot, for_s=30)], doc)), 1)
        self.assertEqual(len(self.gaps([dict(hot, severity="error")], doc)), 1)
        self.assertEqual(len(self.gaps([hot, {"id": "new", "when": {}, "severity": "error"}], doc)), 1)
        self.assertEqual(len(self.gaps([], doc)), 1)


class AdminCommands(unittest.TestCase):
    """일회성 관리 작업은 같은 판의 산출물에 든 명령으로 한다(아키텍처 기준 O14): docs/operations.md 「관리 명령」 표와 설치 스크립트의
    동작 옵션(`install.sh --status` 등), 게이트웨이의 `user`·`token` 하위 명령이 양쪽으로 같고, 설치 스크립트는 제품 묶음에 실린다
    (dev/build_product.py). 덮는 곳: 관리 명령 목록 ↔ 코드, 묶음에 실림까지. 명령이 실제로 도는지는 실기동 e2e(백업·복원·되돌림·계정 삭제)"""

    @staticmethod
    def in_code(install_sh, users_cli):
        got = {"install.sh " + o for o in re.findall(r"^\s*(--[a-z-]+)\)\s*ACTION=\w+", install_sh, re.M)}
        got |= {"gateway %s %s" % p for p in re.findall(r'what == "(\w+)" && sub == "(\w+)"', users_cli)}
        return got

    @staticmethod
    def in_doc(doc):
        m = re.search(r"^## 관리 명령[^\n]*\n(.*?)(?=^## |\Z)", doc, re.M | re.S)
        cells = re.findall(r"^\| ([^|\n]*) \|", m.group(1), re.M) if m else []
        return {"%s %s" % (m2.group(1), m2.group(2).strip()) for c in cells
                for m2 in re.finditer(r"`(install\.sh|gateway)((?: (?:--)?[a-z]+)+)", c)}

    def test_table_matches_the_commands(self):
        code = self.in_code(read(os.path.join(ROOT, "install", "product", "install.sh")), read(os.path.join(ROOT, "gateway", "src", "users_cli.cpp")))
        self.assertGreater(len(code), 8, "관리 명령을 코드에서 못 읽었다")
        self.assertEqual(sorted(self.in_doc(read(os.path.join(ROOT, "docs", "operations.md")))), sorted(code),
                         "관리 명령 표(docs/operations.md) ≠ install.sh 옵션·gateway 하위 명령")
        self.assertIn('cp("install/product/install.sh", "install.sh")', read(os.path.join(ROOT, "dev", "build_product.py")),
                      "설치 스크립트가 제품 묶음에 실리지 않는다")

    def test_the_rule_sees_an_unlisted_command(self):
        sh = "    --status) ACTION=status ;;\n    --prefix) PREFIX=\"$2\"; shift ;;\n    --wipe) ACTION=wipe ;;\n"
        cli = 'if (what == "user" && sub == "add" && argc == 5) {'
        doc = "## 관리 명령 (O14)\n\n| 명령 | 하는 일 |\n|---|---|\n| `install.sh --status` | 판 |\n| `gateway user add <이름> <역할>` | 계정 |\n\n## 다음\n| `install.sh --wipe` | x |\n"
        self.assertEqual(self.in_code(sh, cli), {"install.sh --status", "install.sh --wipe", "gateway user add"})
        self.assertEqual(self.in_doc(doc), {"install.sh --status", "gateway user add"})


class DesignChecklist(unittest.TestCase):
    """설계 점검 목록이 있다(아키텍처 기준 Q5): design.md 「설계 점검 목록」 표가 기준이 든 아홉 갈래(지연·동시성·우선순위·예외·자원·
    재시작·바깥 영향·데이터·보안)를 다 묻는다 — 갈래마다 행이 있고 그 행이 질문이다. 덮는 곳: 목록이 있고 갈래가 빠지지 않는 것까지.
    워커 설계가 이 목록을 실제로 거쳤는지는 보지 않는다(권장 항목, 강제가 아니다)"""
    TOPICS = ("지연", "동시성", "우선순위", "예외", "자원", "재시작", "바깥 영향", "데이터", "보안")

    @classmethod
    def missing(cls, design):
        m = re.search(r"설계 점검 목록[^\n]*\n\n\| 위험 \| 돌아볼 질문 \|\n\|[-|]+\|\n((?:\|[^\n]*\n?)+)", design)
        rows = dict(re.findall(r"^\| ([^|]+?) \| ([^|]+?) \|$", m.group(1), re.M)) if m else {}
        return [t for t in cls.TOPICS if not any(t in name and "?" in q for name, q in rows.items())]

    def test_checklist_asks_every_topic(self):
        self.assertEqual(self.missing(read(os.path.join(ROOT, "design.md"))), [], "설계 점검 목록(design.md)에 빠진 갈래")

    def test_the_rule_sees_a_missing_topic(self):
        head = "**설계 점검 목록 (권장)**: 질문.\n\n| 위험 | 돌아볼 질문 |\n|---|---|\n"
        rows = "".join("| %s | 괜찮은가? |\n" % t for t in self.TOPICS)
        self.assertEqual(self.missing(head + rows), [])
        self.assertEqual(self.missing(head + rows.replace("| 보안 | 괜찮은가? |\n", "")), ["보안"])
        self.assertEqual(self.missing(head + rows.replace("| 데이터 | 괜찮은가? |", "| 데이터 | 나중에 적는다 |")), ["데이터"])
        self.assertEqual(self.missing("목록 없음"), list(self.TOPICS))


class DocsSayNow(unittest.TestCase):
    """문서는 지금 상태를 말하고 결정은 따로 남긴다(아키텍처 기준 Q6): 설계 글에 날짜를 적지 않는다 — "언제 구현·언제 바꿈"이 섞이면
    무엇이 지금 참인지 읽을 수 없다. 날짜가 있어도 되는 곳은 결정을 따로 남기는 자리(docs/decisions.md, 설계 글의 「함께 정한 것」·
    「함께 정할 것」 절), 결과·검토 기록 파일, 시각 예시(`…T10:00:00`), 날짜가 든 파일 이름, 그리고 이유와 함께 장부에 올린 실측 줄.
    덮는 곳: 날짜 표기까지 — 날짜 없이 쓴 이력("전에는 …")은 못 본다. 문서의 판 번호가 지금 판인지는 DocVersions"""
    RECORDS = {  # 통째로 기록인 파일(이유)
        "docs/decisions.md": "결정 기록 — 왜 그렇게 했는지를 따로 남기는 곳",
        "docs/fault-matrix.md": "장애 행렬 결과 장부 — 언제 어디서 돌렸는지가 내용",
    }
    RECORD_PREFIXES = ("docs/review-", "docs/audit/")  # 검토·감사 기록(그날의 상태를 적는 글)
    MEASURED = {  # 설계 글 안의 실측 줄: 파일 → (줄 수, 이유)
        "docs/local-ui-media.md": (1, "보드 실측 기록 — 언제 어느 보드에서 확인했는지가 값의 일부"),
        "docs/map-tiles.md": (2, "PC·보드 실측 기록(받기 시간·응답)"),
        "managers/record/retention.md": (1, "보존 설계의 근거가 된 보드 실측(하루 기록량)"),
        "docs/supply-chain.md": (1, "취약점 경보 대조 시점 — 대조는 그날 기준으로만 참"),
    }
    DATE = re.compile(r"(?<!\d)20\d\d-\d\d-\d\d(?!\d)")
    FINE = re.compile(r"20\d\d-\d\d-\d\dT\d|[\w./-]*20\d\d-\d\d-\d\d[\w-]*\.(?:md|json|log|tar\.gz|jsonl)\b")
    DECIDED = re.compile(r"^(#+) .*함께 정[한할] 것")

    @classmethod
    def dated_lines(cls, text):
        out, skip = [], 0
        for n, line in enumerate(text.split("\n"), 1):
            h = re.match(r"^(#+) ", line)
            if h:
                d = cls.DECIDED.match(line)
                if d:
                    skip = len(d.group(1))
                elif skip and len(h.group(1)) <= skip:
                    skip = 0
            if not skip and cls.DATE.search(cls.FINE.sub("", line)):
                out.append(n)
        return out

    def test_design_docs_carry_no_dates(self):
        import subprocess
        got = {}
        for rel in subprocess.run(["git", "-C", ROOT, "ls-files", "--cached", "--others", "--exclude-standard", "*.md"],
                                  capture_output=True, text=True).stdout.split("\n"):
            if not rel or "third_party/" in rel or rel in self.RECORDS or rel.startswith(self.RECORD_PREFIXES) \
                    or not os.path.isfile(os.path.join(ROOT, rel)) or template_copy(rel):
                continue
            n = len(self.dated_lines(read(os.path.join(ROOT, rel))))
            if n:
                got[rel] = n
        self.assertEqual(got, {k: v[0] for k, v in self.MEASURED.items()},
                         "설계 글에 날짜 — 지금 상태만 적고, 결정이면 「함께 정한 것」·docs/decisions.md 로, 실측 기록이면 이유와 함께 장부에")
        for rel in self.RECORDS:
            self.assertTrue(os.path.isfile(os.path.join(ROOT, rel)), rel + ": 장부의 기록 파일이 없다")

    def test_the_rule_sees_a_dated_status(self):
        day = "2026-" + "11-25"
        self.assertEqual(self.dated_lines("| 상태 | 구현(%s). 9장은 초안 |" % day), [1])
        self.assertEqual(self.dated_lines("| 4 | 개발 모드 | → %s 바꿈: 잡아 둔다 |" % day), [1])
        self.assertEqual(self.dated_lines('{"t": "%sT10:00:00.123+09:00"}\n한계 4(`docs/review-%s.md` 6장)' % (day, day)), [])
        self.assertEqual(self.dated_lines("## 8. 함께 정한 것 (%s)\n\n| 4 | %s 바꿈 |\n\n### 8.1 더\n%s\n\n## 9. 시험\n%s 에 돌림" % ((day,) * 4)), [9])



class PythonDeadCode(unittest.TestCase):
    """실린 코드는 쓰인다(아키텍처 기준 A13, Python): 우리 Python 파일(third_party·dev/map 밖)의 함수·메서드마다 정의 밖에서 그 이름을
    쓰는 자리를 센다 — 이름(`f`)·속성(`x.f`)·이름과 똑같은 문자열(`getattr(x, "f")`)·셸과 CI 글의 `모듈.f(`. 자기 몸 안에서만
    부르는 것(되부르기)은 세지 않는다. 제품·도구 파일의 함수는 시험 밖에서 쓰여야 하고, 시험만 부르면 TEST_ONLY 장부에,
    워커 작성자용 도우미(AUTHOR_DOCS)의 공개 이름은 그 문서나 도우미 맨 위 설명에 부르는 꼴(`f(`)이나 `f` 로 적혀 있으면 된다. 시험 파일과 시험 기준
    코드(TEST_SUPPORT)의 함수는 어디서든 한 번은 쓰여야 한다. 규칙으로 빼는 것: `test_*`·던더·unittest 고리(HOOKS)·표준
    라이브러리가 부르는 덮어쓰기(HOOKS)·등록 데코레이터가 붙은 것. 못 보는 것(이름으로 세는 한계): 다른 클래스·표준
    라이브러리의 같은 이름(`close`·`stop`·`next` — 하나라도 쓰이면 모두 쓰인 것으로 센다), 죽은 함수끼리만 서로 부르는 묶음,
    이름을 만들어 부르는 것(`getattr(x, "do_" + k)`), 함수 아닌 것(안 쓰는 클래스·상수·import)"""
    HOOKS = {"setUp", "tearDown", "setUpClass", "tearDownClass", "setUpModule", "tearDownModule",  # unittest 가 부른다
             "log_message", "handle"}  # http.server·socketserver 가 부르는 덮어쓰기
    PLAIN_DECORATORS = {"staticmethod", "classmethod", "property", "contextlib.contextmanager", "contextmanager"}
    # 워커 작성자가 복사해 쓰는 도우미: 저장소 안에 부르는 워커가 없어도 문서에 적힌 공개 이름은 입구다
    AUTHOR_DOCS = {"workers/_template/python/workspace_worker.py": "workers/_template/README.md"}
    # 시험 기준 코드(제품에 안 실린다): 시험만 import 한다 — 시험 파일처럼 센다
    TEST_SUPPORT = {
        "dev/io_contract.py": "계약 읽기·검사기 — 구조 시험(test_workers)·출력 대조(test_io_output·test_broken_replies)가 쓴다",
        "manager/reference_schema.py": "옛 Python Manager 의 스키마 검사 — test_schema 의 정답 기준으로만 남겼다",
        "rest/reference_profile.py": "옛 Python REST 의 워크스페이스 정보 — test_rest_accept 의 정답 기준으로만 남겼다",
    }
    TEST_ONLY = "시험만 부른다(제품 코드는 안 부른다)"
    AUTHOR_API = "워커 작성자용 도우미의 공개 입구(이 저장소에는 Python 워커가 없다) — 문서에 이름이 없어 장부에"
    WW = "workers/_template/python/workspace_worker.py: "
    LEDGER = {
        WW + "Watchdog.stop": AUTHOR_API + ". 끝낼 때 긴 정리 전에 자체 워치독을 끈다",
        WW + "Subscriber.stop": AUTHOR_API + ". 구독 스레드를 끝낸다(start 의 짝)",
        WW + "CommandClient.stop": AUTHOR_API + ". 명령 스레드를 끝낸다(start 의 짝)",
        WW + "Publisher.subscribers": TEST_ONLY,
    }

    @staticmethod
    def is_test(rel):
        return os.path.basename(rel).startswith("test_")

    @classmethod
    def unused(cls, src, other="", docs=None, support=()):
        """src: {경로: Python 글}, other: 셸·CI 글, docs: {도우미 경로: 작성자 문서 글}, support: 시험 기준 코드 경로.
        돌려주는 것: (어디서도 안 쓰이는 것, 시험만 쓰는 것) — 둘 다 '경로: 클래스.이름'"""
        import ast
        import collections
        docs = docs or {}
        uses = collections.Counter()   # (이름, 시험인가) → 쓰는 자리 수
        found = []                     # (경로, 줄, 붙인 이름, 이름, 자기 몸 안에서 쓴 수, 설명에 적혔나)

        def names(node):
            for n in ast.walk(node):
                if isinstance(n, ast.Name):
                    yield n.id
                elif isinstance(n, ast.Attribute):
                    yield n.attr
                elif isinstance(n, ast.Constant) and isinstance(n.value, str) and n.value.isidentifier():
                    yield n.value

        def collect(node, rel, prefix, head):
            for n in ast.iter_child_nodes(node):
                if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    deco = {ast.unparse(d.func if isinstance(d, ast.Call) else d) for d in n.decorator_list}
                    if not (n.name.startswith("test_") or (n.name.startswith("__") and n.name.endswith("__"))
                            or n.name in cls.HOOKS or deco - cls.PLAIN_DECORATORS):
                        own = sum(1 for x in names(n) if x == n.name)
                        told = not n.name.startswith("_") and re.search(r"\b%s\(|`%s`" % ((re.escape(n.name),) * 2), head) is not None
                        found.append((rel, n.lineno, prefix + n.name, n.name, own, told))
                    collect(n, rel, prefix, head)   # 함수 안 함수는 바깥 이름을 안 붙인다
                elif isinstance(n, ast.ClassDef):
                    collect(n, rel, prefix + n.name + ".", head)
                else:
                    collect(n, rel, prefix, head)

        for rel, text in sorted(src.items()):
            tree = ast.parse(text, rel)
            test = cls.is_test(rel)
            for x in names(tree):
                uses[(x, test)] += 1
            collect(tree, rel, "", (ast.get_docstring(tree) or "") + "\n" + docs.get(rel, "") if rel in docs else "")
        for m in re.finditer(r"\.([A-Za-z_]\w*)\(", other):
            uses[(m.group(1), False)] += 1
        own = collections.Counter()
        for rel, _line, _qual, name, n, _told in found:
            own[(name, cls.is_test(rel))] += n
        dead, test_only = [], []
        for rel, _line, qual, name, _n, told in sorted(found):
            product = uses[(name, False)] - own[(name, False)]
            tests = uses[(name, True)] - own[(name, True)]
            if cls.is_test(rel) or rel in support:
                if product + tests <= 0:
                    dead.append("%s: %s" % (rel, qual))
            elif product <= 0 and not told:
                (test_only if tests > 0 else dead).append("%s: %s" % (rel, qual))
        return sorted(dead), sorted(test_only)

    def python_files(self):
        import subprocess
        rels = subprocess.run(["git", "-C", ROOT, "ls-files", "--cached", "--others", "--exclude-standard", "*.py"],
                              capture_output=True, text=True).stdout.split()
        return [r for r in rels if "third_party/" not in r and not r.startswith("dev/map/") and os.path.exists(os.path.join(ROOT, r))]

    def test_python_functions_are_called(self):
        import subprocess
        src = {r: read(os.path.join(ROOT, r)) for r in self.python_files()}
        others = subprocess.run(["git", "-C", ROOT, "ls-files", "--cached", "--others", "--exclude-standard", "*.sh", "*.yml"],
                                capture_output=True, text=True).stdout.split()
        other = "\n".join(read(os.path.join(ROOT, r)) for r in others if "third_party/" not in r and not r.startswith("dev/map/") and os.path.exists(os.path.join(ROOT, r)))
        docs = {m: read(os.path.join(ROOT, d)) for m, d in self.AUTHOR_DOCS.items()}
        dead, test_only = self.unused(src, other, docs, self.TEST_SUPPORT)
        self.assertEqual(sorted(dead + test_only), sorted(self.LEDGER),
                         "부르는 곳 없는 Python 함수 — 지우거나 이유와 함께 장부에(장부에서 빠진 것은 장부를 줄인다)")
        self.assertEqual([k for k, why in sorted(self.LEDGER.items()) if why == self.TEST_ONLY and k not in test_only], [],
                         "TEST_ONLY 라고 적었는데 시험도 안 부른다 — 지운다")
        for rel in self.TEST_SUPPORT:   # 시험 기준 코드라고 적은 파일을 제품·도구 코드가 import 하면 장부가 거짓이다
            mod = os.path.basename(rel)[:-3]
            self.assertIn(rel, src, "TEST_SUPPORT 에 적은 파일이 없다")
            users = [r for r, t in src.items() if r != rel and not self.is_test(r) and re.search(r"^\s*(?:import|from)\s+%s\b" % mod, t, re.M)]
            self.assertEqual(users, [], "%s 를 시험 아닌 코드가 쓴다 — TEST_SUPPORT 에서 뺀다" % rel)

    def test_the_rule_sees_an_uncalled_python_function(self):
        """정답 조각: 옛 꼴(부르는 곳 없는 도우미·자기만 부르는 것·시험만 부르는 것)은 잡고, 고친 꼴과 규칙으로 빼는 것은 안 잡는다"""
        lib = ('"""도우미. 작성자는 `ready()` 를 부른다"""\nimport atexit\n\n'
               "class Bus:\n    def open(self):\n        self._fill()\n    def _fill(self):\n        pass\n"
               "    def _wait_reply(self):\n        return self._wait_reply()\n    def ready(self):\n        pass\n"
               "    def depth(self):\n        return 0\n    def __len__(self):\n        return 0\n"
               "    def run(self, cmd):\n        return getattr(self, 'cmd_' + cmd)()\n    def by_name(self):\n        pass\n\n"
               "def attach_shared(path):\n    return path\n\n@atexit.register\ndef _bye():\n    pass\n\n"
               "def main():\n    b = Bus()\n    b.open()\n    b.run('x')\n    getattr(b, 'by_name')()\n\nmain()\n")
        test = ("import unittest\nclass T(unittest.TestCase):\n    def setUp(self):\n        self.b = Bus()\n"
                "    def test_depth(self):\n        self.assertEqual(self.b.depth(), 0)\n    def helper(self):\n        pass\n")
        src = {"w/lib.py": lib, "w/test_lib.py": test}
        docs = {"w/lib.py": "`attach_shared(path)` 는 버스를 붙인다"}
        self.assertEqual(self.unused(src), (["w/lib.py: Bus._wait_reply", "w/lib.py: Bus.ready", "w/lib.py: attach_shared",
                                             "w/test_lib.py: T.helper"], ["w/lib.py: Bus.depth"]))
        self.assertEqual(self.unused(src, docs=docs), (["w/lib.py: Bus._wait_reply", "w/test_lib.py: T.helper"], ["w/lib.py: Bus.depth"]))
        self.assertEqual(self.unused(src, docs=docs, support=("w/lib.py",))[1], [])   # 시험 기준 코드는 시험이 부르면 된다
        fixed = {"w/lib.py": lib.replace("    def _wait_reply(self):\n        return self._wait_reply()\n", "").replace("b.run('x')", "b.run('x')\n    b.depth()"),
                 "w/test_lib.py": test.replace("    def helper(self):\n        pass\n", "")}
        self.assertEqual(self.unused(fixed, docs=docs), ([], []))
        self.assertEqual(self.unused({"w/lib.py": lib}, other="python3 -c 'import lib; lib.attach_shared(1)'")[0],
                         ["w/lib.py: Bus._wait_reply", "w/lib.py: Bus.depth", "w/lib.py: Bus.ready"])


class Traceability(unittest.TestCase):
    """요구 ↔ 시험 표(docs/requirements-tests.md, 기준 Q8)와 보안 점검표(docs/security-checklist.md, S19)에 적은 시험 이름은
    코드에 있어야 한다 — 시험을 지우거나 이름을 바꾸면 표가 거짓이 된다"""

    def test_listed_tests_exist(self):
        import subprocess
        code = ""
        for rel in subprocess.run(["git", "-C", ROOT, "ls-files", "--cached", "--others", "--exclude-standard", "*.py", "*.cpp", "*.json"],
                                  capture_output=True, text=True).stdout.split():  # 규칙 id 는 프리셋 JSON 에
            if "third_party/" not in rel and not rel.startswith("dev/map/") and os.path.exists(os.path.join(ROOT, rel)):
                code += read(os.path.join(ROOT, rel)) + "\n"  # 측정 도구(dev/map)는 시험이 아니다 — 거기 적힌 이름으로 표가 참이 되면 안 된다
        missing = []
        for doc in ("requirements-tests.md", "security-checklist.md", "device-safety.md"):
            text = read(os.path.join(ROOT, "docs", doc))
            for name in sorted(set(re.findall(r"`((?:test_|[a-z]+_)[A-Za-z0-9_]+|[A-Z][A-Za-z]+(?:Signing|Watchdog))`", text))):
                if name in ("redact_query",):
                    continue
                if not re.search(r"\b%s\b" % re.escape(name), code):
                    missing.append("%s: %s" % (doc, name))
        self.assertEqual(missing, [], "표에 적은 시험이 코드에 없다")

    CITE = re.compile(r"기준 ((?:[A-Z]\d+)(?:(?:[·,] ?| 의 정적 짝)?[A-Z]\d+)*)")

    @classmethod
    def uncovered(cls, classes, doc):
        """classes: {검사 이름: (설명, [시험 이름])}. 설명에 적은 원칙(`기준 A13`)마다 표에 그 원칙 줄이 있고
        그 검사의 시험이 하나는 적혀 있어야 한다. 돌려주는 것: 빠진 (검사, 원칙)"""
        rows = {}
        for m in re.finditer(r"^\| ([A-Z]\d+(?:·[A-Z]\d+)*) \|(.*)$", doc, re.M):
            for i in m.group(1).split("·"):
                rows[i] = rows.get(i, "") + m.group(2)
        out = []
        for name, (text, tests) in sorted(classes.items()):
            for i in sorted({i for m in cls.CITE.finditer(text or "") for i in re.findall(r"[A-Z]\d+", m.group(1))}):
                if not any("`%s`" % t in rows.get(i, "") for t in tests):
                    out.append("%s: %s" % (name, i))
        return out

    def test_cited_principles_are_in_the_table(self):
        """반대 방향(검사 → 표): 검사를 더하고 표를 안 고치면 표가 옛 판에 머문다"""
        import inspect
        mod = sys.modules[__name__]
        classes = {n: (c.__doc__, sorted(t for t in vars(c) if t.startswith("test_")))
                   for n, c in inspect.getmembers(mod, inspect.isclass) if issubclass(c, unittest.TestCase) and c.__module__ == __name__}
        doc = read(os.path.join(ROOT, "docs", "requirements-tests.md"))
        self.assertEqual(self.uncovered(classes, doc), [], "검사가 적은 원칙이 요구↔시험 표에 없다 — docs/requirements-tests.md 에 줄을")
        self.assertIn("아키텍처 기준(8판)", doc)
        table = "| X1 | x | `test_a` |\n| Y5·Y8 | y | `test_b` |\n"  # 정답 조각은 없는 원칙 이름으로(지도 도구가 이 파일의 원칙 이름을 센다)
        cite = "기" + "준 "
        self.assertEqual(self.uncovered({"X": ("(아키텍처 " + cite + "X1)", ["test_a"]), "Y": (cite + "Y8·Z3 를 본다", ["test_b"]),
                                         "Z": (cite + "X1", ["test_z"])}, table), ["Y: Z3", "Z: X1"])


class I18n(unittest.TestCase):
    """화면 글은 아이디로, 글은 언어팩 한곳(아키텍처 기준 I6, ui/README.md "화면 글"): 화면 코드에 한글 글이 없고,
    코드가 쓰는 아이디는 팩에 있고, 팩에는 쓰지 않는 키가 없다"""
    HANGUL = re.compile(r"[\uac00-\ud7a3]")

    @staticmethod
    def code_only(text):
        text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
        return "\n".join(l.split("//", 1)[0] if not l.lstrip().startswith("//") else "" for l in text.splitlines())

    def screens(self):
        """(코드 파일, 그 파일이 쓰는 팩들)"""
        shell = os.path.join(ROOT, "ui", "web", "lang", "ko.json")
        out = [(os.path.join(ROOT, "ui", "web", f), [shell]) for f in ("kit.js", "shell.js", "system.js", "streams.js", "tip.js", "config_check.js", "i18n.js")]
        for d in sorted(glob.glob(os.path.join(ROOT, "ui", "web", "panels", "*"))) + sorted(glob.glob(os.path.join(ROOT, "workers", "*", "workspace", "panel"))):
            pack = os.path.join(d, "lang", "ko.json")
            for f in sorted(glob.glob(os.path.join(d, "*.js")) + glob.glob(os.path.join(d, "tabs", "*.js"))):
                out.append((f, [pack, shell]))
        return out

    def test_no_hangul_in_screen_code(self):
        bad = []
        files = [f for f, _ in self.screens()] + [os.path.join(ROOT, "ui", "web", "shell.html")]
        for f in files:
            for n, line in enumerate(self.code_only(read(f)).splitlines(), 1):
                if self.HANGUL.search(line):
                    bad.append("%s:%d" % (os.path.relpath(f, ROOT), n))
        self.assertEqual(bad, [], "화면 코드에 한글 글 — 언어팩 아이디로(tr(\"…\"))")

    def test_ids_and_packs_pair(self):
        missing, used = [], {}
        for f, packs in self.screens():
            keys = set()
            for p in packs:
                if os.path.exists(p):
                    keys |= set(load_json(p))
            for k in re.findall(r'\btr\("([^"]+)"', self.code_only(read(f))):
                if k.endswith("."):
                    continue  # 앞부분만 쓰고 뒤를 붙여 만드는 아이디(shell.group.<코드>)
                used.setdefault(packs[0], set()).add(k)
                if k not in keys:
                    missing.append("%s: %s" % (os.path.relpath(f, ROOT), k))
        self.assertEqual(missing, [], "코드가 쓰는 아이디가 팩에 없다")
        # 서버가 내는 화면 글 아이디(srv.*, {id, args, message}) — 셸 팩에 있어야 한다
        import subprocess
        shell_pack = os.path.join(ROOT, "ui", "web", "lang", "ko.json")
        srv = set()
        for rel in subprocess.run(["git", "-C", ROOT, "ls-files", "--cached", "--others", "--exclude-standard", "*.cpp", "*.hpp", "*.py"], capture_output=True, text=True).stdout.split():
            if "/test/" in rel or os.path.basename(rel).startswith("test_") or "third_party/" in rel or not os.path.exists(os.path.join(ROOT, rel)):
                continue
            srv |= set(re.findall(r'"(srv\.[a-z0-9_.]+)"', read(os.path.join(ROOT, rel))))
        missing += ["server: %s" % k for k in sorted(srv - set(load_json(shell_pack)))]
        self.assertEqual(missing, [], "서버가 내는 아이디가 셸 팩에 없다")
        used.setdefault(shell_pack, set()).update(srv)
        # 설정 탭 정의(workspace-settings.json)의 글 아이디(set.*)도 셸 팩
        sets = {i for i in self.def_ids(load_json(os.path.join(ROOT, "install", "config", "workspace-settings.json"))) if i.startswith("set.")}
        self.assertEqual(sorted(sets - set(load_json(shell_pack))), [], "설정 탭 정의의 아이디가 셸 팩에 없다")
        used[shell_pack].update(sets)
        # 계약의 확인 글 아이디(confirm.*, docs/command-confirm.md): 셸 팩 또는 그 워커 자신의 팩(workspace/lang)에 있어야 하고, 쓰는 키로 센다
        confirms = {}
        for rel in subprocess.run(["git", "-C", ROOT, "ls-files", "--cached", "--others", "--exclude-standard", "*io/*.json"], capture_output=True, text=True).stdout.split():
            if "/lib/libworker/" in rel or "/test/" in rel or not os.path.exists(os.path.join(ROOT, rel)):
                continue
            def walk(o):
                if isinstance(o, dict):
                    if isinstance(o.get("confirm"), str) and o["confirm"].startswith("confirm."):
                        confirms.setdefault(o["confirm"], set()).add(rel)
                    for v in o.values():
                        walk(v)
                elif isinstance(o, list):
                    for v in o:
                        walk(v)
            walk(load_json(os.path.join(ROOT, rel)))
        shell_keys = set(load_json(shell_pack))
        missing_confirm = []
        for k, rels in sorted(confirms.items()):
            if k in shell_keys:
                continue
            for rel in sorted(rels):
                owner = os.path.join(ROOT, rel.split("/io/", 1)[0])
                wp = os.path.join(owner, "workspace", "lang", "ko.json")
                if not (os.path.exists(wp) and k in load_json(wp)):
                    missing_confirm.append("%s: %s" % (rel, k))
        self.assertEqual(missing_confirm, [], "계약의 확인 글 아이디가 셸 팩 또는 해당 워커 팩에 없다")
        used[shell_pack].update(confirms)
        unused = []
        all_used = set().union(*used.values()) if used else set()
        for f, packs in self.screens():
            p = packs[0]
            if not os.path.exists(p):
                continue
            for k in load_json(p):
                if k in all_used or k.endswith(".title") or k.startswith(("shell.group.", "err.")):
                    continue  # 제목은 panel.json, 묶음은 코드로 만든 아이디, err.* 는 서버 오류 코드(tr.code)
                unused.append("%s: %s" % (os.path.relpath(p, ROOT), k))
        self.assertEqual(sorted(set(unused)), [], "팩에 쓰지 않는 키 — 지운다")

    ERROR_CODE = re.compile(r'json_error\(\s*\d+\s*,\s*"([a-z_]+)"|"error",\s*\{\s*\{"code",\s*"([a-z_]+)"'
                            r'|\bcode\s*=\s*(?:[^;"\n]*\?\s*)?"([a-z_]+)"(?:\s*:\s*"([a-z_]+)")?')

    @classmethod
    def error_codes(cls, text):
        text = re.sub(r"//[^\n]*", "", text)
        return {g for m in cls.ERROR_CODE.finditer(text) for g in m.groups() if g}

    def test_error_codes_have_screen_texts(self):
        """서버가 내는 오류 코드마다 화면 글이 있다(I3·I6): 게이트웨이(화면이 말하는 유일한 서버)가 내는 코드와 워커 공통 오류 코드
        (틀 io/common.json errors)는 언어팩의 `err.<코드>` 가 있어야 한다 — 없으면 화면에 서버의 영어 글이나 코드가 그대로 보인다"""
        codes = set(json.loads(read(os.path.join(TEMPLATE, "lib", "libworker", "io", "common.json")))["errors"])
        for top in ("src", "core"):
            for path in sources(os.path.join(ROOT, "gateway", top)):
                codes |= self.error_codes(read(path))
        pack = json.loads(read(os.path.join(ROOT, "ui", "web", "lang", "ko.json")))
        self.assertEqual(sorted(c for c in codes if "err." + c not in pack), [], "화면 글 없는 오류 코드 — ui/web/lang/ko.json 에 err.<코드>")
        self.assertTrue(len(codes) >= 15, "오류 코드를 못 찾았다(찾는 식이 낡음)")
        sample = ('return json_error(501, "not_done", "x");\nd.code = "who_are_you";\nr.code = otp.empty() ? "otp_needed" : "nope";\n'
                  'Json{{"error", {{"code", "odd_one"}, {"message", "m"}}}};  // "error", {{"code", "in_comment"\n')
        self.assertEqual(self.error_codes(sample), {"not_done", "who_are_you", "otp_needed", "nope", "odd_one"})

    def test_runtime_texts_are_english(self):
        """로그·오류·명령줄 글은 영어 한 벌(I6 "로그는 한 언어"): 실행되는 C++·셸·Python 도우미의 글자에 한글 없음(주석·설명 글은 됨)"""
        import ast
        import subprocess
        bad = []
        files = subprocess.run(["git", "-C", ROOT, "ls-files", "--cached", "--others", "--exclude-standard", "*.cpp", "*.hpp", "*.sh", "install/bin/*", "workers/_template/python/workspace_worker.py"],
                               capture_output=True, text=True).stdout.split()
        for rel in files:
            if rel.startswith("dev/") or "/test/" in rel or "third_party/" in rel or os.path.basename(rel).startswith("test_"):
                continue  # 개발 도구·시험은 개발자 글
            path = os.path.join(ROOT, rel)
            if not os.path.isfile(path):
                continue
            text = read(path)
            if rel.endswith(".py"):
                tree = ast.parse(text)
                docs = {id(n.body[0].value) for n in ast.walk(tree)
                        if isinstance(n, (ast.Module, ast.FunctionDef, ast.ClassDef)) and n.body and isinstance(n.body[0], ast.Expr)}
                for n in ast.walk(tree):
                    if isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in docs and self.HANGUL.search(n.value):
                        bad.append("%s:%d" % (rel, n.lineno))
                continue
            shell = rel.endswith(".sh") or rel.startswith("install/bin/")
            for k, line in enumerate(text.splitlines(), 1):
                code = (line.split("#", 1)[0] if shell else line.split("//", 1)[0])
                if shell and line.lstrip().startswith("#"):
                    continue
                for lit in re.findall(r'"((?:[^"\\]|\\.)*)"', code):
                    if self.HANGUL.search(lit):
                        bad.append("%s:%d" % (rel, k))
                        break
        self.assertEqual(bad, [], "실행되는 코드의 글자에 한글 — 로그·오류는 영어, 화면 글은 아이디(srv.*)로")

    TEXT_KEYS = ("title", "label", "hint", "description", "help", "placeholder", "empty_label")

    @classmethod
    def def_ids(cls, doc):
        """설정 정의의 글 칸 값(아이디)과 선택지 이름"""
        out = []
        if isinstance(doc, dict):
            for k, v in doc.items():
                if k in cls.TEXT_KEYS and isinstance(v, str):
                    out.append(v)
                elif k == "options" and isinstance(v, list):
                    out += [o[1] for o in v if isinstance(o, list) and len(o) == 2 and isinstance(o[1], str)]
                elif k != "_comment":
                    out += cls.def_ids(v)
        elif isinstance(doc, list):
            for v in doc:
                out += cls.def_ids(v)
        return out

    def test_worker_definition_texts_are_ids(self):
        """워커 설정 스키마(worker-types.json config_schema·모듈 schema.json)의 글은 아이디, 글은 워커 팩 workspace/lang/ko.json(Manager 가 get_schema texts 로 보냄)"""
        for w in workers(with_template=True):
            types = os.path.join(w, "workspace", "worker-types.json")
            if not os.path.exists(types):
                continue
            ids = []
            for decl in load_json(types).values():
                ids += self.def_ids(decl.get("config_schema", {}))
            for m in glob.glob(os.path.join(w, "lib", "*", "schema.json")) + glob.glob(os.path.join(w, "lib", "*", "stream-schema.json")):
                ids += self.def_ids(load_json(m))
            for d in glob.glob(os.path.join(w, "io", "*.json")):  # 계약의 위험 명령 확인 글(confirm.*)도 워커 팩
                ids += [c["confirm"] for c in load_json(d).get("commands", {}).values() if isinstance(c.get("confirm"), str)]
            for pr in glob.glob(os.path.join(w, "workspace", "presets", "*.json")):  # 프리셋 이름(preset.*)도 워커 팩
                lab = load_json(pr).get("label", "")
                ids += [lab] if isinstance(lab, str) and lab else []
            pack_path = os.path.join(w, "workspace", "lang", "ko.json")
            pack = load_json(pack_path) if os.path.exists(pack_path) else {}
            with self.subTest(worker=os.path.basename(w)):
                self.assertEqual([i for i in ids if self.HANGUL.search(i)], [], "정의에 한글 글 — 아이디로")
                # 아이디 모양(cfg.…)만 팩에서 찾는다. 언어와 상관없는 이름(HTTPS·RTSP TCP·fps)은 글자 그대로 둔다
                self.assertEqual(sorted({i for i in ids if i.startswith(("cfg.", "preset.", "confirm."))} - set(pack)), [], "정의의 아이디가 워커 팩에 없다")
                self.assertEqual(sorted(set(pack) - set(ids)), [], "워커 팩에 쓰지 않는 키")
        sets = self.def_ids(load_json(os.path.join(ROOT, "install", "config", "workspace-settings.json")))
        self.assertEqual([i for i in sets if self.HANGUL.search(i)], [], "설정 탭 정의에 한글 글")

    def test_panel_titles_are_ids(self):
        for m in glob.glob(os.path.join(ROOT, "ui", "web", "panels", "*", "panel.json")) + glob.glob(os.path.join(ROOT, "workers", "*", "workspace", "panel", "panel.json")):
            d = load_json(m)
            pack = os.path.join(os.path.dirname(m), "lang", "ko.json")
            with self.subTest(panel=os.path.relpath(m, ROOT)):
                self.assertFalse(self.HANGUL.search(d.get("title", "")), "panel.json title 은 아이디")
                self.assertIn(d.get("title"), load_json(pack) if os.path.exists(pack) else {}, "제목 아이디가 패널 팩에 없다")


class CoChange(unittest.TestCase):
    """함께 바뀌는 것은 한곳에(아키텍처 기준 A15, 권장): 여러 모듈을 한 커밋에서 건드린 비율이 늘지 않게(래칫),
    같이 바뀌어야 하는 설정 키 목록(설정 탭 정의·시작 셸·workspace.env)이 서로 맞는지"""
    MAX_MULTI_PCT = 55  # 최근 100 커밋(코드 커밋) 중 여러 모듈을 건드린 비율 상한 — 2026-12 실측 53 %. 줄면 낮춘다

    def test_multi_module_commits_do_not_grow(self):
        import subprocess
        out = subprocess.run(["git", "-C", ROOT, "log", "-n", "100", "--no-merges", "--name-only", "--format=@@%h"],
                             capture_output=True, text=True).stdout
        commits = [c.strip().split("\n") for c in out.split("@@") if c.strip()]
        if len(commits) < 50:
            self.skipTest("shallow history")

        def mod(f):
            p = f.split("/")
            return p[0] + "/" + p[1] if p[0] in ("workers", "managers") and len(p) > 2 else p[0]
        code = multi = 0
        for c in commits:
            files = [f for f in c[1:] if re.search(r"\.(cpp|hpp|h|py|js|sh)$", f) and "test" not in os.path.basename(f)
                     and not re.search(r"(managers/[a-z]+|monitor|workers/replay|gateway|manager)/lib/libworker/", f)]
            if files:
                code += 1
                multi += len({mod(f) for f in files}) > 1
        pct = round(100 * multi / code) if code else 0
        self.assertLessEqual(pct, self.MAX_MULTI_PCT, "여러 모듈을 함께 바꾸는 커밋이 늘었다(%d %%) — 함께 바뀌는 것을 한곳으로" % pct)

    def test_settings_keys_agree(self):
        """설정 탭에서 바꾸는 키는 시작 셸이 workspace.env 에서 읽고(read_kv), 기본 파일(install/config/workspace.env)에 설명이 있다"""
        tab = {f["key"] for g in load_json(os.path.join(ROOT, "install", "config", "workspace-settings.json"))["groups"] for f in g["fields"]}
        shell = read(os.path.join(ROOT, "workspace-start.sh"))
        m = re.search(r'read_kv "\$DATA/config/workspace.env"((?:[^\n]*\\\n)*[^\n]*)', shell)
        self.assertIsNotNone(m)
        allowed = set(re.findall(r"WORKSPACE_[A-Z_]+", m.group(1)))
        env = read(os.path.join(ROOT, "install", "config", "workspace.env"))
        documented = set(re.findall(r"^#?\s*(WORKSPACE_[A-Z_]+)=", env, re.M))
        self.assertEqual(sorted(tab - allowed), [], "설정 탭 키를 시작 셸이 읽지 않는다")
        self.assertEqual(sorted(tab - documented), [], "설정 탭 키가 기본 workspace.env 에 없다")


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

    # 코어(규칙, 시스템 호출 없음)가 쓰는 OS 헤더 장부(아키텍처 기준 A6). 줄기만 한다: 새로 쓰면 실패, 안 쓰게 되면 여기서 지운다.
    # 남은 것은 파일 이름 짜맞추기(fnmatch)·폴더 훑기(dirent·stat) — 포트 뒤로 옮길 때 지운다
    # 순수 층의 OS 헤더 허용 목록(기준 A6 — 이유 적은 목록, 줄기만). 이유: fnmatch 는 libc 글롭 비교(시스템 호출 없음),
    # 나머지는 그 코어가 "파일 형식·폴더 정리" 자체가 일인 저장 단위라 파일 API 가 곧 규칙(포트로 빼면 같은 일을 두 번 적음)
    CORE_OS_HEADERS = {
        "managers/config/lib/config/core/src/core.cpp": {"dirent.h", "sys/stat.h"},  # 프리셋 폴더 목록·파일 시각(설정 파일 형식 단위)
        "managers/fault/lib/fault/core/src/engine.cpp": {"fnmatch.h"},  # 규칙의 주제 글롭(순수 함수)
        "managers/payload/lib/payload/core/src/modules.cpp": {"fnmatch.h"},  # 모듈 이름 글롭(순수 함수)
        "managers/record/lib/record/core/src/store.cpp": {"dirent.h", "fnmatch.h", "sys/stat.h", "sys/statvfs.h", "unistd.h"},  # 기록 파일 회전·보존(디스크 여유가 규칙)
        "managers/record/lib/record/core/src/topics.cpp": {"fnmatch.h"},  # 주제 글롭(순수 함수)
        "managers/status/lib/status/core/src/health.cpp": {"fnmatch.h"},  # 워커 이름 글롭(순수 함수)
        "monitor/lib/sysmon/core/src/extras.cpp": {"dirent.h", "sys/statvfs.h", "unistd.h"},  # /proc·/sys 읽기가 곧 측정 규칙
        "workers/replay/lib/replay/core/src/recording.cpp": {"dirent.h", "fcntl.h", "sys/stat.h", "unistd.h"},  # 녹화 파일 형식 단위
    }
    OS_HEADER = re.compile(r"#include <((?:sys|linux|netinet|arpa)/[^>]+|unistd\.h|dirent\.h|fnmatch\.h|fcntl\.h|poll\.h|pthread\.h|"
                           r"signal\.h|termios\.h|dlfcn\.h|spawn\.h|sched\.h|semaphore\.h|mqueue\.h)>")

    @staticmethod
    def core_dirs():
        """코어 폴더: 모듈 lib/<모듈>/core, 플랫폼 manager/core·gateway/core"""
        dirs = [os.path.join(ROOT, "manager", "core"), os.path.join(ROOT, "gateway", "core")]
        for w in workers(with_template=True) + list(PLATFORM_WORKERS):
            dirs += [os.path.join(d, "core") for d in sorted(glob.glob(os.path.join(w, "lib", "*"))) if os.path.isdir(os.path.join(d, "core"))]
        return dirs

    def test_modules_know_only_ports(self):
        """모듈은 다른 모듈의 헤더를 include 하지 않는다 — 포트는 계약 꾸러미(lib/ports)로(기준 A4). CMake 도 다른 모듈 폴더를 가리키지 않는다"""
        bad = []
        for w in workers(with_template=True):
            mods = [os.path.basename(m) for m in modules(w)]
            for m in modules(w):
                me = os.path.basename(m)
                others = [x for x in mods if x != me]
                for f in sources(m):
                    for inc in re.findall(r'#include ["<]([^">]+)[">]', read(f)):
                        if inc.split("/")[0] in others:
                            bad.append("%s: %s" % (os.path.relpath(f, ROOT), inc))
                cm = os.path.join(m, "CMakeLists.txt")
                if os.path.exists(cm) and any(("../%s" % x) in read(cm) for x in others):
                    bad.append("%s: points at another module folder" % os.path.relpath(cm, ROOT))
        self.assertEqual(bad, [], "모듈이 다른 모듈의 구현을 안다 — 포트를 계약 꾸러미로")

    def test_core_os_headers_are_ledgered(self):
        """코어의 OS 헤더는 장부에 있는 것만(A6). 장부에 있는데 더 안 쓰면 장부를 줄이라고 실패"""
        seen = {}
        for d in self.core_dirs():
            for f in sources(d):
                rel = os.path.relpath(f, ROOT)
                if "/test/" in rel:
                    continue
                code = "\n".join(l.split("//", 1)[0] for l in read(f).splitlines())
                got = set(self.OS_HEADER.findall(code))
                if got:
                    seen[rel] = got
        new = {f: sorted(h - self.CORE_OS_HEADERS.get(f, set())) for f, h in seen.items() if h - self.CORE_OS_HEADERS.get(f, set())}
        self.assertEqual(new, {}, "코어가 장부에 없는 OS 헤더를 쓴다(포트 뒤로 옮기거나, 정말 필요하면 장부에 이유와 함께)")
        stale = {f: sorted(h - seen.get(f, set())) for f, h in self.CORE_OS_HEADERS.items() if h - seen.get(f, set())}
        self.assertEqual(stale, {}, "장부에 있지만 더 쓰지 않는 헤더 — 장부에서 지운다(줄기만)")

    def test_platform_core_includes_only_core(self):
        """manager/core·gateway/core 는 같은 core 폴더 헤더와 JSON 만 include(바깥 층 src/ 를 모른다 — A1)"""
        for top in ("manager", "gateway"):
            d = os.path.join(ROOT, top, "core")
            for f in sources(d):
                for h in re.findall(r'#include "([^"]+)"', read(f)):
                    with self.subTest(file=os.path.relpath(f, ROOT), include=h):
                        self.assertTrue(h.startswith("nlohmann/") or os.path.exists(os.path.join(d, h)), "core 밖 헤더")

    # 운용/개발 판단 장부(아키텍처 기준 A2): 모드 글자를 비교하는 곳은 여기 적힌 것만. 판단은 프로그램마다 development() 하나,
    # 나머지는 입력 검사(받은 값이 둘 중 하나인가)
    MODE_SITES = {
        "gateway/src/main.cpp": 3,          # 환경 값 검사(둘 중 하나인가), 제품이면 operation 고정
        "gateway/src/server.cpp": 1,        # Gateway::development()
        "manager/src/app.hpp": 1,           # App::development()
        "manager/src/app.cpp": 2,           # set_access_mode 값 검사(둘 중 하나인가)
        "manager/core/peers.cpp": 1,        # 허용 목록 표에 모드를 적음
        "managers/fault/lib/fault/include/fault/module.hpp": 1,  # Module::development()
        "managers/mission/lib/mission/src/module.cpp": 1,        # 명령 조건: 개발이면 막지 않고 advisory
    }

    def test_mode_decided_in_one_place(self):
        pat = re.compile(r'[!=]=\s*"(?:development|operation)"')
        got = {}
        for top in ("gateway", "manager", "managers", "monitor", "workers"):
            for f in sources(os.path.join(ROOT, top)):
                rel = os.path.relpath(f, ROOT)
                if "/test/" in rel or "/lib/libworker/" in rel or "/third_party/" in rel:
                    continue
                code = "\n".join(l.split("//", 1)[0] for l in read(f).splitlines())
                n = len(pat.findall(code))
                if n:
                    got[rel] = n
        self.assertEqual(got, self.MODE_SITES, "모드 판단이 장부 밖에서 생겼거나 줄었다 — development() 를 쓰거나 장부를 고친다")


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
CMD_KEYS = {"description", "args", "reply", "errors", "read", "operate", "lease_ms", "confirm", "timeout_s"}
IO_ERRORS = {"bad_request", "unavailable", "timeout", "busy", "forbidden", "internal"}  # 9.6
SCHEMA_TYPES = {"object", "array", "string", "number", "integer", "boolean", "null"}


def load_json(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def role_files(w):
    """워커의 역할 정의 원본(io/<역할>.json, 워커 정의 self·공통 정의 common은 빼고)"""
    return sorted(p for p in glob.glob(os.path.join(w, "io", "*.json"))
                  if os.path.splitext(os.path.basename(p))[0] not in ic.NOT_ROLES)


def io_dirs():
    """입출력 정의를 가진 폴더: 워커(틀 포함)와 플랫폼 블록(매니저·시스템 모니터) — 매니저 정의도 같은 규칙(기준 I1·I2)"""
    return workers(with_template=True) + list(PLATFORM_WORKERS)


def io_originals():
    """정의 이름 → 원본 파일들(workers/*/io/<역할>.json, managers/*/io/<역할>.json, 사본 io/uses/는 빼고)"""
    out = {}
    for w in io_dirs():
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
            if "type" in t:  # 매니저 정의 모양: 주제 = 스키마 그대로(주기는 설명에). 실행 중 읽는 곳이 있어 모양은 그대로 둔다
                self.check_schema(t, where, defs)
                continue
            self.assertEqual(sorted(set(t) - {"description", "every_ms", "schema"}), [], where + ": 모르는 항목")
            self.assertTrue(isinstance(t.get("every_ms"), (int, float)) and t["every_ms"] > 0, where + ".every_ms > 0")
            self.check_schema(t.get("schema"), where + ".schema", defs)
        for name, b in d.get("data", {}).items():
            where = "%s: data.%s" % (rel, name)
            self.assertEqual(sorted(set(b) - {"description", "format"}), [], where + ": 모르는 항목")
            self.assertIsInstance(b.get("format"), str, where + ".format")
        return d

    def test_io_files(self):
        for w in io_dirs():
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
                    self.assertEqual(sorted(set(u) - {"description", "from", "version", "topics", "commands", "data", "required", "many"}), [],
                                     where + ": 모르는 항목")
                    self.assertIsInstance(u.get("required"), bool, where + ".required(true/false)")
                    if u.get("from") == "*":  # 모든 워커·매니저의 스트림(record·status·fault): 정의 하나가 아니라 사본 없음
                        self.assertTrue(u.get("many"), where + ': from "*" 는 many: true')
                        continue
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
        # 제한 시간(docs/command-path.md 3장): 게이트웨이가 이 명령만 더 기다림. 1~60 초
        if "timeout_s" in c:
            t = c["timeout_s"]
            self.assertTrue(isinstance(t, (int, float)) and not isinstance(t, bool) and 1 <= t <= 60, where + ".timeout_s는 1~60 초")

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
        for w in io_dirs():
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
    def breaking(old, new):
        """깨지는 변경(받는 쪽이 고쳐야 함): 명령·주제를 빼거나, 필수 인자·필수 칸을 더하거나, 칸을 빼거나 형식을 바꿈"""
        why = []

        def schema(t):
            return t if "type" in t else t.get("schema") or {}

        def walk(a, b, path):
            if not isinstance(a, dict) or not isinstance(b, dict):
                return
            if a.get("type") != b.get("type"):
                why.append("%s 형식 %s → %s" % (path, a.get("type"), b.get("type")))
                return
            for k in sorted(set(a.get("properties", {})) - set(b.get("properties", {}))):
                why.append("%s.%s 칸을 뺌" % (path, k))
            for k in sorted(set(b.get("required", [])) - set(a.get("required", []))):
                why.append("%s.%s 를 필수로" % (path, k))
            for k in sorted(set(a.get("properties", {})) & set(b.get("properties", {}))):
                walk(a["properties"][k], b["properties"][k], "%s.%s" % (path, k))

        for kind in ("commands", "topics"):
            for name in sorted(set(old.get(kind, {})) - set(new.get(kind, {}))):
                why.append("%s %s 를 뺌" % (kind, name))
        for name in sorted(set(old.get("commands", {})) & set(new.get("commands", {}))):
            walk(old["commands"][name].get("args", {}), new["commands"][name].get("args", {}), "commands.%s.args" % name)
        for name in sorted(set(old.get("topics", {})) & set(new.get("topics", {}))):
            walk(schema(old["topics"][name]), schema(new["topics"][name]), "topics.%s" % name)
        return why

    def test_changed_definitions_bump_version(self):
        """직전 판과 비교(기준 I2): 역할 정의가 바뀌었으면 판을 올리고, 깨지는 변경이면 큰 판을 올린다.
        비교 대상: 커밋하지 않은 변경(HEAD 대비)과 마지막 커밋(HEAD~1 대비, 얕은 체크아웃이면 건너뜀)"""
        import subprocess
        bases = ["HEAD"]
        if subprocess.run(["git", "-C", ROOT, "rev-parse", "--verify", "-q", "HEAD~1"], capture_output=True).returncode == 0:
            bases.append("HEAD~1")
        for name, paths in sorted(io_originals().items()):
            if len(paths) != 1:
                continue
            path = paths[0]
            rel = os.path.relpath(path, ROOT)
            for base in bases:
                newer = load_json(path) if base == "HEAD" else self.git_json("HEAD", rel)
                old = self.git_json(base, rel)
                if old is None or newer is None or old == newer:
                    continue
                vo, vn = version_tuple(old.get("version")), version_tuple(newer.get("version"))
                with self.subTest(definition=rel, base=base):
                    self.assertTrue(vo and vn and vn > vo, "%s 가 %s 와 다른데 판이 그대로(%s)" % (rel, base, newer.get("version")))
                    why = self.breaking(old, newer)
                    if why:
                        self.assertGreater(vn[0], vo[0], "깨지는 변경인데 큰 판이 그대로(%s → %s): %s" %
                                           (old.get("version"), newer.get("version"), "; ".join(why)))

    @staticmethod
    def git_json(rev, rel):
        import subprocess
        r = subprocess.run(["git", "-C", ROOT, "show", "%s:%s" % (rev, rel)], capture_output=True, text=True)
        if r.returncode != 0:
            return None
        try:
            return json.loads(r.stdout)
        except ValueError:
            return None

    @staticmethod
    def notices():
        out = []
        originals = io_originals()
        for w in io_dirs():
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
        """왼쪽 목록 묶음은 플랫폼이 정한 것만(ui/workspace-screen.md): 공용 패널은 맨 위(group 없음), 워커 패널은 payload(페이로드)·dev(개발 도구) — 보이는 이름은 언어팩"""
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
                self.assertIn(g, ("payload", "dev"), "워커 패널 group은 payload 또는 dev(코드, 보이는 이름은 언어팩 shell.group.*)")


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


class PlatformBins(unittest.TestCase):
    """제품 빌드가 아는 플랫폼 확정본: managers/* 를 손 목록 없이 전부(A17), 확정 뒤 소스 변경은 막음(A10)"""

    def test_every_manager_is_listed(self):
        import build_product as bp  # noqa: PLC0415
        want = {"managers/%s/bin" % os.path.basename(os.path.dirname(m))
                for m in glob.glob(os.path.join(ROOT, "managers", "*", "CMakeLists.txt"))}
        self.assertTrue(want <= set(bp.platform_bins()))
        self.assertTrue({"manager/bin", "gateway/bin", "monitor/bin"} <= set(bp.platform_bins()))

    SCREEN_NAMES = {  # 화면 코드가 매니저 이름을 적은 자리(이유) — 그 밖에는 역할 이름(GET /system 의 managers)으로 찾는다
        ("ui/web/system.js", "record-manager"): "record 는 역할 선언이 없어 형식 이름으로 찾는다(한 자리)",
    }

    @staticmethod
    def screen_names(files, names):
        """files: {경로: 글}. 주석 밖에서 `<이름>-manager` 를 적은 (경로, 이름)"""
        got = set()
        for rel, text in files.items():
            code = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
            code = "\n".join(re.sub(r"(^|[^:])//.*", r"\1", line) for line in code.split("\n"))
            for m in re.finditer(r"\b(%s)-manager\b" % "|".join(sorted(names)), code):
                got.add((rel, m.group(0)))
        return got

    def test_screen_does_not_list_managers(self):
        """매니저를 더해도 화면을 고치지 않는다(A17): 화면 코드는 매니저 이름을 적지 않는다(언어팩의 글은 예외)"""
        import subprocess
        names = [os.path.basename(os.path.dirname(m)) for m in glob.glob(os.path.join(ROOT, "managers", "*", "CMakeLists.txt"))]
        rels = subprocess.run(["git", "-C", ROOT, "ls-files", "--cached", "--others", "--exclude-standard", "ui/web"],
                              capture_output=True, text=True).stdout.split()
        files = {r: read(os.path.join(ROOT, r)) for r in rels if r.endswith((".js", ".html")) and os.path.exists(os.path.join(ROOT, r))}
        self.assertEqual(sorted(self.screen_names(files, names)), sorted(self.SCREEN_NAMES), "화면 코드에 매니저 이름 — 역할 이름으로 찾는다")
        got = self.screen_names({"a.js": 'const f = sys.feedState(X, "fault-manager");  // status-manager 가 준다\n/* mission-manager */'}, names)
        self.assertEqual(got, {("a.js", "fault-manager")})

    def test_source_change_after_release_is_seen(self):
        import shutil
        import subprocess
        import tempfile
        import build_product as bp  # noqa: PLC0415
        tmp = tempfile.mkdtemp(prefix="relcheck")
        self.addCleanup(shutil.rmtree, tmp, True)
        git = lambda *a: subprocess.run(["git", "-C", tmp, "-c", "user.email=t@t", "-c", "user.name=t", *a],
                                        check=True, capture_output=True, text=True).stdout.strip()
        git("init", "-q")
        os.makedirs(os.path.join(tmp, "managers", "x", "bin"))
        for rel, text in (("managers/x/a.cpp", "1"), ("managers/x/bin/BUILD", "b"), ("managers/x/README.md", "r")):
            with open(os.path.join(tmp, rel), "w") as f:
                f.write(text)
        git("add", "-A")
        git("commit", "-qm", "release")
        rel = git("rev-parse", "--short", "HEAD")
        self.assertFalse(bp.source_changed(tmp, rel, "managers/x"))
        for path, changed in (("managers/x/bin/BUILD", False), ("managers/x/README.md", False), ("managers/x/a.cpp", True)):
            with open(os.path.join(tmp, path), "a") as f:
                f.write("+")
            git("commit", "-qam", "edit " + path)
            self.assertEqual(bp.source_changed(tmp, rel, "managers/x"), changed, path)
        self.assertTrue(bp.source_changed(tmp, "", "managers/x"))  # 커밋을 모르면 바뀐 것으로


class ProductBuildMessages(unittest.TestCase):
    """사용자에게 가는 실패는 약속한 오류 모양이다(아키텍처 기준 I3 — 아이디 있는 글): 제품 빌드가 흔한 환경 차이(저장소가 아닌 사본, 워커 없는 제품)에서
    파이썬 예외 글(`Command '['git', …]' returned non-zero`, `[Errno 2] …/workers`)을 화면에 내지 않고 점검 한 줄·빈 목록으로 다룬다"""

    def test_copy_without_git_is_a_check_line(self):
        import shutil
        import subprocess
        import tempfile
        import build_product as bp  # noqa: PLC0415
        tmp = tempfile.mkdtemp(prefix="nogit")
        self.addCleanup(shutil.rmtree, tmp, True)
        env = dict(os.environ, GIT_CEILING_DIRECTORIES=os.path.dirname(tmp))  # 위 폴더가 저장소여도 올라가 찾지 않게
        old = os.environ.copy()
        os.environ.update(env)
        try:
            self.assertIsNone(bp.git_dirty(tmp))
            subprocess.run(["git", "-C", tmp, "init", "-q"], check=True, capture_output=True)
            self.assertEqual(bp.git_dirty(tmp), [])
            with open(os.path.join(tmp, "new file.txt"), "w") as f:
                f.write("x")
            self.assertEqual(bp.git_dirty(tmp), ['"new file.txt"'])
        finally:
            os.environ.clear()
            os.environ.update(old)
        self.assertIn("srv.build.chk.no_git", json.loads(read(os.path.join(ROOT, "ui", "web", "lang", "ko.json"))))

    def test_product_without_workers_has_no_workers_folder(self):
        import shutil
        import tempfile
        import build_product as bp  # noqa: PLC0415
        tmp = tempfile.mkdtemp(prefix="nowk")
        self.addCleanup(shutil.rmtree, tmp, True)
        self.assertEqual(bp.staged_workers(tmp), [])
        os.makedirs(os.path.join(tmp, "workers", "cam"))
        self.assertEqual(bp.staged_workers(tmp), ["cam"])

    def test_listing_goes_through_the_helpers(self):
        """깨 보기 짝: 고치기 전 글자(직접 listdir·check=True 로 git status)가 돌아오면 실패"""
        text = read(os.path.join(ROOT, "dev", "build_product.py"))
        self.assertNotIn('os.listdir(os.path.join(stage, "workers"))', text)
        self.assertIsNone(re.search(r'"status", "--porcelain"\], check=True', text))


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

    def test_extra_file_and_symlink_are_refused(self):
        """목록(SHA256SUMS) 밖 파일이나 심볼릭 링크를 묶음에 끼워 넣으면 거절(기준 S16)"""
        self.pin()
        evil = os.path.join(self.stage, "workers", "evil", "workspace", "prepare.sh")
        os.makedirs(os.path.dirname(evil), exist_ok=True)
        with open(evil, "w") as f:
            f.write("#!/bin/bash\n")
        r = self.verify(self.stage)
        self.assertEqual(r.returncode, 1)
        self.assertIn("unexpected file", r.stderr)
        os.remove(evil)
        os.symlink("/etc/passwd", os.path.join(self.stage, "bin", "link"))
        r = self.verify(self.stage)
        self.assertEqual(r.returncode, 1)
        self.assertIn("symlink", r.stderr)

    def test_build_clock_is_always_utc(self):
        """SOURCE_DATE_EPOCH 유무와 무관하게 UTC 기준이라 지역 시간대 때문에 판 순서가 뒤집히지 않는다"""
        import time
        old = os.environ.pop("SOURCE_DATE_EPOCH", None)
        try:
            t0 = int(time.time())
            a = time.strftime("%Y%m%d-%H%M", self.bp.build_clock())
            os.environ["SOURCE_DATE_EPOCH"] = str(t0)
            b = time.strftime("%Y%m%d-%H%M", self.bp.build_clock())
            self.assertEqual(a[:8], b[:8])  # 같은 UTC 날짜(시간대 차이로 9시간 어긋나지 않음)
        finally:
            if old is None:
                os.environ.pop("SOURCE_DATE_EPOCH", None)
            else:
                os.environ["SOURCE_DATE_EPOCH"] = old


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
