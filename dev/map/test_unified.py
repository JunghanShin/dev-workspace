"""통합 연결도(unified·pygraph·js_ast·observed·mapview) 시험: 정답 조각 + 양방향 사보타주.

  python3 -m unittest dev/map/test_unified.py
JS 사보타주는 acorn 이 있는 node 가 필요하다: 맥에 없으면 리눅스 컨테이너로 돌린다
  DWMAP_DOCKER=<컨테이너> DWMAP_DOCKER_OUT=<컨테이너 /out 에 붙은 맥 폴더> — 둘 다 없으면 건너뜀.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import inventory  # noqa: E402
import mapview  # noqa: E402
import observed  # noqa: E402
import unified  # noqa: E402

INV = inventory.Inventory()


def names(U, how=None):
    """정적 선(실행 기록에서 온 observed 선은 빼고 — 정답 조각이 정적 규칙을 재도록)"""
    return {(U.nodes[a].get("name"), U.nodes[b].get("name")) for (a, b, k) in U.edges
            if a in U.nodes and b in U.nodes and (k == how if how else k != "observed")}


class Pieces(unittest.TestCase):
    """정답 조각 — 각 줄은 손으로 연 실제 자리."""

    @classmethod
    def setUpClass(cls):
        cls.U = mapview.load()

    def test_every_our_file_is_a_node(self):
        ours = [p for p, f in INV.files.items() if f.kind == "ours"]
        self.assertEqual([p for p in ours if unified.file_id(p) not in self.U.nodes], [])

    def test_shell_function_call(self):
        # dev/e2e-product.sh:247 replay_running() { [[ "$(replay_field actual_state)" == running ]]; }
        self.assertIn(("replay_running", "replay_field"), names(self.U, "name"))

    def test_shell_script_call(self):
        # dev/check.sh 가 dev/test_workers.py 를 돌린다
        self.assertIn(("dev/check.sh::<module>", "dev/test_workers.py::<module>", "script_ref"), self.U.edges)

    def test_cmake_builds(self):
        # gateway/CMakeLists.txt:32 add_library(gw_lib STATIC lib/libworker/src/thread.cpp) — 사본은 원본 노드로
        self.assertIn(("gateway/CMakeLists.txt::<module>", "workers/_template/lib/libworker/src/thread.cpp::<module>", "builds"),
                      self.U.edges)

    def test_python_inner_function_node(self):
        # manager/test_manager_accept.py Env.wait_state 안 def check
        self.assertIn("manager/test_manager_accept.py::Env.wait_state.<locals>.check", self.U.nodes)
        self.assertIn(("manager/test_manager_accept.py::Env.wait_state",
                       "manager/test_manager_accept.py::Env.wait_state.<locals>.check", "defines"), self.U.edges)

    def test_python_local_type_via_return(self):
        # e = self.env({...}).start(); e.ok(...) — env 가 Env 를 돌려주고 start 가 self 를 돌려준다
        self.assertIn(("Accept.test_presets", "Env.ok"), names(self.U, "local"))

    def test_js_ctx_call(self):
        # ui/web/panels/board/panel.js:56 ctx.remote("processes") → shell.js 의 remote
        hit = [a for (a, b, k) in self.U.edges if k == "ctx" and a.startswith("ui/web/panels/board/panel.js")
               and b == "ui/web/shell.js::remote"]
        self.assertTrue(hit)

    def test_js_dynamic_import_tabs(self):
        hit = {b for (a, b, k) in self.U.edges if k == "dynamic" and a.startswith("ui/web/panels/workspace/panel.js")}
        self.assertIn("ui/web/panels/workspace/tabs/logs.js::default.mount", hit)

    def test_channel_node_between_functions(self):
        cid = "통로:op:set_autostart"
        gives = {a for (a, b, k) in self.U.chan_edges if b == cid and k == "give"}
        takes = {b for (a, b, k) in self.U.chan_edges if a == cid and k == "take"}
        self.assertTrue(any(g.startswith("c:") for g in gives))  # manager/src/app.cpp 의 처리 함수
        self.assertTrue(takes)

    def test_launch_reaches_main(self):
        hit = [b for (a, b, k) in self.U.chan_edges if k == "entry" and a == "통로:launch:gateway"]
        self.assertTrue(hit)

    def test_observed_ledger_fresh(self):
        r = observed.check(mapview.load(with_observed=False))
        self.assertEqual((len(r["stale"]), len(r["now_static"])), (0, 0))

    def test_path_query(self):
        self.assertNotEqual(mapview.path(self.U, "ui/web/panels/board/panel.js::<module>", "ui/web/shell.js::remote"), "길 없음")

    def test_unused_export_is_public_api(self):
        # ui/web/kit.js:328 export function block — 저장소 안 부르는 곳 없음(README 만): 사용자 패널용 공개 입구
        o = mapview.orphans(self.U)
        self.assertIn("ui/web/kit.js::block", o["public_api"])
        # workspace_worker.py:114 Heartbeat.watchdog — 워커 폴더에 복사해 쓰는 도우미의 공개 메서드
        self.assertTrue(any(self.U.nodes[n]["name"] == "Heartbeat.watchdog" for n in o["public_api"]))
        # 반대쪽: export 아닌 kit 안 함수·C++ 의 안 쓰이는 함수는 공개 입구가 아니다
        self.assertFalse(any(self.U.nodes[n].get("lang") == "cpp" for n in o["public_api"]))
        self.assertTrue(all(self.U.nodes[n]["file"] in ("ui/web/kit.js", "ui/web/streams.js", "ui/web/i18n.js",
                                                         "workers/_template/python/workspace_worker.py") for n in o["public_api"]))


    def test_cpp_implicit_dtor_and_template_member(self):
        # manager/src/store.cpp StoreThread 는 BoundedQueue 멤버를 가진다: 소멸자 몸 뒤 멤버 소멸(암묵)
        e = names(self.U)
        self.assertIn(("pm::StoreThread::~StoreThread", "worker::BoundedQueue::~BoundedQueue<T>"), e)
        # stage.hpp:198 Input<T>::wake_fd 의 q_.wake_fd() — 틀 안 의존 부르기를 틀의 같은 이름 메서드로
        self.assertIn(("worker::Input::wake_fd", "worker::BoundedQueue::wake_fd"), e)

    def test_channel_site_line_after_blank_and_comment(self):
        # dev/workspace-dev.sh 의 MGR_BIN="${WORKSPACE_MANAGER_BIN:-}" — 빈 줄·주석 뒤라도 그 줄에, 함수 밖(<module>)에 붙는다
        with open(os.path.join(inventory.ROOT, "dev/workspace-dev.sh"), encoding="utf-8") as fh:
            want = 1 + next(i for i, ln in enumerate(fh) if ln.startswith('MGR_BIN="${WORKSPACE_MANAGER_BIN'))
        import channels
        sites = [s for s in channels.build(INV).ch["env"].sites
                 if s.path == "dev/workspace-dev.sh" and s.name == "WORKSPACE_MANAGER_BIN" and s.role == "take"]
        self.assertEqual([s.line for s in sites], [want])
        takers = {b for (a, b, k) in self.U.chan_edges if a == "통로:env:WORKSPACE_MANAGER_BIN" and k == "take"}
        self.assertIn("dev/workspace-dev.sh::<module>", takers)
        self.assertNotIn("dev/workspace-dev.sh::start", takers)

    def test_strip_keeps_lines(self):
        import channels_base as cb
        t = "a=1\n\n# 주석\nb=2  # 끝 주석\n\n\n    # 들여쓴 주석\nc=3\n"
        for strip in (cb.strip_sh, cb.strip_py):
            u = strip(t)
            self.assertEqual(u.count("\n"), t.count("\n"))
            self.assertEqual(cb._ln(u, u.index("c=3")), 8)

    def test_module_trial_skips_ctor_dtor_entry(self):
        r = mapview.module_trial(self.U)
        moved = {self.U.nodes[fn]["name"] for m in r.values() for (fn, _to, _a, _b) in m.get("move", [])}
        self.assertTrue(moved)
        self.assertFalse([f for f in moved if "::~" in f or f.endswith("default.mount") or f == "main"])

    def test_js_trace_counts_static_pair(self):
        import js_trace
        # shell.js 안에서 kit.js 를 부르는 정적 선 하나를 골라, 기록 한 줄로 '실행이 지난 정적 선' 1 이 되는지
        js = {n for n, v in self.U.nodes.items() if v.get("lang") == "js" and v.get("kind") != "file"}
        a, b = next((a, b) for (a, b, k) in sorted(self.U.edges) if k != "defines" and a in js and b in js
                    and a.startswith("ui/web/shell.js::") and b.startswith("ui/web/kit.js::"))
        na, nb = self.U.nodes[a], self.U.nodes[b]
        site = next(ln for ln in range(na["line"], na["end"] + 1) if self.U.node_at(na["file"], ln) == a and
                    not any(self.U.nodes[x]["line"] == ln for x in js if self.U.nodes[x]["file"] == na["file"] and x != a))
        r = js_trace.compare(self.U, {"rec": [f"{na['file']}:{site}|{nb['file']}:{nb['line']}"],
                                      "ran": [f"{nb['file']}:{nb['line']}"]}, INV)
        self.assertEqual((r["ran"], r["run"]), (1, 1))
        self.assertIn(r["static_seen"] + r["run_only"], (1,))


    def test_cpp_alias_base_and_generic_lambda(self):
        e = names(self.U)
        # processor/src/module.cpp:35 src_.subscribe — SamplePort 를 using 별칭(SourcePort)으로 상속한 source::Module 로 펼침
        self.assertIn(("processor::Module::attach", "source::Module::subscribe"), e)
        # host.cpp:726 none_of(stages_.begin(), …, [&](const auto& s) { s->name() }) — auto 매개변수를 범위 원소 형으로
        self.assertIn(("worker::Host::run", "worker::Stage::name"), e)
        # stage.hpp:177 Input<T> 초기화 목록 q_(opts_.queue, opts_.overflow) — 틀 안이라 안 풀린 생성자
        self.assertIn(("worker::Input::Input<T>", "worker::BoundedQueue::BoundedQueue<T>"), e)

    def test_path_through_shell_variable_and_for_list(self):
        import channels
        sites = {(s.path, s.name) for s in channels.build(INV).ch["path"].sites}
        self.assertIn(("gateway/nginx/apply.sh", "run/nginx/nginx.conf"), sites)  # dir="${…:-$data/run/nginx}" … "$dir/nginx.conf"
        self.assertIn(("workspace-start.sh", "config/mode"), sites)  # for f in config/mode …; do … "$DATA/$f"
        self.assertFalse([n for (_p, n) in sites if n.count("}") > n.count("{")])

    def test_topic_in_code_and_js_factory(self):
        import channels
        sites = {(s.path, s.name, s.role) for s in channels.build(INV).ch["topic"].sites}
        self.assertIn(("manager/src/app.cpp", "workers", "give"), sites)  # pub_.offer({"workers", …})
        self.assertIn(("gateway/src/mgr_cache.cpp", "system", "take"), sites)  # req["topics"] = Json::array({"workers", "system"})
        e = names(self.U)
        # shell.js:403 topPills.link.set(…) — topPills = { link: ui.pill(…) } 이고 pill 이 p.set 을 단 p 를 돌려줌
        self.assertIn(("renderTop", "pill.<locals>.p.set"), e)
        # overview.js:72 els.tHealth.set — els.tHealth = ui.tile(…), tile 은 readout(…) 을 그대로 돌려줌(연쇄)
        self.assertIn(("render", "readout.<locals>.r.set"), e)
        # overview.js:33 makeCard(ui, h, …) 안 ui.pill — 부르는 자리가 모두 ctx.ui 를 넘김
        self.assertIn(("makeCard", "pill"), e)

    def test_param_flow_python_js_cmake(self):
        e = names(self.U)
        # build_product.py:536 runner.sh(…) — compile_apps 의 runner 는 부르는 자리(647)가 Runner(…) if … else None 을 넘김
        self.assertIn(("compile_apps", "Runner.sh"), e)
        # test_manager_accept.py:372 self.envs.append(e) 뒤 tearDown 의 for e in self.envs: e.close()
        self.assertIn(("Accept.tearDown", "Env.close"), e)
        # test_rest_accept.py:741 self.srv, … = srv, … (생성자 매개변수) — Session(self.srv) 가 넘긴 형(Server)
        self.assertIn(("Session.json", "Server.json"), e)
        # test_rest_accept.py:1609 a, b = self.worker("x1"), self.worker("x2") → a.send
        self.assertIn(("StreamsMux.test_two_workers_tagged", "FakeStreamWorker.send"), e)
        # test_manager_accept.py:297 안쪽 함수 check() 의 self.status — 품은 메서드(Env.wait_state)의 self
        self.assertIn(("Env.wait_state.<locals>.check", "Env.status"), e)
        # shell.js:306 act(label, fn) 의 fn() — 부르는 자리(connections.js save 등)가 넘긴 람다
        self.assertIn(("act", "save.<locals>.λ@163"), e)
        # libworker CMakeLists.txt:72 가 만들어 넣는 코드가 worker::register_io_files 를 부름
        gen = {(a, b) for (a, b, k) in self.U.edges if k == "generated"}
        self.assertTrue(any(self.U.nodes[b].get("name") == "worker::register_io_files" for (_a, b) in gen))

    def test_cpp_dependent_member_chain(self):
        # stage.hpp:165 in_.q_.push(…) — 템플릿 안 의존 멤버 사슬: in_ 의 클래스에서 q_ 필드 형(BoundedQueue)을 찾는다
        self.assertIn(("worker::Input::Context::push", "worker::BoundedQueue::push"), names(self.U, "template_member"))

    def test_js_column_helpers(self):
        import js_trace
        v = {"line": 10, "end": 10, "col": 20, "end_col": 40}
        self.assertTrue(js_trace._contains(v, 10, 25))
        self.assertFalse(js_trace._contains(v, 10, 5))
        # 계측이 같은 줄 열 3 에 7글자를 넣었으면 계측 열 30 은 원본 23
        self.assertEqual(js_trace._orig_col({"f:10": [[3, 7]]}, "f:10", 30), 23)


class ChanTrace(unittest.TestCase):
    """통로 실행 대조(chan_cmp) — 기록 몇 줄로 대조 규칙을 본다."""

    def test_rows(self):
        import chan_cmp
        tmp = tempfile.mkdtemp(prefix="dwmap-chan-")
        self.addCleanup(shutil.rmtree, tmp, True)
        with open(os.path.join(tmp, "k-1-gateway.txt"), "w") as fh:
            fh.write("json\tsend\top=set_autostart\nopen\tfile\tcmd/config-manager.sock\nsig\ttake\t17\n"
                     "env\tget\tWORKSPACE_DATA\nenv\tget\tHOME\nmkey\tsend\tconfig_snapshots\n")
        with open(os.path.join(tmp, "k-2-bash.txt"), "w") as fh:
            fh.write("sig\ttake\t3\n")  # 셸이 받은 신호 — 우리 것 아님
        rows, procs = chan_cmp.compare(tmp, INV)
        r = {x["key"]: x for x in rows}
        self.assertEqual(procs, (2, 1))
        self.assertNotIn("set_autostart", r["op"]["unseen"])
        self.assertNotIn("run/cmd/*.sock", r["path"]["unseen"])  # 끝 두 마디로 비교
        self.assertNotIn("SIGCHLD", r["signal"]["unseen"])
        self.assertEqual(r["signal"]["run"], 1)  # bash 의 신호 3 은 세지 않음
        self.assertIn("HOME", r["env"]["run_only"]["system"])
        self.assertNotIn("config_snapshots", r["metric"]["unseen"])

    def test_shell_env_record_counts(self):
        import chan_cmp
        tmp = tempfile.mkdtemp(prefix="dwmap-chan-")
        self.addCleanup(shutil.rmtree, tmp, True)
        with open(os.path.join(tmp, "k-7-sh:workspace-start.sh.txt"), "w") as fh:
            fh.write("env\tget\tWORKSPACE_DATA\n")
        r = {x["key"]: x for x in chan_cmp.compare(tmp, INV)[0]}
        self.assertNotIn("WORKSPACE_DATA", r["env"]["unseen"])

    @unittest.skipUnless(os.environ.get("DWMAP_DOCKER"), "gcc·LD_PRELOAD 가 있는 리눅스 컨테이너 필요")
    def test_chan_hook_topics_and_unittest_module(self):
        # 스트림 묶음 {"topics": {주제: …}} 의 키, env … python3 -m unittest test_x 의 시험 이름이 기록된다
        box = os.environ["DWMAP_DOCKER"]
        sh = r"""
gcc -shared -fPIC -O1 -o /tmp/chk.so /src/dev/map/trace/chan_hook.c -ldl || exit 1
d=$(mktemp -d)
cat > $d/t.py <<'PY'
import socket
a, b = socket.socketpair()
a.send(b'{"seq": 1, "topics": {"fault": {"k": "}"}}, "events": []}')
b.recv(200)
PY
DWMAP_CHAN=$d LD_PRELOAD=/tmp/chk.so python3 $d/t.py
(cd $d && DWMAP_CHAN=$d LD_PRELOAD=/tmp/chk.so env X=1 python3 -m unittest nosuch_test_mod 2>/dev/null)
DWMAP_CHAN=$d LD_PRELOAD=/tmp/chk.so python3 -c 'import os; os.memfd_create("dwbus")'

cat $d/k-*; rm -rf $d
"""
        out = subprocess.run(["docker", "exec", "-i", box, "bash", "-s"], input=sh, capture_output=True, text=True).stdout
        self.assertIn("json\tsend\ttopic=fault", out, out)
        self.assertNotIn("topic=k", out)  # 둘째 깊이 키는 주제가 아니다
        self.assertIn("exec\trun\tnosuch_test_mod", out, out)
        self.assertIn("shm\topen\tdwbus", out, out)  # 데이터 버스(libframebus)는 memfd_create

    def test_data_bus_runtime_names(self):
        # 버스 소켓 자리 <종류>/<워커>.sock 의 종류 폴더가 data 실행 이름(default_socket(워커, "frames"))
        import collections
        import chan_cmp
        rows = collections.defaultdict(set)
        rows[("open", "file")] |= {"/home/t/run/frames/example.sock", "/home/t/run/stream/example.sock", "/etc/hosts"}
        rows[("shm", "open")].add("framebus")
        rows[("json", "recv")] |= {"topic=fault", "topic=additionalProperties", "topic=type"}
        d = chan_cmp.runtime_names(rows)["data"]
        self.assertIn("frames", d)
        self.assertIn("framebus", d)
        self.assertNotIn("run", d)
        # 밖 프로그램 실행(/usr/sbin/nginx)은 정적 ext:nginx 와 맞는다, 우리 이름과 섞이지 않는다
        ch = chan_cmp.C.ch["launch"] if hasattr(chan_cmp, "C") else None
        self.assertTrue(chan_cmp._match("launch", {"ext:nginx"}, ch, "/usr/sbin/nginx"))
        self.assertFalse(chan_cmp._match("launch", {"ext:nginx"}, ch, "nginx-helper"))
        t = chan_cmp.runtime_names(rows)["topic"]
        self.assertEqual(t, {"fault"})  # 스키마 낱말은 주제가 아니다

    @unittest.skipUnless(os.environ.get("DWMAP_DOCKER"), "bash 4.4+ 가 있는 리눅스 컨테이너 필요")
    def test_bash_env_hook_both_ways(self):
        # 내보낸 변수를 읽으면 기록, 안 내보낸 지역 변수는 기록 안 함(사보타주: export 를 빼면 사라진다)
        box = os.environ["DWMAP_DOCKER"]
        for export, want in (("export ", True), ("", False)):
            sh = ("d=$(mktemp -d); printf 'set -u\\n%sWORKSPACE_X=1\\necho $WORKSPACE_X\\n' > $d/t.sh; "
                  "DWMAP_CHAN=$d BASH_ENV=/src/dev/map/trace/chansh/bash_env.sh bash $d/t.sh >/dev/null; cat $d/k-* 2>/dev/null; rm -rf $d") % export
            out = subprocess.run(["docker", "exec", box, "bash", "-c", sh], capture_output=True, text=True).stdout
            self.assertEqual("env\tget\tWORKSPACE_X" in out, want, out)


class SabotageMeters(unittest.TestCase):
    """새 측정 규칙의 사보타주: 고치기 전 모양으로 되돌리거나 기록을 틀면 시험이 잡는다."""

    def test_old_strip_regex_shifts_lines(self):
        import re
        old = lambda t: re.sub(r"(?m)^\s*#[^\n]*|\s#\s[^\n]*", "", t)  # 고치기 전 strip_sh
        t = "a=1\n\n# 주석\nc=3\n"
        self.assertNotEqual(old(t).count("\n"), t.count("\n"))

    def test_chan_renamed_op_is_unseen(self):
        import chan_cmp
        tmp = tempfile.mkdtemp(prefix="dwmap-chan-")
        self.addCleanup(shutil.rmtree, tmp, True)
        with open(os.path.join(tmp, "k-1-gateway.txt"), "w") as fh:
            fh.write("json\tsend\top=set_autostartX\n")
        r = {x["key"]: x for x in chan_cmp.compare(tmp, INV)[0]}
        self.assertIn("set_autostart", r["op"]["unseen"])
        self.assertEqual(sum(len(v) for v in r["op"]["run_only"].values()), 1)

    def test_js_trace_reversed_pair_is_run_only(self):
        import js_trace
        U = mapview.load(with_observed=False)
        js = {n for n, v in U.nodes.items() if v.get("lang") == "js" and v.get("kind") != "file"}
        pairs = {(x, y) for (x, y, _k) in U.edges}

        def site_in(n):
            v = U.nodes[n]
            return next((ln for ln in range(v["line"] + 1, v["end"] + 1) if U.node_at(v["file"], ln) == n and
                         not any(U.nodes[x]["line"] == ln for x in js if U.nodes[x]["file"] == v["file"])), None)
        a, b, site = next((a, b, site_in(b)) for (a, b, k) in sorted(U.edges) if k != "defines" and a in js and b in js
                          and a.startswith("ui/web/shell.js::") and b.startswith("ui/web/kit.js::") and (b, a) not in pairs
                          and site_in(b))
        nb, na = U.nodes[b], U.nodes[a]
        r = js_trace.compare(U, {"rec": [f"{nb['file']}:{site}|{na['file']}:{na['line']}"], "ran": []}, INV)
        self.assertEqual((r["static_seen"], r["run_only"]), (0, 1))


class Sabotage(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="dwmap-usab-")
        cls.root = os.path.join(cls.tmp, "ws")
        subprocess.check_call(["git", "clone", "-q", "--shared", inventory.ROOT, cls.root])

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def edit(self, path, old, new):
        full = os.path.join(self.root, path)
        with open(full, encoding="utf-8") as fh:
            t = fh.read()
        self.assertIn(old, t)
        with open(full, "w", encoding="utf-8") as fh:
            fh.write(t.replace(old, new, 1))

        def undo():
            with open(full, "w", encoding="utf-8") as fh:
                fh.write(t)
        self.addCleanup(undo)

    def build(self):
        return unified.build(inventory.Inventory(self.root), cpp_json="/nonexistent", js_json="/nonexistent")

    def test_shell_rename_cuts_and_adds(self):
        self.assertIn(("replay_running", "replay_field"), names(self.build(), "name"))
        self.edit("dev/e2e-product.sh", 'replay_running() { [[ "$(replay_field actual_state)"',
                  'replay_running() { [[ "$(replay_fieldX actual_state)"')
        U = self.build()
        self.assertNotIn(("replay_running", "replay_field"), names(U, "name"))
        self.edit("dev/e2e-product.sh", "replay_restarts() { local n;", "replay_restarts() { replay_running; local n;")
        self.assertIn(("replay_restarts", "replay_running"), names(self.build(), "name"))

    def test_python_inner_call(self):
        self.edit("manager/test_manager_accept.py", "    def wait_state(self, wid, actual, timeout=15.0, **extra):",
                  "    def wait_state(self, wid, actual, timeout=15.0, **extra):\n        def zz_inner():\n            return 1\n"
                  "        zz_inner()")
        U = self.build()
        self.assertIn(("Env.wait_state", "Env.wait_state.<locals>.zz_inner"), names(U, "name"))

    def test_channel_cut(self):
        self.edit("manager/src/app.cpp", 'op == "set_autostart"', 'op == "set_autostart_x"')
        U = self.build()
        self.assertIn("통로:op:set_autostart_x", U.nodes)
        self.assertFalse([1 for (a, b, k) in U.chan_edges if a == "통로:op:set_autostart_x" and k == "take"])

    def test_js_ast_both_ways(self):
        js_files = [p for p, f in inventory.Inventory(self.root).files.items() if f.kind == "ours" and f.lang == "js"]
        ok = subprocess.run(["node", "-e", "require('acorn')"], capture_output=True).returncode == 0
        dock, out = os.environ.get("DWMAP_DOCKER"), os.environ.get("DWMAP_DOCKER_OUT")
        if not ok and not (dock and out):
            self.skipTest("acorn 있는 node 없음(DWMAP_DOCKER·DWMAP_DOCKER_OUT 도 없음)")

        def run():
            if ok:
                lst = os.path.join(self.tmp, "js.txt")
                open(lst, "w").write("\n".join(js_files))
                r = subprocess.run(["node", os.path.join(HERE, "js_ast.js"), self.root, lst], capture_output=True, text=True)
                return json.loads(r.stdout)
            box = tempfile.mkdtemp(prefix="jsab-", dir=out)
            try:
                for p in js_files:
                    os.makedirs(os.path.join(box, os.path.dirname(p)), exist_ok=True)
                    shutil.copy(os.path.join(self.root, p), os.path.join(box, p))
                shutil.copy(os.path.join(HERE, "js_ast.js"), os.path.join(box, "js_ast.js"))
                open(os.path.join(box, "js.txt"), "w").write("\n".join(js_files))
                cbox = "/out/" + os.path.relpath(box, out)
                r = subprocess.run(["docker", "exec", dock, "node", cbox + "/js_ast.js", cbox, cbox + "/js.txt"],
                                   capture_output=True, text=True)
                return json.loads(r.stdout)
            finally:
                shutil.rmtree(box, ignore_errors=True)

        def has(d, how):
            return any(e["how"] == how and e["src"].startswith("ui/web/panels/board/panel.js") and
                       e["dst"] == "ui/web/shell.js::remote" for e in d["edges"])
        self.assertTrue(has(run(), "ctx"))
        self.edit("ui/web/shell.js", "sub: it.key === key ? \"\" : sub, api, remote,", "sub: it.key === key ? \"\" : sub, api,")
        self.assertFalse(has(run(), "ctx"))  # ctx 에서 remote 를 빼면 패널의 ctx.remote() 선이 끊긴다


if __name__ == "__main__":
    unittest.main()
