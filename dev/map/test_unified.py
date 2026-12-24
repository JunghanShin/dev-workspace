"""통합 연결도(unified·pygraph·js_ast·observed·mapview) 시험: 정답 조각 + 양방향 사보타주.

  python3 -m unittest dev/map/test_unified.py
JS 사보타주는 acorn 이 있는 node 가 필요하다: 맥에 없으면 리눅스 컨테이너로 돌린다
  DWMAP_DOCKER=<컨테이너> DWMAP_DOCKER_OUT=<컨테이너 /out 에 붙은 맥 폴더> — 둘 다 없으면 건너뜀.
"""
import collections
import json
import os
import re
import shlex
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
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

    def test_js_trace_column_picks_inner_function(self):
        import js_trace
        # shell.js:544 한 줄에 ctx.history(바깥)·ctx.state(열 83) 두 함수 — 열을 단 기록은 안쪽 것을 고른다,
        # 열 없는 옛 기록은 부른 쪽에서 정적 선이 있는 쪽(panel.js refresh → ctx.state)
        a = "workers/_template/workspace/panel/panel.js::refresh"
        b = "ui/web/shell.js::route.<locals>.ctx.state"
        na, nb = self.U.nodes[a], self.U.nodes[b]
        site = next(ln for ln in range(na["line"], na["end"] + 1) if self.U.node_at(na["file"], ln) == a)
        for callee in (f"{nb['file']}:{nb['line']}:{nb['col']}", f"{nb['file']}:{nb['line']}"):
            r = js_trace.compare(self.U, {"rec": [f"{na['file']}:{site}|{callee}"], "ran": [callee]}, INV)
            self.assertEqual((r["static_seen"], r["run_only"]), (1, 0), callee)
        # 열이 바깥 함수를 가리키면 바깥 것(정적 선 없음 → 실행에만)
        callee = f"{nb['file']}:{nb['line']}:{self.U.nodes['ui/web/shell.js::route.<locals>.ctx.history']['col']}"
        r = js_trace.compare(self.U, {"rec": [f"{na['file']}:{site}|{callee}"], "ran": [callee]}, INV)
        self.assertEqual((r["static_seen"], r["run_only"]), (0, 1))


    def test_js_trace_merge_uses_each_runs_shift(self):
        import js_trace
        # 판마다 계측 글 길이가 달라 열 밀림이 다르다: 합칠 때 각자 표로 되돌린다(앞 판 30→23, 뒤 판은 그대로 30)
        a = {"rec": ["ui/web/kit.js:10:30|ui/web/kit.js:5"], "ran": ["ui/web/kit.js:5"], "shift": {"ui/web/kit.js:10": [[3, 7]]}}
        b = {"rec": ["ui/web/kit.js:10:30|ui/web/kit.js:5", "url:/kit.js:10:30|ui/web/kit.js:6"], "ran": ["ui/web/kit.js:6"], "shift": {}}
        m = js_trace.merge([a, b], INV)
        self.assertEqual(m["rec"], ["ui/web/kit.js:10:23|ui/web/kit.js:5", "ui/web/kit.js:10:30|ui/web/kit.js:5",
                                    "ui/web/kit.js:10:30|ui/web/kit.js:6"])
        self.assertEqual((m["shift"], m["ran"]), ({}, ["ui/web/kit.js:5", "ui/web/kit.js:6"]))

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
        self.assertIn(("gateway/src/mgr_cache.cpp", "manager", "take"), sites)  # req["topics"] = Json::array({"workers", "manager"})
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
        # test_io_output.py:230 check_status(c, …) — c 형은 두 단계 건너(check_reply 의 c ← 171 의 contract) → c.status.find
        self.assertIn(("check_status", "Named.find"), e)
        # test_rest_accept.py:641 for k in ("mgr", "w1", "w2"): T[k].close() — 칸 형들(FakeManager·FakeCommandWorker)의 공통 조상
        self.assertIn(("tearDownModule", "UnixServer.close"), e)
        # test_rest_accept.py:1577 for w in self.workers.values(): w.close() — 1586 self.workers[wid] = w(FakeStreamWorker)
        self.assertIn(("StreamsMux.tearDown", "FakeStreamWorker.close"), e)
        # test_rest_accept.py:1323 profile = oracle("profile") — 함수 안 import 한 모듈을 돌려줌 → profile.info
        self.assertIn(("Reads.test_workspace_info", "info"), e)
        # shell.js:306 act(label, fn) 의 fn() — 부르는 자리(connections.js save 등)가 넘긴 람다
        self.assertIn(("act", "save.<locals>.λ@163"), e)
        # libworker CMakeLists.txt:72 가 만들어 넣는 코드가 worker::register_io_files 를 부름
        gen = {(a, b) for (a, b, k) in self.U.edges if k == "generated"}
        self.assertTrue(any(self.U.nodes[b].get("name") == "worker::register_io_files" for (_a, b) in gen))

    def test_js_value_flow(self):
        e = names(self.U)
        # kit.js:228 box.set = (rs) => … 뒤 229 box.set(rows) — 지역 이름에 꽂은 메서드
        self.assertIn(("kvList", "kvList.<locals>.box.set"), names(self.U, "ownprop"))  # defines 선과 가르려고 칸을 정함
        # kit.js:392 p.set = ((orig) => (st) => …)(p.set) 뒤 p.set(state) — 곧바로 부른 함수가 돌려준 함수, orig 는 pill 의 p.set
        self.assertIn(("workerPill", "workerPill.<locals>.λ@392.<locals>.λ@392"), names(self.U, "returned"))
        self.assertIn(("workerPill.<locals>.λ@392.<locals>.λ@392", "pill.<locals>.p.set"), e)
        # kit.js:436 settingsButton(dlg) 의 dlg.show() — 패널이 넘긴 els.settings = ui.workerSettings(…) 의 d.show
        self.assertIn(("settingsButton.<locals>.{}.onClick", "workerSettings.<locals>.d.show"), e)
        # kit.js:887 const showDialog = d.show(덮기 전 dialog 의 것) → 888 showDialog()
        self.assertIn(("workerSettings.<locals>.d.show", "dialog.<locals>.d.show"), e)
        # streams.js:85 subscribe(id, hz, onLine) 가 { hz, onLine } 로 담아 둔 콜백 → 24 s.onLine(msg)
        self.assertIn(("deliver", "openFeed.<locals>.λ@36"), e)
        # 반대쪽: 같은 글 p.set 이라도 다른 이름(panelTabs 의 URLSearchParams p)은 아님, 덮어쓴 자기 자신으로 잇지 않음
        self.assertNotIn(("panelTabs.<locals>.root.set", "workerPill.<locals>.λ@392.<locals>.λ@392"), e)
        self.assertNotIn(("workerSettings.<locals>.d.show", "workerSettings.<locals>.d.show"), e)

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


    @unittest.skipUnless(os.environ.get("DWMAP_DOCKER"), "gcc·LD_PRELOAD·bash 가 있는 리눅스 컨테이너 필요")
    def test_signal_recorders_three_ways(self):
        # C(signal·sigaction, SIG_IGN 포함)·Python(signal.signal·alarm)·셸(trap) 세 기록기가 각각 신호를 남긴다
        box = os.environ["DWMAP_DOCKER"]
        sh = r"""
gcc -shared -fPIC -O1 -o /tmp/chk.so /src/dev/map/trace/chan_hook.c -ldl || exit 1
d=$(mktemp -d); e=$(mktemp -d); f=$(mktemp -d)
DWMAP_CHAN=$d LD_PRELOAD=/tmp/chk.so python3 -S -c 'import signal; signal.signal(signal.SIGPIPE, signal.SIG_IGN)'
DWMAP_CHAN=$e PYTHONPATH=/src/dev/map/trace/chanpy python3 -c 'import signal; signal.alarm(0)'
printf 'trap "true" EXIT
trap "" INT
echo x
' > $f/t.sh
DWMAP_CHAN=$f BASH_ENV=/src/dev/map/trace/chansh/bash_env.sh bash $f/t.sh >/dev/null
echo C; cat $d/k-* 2>/dev/null; echo P; cat $e/k-* 2>/dev/null; echo S; cat $f/k-* 2>/dev/null; rm -rf $d $e $f
"""
        out = subprocess.run(["docker", "exec", "-i", box, "bash", "-s"], input=sh, capture_output=True, text=True).stdout
        c = out.partition("\nP\n")[0]
        p = out.partition("\nP\n")[2].partition("S\n")[0]
        s = out.partition("\nP\n")[2].partition("S\n")[2]
        self.assertIn("sig\ttake\t13", c, out)   # SIG_IGN 도 신호를 다루는 자리
        self.assertIn("sig\ttake\t14", p, out)   # alarm = SIGALRM
        self.assertIn("sig\ttake\tEXIT", s, out)
        self.assertIn("sig\ttake\tINT", s, out)

    @unittest.skipUnless(os.environ.get("DWMAP_DOCKER"), "bash 4.4+ 가 있는 리눅스 컨테이너 필요")
    def test_bash_cfg_from_sourced_file(self):
        # . 로 읽은 설정 파일의 키(스크립트 글에 NAME= 없음)는 cfg get, 스크립트가 스스로 채운 이름(대입·read)은 안 적음
        box = os.environ["DWMAP_DOCKER"]
        sh = ("d=$(mktemp -d); printf 'WORKSPACE_Q=7\\n' > $d/b.env; "
              "printf '# WORKSPACE_Q=예시(사용법 주석)\\n. %s/b.env\\necho $WORKSPACE_Q\\nLOCALV=1\\necho $LOCALV\\nread -r RDV <<< x\\necho $RDV\\n' $d > $d/t.sh; "
              "DWMAP_CHAN=$d BASH_ENV=/src/dev/map/trace/chansh/bash_env.sh bash $d/t.sh >/dev/null; cat $d/k-* 2>/dev/null; rm -rf $d")
        out = subprocess.run(["docker", "exec", box, "bash", "-c", sh], capture_output=True, text=True).stdout
        self.assertIn("cfg\tget\tWORKSPACE_Q", out, out)
        self.assertNotIn("LOCALV", out)
        self.assertNotIn("RDV", out)

    def test_cfg_rows_count_as_env(self):
        import collections
        import chan_cmp
        rows = collections.defaultdict(set)
        rows[("cfg", "get")].add("WORKSPACE_HTTPS")
        self.assertIn("WORKSPACE_HTTPS", chan_cmp.runtime_names(rows)["env"])

    def test_signal_names_from_trap(self):
        # 셸 trap 의 이름(EXIT·INT)은 SIG 를 붙여 정적 이름(SIGEXIT·SIGINT)과 맞춘다, 소문자·숫자 섞인 글은 아니다
        import collections
        import chan_cmp
        rows = collections.defaultdict(set)
        rows[("sig", "take")] |= {"EXIT", "INT", "15", "foo"}
        g = chan_cmp.runtime_names(rows)["signal"]
        self.assertTrue({"SIGEXIT", "SIGINT", "SIGTERM"} <= g, g)
        self.assertNotIn("SIGfoo", g)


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
                for jf in ("js_ast.js", "js_ast_base.js"):
                    shutil.copy(os.path.join(HERE, jf), os.path.join(box, jf))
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
        # 탭 ctx 덮어쓰기(tabUi 의 panelHead): 덮은 메서드 이름을 바꾸면 탭의 ctx.ui.panelHead 는 kit.js 로 돌아간다
        cmd = "ui/web/panels/workspace/tabs/commands.js::default.mount"
        ov = "ui/web/panels/workspace/panel.js::tabUi.<locals>.{}.panelHead"

        def pairs(d):
            return {(e["src"], e["dst"]) for e in d["edges"]}
        p = pairs(run())
        self.assertIn((cmd, ov), p)
        # 표에 넣은 subscribe 끊기 함수(feeds[id] = f; f.off = subscribe(…)) → closeFeed 의 f.off()
        self.assertIn(("ui/web/system.js::closeFeed", "ui/web/streams.js::subscribe.<locals>.λ@92"), p)
        self.edit("ui/web/panels/workspace/panel.js", "    panelHead(o = {}) {", "    panelHeadZ(o = {}) {")
        self.edit("ui/web/system.js", "  feeds[id] = f;\n", "  feedsZ[id] = f;\n")
        p = pairs(run())
        self.assertNotIn((cmd, ov), p)
        self.assertIn((cmd, "ui/web/kit.js::panelHead"), p)
        self.assertNotIn(("ui/web/system.js::closeFeed", "ui/web/streams.js::subscribe.<locals>.λ@92"), p)
        # 표 행 객체: st.rows[path] = { …, show } 의 show 칸 이름을 바꾸면 refresh 의 r.show() 선이 끊긴다
        rs = ("ui/web/kit.js::workerSettings.<locals>.refresh", "ui/web/kit.js::workerSettings.<locals>.scalarRow.<locals>.λ@635")
        self.assertIn(rs, p)
        self.edit("ui/web/kit.js", "st.rows[path] = { row, err, show, has:", "st.rows[path] = { row, err, showZ: show, has:")
        self.assertNotIn(rs, pairs(run()))



class Round7(unittest.TestCase):
    """7회차 규칙: 정답 조각(손으로 연 실제 자리) + 양방향 사보타주(clone 사본만 고침)."""

    @classmethod
    def setUpClass(cls):
        cls.U = mapview.load(with_observed=False)
        cls.tmp = tempfile.mkdtemp(prefix="dwmap-r7-")
        cls.root = os.path.join(cls.tmp, "ws")
        subprocess.check_call(["git", "clone", "-q", "--shared", inventory.ROOT, cls.root])

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    edit = Sabotage.edit

    def add(self, path, text):
        full = os.path.join(self.root, path)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w") as fh:
            fh.write(text)
        subprocess.check_call(["git", "-C", self.root, "add", path])
        self.addCleanup(lambda: (subprocess.check_call(["git", "-C", self.root, "rm", "-q", "--cached", path]), os.remove(full)))

    def build(self):
        return unified.build(inventory.Inventory(self.root), cpp_json="/nonexistent", js_json="/nonexistent")

    def test_worker_fan_pieces(self):
        e = self.U.edges
        # dev/workspace-dev.sh:74-76 for wdir in "$ROOT"/workers/*/ … == _* ]] && continue … prep="${wdir}workspace/prepare.sh"
        self.assertIn(("dev/workspace-dev.sh::<module>", "workers/replay/workspace/prepare.sh::<module>", "script_fan"), e)
        self.assertNotIn(("dev/workspace-dev.sh::<module>", "workers/_template/workspace/prepare.sh::<module>", "script_fan"), e)
        # dev/new-worker.sh: 틀(_template)을 새 워커 폴더로 복사한 뒤 그 폴더의 prepare/install — 복사로 이어진 글자 폴더
        self.assertIn(("dev/new-worker.sh::<module>", "workers/_template/workspace/prepare.sh::<module>", "script_fan"), e)
        # dev/e2e-product.sh unpack: "$inst/install.sh" — 워커 install.sh 가 아니라 하나뿐인 비워커 후보
        self.assertIn(("dev/e2e-product.sh::unpack", "install/product/install.sh::<module>", "script_ref"), e)
        self.assertFalse([1 for (a, b, k) in e if a == "dev/e2e-product.sh::unpack" and b.startswith("workers/")])
        # libworker/CMakeLists.txt:15·17 set(WORKER_INTEGRATION …) 두 갈래 → ${WORKER_INTEGRATION}
        for f in ("src/workspace/workspace.cpp", "src/standalone.cpp", "tools/worker-cli.cpp"):
            self.assertIn(("workers/_template/lib/libworker/CMakeLists.txt::<module>",
                           "workers/_template/lib/libworker/" + f + "::<module>", "builds"), e)

    def test_worker_fan_sabotage(self):
        tmpl = ("dev/workspace-dev.sh::<module>", "workers/_template/workspace/prepare.sh::<module>", "script_fan")
        self.assertNotIn(tmpl, self.build().edges)
        self.edit("dev/workspace-dev.sh", '[[ "$(basename "$wdir")" == _* ]] && continue', "true")
        self.assertIn(tmpl, self.build().edges)  # 틀 건너뛰기를 빼면 틀로도 간다

    def test_fan_and_redirect_both_ways(self):
        self.add("dev/zz_fan.sh", 'for w in workers/*/; do bash "$w/workspace/prepare.sh"; done\n')
        e = self.build().edges
        self.assertIn(("dev/zz_fan.sh::<module>", "workers/replay/workspace/prepare.sh::<module>", "script_fan"), e)
        self.add("dev/zz_red.sh", 'for w in workers/*/; do echo x > "$w/workspace/prepare.sh"; done\n')
        e = self.build().edges
        self.assertFalse([1 for (a, b, k) in e if a == "dev/zz_red.sh::<module>" and k in ("script_fan", "script_ref")])

    def test_cmake_expand_sabotage(self):
        sa = ("workers/_template/lib/libworker/CMakeLists.txt::<module>",
              "workers/_template/lib/libworker/src/standalone.cpp::<module>", "builds")
        self.edit("workers/_template/lib/libworker/CMakeLists.txt", "set(WORKER_INTEGRATION src/standalone.cpp)",
                  "set(WORKER_INTEGRATION src/zz_none.cpp)")
        U = self.build()
        self.assertNotIn(sa, U.edges)
        self.assertIn(("workers/_template/lib/libworker/CMakeLists.txt::<module>",
                       "workers/_template/lib/libworker/src/workspace/workspace.cpp::<module>", "builds"), U.edges)

    def test_bundle_paths_both_ways(self):
        import channels

        def roles(inv, name):
            return {(s.role, s.path) for s in channels.build(inv).ch["path"].sites if s.name == name}
        r = roles(INV, "PRODUCT_LOGIN")
        # build_product.py:410 for name, val in (("PRODUCT_NAME", …), …): open(os.path.join(stage, name)
        # install/product/install.sh:223 "$HERE/PRODUCT_LOGIN"
        self.assertIn(("give", "dev/build_product.py"), r)
        self.assertIn(("take", "install/product/install.sh"), r)
        self.assertFalse([s for s in channels.build(INV).ch["launch"].sites if s.name.endswith((".tar.gz", ".tgz"))])
        self.edit("dev/build_product.py", '("PRODUCT_LOGIN"', '("PRODUCT_LOGINZ"')
        r = roles(inventory.Inventory(self.root), "PRODUCT_LOGIN")
        self.assertNotIn(("give", "dev/build_product.py"), r)  # 주는 이름을 바꾸면 받기만 남는다

    def test_chan_cmp_mktemp_and_system(self):
        import chan_cmp
        tmp = tempfile.mkdtemp(prefix="dwmap-chan7-")
        self.addCleanup(shutil.rmtree, tmp, True)

        def run(paths):
            with open(os.path.join(tmp, "k-1-x.txt"), "w") as fh:  # chan_hook: open file <끝 두 마디>
                fh.write("".join("open\tfile\t%s\n" % p for p in paths))
            return {x["key"]: x for x in chan_cmp.compare(tmp, INV)[0]}["path"]
        r = run(["tmp/cgcheck-q1W2e3", "sys/socket.h", "x/.gitignore", "d/.a.zz.tmp.1524"])
        self.assertNotIn("tmp/cgcheck-XXXXXX", r["unseen"])  # mktemp 이름틀 = 실제 임시 이름
        self.assertIn("sys/socket.h", r["run_only"]["system"])
        self.assertIn("x/.gitignore", r["run_only"]["system"])
        self.assertNotIn("d/.a.zz.tmp.1524", r["run_only"]["system"])  # 우리 임시 이름은 시스템 칸에 숨지 않는다
        r = run(["tmp/cgcheck"])
        self.assertIn("tmp/cgcheck-XXXXXX", r["unseen"])  # 이름틀이 아닌 다른 이름은 맞지 않는다

    def test_env_get_unset_counts(self):
        import collections
        import chan_cmp
        rows = collections.defaultdict(set)
        rows[("env", "get_unset")].add("WORKSPACE_HEALTH_WAIT")
        self.assertIn("WORKSPACE_HEALTH_WAIT", chan_cmp.runtime_names(rows)["env"])
        rows = collections.defaultdict(set)
        rows[("env", "set")].add("WORKSPACE_HEALTH_WAIT")
        self.assertNotIn("WORKSPACE_HEALTH_WAIT", chan_cmp.runtime_names(rows)["env"])

    def test_env_unset_only_is_not_run_only(self):
        # 값 없이만 읽은 이름은 실행에만 칸에 오르지 않고(셸 지역 ${CONN:-}), 정적 이름이면 지난 것으로 센다
        import chan_cmp
        tmp = tempfile.mkdtemp(prefix="dwmap-chan7u-")
        self.addCleanup(shutil.rmtree, tmp, True)
        with open(os.path.join(tmp, "k-1-python3.txt"), "w") as fh:
            fh.write("env\tget_unset\tWORKSPACE_HEALTH_WAIT\nenv\tget_unset\tZZCONN\nenv\tget\tZZREAL\n")
        r = {x["key"]: x for x in chan_cmp.compare(tmp, INV)[0]}["env"]
        allrun = {v for vs in r["run_only"].values() for v in vs}
        self.assertNotIn("WORKSPACE_HEALTH_WAIT", r["unseen"])
        self.assertNotIn("ZZCONN", allrun)
        self.assertIn("ZZREAL", allrun)

    def test_js_trace_own_object_method(self):
        # {}.onchange 같은 객체 메서드 안 λ 도 제 함수의 것(rsplit ".<locals>.")
        c = "ui/web/kit.js::listEditor.<locals>.{}.onchange.<locals>.λ@10"
        self.assertEqual(c.rsplit(".<locals>.", 1)[0], "ui/web/kit.js::listEditor.<locals>.{}.onchange")

    def test_js_override_and_table_pieces(self):
        with open(os.path.join(inventory.ROOT, "docs/audit/js_graph.json")) as fh:
            d = json.load(fh)
        e = {(x["src"], x["dst"], x["how"]) for x in d["edges"]}
        # panels/workspace/panel.js:16 tabUi(ui) 가 Object.assign({}, ui, { panelHead … }) — 탭의 ctx.ui.panelHead 는 덮은 쪽
        self.assertIn(("ui/web/panels/workspace/tabs/commands.js::default.mount",
                       "ui/web/panels/workspace/panel.js::tabUi.<locals>.{}.panelHead", "ctx"), e)
        self.assertNotIn(("ui/web/panels/workspace/tabs/commands.js::default.mount", "ui/web/kit.js::panelHead", "ns"), e)
        # system.js closeFeed: 표에 넣어 둔 subscribe 의 끊기 함수를 꺼내 부른다
        self.assertIn(("ui/web/system.js::closeFeed", "ui/web/streams.js::subscribe.<locals>.λ@92", "returned"), e)

    def test_js_trace_panel_url_like_gateway(self):
        # 게이트웨이 worker_panel_dirs: panel.json 의 id(없으면 폴더 이름) — 틀(_template)의 패널 id 는 example
        import js_trace
        self.assertEqual(js_trace._url_file(INV, "/panels/example/panel.js"), "workers/_template/workspace/panel/panel.js")
        self.assertEqual(js_trace._url_file(INV, "/panels/replay/panel.js"), "workers/replay/workspace/panel/panel.js")
        self.assertEqual(js_trace._url_file(INV, "/panels/board/panel.js"), "ui/web/panels/board/panel.js")
        # 작업 사본에만 있는 시험 패널(kitw)은 같은 이름 파일이 있어도 저장소 노드로 돌리지 않는다
        self.assertTrue(js_trace._url_file(INV, "/panels/kitw/panel.js").startswith("outside:"))

    def test_js_row_table_piece(self):
        # kit.js:568 refresh 의 for (const [path, r] of Object.entries(st.rows)) … r.show() → kit.js:636 st.rows[path] = { …, show }
        with open(os.path.join(inventory.ROOT, "docs/audit/js_graph.json")) as fh:
            e = {(x["src"], x["dst"], x["how"]) for x in json.load(fh)["edges"]}
        self.assertIn(("ui/web/kit.js::workerSettings.<locals>.refresh",
                       "ui/web/kit.js::workerSettings.<locals>.scalarRow.<locals>.λ@635", "table"), e)

    @unittest.skipUnless(os.environ.get("DWMAP_DOCKER"), "bash 4.4+ 가 있는 리눅스 컨테이너 필요")
    def test_bash_env_assign_head_environ_unset(self):
        # 글 안(메시지 따옴표·주석 뒤)의 NAME= 는 대입이 아니다 → 바깥 설정 값으로 기록, awk ENVIRON["X"] 는 env get,
        # ${X:-기본} 에서 X 가 없으면 get_unset. 사보타주: 진짜 대입(줄 머리 NAME=)·안 내보낸 이름·소문자는 안 적는다
        box = os.environ["DWMAP_DOCKER"]
        sh = r"""
d=$(mktemp -d)
printf 'WSB_X=1
' > $d/c.env
cat > $d/t.sh <<'S'
. "$(dirname "$0")/c.env"
echo "set WSB_X=2 later" "$WSB_X"
LOCALZ=1; echo "$LOCALZ"
export AWKV=1; awk 'BEGIN{print ENVIRON["AWKV"]}' </dev/null
NOTEXP=1; awk 'BEGIN{print ENVIRON["NOTEXP"]}' </dev/null
echo "${UNSETQ:-d} ${lowerq:-d}"
S
DWMAP_CHAN=$d BASH_ENV=/src/dev/map/trace/chansh/bash_env.sh bash $d/t.sh >/dev/null; cat $d/k-* 2>/dev/null; rm -rf $d
"""
        out = subprocess.run(["docker", "exec", "-i", box, "bash", "-s"], input=sh, capture_output=True, text=True).stdout
        self.assertIn("cfg\tget\tWSB_X", out, out)
        self.assertIn("env\tget\tAWKV", out, out)
        self.assertIn("env\tget_unset\tUNSETQ", out, out)
        for n in ("LOCALZ", "NOTEXP", "lowerq"):
            self.assertNotIn(n, out)



class Round8(unittest.TestCase):
    """8회차 규칙: 측정기 오분류 고침(nginx 끝 ;·바깥 서버·머리 글 경로·마디 안 :x·REST 주소 꼴 파일 경로·명령 머리 이름)과
    기록기 새 훅(stat·access·mkdir·rename·symlink·opendir·bind·fopen64·execv). 정답 조각 + 양방향 사보타주(clone 사본만 고침)."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="dwmap-r8-")
        cls.root = os.path.join(cls.tmp, "ws")
        subprocess.check_call(["git", "clone", "-q", "--shared", inventory.ROOT, cls.root])

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    edit = Sabotage.edit

    def ch(self, key, inv=None):
        import channels
        C = channels.build(inv or INV)
        return C, C.ch[key]

    def test_rest_nginx_semicolon_and_outside_host(self):
        C, c = self.ch("rest")
        names = {s.name for s in c.sites}
        # gateway/nginx/render.sh:117 proxy_pass http://gateway/api/auth/check;  — 끝 ; 는 nginx 문법
        self.assertIn(("/auth/check", "take", "gateway/nginx/render.sh"), {(s.name, s.role, s.path) for s in c.sites})
        self.assertFalse([n for n in names if n.endswith(";")])
        # render.sh:148 위성 타일 https://server.arcgisonline.com/ArcGIS/... — 바깥 서버, 게이트웨이 REST 아님
        self.assertFalse([n for n in names if "ArcGIS" in n])
        self.assertIn(("gateway/nginx/render.sh", 148), {(p, ln) for p, ln, _ in c.generic["sh.바깥서버주소"]})
        self.edit("gateway/nginx/render.sh", "proxy_pass http://gateway/api/auth/check;", "proxy_pass http://gateway/api/auth/checkq;")
        self.edit("gateway/nginx/render.sh", "https://server.arcgisonline.com/ArcGIS", "https://10.1.2.3/ArcGIS")
        names = {s.name for s in self.ch("rest", inventory.Inventory(self.root))[1].sites}
        self.assertIn("/auth/checkq", names)      # 이름을 바꾸면 따라온다(; 없이)
        self.assertTrue([n for n in names if "ArcGIS" in n])  # 주소 숫자면(바깥 도메인 아님) 다시 REST 쪽 글

    def test_rest_prefix_literal(self):
        c = self.ch("rest")[1]
        # ui/web/shell.js:250 fetch("/api/remote/" + name + "?" …) — 그 아래 경로 전부
        self.assertIn(("/api/remote/*", "take", "ui/web/shell.js"), {(s.name, s.role, s.path) for s in c.sites})
        self.assertNotIn("/api/remote", {s.name for s in c.sites})
        self.edit("ui/web/shell.js", 'fetch("/api/remote/" + name', 'fetch("/api/remote/" , name')
        names = {(s.name, s.path) for s in self.ch("rest", inventory.Inventory(self.root))[1].sites}
        self.assertNotIn(("/api/remote/*", "ui/web/shell.js"), names)  # 뒤에 붙이는 + 가 없으면 머리 경로 아님

    def test_route_segment_wildcard(self):
        import channels
        m = channels._route_match
        self.assertTrue(m("/lang/ko.json", "/lang/:x.json"))
        self.assertTrue(m("/panels/board/lang/en.json", "/panels/:x/lang/:x.json"))
        self.assertTrue(m("/workers/e_busy/start", "/workers/e_:x/start"))
        self.assertFalse(m("/lang/ko.txt", "/lang/:x.json"))
        self.assertFalse(m("/workers/x_busy/start", "/workers/e_:x/start"))
        self.assertFalse(m("/lang/a/ko.json", "/lang/:x.json"))  # 마디 수가 다르면 아님

    def test_path_rest_tail_is_not_a_file(self):
        names = {s.name for s in self.ch("path")[1].sites}
        # gateway/core/ui_rules.cpp:151 path = "/logs/service" — REST /logs/service, ui/web/kit.js:876 `${base}/config/apply` — REST
        for n in ("logs/service", "records/commands", "config/apply"):
            self.assertNotIn(n, names)
        self.assertIn("run/tegrastats.line", names)  # 데이터 폴더 파일은 그대로(monitor/lib/sysmon/src/module.cpp:106)
        self.edit("gateway/core/ui_rules.cpp", 'path = "/logs/service";', 'path = "/logs/servicez";')
        names = {s.name for s in self.ch("path", inventory.Inventory(self.root))[1].sites}
        self.assertIn("logs/servicez", names)  # 게이트웨이 경로에 없는 글이면 파일 경로로 남는다(규칙이 REST 표를 본다)

    def test_cmd_prefix_name(self):
        import chan_cmp
        self.assertTrue(chan_cmp._match("cmd", {"err_"}, None, "err_busy"))
        self.assertFalse(chan_cmp._match("cmd", {"err_busy"}, None, "err_"))  # 실행 쪽 이름은 머리로 보지 않는다
        self.assertFalse(chan_cmp._match("cmd", {"err_"}, None, "erx_busy"))
        self.assertFalse(chan_cmp._match("cmd", {"stream.stop"}, None, "stream.stopx"))  # _ 로 끝나지 않으면 그대로

    @unittest.skipUnless(os.environ.get("DWMAP_DOCKER"), "gcc·LD_PRELOAD·bash·g++ 가 있는 리눅스 컨테이너 필요")
    def test_chan_hook_paths_without_open(self):
        # 셸 [[ -e ]](stat)·mkdir -p·ln -sfn + mv -T(symlink·rename)·Python bind·os.path.exists(stat64)·listdir(opendir)·
        # C++ ifstream/ofstream(fopen64)·execv 가 path·launch 줄을 남긴다. "."·빈 이름은 남기지 않는다
        box = os.environ["DWMAP_DOCKER"]
        sh = r"""
gcc -shared -fPIC -O1 -o /tmp/chk8.so /src/dev/map/trace/chan_hook.c -ldl || exit 1
w=$(mktemp -d); d=$(mktemp -d); cd $w
printf '#include <fstream>
#include <unistd.h>
int main(){std::ifstream f("run/tegrastats.line");std::ofstream o("q8/meta.json");char*a[]={(char*)"true",0};execv("/bin/true",a);}' > m.cpp
mkdir q8; g++ m.cpp -o m || exit 1
export DWMAP_CHAN=$d LD_PRELOAD=/tmp/chk8.so
bash -c '[[ -e state/workers.json.bak ]]; mkdir -p backups; ln -sfn rel current.new && mv -T current.new current'
python3 -c 'import socket,os; s=socket.socket(socket.AF_UNIX,socket.SOCK_DGRAM); s.bind("run_notify.sock"); os.path.exists("config/x8.json"); os.listdir("q8")'
./m
cat $d/k-* | sort -u; cd /; rm -rf $w $d
"""
        out = subprocess.run(["docker", "exec", "-i", box, "bash", "-s"], input=sh, capture_output=True, text=True).stdout
        for v in ("state/workers.json.bak", "backups", "current.new", "current", "run_notify.sock", "config/x8.json", "q8",
                  "run/tegrastats.line", "q8/meta.json"):
            self.assertIn("open\tfile\t" + v + "\n", out, out)
        self.assertIn("exec\trun\ttrue\n", out, out)
        self.assertNotIn("open\tfile\t\n", out)
        self.assertNotIn("open\tfile\t.\n", out)

    @unittest.skipUnless(os.environ.get("DWMAP_DOCKER"), "bash·python3 가 있는 리눅스 컨테이너 필요")
    def test_bash_env_does_not_change_start_shell(self):
        # 셸 기록기를 붙여도 시작 셸의 재시작 시간이 그대로다(기록기가 글 전체 패턴을 명령마다 대던 판은 이 시험을 깼다:
        # 이름 하나에 1~3 s 멈춘 사이 죽은 게이트웨이를 trap 안에서 알림 처리해 wait -n 이 못 깼다). 그리고 bash 스스로 두는
        # SECONDS 는 cfg(바깥 설정 값)가 아니다
        box = os.environ["DWMAP_DOCKER"]
        sh = r"""
d=$(mktemp -d); w=$(mktemp -d); cp -a /src/. $w/
cd $w && DWMAP_CHAN=$d BASH_ENV=/src/dev/map/trace/chansh/bash_env.sh timeout 200 python3 dev/test_workers.py StartShellRestarts 2>&1 | tail -1
echo REC; cat $d/k-*sh:* 2>/dev/null; cd /; rm -rf $d $w
"""
        out = subprocess.run(["docker", "exec", "-i", box, "bash", "-s"], input=sh, capture_output=True, text=True).stdout
        self.assertTrue(out.startswith("OK"), out)
        rec = out.partition("REC\n")[2]
        self.assertIn("env\tget\tWORKSPACE_GATEWAY_BIN", rec, out)
        self.assertNotIn("SECONDS", rec)

    @unittest.skipUnless(os.environ.get("DWMAP_DOCKER"), "python3 가 있는 리눅스 컨테이너 필요(1번이 좀비를 안 거두는 컨테이너)")
    def test_reaper_reaps_orphans(self):
        # 컨테이너 1번(sleep infinity)은 고아 좀비를 안 거둬 kill -0 이 '산다'로 읽는다 → e2e 고장 행렬 F09 가 거짓 실패.
        # reaper.py 아래에서는 setsid 로 띄우고 끝난 셸이 거둬져 kill -0 이 실패해야 한다(감싸개 없이는 그대로 산다 = 사보타주)
        box = os.environ["DWMAP_DOCKER"]
        sh = r"""
cat > /tmp/probe8r.sh <<'P'
p=$(bash -c 'setsid sleep 0.3 >/dev/null 2>&1 & echo $!'); sleep 1.5; kill -0 $p 2>/dev/null && echo ALIVE || echo GONE
P
echo "with: $(python3 /src/dev/map/linux/reaper.py bash /tmp/probe8r.sh)"
echo "without: $(bash /tmp/probe8r.sh)"; rm -f /tmp/probe8r.sh
"""
        out = subprocess.run(["docker", "exec", "-i", box, "bash", "-s"], input=sh, capture_output=True, text=True).stdout
        self.assertIn("without: ALIVE", out, out)  # 감싸개 없이는 좀비가 산다고 읽힘(이 시험이 그 상황을 만든다는 확인)
        self.assertIn("with: GONE", out, out)


class Round9(unittest.TestCase):
    """9차: 함수 실행 기록을 시험 밖 판(작업 사본·임시 폴더 사본·판이 지우는 임시 빌드)까지"""

    def test_rel_maps_copies_by_suffix(self):
        import trace_cmp
        self.assertEqual(trace_cmp._rel("/src/gateway/src/server.cpp"), "gateway/src/server.cpp")
        self.assertEqual(trace_cmp._rel("/root/ws/gateway/src/server.cpp"), "gateway/src/server.cpp")
        self.assertEqual(trace_cmp._rel("/tmp/tmpab12/logger/workspace_history.py"), "logger/workspace_history.py")
        # new-worker.sh 가 틀을 복사한 워커 → 틀
        self.assertEqual(trace_cmp._rel("/out/ws/workers/vidw/lib/libvideo/src/module.cpp"),
                         "workers/_template/lib/libvideo/src/module.cpp")
        # 저장소에 있는 워커는 그 워커 그대로(틀로 돌리지 않음)
        self.assertEqual(trace_cmp._rel("/root/ws/workers/replay/src/main.cpp"), "workers/replay/src/main.cpp")
        self.assertIsNone(trace_cmp._rel("/usr/include/c++/11/bits/stl_vector.h"))
        self.assertIsNone(trace_cmp._rel("<frozen importlib._bootstrap>"))

    def test_py_rows_absolute_paths(self):
        import trace_cmp
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        with open(os.path.join(d, "p-1-x.txt"), "w") as fh:
            fh.write("-\t0\t-\t/tmp/q/logger/workspace_history.py\t1\t<module>\tv\n")
            fh.write("/tmp/q/logger/workspace_history.py\t1\t<module>\t/tmp/q/logger/workspace_history.py\t85\tmain\td\n")
            fh.write("/tmp/q/logger/workspace_history.py\t85\tmain\t/usr/lib/python3.10/json/x.py\t1\tf\td\n")  # 밖 → 버림
        rows, n = trace_cmp.load_py_rows(d)
        self.assertEqual(n, 1)
        self.assertIn(("logger/workspace_history.py", 1, "<module>", "logger/workspace_history.py", 85, "main", "d"), rows)
        self.assertEqual(len(rows), 2, rows)

    def test_py_copy_by_unique_name_checks_line(self):
        # 다른 이름 폴더로 복사된 워커 틀은 저장소에 하나뿐인 이름으로 맞추되, 그 줄에 그 함수가 있을 때만. C++ 은 이 길 없음
        import trace_cmp
        w = "/tmp/ws-x/ws/workers/dev/workspace/workspace_worker.py"
        line = next(i for i, t in enumerate(open(os.path.join(HERE, "..", "..", "workers", "_template", "python",
                                                             "workspace_worker.py")), 1) if "class Heartbeat" in t)
        self.assertEqual(trace_cmp._py_path(w, line, "Heartbeat"), "workers/_template/python/workspace_worker.py")
        self.assertIsNone(trace_cmp._py_path(w, line + 1, "Heartbeat"))   # 줄이 다르면(이름만 같은 다른 파일) 버림
        self.assertIsNone(trace_cmp._py_path("/tmp/q/main.py", 1, "<module>"))  # 이름이 여럿인 파일
        self.assertIsNone(trace_cmp._rel(w))

    def test_copy_rel_drops_edited_copies(self):
        # 판이 고친 사본(differs)·지워진 새 워커의 고쳐 쓴 파일(gone + new-worker.sh 가 고치는 이름)은 저장소 노드에 안 붙인다
        import trace_cmp
        v = "/out/ws/workers/vidw/src/main.cpp"
        lib = "/tmp/nw-x/b/workers/probe/lib/libworker/src/host.cpp"
        main = "/tmp/nw-x/b/workers/probe/src/main.cpp"
        self.assertEqual(trace_cmp.copy_rel(v, {}), "workers/_template/src/main.cpp")  # 확인 기록이 없으면(옛 기록) 그대로
        self.assertIsNone(trace_cmp.copy_rel(v, {v: "differs"}))
        self.assertEqual(trace_cmp.copy_rel(v, {v: "same"}), "workers/_template/src/main.cpp")
        self.assertIsNone(trace_cmp.copy_rel(main, {main: "gone"}))
        self.assertEqual(trace_cmp.copy_rel(lib, {lib: "gone"}), "workers/_template/lib/libworker/src/host.cpp")
        self.assertEqual(trace_cmp.copy_rel("/src/gateway/src/main.cpp", {}), "gateway/src/main.cpp")

    def test_merge_dirs(self):
        import trace_cmp
        a, b, out = tempfile.mkdtemp(), tempfile.mkdtemp(), tempfile.mkdtemp()
        for x in (a, b, out):
            self.addCleanup(shutil.rmtree, x, True)
        json.dump({"rows": [{"callee": None, "site": None, "callee_obj": "x", "site_obj": "y", "procs": 1}],
                   "procs": {"gateway": 2}}, open(os.path.join(a, "sym.json"), "w"))
        json.dump({"rows": [{"callee": None, "site": None, "callee_obj": "z", "site_obj": "y", "procs": 1}],
                   "procs": {"gateway": 1, "sysmon": 1}}, open(os.path.join(b, "sym.json"), "w"))
        for d in (a, b):
            open(os.path.join(d, "p-7-t.txt"), "w").write("-\t0\t-\tdev/x.py\t1\tf\tv\n")  # 같은 pid 이름
        trace_cmp.merge(out, [a, b])
        m = json.load(open(os.path.join(out, "sym.json")))
        self.assertEqual(len(m["rows"]), 2)
        self.assertEqual(m["procs"], {"gateway": 3, "sysmon": 1})
        self.assertEqual(sorted(os.listdir(out)), ["p-0-7-t.txt", "p-1-7-t.txt", "sym.json"])

    def test_inlined_build_rows_count_nodes_not_edges(self):
        # 인라인 허용 최적화 빌드의 짝은 '돈 함수'로만 세고 선(정적에 없는 실행에만)으로는 안 센다. 표시를 지우면 실행에만이 는다
        import callgraph
        import trace_cmp
        g = callgraph.Graph()
        for n, (a, b) in {"A": (1, 10), "B": (20, 30), "C": (40, 50)}.items():
            g.node(n, name=n, file="x/y.cpp", line=a, end=b, module="m", lang="cpp", mangled="_Z" + n, kind="FUNCTION_DECL")
        g.edges[("A", "B", "direct")] += 1

        def rows(inl):
            return {"rows": [{"callee": ["_ZC", "C()", "/src/x/y.cpp", 41], "site": ["_ZA", "A()", "/src/x/y.cpp", 5],
                              "procs": 1, "inlined": inl}], "procs": {"t": 1}}
        s = trace_cmp.compare_cpp(g, rows(True))
        self.assertEqual((s["run_only"], s["shapes"].get("inlined_build.nodes_only")), (0, 1), s)
        self.assertNotIn("C", s["unran"])
        self.assertNotIn("A", s["unran"])
        s = trace_cmp.compare_cpp(g, rows(False))
        self.assertEqual(s["run_only"], 1)

    def test_tool_site_is_not_a_repo_node(self):
        # 판 도구 코드(dev/map 탐침 워커)의 main 이 링크 이름만 같은 저장소 다른 파일의 main 에 붙지 않는다 — 부른 저장소 함수는 돈 것으로
        import callgraph
        import trace_cmp
        g = callgraph.Graph()
        g.node("M", name="main", file="workers/replay/test/test_worker.cpp", line=1, end=9, module="m", lang="cpp", mangled="main",
               kind="FUNCTION_DECL")
        g.node("R", name="run", file="x/host.cpp", line=20, end=30, module="m", lang="cpp", mangled="_ZR", kind="FUNCTION_DECL")
        rows = {"rows": [{"callee": ["_ZR", "run()", "/src/x/host.cpp", 21],
                          "site": ["main", "main", "/src/dev/map/linux/probe_worker/main.cpp", 42], "procs": 1}], "procs": {"t": 1}}
        s = trace_cmp.compare_cpp(g, rows)
        self.assertEqual((s["run_only"], s["shapes"].get("site.tool")), (0, 1), s)
        self.assertNotIn("R", s["unran"])
        self.assertIn("M", s["unran"])
        # 같은 파일이면 링크 이름으로 찾는다(줄이 범위 밖인 정의)
        rows["rows"][0]["site"] = ["main", "main", "/src/workers/replay/test/test_worker.cpp", 99]
        s = trace_cmp.compare_cpp(g, rows)
        self.assertEqual(s["run_only"], 1, s)

    @unittest.skipUnless(os.environ.get("DWMAP_DOCKER"), "gcc·readelf 가 있는 리눅스 컨테이너 필요")
    def test_inlined_build_detected(self):
        # -O2 계측은 인라인 빌드로, 기록 판의 -fno-inline 을 더하면(func_env.sh 의 NOINL) 아니게, -O0 도 아니게
        box = os.environ["DWMAP_DOCKER"]
        sh = r"""
source /src/dev/map/linux/func_env.sh >/dev/null 2>&1
d=$(mktemp -d); cd $d; printf 'int f(int x){return x+1;}\nint main(){return f(0)-1;}\n' > t.cpp
for o in "-O2" "-O2 $NOINL" "-O0" "-O3 -O0"; do
  g++ $o -g -finstrument-functions t.cpp -o t 2>/dev/null -Wl,--unresolved-symbols=ignore-all
  echo "[$o] $(python3 -c 'import sys; sys.path.insert(0, "/src/dev/map"); import trace_cmp; print(trace_cmp._inlined_build("t"))')"
done; cd /; rm -rf $d
"""
        out = subprocess.run(["docker", "exec", "-i", box, "bash", "-s"], input=sh, capture_output=True, text=True).stdout
        self.assertIn("[-O2] True", out, out)
        self.assertRegex(out, r"\[-O2 -fno-inline[^\]]*\] False", out)
        self.assertIn("[-O0] False", out, out)
        self.assertIn("[-O3 -O0] False", out, out)

    @unittest.skipUnless(os.environ.get("DWMAP_DOCKER"), "gcc·cmake·addr2line 가 있는 리눅스 컨테이너 필요")
    def test_cyg_hook_temp_exe_symbolized_after_delete(self):
        # 판이 지운 /tmp 실행 파일도 기록기가 objs/ 에 둔 복사본으로 파일:줄까지 풀린다. 실행 파일은 실제 절대 경로로 남는다
        # (dladdr 은 ./lt 처럼 argv 그대로 — 판이 나중에 지우는 심볼릭 링크일 수 있다). 복사본을 지우면 못 푼다(사보타주)
        box = os.environ["DWMAP_DOCKER"]
        sh = r"""
T=$(mktemp -d /tmp/r9t-XXXXXX); export DWMAP_TRACE=$T/tr; mkdir -p $DWMAP_TRACE
gcc -O1 -fPIC -c /src/dev/map/trace/cyg_hook.c -o $T/h.o || exit 1
d=$(mktemp -d); cd $d; printf 'static int f(){return 1;}\nint main(){return f()-1;}\n' > t.cpp
g++ -g -finstrument-functions t.cpp $T/h.o -ldl -rdynamic -o t && ln -s t lt && ./lt; cd /; rm -rf $d
echo EXE; cut -d' ' -f3 $DWMAP_TRACE/c-* | sort -u
python3 /src/dev/map/trace_cmp.py symbolize $DWMAP_TRACE >/dev/null
echo SYM; python3 -c "import json,sys; print([r['callee'][1] for r in json.load(open(sys.argv[1]))['rows'] if r['callee'] and r['callee'][3]])" $DWMAP_TRACE/sym.json
rm -rf $DWMAP_TRACE/objs; python3 /src/dev/map/trace_cmp.py symbolize $DWMAP_TRACE >/dev/null
echo NOOBJ; python3 -c "import json,sys; print([r['callee'][1] for r in json.load(open(sys.argv[1]))['rows'] if r['callee'] and r['callee'][3]])" $DWMAP_TRACE/sym.json
rm -rf $T
"""
        out = subprocess.run(["docker", "exec", "-i", box, "bash", "-s"], input=sh, capture_output=True, text=True).stdout
        exe = out.partition("EXE\n")[2].partition("SYM")[0]
        self.assertTrue(all(x.startswith("/") for x in exe.split()), out)
        self.assertTrue(any(x.endswith("/t") for x in exe.split()) and not any(x.endswith("/lt") for x in exe.split()), out)  # 링크가 아니라 실제 파일
        sym = out.partition("SYM\n")[2].partition("NOOBJ")[0]
        self.assertIn("f()", sym, out)
        self.assertNotIn("f()", out.partition("NOOBJ\n")[2], out)

    @unittest.skipUnless(os.environ.get("DWMAP_DOCKER"), "gcc·addr2line 가 있는 리눅스 컨테이너 필요")
    def test_symbolize_prefers_recorded_copy(self):
        # 돈 뒤 같은 자리가 다른 실행 파일로 바뀌어도(판을 중간부터 다시 돌리며 사본을 새로 복사) 기록기가 둔 복사본으로 푼다
        box = os.environ["DWMAP_DOCKER"]
        sh = r"""
T=$(mktemp -d /tmp/r9s-XXXXXX); export DWMAP_TRACE=$T/tr; mkdir -p $DWMAP_TRACE
gcc -O1 -fPIC -c /src/dev/map/trace/cyg_hook.c -o $T/h.o
cd $T; printf 'static int dwmap_ran(){return 1;}\nint main(){return dwmap_ran()-1;}\n' > t.cpp
g++ -g -finstrument-functions t.cpp $T/h.o -ldl -rdynamic -o t && ./t
printf 'int other_a(){return 2;}\nint main(){return other_a()-2;}\n' > u.cpp; g++ -g u.cpp -o t   # 같은 자리, 다른 파일
python3 /src/dev/map/trace_cmp.py symbolize $DWMAP_TRACE >/dev/null
python3 -c "import json,sys; print('NAMES', sorted({r['callee'][1] for r in json.load(open(sys.argv[1]))['rows'] if r['callee']}))" $DWMAP_TRACE/sym.json
cd /; rm -rf $T
"""
        out = subprocess.run(["docker", "exec", "-i", box, "bash", "-s"], input=sh, capture_output=True, text=True).stdout
        self.assertIn("dwmap_ran()", out, out)

    @unittest.skipUnless(os.environ.get("DWMAP_DOCKER"), "python3 가 있는 리눅스 컨테이너 필요")
    def test_py_recorder_copies(self):
        # DWMAP_COPIES=1 이면 /src 밖 사본(시험이 임시 폴더에 복사한 logger)도 절대 경로로, 없으면 안 남는다(사보타주 짝)
        box = os.environ["DWMAP_DOCKER"]
        sh = r"""
for c in 1 0; do
  T=$(mktemp -d /tmp/r9p-XXXXXX); mkdir $T/tr; cp -a /src/logger $T/
  (cd $T && env DWMAP_TRACE=$T/tr PYTHONPATH=/src/dev/map/trace/py DWMAP_COPIES=$c python3 logger/workspace_history.py --dir /nonexist --id x --minutes 1 >/dev/null 2>&1)
  echo "copies=$c $(cat $T/tr/p-* 2>/dev/null | grep -c 'logger/workspace_history.py')"; rm -rf $T
done
"""
        out = subprocess.run(["docker", "exec", "-i", box, "bash", "-s"], input=sh, capture_output=True, text=True).stdout
        self.assertRegex(out, r"copies=1 [1-9]", out)
        self.assertIn("copies=0 0", out, out)

    @unittest.skipUnless(os.environ.get("DWMAP_DOCKER"), "python3 가 있는 리눅스 컨테이너 필요")
    def test_py_recorder_pth_once(self):
        # PYTHONPATH 를 덮어 띄운 자식도 func_all.sh 의 .pth 줄로 기록되고, PYTHONPATH 와 .pth 두 길이 겹쳐도 한 번만 건다
        box = os.environ["DWMAP_DOCKER"]
        with open(os.path.join(HERE, "linux", "func_all.sh")) as fh:
            pth = re.search(r"^PTH='(.*)'$", fh.read(), re.M).group(1)
        sh = r"""
T=$(mktemp -d /tmp/r9pth-XXXXXX); mkdir $T/site $T/tr; cat > $T/site/zz.pth
printf 'def f():\n    return 1\nf()\n' > $T/w.py
printf 'import site, sys\nsite.addsitedir(sys.argv[1])\nexec(compile(open(sys.argv[2]).read(), sys.argv[2], "exec"))\n' > $T/d.py
run() { env DWMAP_TRACE=$T/tr DWMAP_COPIES=1 "$@" python3 $T/d.py $T/site $T/w.py; }
run PYTHONPATH=/nonexistent; echo "child $(ls $T/tr | wc -l)"; rm -f $T/tr/*
run PYTHONPATH=/src/dev/map/trace/py; echo "both $(ls $T/tr | wc -l) $(cat $T/tr/* | sort | uniq -d | wc -l)"; rm -f $T/tr/*
env -u DWMAP_TRACE python3 -c "import site; site.addsitedir('$T/site')"; echo "off $(ls $T/tr | wc -l)"
rm -rf $T
"""
        out = subprocess.run(["docker", "exec", "-i", box, "bash", "-c", sh.replace("cat > $T/site/zz.pth", "printf '%s\\n' " + shlex.quote(pth) + " > $T/site/zz.pth")],
                             capture_output=True, text=True).stdout
        self.assertIn("child 1", out, out)
        self.assertIn("both 1 0", out, out)  # 파일 하나, 겹친 줄 없음
        self.assertIn("off 0", out, out)

    @unittest.skipUnless(os.environ.get("DWMAP_DOCKER"), "python3 가 있는 리눅스 컨테이너 필요")
    def test_reaper_stops_leftovers(self):
        # 명령이 끝난 뒤 남은 고아(중간에 멈춘 e2e 의 서비스)는 내리고 끝난다 — 다음 판의 pgrep·포트를 흐리지 않게
        box = os.environ["DWMAP_DOCKER"]
        sh = r"""
printf 'setsid sleep 333 >/dev/null 2>&1 &\n' > /tmp/r9r.sh
python3 /src/dev/map/linux/reaper.py bash /tmp/r9r.sh; echo "rc=$?"
pgrep -f 'sleep 333' >/dev/null && echo LEFT || echo CLEAN; rm -f /tmp/r9r.sh
"""
        out = subprocess.run(["docker", "exec", "-i", box, "bash", "-s"], input=sh, capture_output=True, text=True).stdout
        self.assertIn("rc=0", out, out)
        self.assertIn("CLEAN", out, out)


class Round10(unittest.TestCase):
    """10차: 부르는 곳은 있는데 안 지나던 길을 지나게 하는 판 도구(고장 넣기·sh 감싸개·알림 받기·탐침 워커)"""

    def test_notify_sink_prints_first_watchdog_only(self):
        d = tempfile.mkdtemp(prefix="r10n", dir="/tmp")
        sock = os.path.join(d, "n.sock")
        p = subprocess.Popen([sys.executable, os.path.join(HERE, "linux", "notify_sink.py"), sock, "2"], stdout=subprocess.PIPE, text=True)
        try:
            for _ in range(50):
                if os.path.exists(sock):
                    break
                time.sleep(0.05)
            c = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
            for m in (b"READY=1 id=x", b"WATCHDOG=1 id=x a_q=1", b"WATCHDOG=1 id=x a_q=2"):
                c.sendto(m, sock)
            c.close()
            out = p.communicate(timeout=10)[0]
        finally:
            p.kill() if p.poll() is None else None
            shutil.rmtree(d, ignore_errors=True)
        self.assertEqual(out.strip().splitlines(), ["WATCHDOG=1 id=x a_q=1"], out)

    @unittest.skipUnless(os.environ.get("DWMAP_DOCKER"), "gcc·LD_PRELOAD 가 있는 리눅스 컨테이너 필요")
    def test_fault_poll_fails_only_named_thread(self):
        # 이름이 맞는 스레드의 poll 만 정한 시간 뒤 -1·ENOMEM, 다른 스레드는 그대로
        box = os.environ["DWMAP_DOCKER"]
        prog = r"""
#include <errno.h>
#include <poll.h>
#include <pthread.h>
#include <stdio.h>
#include <unistd.h>
static void* run(void* name) {
    pthread_setname_np(pthread_self(), (const char*)name);
    int fails = 0;
    for (int i = 0; i < 30; ++i) if (poll(NULL, 0, 10) < 0 && errno == ENOMEM) ++fails;
    printf("%s fails=%d\n", (const char*)name, fails > 0);
    return NULL;
}
int main(void) {
    pthread_t a, b;
    pthread_create(&a, NULL, run, "victim"); pthread_join(a, NULL);
    pthread_create(&b, NULL, run, "other"); pthread_join(b, NULL);
    return 0;
}
"""
        sh = """T=$(mktemp -d); cat > $T/p.c
gcc -O1 -o $T/p $T/p.c -lpthread && gcc -shared -fPIC -O1 -o $T/f.so /src/dev/map/trace/fault_poll.c -ldl -lpthread || exit 1
LD_PRELOAD=$T/f.so DWMAP_FAULT_THREAD=victim DWMAP_FAULT_AFTER_MS=50 $T/p; rm -rf $T"""
        out = subprocess.run(["docker", "exec", "-i", box, "bash", "-c", sh], input=prog, capture_output=True, text=True).stdout
        self.assertIn("victim fails=1", out, out)
        self.assertIn("other fails=0", out, out)

    @unittest.skipUnless(os.environ.get("DWMAP_DOCKER"), "gcc·bash 가 있는 리눅스 컨테이너 필요")
    def test_sh_wrapper_runs_bash_that_reads_bash_env(self):
        # /bin/sh 자리 감싸개로 띄운 스크립트는 bash(POSIX 판 아님)라 BASH_ENV 를 읽는다 — 셸 기록기가 dash 시험을 본다
        box = os.environ["DWMAP_DOCKER"]
        sh = r"""T=$(mktemp -d); gcc -O1 -o $T/sh /src/dev/map/trace/sh_as_bash.c || exit 1
echo 'echo envread' > $T/env.sh; printf '#!%s\necho "v=${BASH_VERSION:+bash} p=$(set -o | grep -c "posix *on")"\n' $T/sh > $T/s; chmod +x $T/s
BASH_ENV=$T/env.sh $T/s; rm -rf $T"""
        out = subprocess.run(["docker", "exec", box, "bash", "-c", sh], capture_output=True, text=True).stdout
        self.assertIn("envread", out, out)
        self.assertIn("v=bash p=0", out, out)

    @unittest.skipUnless(os.environ.get("DWMAP_DOCKER"), "g++·cmake 가 있는 리눅스 컨테이너 필요")
    def test_probe_worker_takes_base_defaults(self):
        # 탐침 워커: 덮어쓰지 않은 모듈의 reconfigure 기본(거절)·출력 단계 지표가 heartbeat 에 실린다
        box = os.environ["DWMAP_DOCKER"]
        sh = r"""T=$(mktemp -d); B=$T/b
cmake -S /src/dev/map/linux/probe_worker -B $B -DCMAKE_BUILD_TYPE=Debug >/dev/null 2>&1 && cmake --build $B -j4 >/dev/null 2>&1 || { echo build-failed; exit 1; }
python3 /src/dev/map/linux/notify_sink.py $T/n.sock 6 > $T/n.out & k=$!; sleep 0.5
printf '{"id": "probet", "config": {"plain": {}, "probe": {}}}\n' > $T/c.json
env -u WORKSPACE_DATA WORKSPACE_NOTIFY_SOCKET=$T/n.sock $B/probe-worker --config $T/c.json > $T/o 2>&1 & p=$!; sleep 2.5
printf '{"id": "probet", "config_version": 1, "config": {"plain": {"x": 1}, "probe": {}}}\n' > $T/c.json; kill -HUP $p; sleep 1
kill -TERM $p; wait $p; echo "rc=$?"; wait $k; cat $T/o $T/n.out; rm -rf $T"""
        out = subprocess.run(["docker", "exec", box, "bash", "-c", sh], capture_output=True, text=True, timeout=900).stdout
        self.assertIn("rc=0", out, out)
        self.assertIn("plain: cannot apply without restart", out, out)
        self.assertRegex(out, r"probe_tx_q_max=\d", out)


class Round11(unittest.TestCase):
    """11차: 안 지난 정적 선을 줄 단위로 가르고(자리·상태), 이유 칸(근거 장부)으로 남김없이 나누는 측정기 + 판 도구(고장 넣기)"""

    class G:
        def __init__(self, nodes, sites=None, edges=None):
            self.nodes, self.sites, self.edges = nodes, sites or {}, edges or {}

    def test_unrun_line_states(self):
        # 기록이 못 담는 모양 칸은 '그 자리까지 갔다'(그 범위 줄에 기록이 있음)를 확인한 때만 — 다른 곳에서 돌았다는 것만으로는 아님
        import trace_cmp
        nodes = {"a": {"name": "A::f", "file": "x.cpp", "line": 10, "end": 30, "lang": "cpp"},
                 "b": {"name": "B::g", "file": "x.cpp", "line": 40, "end": 50, "lang": "cpp"},
                 "m": {"name": "Mutex::lock", "file": "m.hpp", "line": 5, "end": 6, "lang": "cpp"},
                 "d": {"name": "A::~A", "file": "x.cpp", "line": 60, "end": 62, "lang": "cpp"},
                 "py": {"name": "f", "file": "y.py", "line": 1, "end": 9, "lang": "py"}}
        g = self.G(nodes, {("a", "b", "direct"): {("x.cpp", 12, 13)}, ("a", "m", "raii_lock"): {("x.cpp", 15, 25)},
                           ("a", "b", "ref"): {("x.cpp", 20, 25)}, ("a", "b", "implicit_dtor"): {("x.cpp", 16, 25)},
                           ("d", "b", "implicit_dtor"): {("x.cpp", 62, 62)}, ("py", "b", "ref"): {("y.py", 3, 3)}})
        def st(pair, kinds, lines=(), outside=(), dtor=(), ran=(), exec_lines=()):
            trace_cmp.EXEC_LINES.clear()
            trace_cmp.EXEC_LINES.update(exec_lines)
            try:
                return trace_cmp.unrun_line_state(g, pair, set(lines), set(kinds), set(outside), set(dtor), set(ran))[0]
            finally:
                trace_cmp.EXEC_LINES.clear()
        ab, am = ("a", "b"), ("a", "m")
        self.assertEqual(st(ab, {"direct"}), "line_unseen")
        self.assertEqual(st(ab, {"direct"}, lines=[("x.cpp", 13)]), "line_ran")  # 식 범위(12~13) 안 다른 부르기가 돎
        self.assertEqual(st(ab, {"direct"}, lines=[("x.cpp", 14)]), "line_unseen")
        self.assertEqual(st(ab, {"direct"}, exec_lines=[("x.cpp", 12)]), "line_ran")  # 줄 기록(gcov)도 '그 줄이 돎'
        # lock_guard: lock 이 표준 틀 안에서 불려 돌았어도, 이 범위(15~25)에 기록이 없으면 모양 칸이 아니다
        self.assertEqual(st(am, {"raii_lock"}, outside=["m"]), "line_unseen")
        self.assertEqual(st(am, {"raii_lock"}, outside=["m"], lines=[("x.cpp", 22)]), "raii_in_std")  # 범위 뒷줄 → 지나감
        self.assertEqual(st(am, {"raii_lock"}, lines=[("x.cpp", 22)]), "line_ran")  # 밖에서 불린 기록이 없으면 칸 아님
        self.assertEqual(st(ab, {"ref"}, outside=["b"]), "line_unseen")
        self.assertEqual(st(ab, {"ref"}, outside=["b"], exec_lines=[("x.cpp", 20)]), "ref_called_outside")
        self.assertEqual(st(ab, {"implicit_dtor"}, outside=["b"], lines=[("x.cpp", 18)]), "dtor_in_std")
        self.assertEqual(st(ab, {"implicit_dtor"}, dtor=["b"], lines=[("x.cpp", 18)]), "dtor_chain")
        self.assertEqual(st(ab, {"implicit_dtor"}, dtor=["b"]), "line_unseen")
        # 소멸자 몸 뒤 멤버 소멸: 그 소멸자가 돌았으면 지난 것
        self.assertEqual(st(("d", "b"), {"implicit_dtor"}, dtor=["b"], ran=["d"]), "dtor_chain")
        self.assertEqual(st(("d", "b"), {"implicit_dtor"}, dtor=["b"]), "line_unseen")
        # Python 은 부른 줄이 없어 부른 쪽이 돌았는지(짝 단위)만
        self.assertEqual(st(("py", "b"), {"ref"}, outside=["b"], ran=["py"]), "ref_called_outside")
        self.assertEqual(st(("py", "b"), {"ref"}, outside=["b"]), "line_unseen")

    def test_unrun_why_classes_and_evidence(self):
        import trace_cmp
        nodes = {"a": {"name": "A::f", "file": "src/a.cpp"}, "b": {"name": "B::g", "file": "src/b.cpp"},
                 "t": {"name": "Fake::g", "file": "test/test_a.cpp"}, "u": {"name": "U::h", "file": "src/u.cpp"},
                 "c": {"name": "T.f.<locals>.peers", "file": "t.py"}, "p": {"name": "T.f", "file": "t.py"},
                 "d": {"name": "dead", "file": "src/d.hpp"}, "d2": {"name": "dead", "file": "src/other/d.hpp"},
                 "d3": {"name": "dead", "file": "src/xd.hpp"}}
        g = self.G(nodes)
        s = {"unran": ["u", "d", "d3"], "unrun_lines": {
            ("a", "b"): ("line_unseen", [("src/a.cpp", 10, 10)]),   # 근거 장부(자리 맞음)
            ("a", "t"): ("line_ran", [("src/a.cpp", 11, 11)]),      # 제품 → 시험 대역 펼침(그 줄은 돎)
            ("b", "t"): ("line_unseen", [("src/b.cpp", 5, 5)]),     # 대역 펼침인데 그 줄도 안 돎 → 이유 없음
            ("a", "u"): ("line_unseen", [("src/a.cpp", 12, 12)]),   # 끝 노드가 안 돎
            ("a", "zz"): ("line_ran", [("src/a.cpp", 13, 13)]),     # 몸 없는 대상(그 줄은 돎)
            ("b", "zz"): ("line_unseen", [("src/b.cpp", 6, 6)]),    # 몸 없는 대상인데 그 줄이 안 돎(throw 길) → 이유 없음
            ("p", "c"): ("line_unseen", [("t.py", 3, 3)]),          # 닫힘을 값으로 넘김
            ("b", "a"): ("dtor_chain", []),
            ("b", "b"): ("line_unseen", [("src/xb.cpp", 7, 7)])},   # 근거 칸 파일이 'b.cpp' — 'xb.cpp' 에 맞으면 안 됨
            "static_kinds": {("a", "b"): {"direct"}, ("a", "t"): {"virtual_fan"}, ("b", "t"): {"virtual_fan"}, ("a", "u"): {"direct"},
                             ("a", "zz"): {"direct"}, ("b", "zz"): {"direct"}, ("p", "c"): {"defines", "ref"},
                             ("b", "a"): {"implicit_dtor"}, ("b", "b"): {"direct"}}}
        ev = {"edges": [{"caller": "A::f", "callee": "B::g", "at": "a.cpp:10", "class": "defensive"},
                        {"caller": "B::g", "callee": "*", "at": "b.cpp:7", "class": "suffix"},       # 경로 경계 밖 → 안 씀
                        {"caller": "B::g", "callee": "Fake::g", "at": "b.cpp:99", "class": "wrong_line"}],  # 자리가 틀림 → 안 씀
              "nodes": [{"node": "dead", "file": "src/d.hpp", "class": "dead_candidate"}, {"node": "gone", "file": "x", "class": "x"}]}
        w = trace_cmp.unrun_why(g, s, ev)
        self.assertEqual(w["edges"], {("a", "b"): "evidence:defensive", ("a", "t"): "test_double_fan", ("b", "t"): "none",
                                      ("a", "u"): "end_node_unran", ("a", "zz"): "bodiless", ("b", "zz"): "none",
                                      ("p", "c"): "closure_called_elsewhere", ("b", "a"): "dtor_chain", ("b", "b"): "none"})
        self.assertEqual(w["nodes"], {"u": "none", "d": "evidence:dead_candidate", "d3": "none"})  # src/xd.hpp 는 d.hpp 아님
        stale = trace_cmp.stale_evidence(ev, w["used"])  # 자리 틀린 칸·경계 밖 칸·없는 노드 칸은 안 쓰임
        self.assertEqual([e["class"] for e in stale], ["suffix", "wrong_line", "x"])
        # 자리 없는 근거 칸·파일 없는 노드 칸은 너무 넓게 먹는다 — 받지 않는다
        with self.assertRaises(ValueError):
            trace_cmp.unrun_why(g, s, {"edges": [{"caller": "A::f", "callee": "*", "class": "wide"}], "nodes": []})
        with self.assertRaises(ValueError):
            trace_cmp.unrun_why(g, s, {"edges": [], "nodes": [{"node": "dead", "file": "", "class": "wide"}]})

    def test_py_local_name_does_not_shadow_into_ref(self):
        # dev/build_product.py: check()·_release_hashes() 의 지역 값 `build`(BUILD 파일 경로)는 함수 build() 가 아니다
        import callgraph
        g = callgraph.build(INV)
        refs = {(g.nodes[a]["name"], g.nodes[b]["name"]) for (a, b, k) in g.edges if k == "ref" and a in g.nodes and b in g.nodes
                and g.nodes[a].get("file") == "dev/build_product.py"}
        self.assertNotIn(("check", "build"), refs)
        self.assertNotIn(("_release_hashes", "build"), refs)
        self.assertIn(("main", "on_term"), refs)  # signal(SIGTERM, on_term) — 진짜 함수 값 넘김은 그대로

    def test_raii_lock_edges(self):
        # std::lock_guard<Mutex> 지역 값 → Mutex::lock·unlock (10차 정적 한계 — 표준 틀 안의 부르기)
        import callgraph
        g = callgraph.build(INV)
        got = {(g.nodes[a]["name"], g.nodes[b]["name"]) for (a, b, k) in g.edges if k == "raii_lock" and a in g.nodes and b in g.nodes}
        self.assertTrue(any(b == "worker::Mutex::lock" for a, b in got), sorted(got)[:5])
        self.assertTrue(any(b == "worker::Mutex::unlock" for a, b in got), sorted(got)[:5])
        self.assertTrue(all(b.endswith(("::lock", "::unlock", "::lock_shared", "::unlock_shared")) for a, b in got), got)

    @unittest.skipUnless(os.environ.get("DWMAP_DOCKER_CLANG"), "libclang 이 있는 리눅스 컨테이너 필요(DWMAP_DOCKER_CLANG)")
    def test_cpp_ast_dtor_and_lock_shapes(self):
        # cpp_ast.py 를 작은 TU 에 직접 돌린다(장부 JSON 이 아니라 해석기 자체를 잰다)
        box = os.environ["DWMAP_DOCKER_CLANG"]
        src = r"""
#include <map>
#include <memory>
#include <mutex>
#include <vector>
struct M { void lock(); void unlock(); bool try_lock(); };
struct X { ~X(); int v() const; };
struct H {
    std::vector<std::unique_ptr<X>> xs; std::map<int, X> m; M mu;
    int walk() const { int n = 0; for (const auto& x : xs) n += x->v(); return n; }
    int first() const { return (*xs.begin())->v(); }
    const X& at(int k) const { return m.at(k); }
    int byref() { return at(1).v(); }
    X byval();
    int take() { return byval().v(); }
    void guard() { std::lock_guard<M> g(mu); }
    void defer() { std::unique_lock<M> l(mu, std::defer_lock); }
    void adopt() { std::lock_guard<M> g(mu, std::adopt_lock); }
    void tryl() { std::unique_lock<M> l(mu, std::try_to_lock); }
    void drop() { xs.clear(); { X local; local.v(); } }
};
void M::lock() {}
void M::unlock() {}
bool M::try_lock() { return true; }
X::~X() {}
int X::v() const { return 1; }
X H::byval() { return X(); }
"""
        sh = r"""T=$(mktemp -d)/repo; mkdir -p $T/src; cat > $T/src/h.cpp; cd $T && git init -q && git add -A && git -c user.email=t@t -c user.name=t commit -qm t
printf '[{"directory":"%s","file":"%s/src/h.cpp","command":"clang++ -std=c++17 -c %s/src/h.cpp"}]' $T $T $T > $T/compile_commands.json
python3 /src/dev/map/cpp_ast.py $T --root $T -o $T/g.json >/dev/null 2>&1; cat $T/g.json"""
        r = subprocess.run(["docker", "exec", "-i", box, "bash", "-c", sh], input=src, capture_output=True, text=True, timeout=600)
        d = json.loads(r.stdout)
        name = {n["usr"]: n["name"] for n in d["nodes"]}
        got = collections.defaultdict(set)
        for e in d["edges"]:
            got[e["kind"]].add((name.get(e["src"], e["src"]).split("::")[-1], name.get(e["dst"], e["dst"]).split("::")[-1]))
        dt = got["implicit_dtor"]
        for fn in ("walk", "first", "byref", "guard"):  # 반복자·operator*·참조 돌려줌·lock_guard 는 X 를 없애지 않는다
            self.assertNotIn((fn, "~X"), dt, dt)
        self.assertIn(("take", "~X"), dt)   # 값으로 돌려받은 임시는 없어진다
        self.assertIn(("drop", "~X"), dt)   # 지역 값
        rl = got["raii_lock"]
        self.assertEqual({b for a, b in rl if a == "guard"}, {"lock", "unlock"})
        self.assertEqual({b for a, b in rl if a == "defer"}, set())          # defer_lock: 잠그지도 풀지도 않음
        self.assertEqual({b for a, b in rl if a == "adopt"}, {"unlock"})     # adopt_lock: 이미 잠긴 것을 풀기만
        self.assertEqual({b for a, b in rl if a == "tryl"}, {"try_lock", "unlock"})

    @unittest.skipUnless(os.environ.get("DWMAP_DOCKER"), "gcc 가 있는 리눅스 컨테이너 필요")
    def test_gcov_exit_writes_counts_for_underscore_exit(self):
        # process-manager 처럼 _exit 로 끝나면 .gcda 가 안 생긴다 — gcov_exit.so 를 걸면 생긴다(첫 프로세스만)
        box = os.environ["DWMAP_DOCKER"]
        sh = r"""T=$(mktemp -d); cd $T; printf '#include <unistd.h>\nint main(void){ _exit(3); }\n' > p.c
gcc --coverage -O0 -o p p.c && gcc -shared -fPIC -O1 -o ge.so /src/dev/map/trace/gcov_exit.c -ldl || exit 1
./p; echo "plain rc=$? gcda=$(ls *.gcda 2>/dev/null | wc -l)"; LD_PRELOAD=$T/ge.so ./p; echo "wrapped rc=$? gcda=$(ls *.gcda 2>/dev/null | wc -l)"
rm -rf $T"""
        out = subprocess.run(["docker", "exec", box, "bash", "-c", sh], capture_output=True, text=True).stdout
        self.assertIn("plain rc=3 gcda=0", out, out)
        self.assertIn("wrapped rc=3 gcda=1", out, out)

    @unittest.skipUnless(os.environ.get("DWMAP_DOCKER"), "gcc·LD_PRELOAD 가 있는 리눅스 컨테이너 필요")
    def test_fault_sys_sleep_arm_thread(self):
        # 규칙 fn:match:ERRNO|SLEEPms — 무장 파일이 있을 때만, 이름이 맞는 스레드만, SLEEP 은 실패 없이 늦춤
        box = os.environ["DWMAP_DOCKER"]
        prog = r"""
#include <errno.h>
#include <fcntl.h>
#include <pthread.h>
#include <stdio.h>
#include <time.h>
#include <unistd.h>
static double now(void) { struct timespec t; clock_gettime(CLOCK_MONOTONIC, &t); return t.tv_sec + t.tv_nsec / 1e9; }
static const char* path;
static void* run(void* name) {
    pthread_setname_np(pthread_self(), (const char*)name);
    int fd = open(path, O_RDONLY);
    printf("%s open=%s\n", (const char*)name, fd >= 0 ? "ok" : errno == EACCES ? "EACCES" : "other");
    if (fd >= 0) close(fd);
    return NULL;
}
int main(int argc, char** argv) {
    path = argv[1];
    pthread_t a;
    pthread_create(&a, NULL, run, (void*)argv[2]); pthread_join(a, NULL);
    if (argc > 3) { double t = now(); int fd = open(path, O_RDONLY); close(fd); printf("slept=%d\n", now() - t > 0.4); }
    return 0;
}
"""
        sh = r"""T=$(mktemp -d); cat > $T/p.c; touch $T/target
gcc -O1 -o $T/p $T/p.c -lpthread && gcc -shared -fPIC -O1 -o $T/f.so /src/dev/map/trace/fault_sys.c -ldl -lpthread || exit 1
R="open:target:EACCES"; A="DWMAP_FAULT_ARM=$T/arm DWMAP_FAULT_TNAME=vic"
env LD_PRELOAD=$T/f.so DWMAP_FAULT_SYS=$R $A $T/p $T/target victim | sed 's/^/unarmed /'
touch $T/arm
env LD_PRELOAD=$T/f.so DWMAP_FAULT_SYS=$R $A $T/p $T/target victim | sed 's/^/armed /'
env LD_PRELOAD=$T/f.so DWMAP_FAULT_SYS=$R $A $T/p $T/target other | sed 's/^/armed /'
env LD_PRELOAD=$T/f.so DWMAP_FAULT_SYS=open:target:SLEEP500 $T/p $T/target x slow | sed 's/^/sleep /'
env LD_PRELOAD=$T/f.so DWMAP_FAULT_SYS=open:nomatch:SLEEP500 $T/p $T/target x slow | sed 's/^/nomatch /'
rm -rf $T"""
        out = subprocess.run(["docker", "exec", "-i", box, "bash", "-c", sh], input=prog, capture_output=True, text=True).stdout
        for want in ("unarmed victim open=ok", "armed victim open=EACCES", "armed other open=ok", "sleep x open=ok", "sleep slept=1",
                     "nomatch slept=0"):
            self.assertIn(want, out, out)

    @unittest.skipUnless(os.environ.get("DWMAP_DOCKER"), "g++·LD_PRELOAD 가 있는 리눅스 컨테이너 필요")
    def test_fault_new_throws_in_named_thread_after_skip(self):
        # 이름이 정확히 맞는 스레드에서, 무장 뒤 할당 SKIP 번을 두고 COUNT 번 bad_alloc — 다른 스레드는 그대로
        box = os.environ["DWMAP_DOCKER"]
        prog = r"""
#include <cstdio>
#include <new>
#include <pthread.h>
#include <string>
#include <vector>
static void* run(void* name) {
    pthread_setname_np(pthread_self(), (const char*)name);
    int ok = 0, bad = 0, first = -1;
    for (int i = 0; i < 20; ++i) {
        try { auto* p = new std::vector<int>(4); delete p; ++ok; } catch (const std::bad_alloc&) { ++bad; if (first < 0) first = i; }
    }
    std::printf("%s ok=%d bad=%d first=%d\n", (const char*)name, ok, bad, first);
    return nullptr;
}
int main() {
    pthread_t a, b;
    pthread_create(&b, nullptr, run, (void*)"victim2"); pthread_join(b, nullptr);  // 앞부분만 같은 이름이 먼저(횟수를 먼저 쓰지 않아야)
    pthread_create(&a, nullptr, run, (void*)"victim"); pthread_join(a, nullptr);
    return 0;
}
"""
        sh = r"""T=$(mktemp -d); cat > $T/p.cpp; touch $T/arm
g++ -O0 -o $T/p $T/p.cpp -lpthread && g++ -shared -fPIC -O1 -o $T/f.so /src/dev/map/trace/fault_new.cpp -lpthread || exit 1
LD_PRELOAD=$T/f.so DWMAP_FAULT_NEW_THREAD=victim DWMAP_FAULT_NEW_AFTER_MS=0 DWMAP_FAULT_NEW_ARM=$T/arm DWMAP_FAULT_NEW_COUNT=3 \
  DWMAP_FAULT_NEW_SKIP=4 $T/p; rm -rf $T"""
        out = subprocess.run(["docker", "exec", "-i", box, "bash", "-c", sh], input=prog, capture_output=True, text=True).stdout
        self.assertIn("victim2 ok=20 bad=0 first=-1", out, out)  # 이름이 정확히 같아야(앞부분만 같으면 아님)
        self.assertIn("victim ok=17 bad=3 first=2", out, out)  # 한 번에 할당 둘(vector 객체·자리)이라 SKIP 4 = 앞 두 번은 그대로


def _json(path):
    with open(path) as fh:
        return json.load(fh)


class Round12(unittest.TestCase):
    """12차: 두 번째 방법 대조(C++ = GCC 부르기 그래프, Python = jedi, JS = TS 검사기), JS·셸의 안 지난 이유 칸,
    컴파일러가 본 선 장부(cc_edges.json)가 지도에 들어가는 길"""

    class U:
        def __init__(self, nodes, edges=(), miss=None):
            self.nodes, self.edges, self.miss = nodes, {e: 1 for e in edges}, miss or {}

    CG_SRC = r"""#include <memory>
struct C { C(); ~C(); int v; };
C::C() : v(1) {}
C::~C() {}
int leaf() { return 1; }
int init() { return leaf(); }
static int k = init();
template <class F> void guard(F f) { f(); }
void run() {
  guard([] { leaf(); });
  auto p = std::make_unique<C>();
}
int def(int x = leaf());
int def(int x) { return x; }
void user() { def(); }
"""

    @unittest.skipUnless(os.environ.get("DWMAP_DOCKER") and os.environ.get("DWMAP_DOCKER_OUT"), "g++ 가 있는 리눅스 컨테이너 필요")
    def test_gcc_callgraph_finds_what_libclang_misses(self):
        # 정답 조각: make_unique 안 생성자·unique_ptr 의 소멸자·기본 인자·넘겨받은 람다 — 글에는 부르기가 없거나 표준 틀 안이다.
        # GCC 그래프를 우리 노드로 접으면 그 넷이 짝으로 나오고, 파일 범위 초기식(TU 끝 줄의 가짜 함수)은 마지막 함수의 부르기로 안 센다
        import types
        import gcc_cg
        box, out = os.environ["DWMAP_DOCKER"], os.environ["DWMAP_DOCKER_OUT"]
        d = os.path.join(out, "t12cg")
        shutil.rmtree(d, ignore_errors=True)
        os.makedirs(os.path.join(d, "src"))
        os.makedirs(os.path.join(d, "cg", "p"))
        with open(os.path.join(d, "src", "x.cpp"), "w") as fh:
            fh.write(self.CG_SRC)
        r = subprocess.run(["docker", "exec", box, "bash", "-c",
                            "cd /out/t12cg/src && g++ -std=c++17 -O0 -fno-inline -fcallgraph-info -w -c /out/t12cg/src/x.cpp "
                            "-o /out/t12cg/cg/p/0.o"], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        N = lambda usr, line, end, kind="FUNCTION_DECL": {"usr": usr, "name": usr, "file": "x.cpp", "line": line, "end": end,
                                                          "mangled": "", "kind": kind}
        graph = {"nodes": [N("C::C", 3, 3, "CONSTRUCTOR"), N("C::~C", 4, 4, "DESTRUCTOR"), N("leaf", 5, 5), N("init", 6, 6),
                           N("guard", 8, 8), N("run", 9, 12), N("def", 14, 14), N("user", 15, 15)],
                 "edges": [{"src": "run", "dst": "guard", "kind": "direct", "n": 1},
                           {"src": "init", "dst": "leaf", "kind": "direct", "n": 1},
                           {"src": "user", "dst": "def", "kind": "direct", "n": 1}], "misses": []}
        inv = types.SimpleNamespace(files={"x.cpp": types.SimpleNamespace(canon="x.cpp")})
        old = gcc_cg.SRC
        gcc_cg.SRC = "/out/t12cg/src/"
        try:
            s = gcc_cg.compare(os.path.join(d, "cg"), graph, inv)
            rows, alloc = gcc_cg.ledger_rows(os.path.join(d, "cg"), graph, inv)
            static_init = set(gcc_cg.collapse.static_init)
        finally:
            gcc_cg.SRC = old
            shutil.rmtree(d, ignore_errors=True)
        got = {(a, b) for a, b, *_ in s["gcc_only"]}
        for p in (("run", "C::C"), ("run", "C::~C"), ("user", "leaf"), ("guard", "run"), ("run", "leaf")):
            self.assertIn(p, got, sorted(got))
        self.assertEqual({(a, b) for a, b in s["both"]}, {("run", "guard"), ("init", "leaf"), ("user", "def")})
        self.assertEqual(static_init, {"init"})          # 초기식이 부른 함수는 따로 모은다
        self.assertNotIn(("user", "init"), got)          # 가짜 초기화 함수가 놓인 끝 줄의 함수(user)의 부르기가 아니다
        via = {(r["src"], r["dst"]): r.get("via") for r in rows}
        self.assertEqual(via[("guard", "run")], "closure")  # 끝은 run 이 적은 람다
        self.assertIsNone(via[("run", "C::C")])
        self.assertTrue(all(r["at"] for r in rows), rows)   # 자리 없는 줄은 장부에 안 넣는다(이유 칸이 줄을 본다)

    def test_gcc_cg_keys_and_filters(self):
        # 손으로 만든 .ci: 타원(몸 없는 밖 이름)은 정의가 아니다 · C1 은 C2 의 별칭 · 간접 부르기는 견줌 밖 · 전역 new 는 장부 밖
        import types
        import gcc_cg
        d = tempfile.mkdtemp()
        try:
            os.makedirs(os.path.join(d, "p"))
            node = lambda t, loc, extra="": f'node: {{ title: "{t}" label: "{t}\\n{loc}" {extra}}}\n'
            edge = lambda a, b, loc: f'edge: {{ sourcename: "{a}" targetname: "{b}" label: "{loc}" }}\n'
            with open(os.path.join(d, "p", "0.ci"), "w") as fh:
                fh.write(node("_Z1av", "/src/x.cpp:10:5") + node("_ZN1CC2Ev", "/src/x.cpp:40:1") +
                         node("_Z1bv", "/src/x.cpp:50:1", "shape : ellipse ") + node("_Znwm", "/src/x.cpp:60:1") +
                         node("stdmk", "/usr/include/c++/11/bits/unique_ptr.h:9:1") +
                         edge("_Z1av", "stdmk", "/src/x.cpp:12:3") + edge("stdmk", "_ZN1CC1Ev", "/usr/include/x.h:1:1") +
                         edge("_Z1av", "_Z1bv", "/src/x.cpp:13:3") + edge("_Z1av", "__indirect_call", "/src/x.cpp:14:3") +
                         edge("_Z1av", "_Znwm", "/src/x.cpp:15:3"))
            N = lambda usr, name, line, end, kind="FUNCTION_DECL": {"usr": usr, "name": name, "file": "x.cpp", "line": line,
                                                                    "end": end, "mangled": "", "kind": kind}
            graph = {"nodes": [N("a", "a", 10, 20), N("c", "C::C", 40, 41, "CONSTRUCTOR"), N("b", "b", 50, 51),
                               N("n", "operator new", 60, 61)], "edges": [], "misses": []}
            inv = types.SimpleNamespace(files={"x.cpp": types.SimpleNamespace(canon="x.cpp")})
            s = gcc_cg.compare(d, graph, inv)
            rows, alloc = gcc_cg.ledger_rows(d, graph, inv)
        finally:
            shutil.rmtree(d)
        got = {(a, b) for a, b, *_ in s["gcc_only"]}
        self.assertEqual(got, {("a", "C::C"), ("a", "operator new")})   # b 는 타원뿐(이 프로젝트에 몸이 없고 링크 이름도 없다) → 못 이음
        self.assertEqual(s["indirect"], 1)
        self.assertEqual([(r["src"], r["dst"], r["at"]) for r in rows], [("a", "c", ["x.cpp:12"])])  # 첫 발의 자리를 든다
        self.assertEqual(alloc, 1)

    def test_cc_ledger_enters_map_with_kinds(self):
        # 장부의 줄이 전부 지도에 들어가고(낡은 줄 0), 끝이 소멸자면 implicit_dtor·닫힘이면 closure_call·나머지는 direct
        import callgraph
        g = callgraph.build(inventory.Inventory())
        led = _json(os.path.join(HERE, "cc_edges.json"))["edges"]
        self.assertGreater(len(led), 100)
        self.assertEqual(g.cc_stale, 0)
        self.assertEqual(len(g.cc_pairs), len({(e["src"], e["dst"]) for e in led}))
        for e in led:
            a, b = "c:" + e["src"], "c:" + e["dst"]
            want = "closure_call" if e.get("via") in ("closure", "local") else \
                "implicit_dtor" if g.nodes[b].get("kind") == "DESTRUCTOR" else "direct"
            self.assertIn((a, b, want), g.edges, e)
            self.assertTrue(g.sites[(a, b, want)], e)
        self.assertEqual(g.cpp_nodef_kinds.get("unknown", 0), 0, g.cpp_nodef_kinds)   # 몸 없는 선언은 전부 없는 것이 맞는 종류
        self.assertEqual(callgraph.nodef_kind(None, 0, "f"), "unknown")
        # 기본 인자 안 부르기는 부른 쪽이 아니라 선언한 쪽에 적히므로 종류를 따로 둔다(GCC 는 부른 쪽에 적는다)
        self.assertTrue(any(k == "default_arg" for (_, _, k) in g.edges))

    def test_trace_states_for_compiler_edges(self):
        import trace_cmp
        nodes = {"a": {"name": "A::start", "file": "x.cpp", "line": 10, "end": 30, "lang": "cpp", "kind": "CXX_METHOD"},
                 "k": {"name": "K::K", "file": "x.cpp", "line": 40, "end": 45, "lang": "cpp", "kind": "CONSTRUCTOR"},
                 "m": {"name": "M::M", "file": "x.cpp", "line": 50, "end": 51, "lang": "cpp", "kind": "CONSTRUCTOR"},
                 "d": {"name": "M::~M", "file": "x.cpp", "line": 60, "end": 61, "lang": "cpp", "kind": "DESTRUCTOR"},
                 "t": {"name": "t", "file": "x.cpp", "line": 70, "end": 80, "lang": "cpp", "kind": "FUNCTION_DECL"}}
        g = Round11.G(nodes, {("a", "k", "direct"): {("x.cpp", 12, 12)}, ("a", "m", "direct"): {("x.cpp", 13, 13)},
                              ("k", "d", "implicit_dtor"): {("x.cpp", 40, 40)}, ("a", "t", "closure_call"): {("x.cpp", 14, 14)}})
        g.cc_pairs = {("a", "k"), ("a", "m"), ("k", "d"), ("a", "t")}
        g.from_implicit = {"m"}
        lines = {("x.cpp", 12), ("x.cpp", 13), ("x.cpp", 14), ("x.cpp", 40)}
        st = lambda p, k, **kw: trace_cmp.unrun_line_state(g, p, lines, {k}, **kw)[0]
        self.assertEqual(st(("a", "k"), "direct", from_outside={"k"}), "ctor_in_std")
        self.assertEqual(st(("a", "k"), "direct"), "line_ran")                 # 표준 틀 안에서 불린 기록이 없으면 안 붙는다
        self.assertEqual(st(("a", "m"), "direct"), "ctor_via_implicit")
        g.cc_pairs = set()
        self.assertEqual(st(("a", "k"), "direct", from_outside={"k"}), "line_ran")  # 장부의 선이 아니면(글에 있는 부르기) 안 붙는다
        g.cc_pairs = {("a", "k"), ("a", "m"), ("k", "d"), ("a", "t")}
        s = {"unran": [], "static_kinds": {("k", "d"): {"implicit_dtor"}, ("a", "t"): {"closure_call"}},
             "unrun_lines": {("k", "d"): ("dtor_chain", []), ("a", "t"): ("line_ran", [])}}
        w = trace_cmp.unrun_why(g, s, {"edges": [], "nodes": []})["edges"]
        self.assertEqual(w[("k", "d")], "ctor_unwind")          # 생성자 → 소멸자: 던질 때만 도는 정리 길(소멸자가 딴 길로 돈 것과 다름)
        self.assertEqual(w[("a", "t")], "inner_body_untraced")
        # 가상 펼침 짝의 이유 칸
        nodes["v"] = {"name": "V::f", "file": "x/test/t.cpp", "line": 1, "end": 2, "lang": "cpp"}
        nodes["w"] = {"name": "W::f", "file": "x.cpp", "line": 90, "end": 91, "lang": "cpp"}
        s = {"unran": ["w"], "unrun_fan": [("a", "v"), ("a", "w"), ("a", "k"), ("a", "m"), ("a", "zz")],
             "unrun_lines": {("a", "k"): ("line_ran", []), ("a", "m"): ("line_unseen", [])}}
        self.assertEqual(trace_cmp.fan_why(g, s), {("a", "v"): "test_double", ("a", "w"): "end_node_unran",
                                                   ("a", "k"): "picked_other", ("a", "m"): "site_unseen", ("a", "zz"): "bodiless"})

    @unittest.skipUnless(os.environ.get("DWMAP_DOCKER_CLANG"), "libclang 이 있는 리눅스 컨테이너 필요(DWMAP_DOCKER_CLANG)")
    def test_cpp_ast_default_argument_kind(self):
        # 기본 인자 안 부르기(int def(int x = leaf())): 선은 선언한 함수에 적되 종류를 default_arg 로 — 몸 안의 부르기(direct)와 섞지 않는다
        box = os.environ["DWMAP_DOCKER_CLANG"]
        src = "int leaf() { return 1; }\nint other() { return 2; }\nint def(int x = leaf()) { return x + other(); }\nint user() { return def(); }\n"
        sh = r"""T=$(mktemp -d)/repo; mkdir -p $T/src; cat > $T/src/h.cpp; cd $T && git init -q && git add -A && git -c user.email=t@t -c user.name=t commit -qm t
printf '[{"directory":"%s","file":"%s/src/h.cpp","command":"clang++ -std=c++17 -c %s/src/h.cpp"}]' $T $T $T > $T/compile_commands.json
python3 /src/dev/map/cpp_ast.py $T --root $T -o $T/g.json >/dev/null 2>&1; cat $T/g.json"""
        r = subprocess.run(["docker", "exec", "-i", box, "bash", "-c", sh], input=src, capture_output=True, text=True, timeout=600)
        d = json.loads(r.stdout)
        name = {n["usr"]: n["name"] for n in d["nodes"]}
        got = {(name[e["src"]], name[e["dst"]], e["kind"]) for e in d["edges"]}
        self.assertIn(("def", "leaf", "default_arg"), got, got)
        self.assertIn(("def", "other", "direct"), got, got)
        self.assertNotIn(("def", "leaf", "direct"), got)

    def _docker_out(self, name):
        box, out = os.environ["DWMAP_DOCKER"], os.environ["DWMAP_DOCKER_OUT"]
        d = os.path.join(out, name)
        shutil.rmtree(d, ignore_errors=True)
        os.makedirs(d)
        return box, d

    @unittest.skipUnless(os.environ.get("DWMAP_DOCKER") and os.environ.get("DWMAP_DOCKER_OUT"), "jedi 가 있는 리눅스 컨테이너 필요")
    def test_jedi_pairs_are_all_in_map(self):
        # 실제 파일 몇 개: jedi 가 저장소 안 정의로 간 짝이 전부 지도에 있다. 지도에서 선 하나를 빼면 그 짝이 '놓침'으로 나온다
        import callgraph
        import py_defcheck
        box, d = self._docker_out("t12py")
        files = ["dev/build_product.py", "dev/io_contract.py", "manager/reference_schema.py", "manager/test_schema.py"]
        with open(os.path.join(d, "files.txt"), "w") as fh:
            fh.write("\n".join(files) + "\n")
        r = subprocess.run(["docker", "exec", box, "python3", "/src/dev/map/py_defcheck.py", "scan", "/src",
                            "/out/t12py/files.txt", "/out/t12py/out.json"], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        data = _json(os.path.join(d, "out.json"))
        shutil.rmtree(d, ignore_errors=True)
        inv = inventory.Inventory()
        g = callgraph.build(inv)
        s = py_defcheck.compare(data, g, inv)
        self.assertEqual(s["fails"], [])
        self.assertGreater(s["pairs"], 20)
        self.assertEqual(s["missing"], [])
        in_map = {(x, y) for (x, y, k) in g.edges if k != "defines"}
        hit = next(p for p in sorted(s["pair_list"]) if p in in_map)
        for k in [k for (x, y, k) in list(g.edges) if (x, y) == hit]:
            del g.edges[(hit[0], hit[1], k)]
        s2 = py_defcheck.compare(data, g, inv)
        self.assertIn(hit, {(a, b) for a, b, *_ in s2["missing"]})

    @unittest.skipUnless(os.environ.get("DWMAP_DOCKER") and os.environ.get("DWMAP_DOCKER_OUT"), "typescript 가 있는 리눅스 컨테이너 필요")
    def test_ts_checker_pairs_are_all_in_map(self):
        import js_defcheck
        box, d = self._docker_out("t12js")
        files = ["ui/web/kit.js", "ui/web/shell.js", "ui/web/i18n.js", "ui/web/tip.js", "ui/web/config_check.js"]
        with open(os.path.join(d, "files.txt"), "w") as fh:
            fh.write("\n".join(files) + "\n")
        r = subprocess.run(["docker", "exec", box, "bash", "-c",
                            "node /src/dev/map/js_defcheck.js /src /out/t12js/files.txt > /out/t12js/out.json"],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        data = _json(os.path.join(d, "out.json"))
        shutil.rmtree(d, ignore_errors=True)
        inv = inventory.Inventory()
        U = mapview.load(with_observed=False)
        s = js_defcheck.compare(data, U, inv)
        self.assertGreater(s["pairs"], 100)
        self.assertEqual(s["missing"], [])
        self.assertGreater(s["res"].get("outside", 0), 150)   # 내장 형(lib)을 읽었다 — 못 읽으면 Set·DOM 이 전부 '모름'
        in_map = {(a, b) for (a, b, k) in U.edges if k != "defines"}
        hit = next(p for p in sorted(s["pair_list"]) if p in in_map and not p[0].endswith("<module>"))
        for k in [k for (x, y, k) in list(U.edges) if (x, y) == hit]:
            del U.edges[(hit[0], hit[1], k)]
        s2 = js_defcheck.compare(data, U, inv)
        self.assertIn(hit, {(a, b) for a, b, *_ in s2["missing"]})

    def test_js_unrun_reason_columns(self):
        import js_trace
        N = lambda f, a, b: {"lang": "js", "file": f, "line": a, "end": b}
        nodes = {"a.js::<module>": N("a.js", 1, 99), "a.js::f": N("a.js", 10, 20), "a.js::g": N("a.js", 30, 40),
                 "a.js::dead": N("a.js", 50, 60), "b.js::<module>": N("b.js", 1, 9), "b.js::box.set": N("b.js", 2, 3),
                 "b.js::other.set": N("b.js", 5, 6), "b.js::h": N("b.js", 7, 8),
                 "a.js::cb2": N("a.js", 70, 71)}
        E = [("a.js::f", "b.js::<module>", "import"), ("a.js::dead", "a.js::g", "name"), ("a.js::f", "a.js::g", "callback"),
             ("a.js::f", "b.js::box.set", "factory"), ("a.js::f", "b.js::other.set", "factory"), ("a.js::f", "b.js::h", "name"),
             ("a.js::g", "b.js::h", "name"), ("a.js::f", "a.js::cb2", "callback")]
        U = self.U(nodes, E)
        s = {"ran_nodes": {"a.js::f", "a.js::g", "b.js::other.set", "b.js::h"}, "run_pairs": {("a.js::f", "b.js::other.set")},
             "static_unseen": [(a, b) for a, b, _ in E if (a, b) != ("a.js::f", "b.js::other.set")]}
        ev = {"js_edges": [{"caller": "f", "callee": "h", "at": "a.js:15", "class": "catch_only", "why": "…"},
                           {"caller": "g", "callee": "h", "at": "a.js:15", "class": "catch_only", "why": "자리가 g 밖"}]}
        w, used = js_trace.unrun_why(U, s, ev)
        self.assertEqual(w, {("a.js::f", "b.js::<module>"): "module_load", ("a.js::dead", "a.js::g"): "end_node_unran",
                             ("a.js::f", "a.js::g"): "value_called_elsewhere", ("a.js::f", "b.js::box.set"): "fan_other_target",
                             ("a.js::f", "b.js::h"): "evidence:catch_only", ("a.js::g", "b.js::h"): "none",
                             ("a.js::f", "a.js::cb2"): "none"})   # 값으로 넘겼어도 받은 함수가 안 돌았으면 이유가 아니다
        self.assertEqual(used, {0})                       # 자리가 부르는 함수 범위 밖인 근거는 안 먹는다(낡은 근거로 남는다)
        with self.assertRaises(ValueError):
            js_trace.unrun_why(U, s, {"js_edges": [{"caller": "g", "callee": "h", "class": "x"}]})
        # 실제 장부: 이유 없는 선 0, 쓰이지 않은 근거 0 은 jstrace 가 기록 파일로 본다(여기는 근거 칸의 모양만)
        real = _json(os.path.join(ROOT, "docs", "audit", "unrun_evidence.json")) \
            if os.path.exists(os.path.join(ROOT, "docs", "audit", "unrun_evidence.json")) else {"js_edges": []}
        for e in real.get("js_edges", []):
            self.assertTrue(e["at"].rpartition(":")[2].isdigit() and e["class"] and e["why"], e)

    def test_shell_function_trace_compare(self):
        import sh_trace
        S = lambda f, name, kind="function": {"lang": "sh", "file": f, "name": name, "kind": kind}
        nodes = {"a.sh::<module>": S("a.sh", "<module>", "file"), "a.sh::outer": S("a.sh", "outer"), "a.sh::inner": S("a.sh", "inner"),
                 "a.sh::cb": S("a.sh", "cb"), "a.sh::never": S("a.sh", "never"), "a.sh::until_ok": S("a.sh", "until_ok"),
                 "lib/a.sh::<module>": S("lib/a.sh", "<module>", "file"), "lib/a.sh::libf": S("lib/a.sh", "libf")}
        E = [("a.sh::<module>", "a.sh::outer", "name"), ("a.sh::outer", "a.sh::inner", "name"), ("a.sh::outer", "a.sh::cb", "ref"),
             ("a.sh::outer", "a.sh::until_ok", "name"), ("a.sh::never", "a.sh::inner", "name"),
             ("a.sh::<module>", "lib/a.sh::libf", "name")]
        rows = {("outer", "main", "/root/ws/a.sh", "/root/ws/a.sh"), ("inner", "outer", "/root/ws/a.sh", "/root/ws/a.sh"),
                ("until_ok", "outer", "/root/ws/a.sh", "/root/ws/a.sh"), ("cb", "until_ok", "/root/ws/a.sh", "/root/ws/a.sh"),
                ("libf", "main", "/root/ws/lib/a.sh", "/root/ws/a.sh"), ("say", "main", "/src/dev/map/linux/x.sh", "/src/dev/map/linux/x.sh")}
        s = sh_trace.compare(self.U(nodes, E), rows)
        self.assertEqual((s["funcs"], s["ran"], s["name_pairs"], s["seen"]), (6, 5, 5, 4))
        self.assertEqual(s["run_only"], {("a.sh::until_ok", "a.sh::cb"): "via_value"})   # 이름을 넘겨받은 쪽이 불렀다
        self.assertEqual(s["unrun_fn"], {"a.sh::never": "no_caller"})
        self.assertEqual(s["unrun_edge"], {("a.sh::never", "a.sh::inner"): "end_node_unran"})
        self.assertEqual(s["shapes"], {"callee.not_ours": 1})
        # 같은 이름 파일이 둘이면 경로 꼬리가 더 길게 맞는 쪽(lib/a.sh 의 libf)으로
        self.assertIn(("a.sh::<module>", "lib/a.sh::libf"), {p for p in s["unrun_edge"]} | {("a.sh::<module>", "lib/a.sh::libf")})
        stale = sh_trace.evidence_apply(s, {"sh_funcs": [{"file": "a.sh", "func": "never", "class": "dead_candidate", "why": "…"},
                                                        {"file": "a.sh", "func": "outer", "class": "x", "why": "돈 함수"}]})
        self.assertEqual(s["unrun_fn"], {"a.sh::never": "evidence:dead_candidate"})
        self.assertEqual([e["func"] for e in stale], ["outer"])

    @unittest.skipUnless(os.environ.get("DWMAP_DOCKER"), "bash 4.4+ 가 있는 리눅스 컨테이너 필요")
    def test_bash_env_records_function_calls(self):
        # 기록기: 함수 안 첫 명령에서 (함수, 부른 쪽, 두 파일) — . 로 읽은 파일의 함수·$( ) 안 부르기도
        box = os.environ["DWMAP_DOCKER"]
        sh = r"""T=$(mktemp -d); cd $T; printf 'inner() { echo in; }\nouter() { inner; local v=$(inner); }\n. %s/lib.sh\nouter; libf\n' $T > a.sh
printf 'libf() { inner; }\nunused() { :; }\n' > lib.sh
DWMAP_CHAN=$T BASH_ENV=/src/dev/map/trace/chansh/bash_env.sh bash a.sh >/dev/null; grep -h '^fn' k-* | cut -f3,4 | sort | tr '\t\n' '<,'; rm -rf $T"""
        out = subprocess.run(["docker", "exec", box, "bash", "-c", sh], capture_output=True, text=True).stdout
        self.assertEqual(out, "inner<libf,inner<outer,libf<main,outer<main,", out)


if __name__ == "__main__":
    unittest.main()


class Stage1(unittest.TestCase):
    """지도 다음 단계: 모듈 규약(contract.py — 입구·기대는 선·끼우는 자리·주인·닫힌 목록)과 기준 원칙 ↔ 검사 짝(rules.py)"""

    @staticmethod
    def _u(nodes, edges, sites=()):
        import types
        U = types.SimpleNamespace(nodes={}, edges=collections.Counter())
        for nid, (mod, path, kind, lang) in nodes.items():
            U.nodes[nid] = {"module": mod, "file": path, "kind": kind, "lang": lang}
        for e in edges:
            U.edges[e] += 1
        by = collections.defaultdict(list)
        for key, name, role, path in sites:
            by[key].append(types.SimpleNamespace(name=name, role=role, path=path, line=1))
        U.channels = types.SimpleNamespace(ch={k: types.SimpleNamespace(key=k, sites=v) for k, v in by.items()})
        return U

    NODES = {
        "pub": ("libworker", "workers/_template/lib/libworker/include/worker/host.hpp", "file", "cpp"),
        "priv": ("libworker", "workers/_template/lib/libworker/src/detail.hpp", "file", "cpp"),
        "run": ("libworker", "workers/_template/lib/libworker/src/host.cpp", "func", "cpp"),
        "cfg": ("m.config", "managers/config/lib/config/src/module.cpp", "file", "cpp"),
        "cfg_start": ("m.config", "managers/config/lib/config/src/module.cpp", "func", "cpp"),
        "cfg_test": ("m.config", "managers/config/test/test_config.cpp", "file", "cpp"),
        "gw": ("gateway", "gateway/src/server.cpp", "file", "cpp"),
        "mapf": ("map", "dev/map/x.py", "file", "py"),
    }
    EDGES = [("cfg", "pub", "include"), ("cfg_start", "run", "direct"), ("run", "cfg_start", "virtual_fan"),
             ("cfg_test", "priv", "include"), ("cfg", "cfg_start", "defines"), ("mapf", "pub", "import")]

    def test_contract_dep_seam_and_violations(self):
        import contract
        U = self._u(self.NODES, self.EDGES)
        e = contract.code_edges(U)
        self.assertEqual(sorted((a, b, h) for a, b, h, *_ in e),
                         [("libworker", "m.config", "virtual_fan"), ("m.config", "libworker", "direct"),
                          ("m.config", "libworker", "include"), ("m.config", "libworker", "include")])  # 같은 모듈 안·map 은 빠진다
        # 기대는 선은 파일 선뿐: 가상 함수로 위를 부르는 것은 기대는 것이 아니라 끼우는 자리
        self.assertEqual(dict(contract.deps(e)), {"m.config": {"libworker"}})  # 시험의 include 는 뺌(값은 같다)
        self.assertEqual(contract.cycles(e), [])
        self.assertEqual(contract.upward(e), [])
        sm, hows = contract.seams(U, e)
        self.assertEqual(dict(sm), {("libworker", "run"): {"m.config"}})
        self.assertEqual(dict(hows), {"virtual_fan": 1})
        # 시험이 안쪽 헤더를 끌어 쓰는 것은 위반이 아니다. 제품 파일이 끌어 쓰면 위반
        self.assertEqual(contract.internal_uses(U, e), [])
        U2 = self._u(self.NODES, self.EDGES + [("gw", "priv", "include")])
        self.assertEqual(contract.internal_uses(U2, contract.code_edges(U2)),
                         [("gateway/src/server.cpp", "workers/_template/lib/libworker/src/detail.hpp", "include")])
        # 라이브러리가 위 모듈의 파일을 끌어 쓰면: 위로 기댐 + 순환, 그리고 그 부르기는 더는 끼우는 자리가 아니다
        U3 = self._u(self.NODES, self.EDGES + [("pub", "cfg", "include")])
        e3 = contract.code_edges(U3)
        self.assertEqual(contract.upward(e3), [("libworker", "m.config")])
        self.assertEqual(contract.cycles(e3), [["libworker", "m.config"]])
        self.assertEqual(dict(contract.seams(U3, e3)[0]), {})
        # 시험만 끌어 쓰는 모듈은 기대는 모듈이 아니다
        U4 = self._u(dict(self.NODES, gwh=("gateway", "gateway/include/gw/x.hpp", "file", "cpp")), self.EDGES + [("cfg_test", "gwh", "include")])
        self.assertEqual(dict(contract.deps(contract.code_edges(U4))), {"m.config": {"libworker"}})
        # 입구: 밖에서 쓰는 파일·함수, 시험만 쓰는 것은 따로
        ent = contract.entries(U, e)["libworker"]
        self.assertEqual({k: set(v) for k, v in ent["files"].items()}, {self.NODES["pub"][1]: {"m.config"}})
        self.assertEqual(set(ent["funcs"]), {"run"})
        self.assertEqual(set(ent["test_files"]), {self.NODES["priv"][1]})

    def test_contract_channels_one_giver_and_data_owner(self):
        import contract
        sites = [("topic", "system", "give", "manager/src/app.cpp"), ("topic", "system", "give", "managers/status/lib/status/src/m.cpp"),
                 ("topic", "fault", "give", "managers/fault/lib/fault/src/m.cpp"), ("topic", "fault", "give", "gateway/test/test_x.cpp"),
                 ("env", "X", "give", "gateway/src/a.cpp"), ("env", "X", "give", "manager/src/a.cpp"),
                 ("path", "run/a.sock", "take", "gateway/src/a.cpp"), ("path", "run/a.sock", "take", "manager/src/a.cpp"),
                 ("path", "config/users.json", "take", "gateway/src/a.cpp"), ("path", "config/users.json", "take", "ui/x.py"),
                 ("path", "io.json", "take", "gateway/src/a.cpp"), ("path", "io.json", "take", "manager/src/a.cpp"),
                 ("path", "run/one.sock", "take", "gateway/src/a.cpp"), ("path", "gateway/src", "take", "dev/b.sh"),
                 ("path", "gateway/src", "take", "install/b.sh")]
        roles = contract.chan_roles(self._u({}, [], sites))
        mg, count = contract.multi_give(roles)
        self.assertEqual(mg, [("topic", "system", ["m.status", "manager"])])  # 시험 자리만 더 주는 fault 는 하나로 센다
        self.assertEqual(dict(count), {"topic": 1, "env": 1})  # env 는 수만
        data = contract.shared_data(roles, {"users.json"})
        self.assertEqual(data, [("config/users.json", ["gateway", "ui"], True, "state"), ("io.json", ["gateway", "manager"], False, "decl"),
                                ("run/a.sock", ["gateway", "manager"], False, "state")])  # 한 모듈만·소스 폴더 경로는 뺀다

    def test_contract_closed_list_and_owner_ledger(self):
        import contract
        with tempfile.TemporaryDirectory() as d:
            files = {
                "managers/config/a.cpp": "int a;\n", "managers/fault/a.cpp": "int a;\n",
                "ui/web/over.js": 'show("config-manager"); show("fault-manager");\n',
                "manager/src/app.cpp": "// managers/config/design.md, managers/fault/design.md\nint x;\n",
                "gateway/src/one.cpp": 'const char* k = "config-manager";\n',
                "dev/test_all.py": 'M = ["managers/config", "managers/fault"]\n',
                "dev/test_workers.py": 'class StateOwners:\n    OWNERS = {"users.json": {"gateway": "주인"}, "peers.json": {}}\n',
            }
            for rel, text in files.items():
                os.makedirs(os.path.dirname(os.path.join(d, rel)), exist_ok=True)
                open(os.path.join(d, rel), "w").write(text)
            subprocess.run(["git", "init", "-q", d], check=True)
            subprocess.run(["git", "-C", d, "add", "-A"], check=True)
            inv = inventory.Inventory(root=d)
            got = [(g, p, n, t) for g, p, n, _total, _hit, t in contract.closed_lists(inv)]
            # 주석에만 적은 것·하나만 적은 것은 목록이 아니다. 시험 파일은 시험으로 표시
            self.assertEqual(got, [("managers", "dev/test_all.py", 2, True), ("managers", "ui/web/over.js", 2, False)])
            self.assertEqual(contract.owners_ledger(d), {"users.json", "peers.json"})

    def test_contract_name_lists(self):
        # 통로 이름 축: 한 파일이 '다른 모듈 하나만 주는' 이름을 그 종류로 3개 이상 적으면 주인마다 한 줄
        import contract
        gw, gw2, mgr, ui = "gateway/core/routes.cpp", "gateway/src/x.cpp", "manager/src/app.cpp", "ui/web/o.js"
        flt, lw = "managers/fault/lib/fault/src/module.cpp", "workers/_template/lib/libworker/src/host.cpp"
        sites = [("op", n, "give", mgr) for n in "abcd"] + [("op", n, "take", gw) for n in "abc"] + [("op", n, "take", gw2) for n in "ab"]
        sites += [("op", n, "take", mgr) for n in "abc"]  # 제 이름을 제가 받는 것
        sites += [("op", n, "take", "gateway/test/test_core.cpp") for n in "abcd"]  # 시험
        sites += [("cmd", "f1", "give", flt), ("cmd", "f2", "decl", flt), ("cmd", "g1", "give", lw)] + [("cmd", n, "take", ui) for n in ("f1", "f2", "g1")]
        sites += [("errcode", "bad", "give", mgr), ("errcode", "bad", "give", gw), ("errcode", "e1", "give", gw), ("errcode", "e2", "give", gw)]
        sites += [("errcode", n, "take", ui) for n in ("bad", "e1", "e2")]  # 여럿이 주는 bad 는 주인이 없어 2개뿐
        sites += [("env", n, "give", mgr) for n in "xyz"] + [("env", n, "take", ui) for n in "xyz"]  # 이 축이 아닌 종류
        U = self._u({}, [], sites)
        got = contract.name_lists(U, contract.chan_roles(U))
        self.assertEqual(got, [("cmd←libworker", ui, 1, 1, ["g1"], False), ("cmd←m.fault", ui, 2, 2, ["f1", "f2"], False),
                               ("op←manager", gw, 3, 4, ["a", "b", "c"], False)])

    def test_contract_shared_name_files(self):
        # 주인 없는 이름 축: 둘 이상 모듈이 적는 이름을 한 파일이 3개 이상 적은 자리. 한 모듈만 적는 이름·시험 자리는 안 센다
        import contract
        st, gw, gw2, mgr = "workspace-start.sh", "gateway/src/main.cpp", "gateway/src/x.cpp", "manager/src/main.cpp"
        sites = [("env", n, "give", st) for n in ("A", "B", "C", "D")] + [("env", n, "take", gw) for n in ("A", "B", "C")]
        sites += [("env", n, "take", gw2) for n in ("A", "B")] + [("env", "E", "take", gw2)]  # E 는 gateway 만 → 둘뿐
        sites += [("env", n, "take", "gateway/test/test_core.cpp") for n in ("A", "B", "C", "D")]  # 시험: D 는 여전히 start 만
        sites += [("env", n, "take", mgr) for n in ("A", "B")] + [("env", "F", "take", mgr), ("env", "F", "give", mgr)]
        sites += [("op", n, "give", mgr) for n in "abc"] + [("op", n, "take", gw) for n in "abc"]  # 이 축이 아닌 종류
        U = self._u({}, [], sites)
        got = contract.shared_name_files(U, contract.chan_roles(U), kinds=("env", "launch"))
        self.assertEqual(got["env"], {"names": 6, "shared": 3, "files": [(gw, 3, ["A", "B", "C"]), (st, 3, ["A", "B", "C"])]})
        self.assertEqual(got["launch"], {"names": 0, "shared": 0, "files": []})

    def test_contract_family_and_setting_lists(self):
        import contract
        form = lambda *keys: json.dumps({"groups": [{"fields": [{"key": k} for k in keys]}]})
        with tempfile.TemporaryDirectory() as d:
            files = {
                "ui/web/panels/board/panel.js": 'go("auto"); go("workspace");\n',  # 식구 자신
                "ui/web/panels/auto/panel.js": "x;\n",
                "ui/web/panels/workspace/panel.js": 'const TABS = [["overview", 1], ["logs", 2]];\n',
                "ui/web/panels/workspace/tabs/overview.js": 'open("logs"); open("overview");\n',  # 식구 자신
                "ui/web/panels/workspace/tabs/logs.js": "x;\n",
                "ui/web/shell.js": 'if (p.id === "auto") x(); // "board"\ngo("workspace");\n',  # board 는 주석
                "ui/web/kit.js": 'x("board"); logs; overview;\n',  # 하나뿐, 따옴표 없는 낱말
                "gateway/src/s.cpp": 'const char* a = "board"; const char* b = "auto"; const char* c = "logs"; const char* e = "overview";\n',  # 화면 밖
                "install/config/workspace-settings.json": form("WORKSPACE_A", "WORKSPACE_B", "WORKSPACE_C"),
                "install/config/workspace.env": "WORKSPACE_A=1\nWORKSPACE_B=2\nWORKSPACE_C=3\n",
                "gateway/src/server.cpp": 'getenv("WORKSPACE_A"); getenv("WORKSPACE_B"); getenv("WORKSPACE_C");\n',
                "gateway/src/one.cpp": 'getenv("WORKSPACE_A"); getenv("WORKSPACE_B"); // WORKSPACE_C\n',
                "gateway/test/test_s.cpp": 'getenv("WORKSPACE_A"); getenv("WORKSPACE_B"); getenv("WORKSPACE_C");\n',
                "workers/replay/lib/replay/schema.json": form("dir", "keep_days"),
                "workers/replay/workspace/worker-types.json": json.dumps({"types": [{"config_schema": json.loads(form("dir", "keep_days", "extra"))}]}),
                "workers/replay/lib/replay/src/module.cpp": 'read(c, "dir"); read(c, "keep_days"); int extra; int dir;\n',
                "managers/mission/worker-types.json": json.dumps([{"config_schema": json.loads(form("dir", "keep_days", "max_mb"))}]),
                "managers/mission/lib/mission/src/module.cpp": 'read(cfg, "dir"); read(cfg, "keep_days"); int mission;\n',  # 제 모듈이 선언한 같은 이름
                "managers/fault/lib/fault/src/module.cpp": 'read(c, "dir"); read(c, "keep_days");\n',  # 선언 없이 남의 항목 이름을 적음
                "managers/fault/one.json": json.dumps({"groups": [{"fields": [{"key": "only"}]}]}),  # 항목 하나는 선언으로 안 봄
            }
            for rel, text in files.items():
                os.makedirs(os.path.dirname(os.path.join(d, rel)), exist_ok=True)
                open(os.path.join(d, rel), "w").write(text)
            subprocess.run(["git", "init", "-q", d], check=True)
            subprocess.run(["git", "-C", d, "add", "-A"], check=True)
            inv = inventory.Inventory(root=d)
            self.assertEqual([c[:5] for c in contract.family_lists(inv)],
                             [("panels", "ui/web/shell.js", 2, 3, ["auto", "workspace"]),
                              ("tabs", "ui/web/panels/workspace/panel.js", 2, 2, ["logs", "overview"])])
            got = [(g, p, n, t, test) for g, p, n, t, _h, test in contract.setting_lists(inv)]
            ws, sch, wt, rec = ("install/config/workspace-settings.json", "workers/replay/lib/replay/schema.json",
                                "workers/replay/workspace/worker-types.json", "managers/mission/worker-types.json")
            self.assertEqual(got, [
                ("set:" + ws, "gateway/src/server.cpp", 3, 3, False), ("set:" + ws, "gateway/test/test_s.cpp", 3, 3, True),
                ("set:" + ws, "install/config/workspace.env", 3, 3, False),  # 둘만 적은 one.cpp(셋째는 주석)는 빠진다
                ("set:" + sch, "managers/fault/lib/fault/src/module.cpp", 2, 2, False),  # mission 은 제 선언의 이름이라 빠진다
                ("set:" + sch, "workers/replay/lib/replay/src/module.cpp", 2, 2, False),  # worker-types 의 3개 중 2개(따옴표 없는 extra)는 모자람
                ("setcopy:" + rec, sch, 2, 3, False),  # 같은 이름을 든 선언끼리(사본인지 동명인지는 사람이 본다). 3개짜리끼리 2개 겹침은 모자람
                ("setcopy:" + sch, wt, 2, 2, False)])

    def test_contract_on_this_repo(self):
        # 이 저장소: 공개 자리 밖 끌어 쓰기·순환·위로 기댐 0, 끼우는 자리는 틀 라이브러리·화면 셸에서만, 주인 장부 8
        import contract
        m = contract.measure()
        self.assertEqual((m["internal"], m["cycles"], m["upward"]), ([], [], []))
        self.assertEqual({ma for ma, _a in m["seams"]}, {"libworker", "tpl.processor", "ui"})
        self.assertEqual([(k, n) for k, n, _m in m["multi_give"]], [("data", "frames")])  # topic:system 겹침은 process-manager 쪽 이름을 manager 로 바꿔 없앴다
        state = [d for d in m["data"] if d[3] == "state"]
        self.assertEqual(sum(1 for d in state if d[2]), 18)  # 주인 장부를 run/·설치 기록·기록 폴더까지 넓힌 뒤(8 → 18)
        self.assertEqual([d[0] for d in state if not d[2]], [])  # records/*.jsonl 은 폴더 이름 글자("records")로 장부에 올렸다
        self.assertEqual(len(contract.owners_ledger(ROOT)), 18)
        self.assertEqual([c[1] for c in m["closed"] if not c[5]], ["workers/_template/CMakeLists.txt"])  # 개요 탭은 매니저 이름 대신 역할 이름을 쓴다
        self.assertEqual([(c[0], c[1], c[2], c[3]) for c in m["families"]],
                         [("panels", "ui/web/shell.js", 2, 3), ("tabs", "ui/web/panels/workspace/panel.js", 6, 6)])
        names = {(c[0], c[1]): (c[2], c[3]) for c in m["names"]}
        self.assertEqual(names[("op←manager", "gateway/core/routes.cpp")], (17, 21))
        self.assertEqual(names[("sub←manager", "managers/record/lib/record/core/src/platform.cpp")], (3, 3))
        self.assertEqual(collections.Counter(c[0].split("←")[0] for c in m["names"]), {"rest": 6, "op": 3, "cmd": 2, "errcode": 2, "sub": 1})
        ws = "set:install/config/workspace-settings.json"
        self.assertEqual(sorted(c[1] for c in m["settings"] if c[0] == ws and c[2] == 9),
                         ["gateway/src/server.cpp", "install/config/workspace.env", "workspace-start.sh"])
        self.assertEqual(sum(1 for c in m["settings"] if c[0].startswith("setcopy:")), 4)
        sn = m["shared_names"]
        self.assertEqual({k: (d["names"], d["shared"], len(d["files"])) for k, d in sn.items()},
                         {"env": (97, 42, 19), "launch": (72, 22, 13), "i18n": (789, 148, 14)})  # env −1: 안 쓰던 dev 셸 start() 의 PYTHONPATH, 언어팩 +5: 오류 코드 글 4·no_git
        self.assertEqual(sn["env"]["files"][0][:2], ("workspace-start.sh", 17))
        rows = {r["module"]: r for r in contract.module_rows(m)}
        self.assertEqual(len(rows["libworker"]["users"]), 15)
        self.assertEqual(rows["gateway"]["uses"], ["libworker"])

    def test_rule_sabotage_cases_point_at_real_checks(self):
        # 깨 보는 도구(rule_sabotage.py): 경우마다 가리키는 검사가 dev/test_workers.py 에 실제로 있고, 저장소 본체는 받지 않는다
        import rule_sabotage as rs
        src = open(os.path.join(ROOT, "dev/test_workers.py")).read()
        for rule, test, _mut, _what in rs.CASES:
            cls, _, meth = test.partition(".")
            self.assertRegex(src, r"(?m)^class %s\(" % cls, test)
            if meth:
                self.assertIn("    def %s(self" % meth, src, test)
        rules = sorted({c[0] for c in rs.CASES})
        self.assertEqual(len(rules), 49, rules)  # C1·C4 는 리눅스 root 에서만(맥에서는 건너뜀)
        self.assertEqual(len(rs.CASES), 57)
        self.assertFalse(rs.is_clone(ROOT))
        self.assertFalse(rs.is_clone(""))
        with tempfile.TemporaryDirectory() as d:
            self.assertFalse(rs.is_clone(d))  # git 저장소가 아니다
            os.mkdir(os.path.join(d, ".git"))
            self.assertTrue(rs.is_clone(d))

    def test_contract_draft_on_this_repo(self):
        # 모듈 규약 초안의 잰 칸: 공개 자리(include/) 헤더 가운데 다른 모듈의 제품 코드가 쓰는 것, 아무 모듈도 안 쓰는 것.
        # 손 대조(git grep): libworker 의 남은 다섯은 공개 유지(host.hpp 가 끌어 씀 / worker_io 가 만든 코드가 씀). 받는 모듈이 이름을 적지 않는 Manager 통로는 topic:commands 하나
        import contract
        m = self.contract_measure() if hasattr(self, "contract_measure") else contract.measure()
        d = contract.draft(m)
        tot = tuple(sum(len(x[k]) for x in d.values()) for k in ("public", "used", "test_only", "unused"))
        self.assertEqual(tot, (57, 23, 0, 34))  # 안쪽 헤더 셋(command_server·input_check·schema)을 src/ 로 내린 뒤
        self.assertEqual(sorted(os.path.basename(f) for f in d["libworker"]["unused"]),
                         ["guard.hpp", "inputs.hpp", "io.hpp", "split_merge.hpp", "stage.hpp"])  # host.hpp 가 끌어 쓰는 넷 + 생성 코드가 쓰는 io.hpp
        self.assertEqual(d["libframebus"]["used"]["workers/_template/lib/libframebus/include/framebus/framebus.hpp"],
                         {"libvideo", "replay", "tpl.peer", "tpl.source"})
        self.assertEqual(d["manager"]["no_taker"], [("topic", "commands")])
        self.assertEqual(d["tpl.peer"]["no_taker"], [])  # 틀 워커(template)가 이름을 적어 받는다 — 자기 자신은 받는 곳으로 치지 않는다
        self.assertEqual(sum(len(x["no_taker"]) for x in d.values()), 106)  # 자기만 받는 이름·선언만 한 이름도 센다
        self.assertNotIn(("op", "list"), d["manager"]["no_taker"])
        self.assertFalse(any(k == "metric" for x in d.values() for k, _ in x["no_taker"]))  # 지표는 화면이 통째로 읽어 뺀다

    def test_rule_sabotage_box_and_e2e_cases_point_at_real_code(self):
        # 컨테이너 쪽 깨 보기(rule_sabotage_box·_e2e): 경우마다 바꿀 글이 저장소 그 파일에 실제로 있다(없으면 '못찾음'으로 새는 것을 여기서 막는다).
        # 세 도구가 덮는 원칙을 합치면 검사·표 짝이 있는 108개 전부(기준 문서가 곁에 있으면 그 목록과 대조)
        import rule_sabotage as rs
        import rule_sabotage_box as rb
        import rule_sabotage_e2e as re2
        for c in rb.CASES:
            self.assertEqual(len(c), 7, c[0])
            self.assertIn(c[2], open(os.path.join(ROOT, c[1]), encoding="utf-8").read(), (c[0], c[1]))
            self.assertNotEqual(c[2], c[3], c[0])
        for _rs, rel, old, new, expect, _what in re2.CASES:
            self.assertIn(old, open(os.path.join(ROOT, rel), encoding="utf-8").read(), rel)
        e2e = open(os.path.join(ROOT, "dev/e2e-product.sh"), encoding="utf-8").read()
        self.assertIn(re2.PATCH[0], e2e)
        for c in re2.CASES:
            if c[4] != "e2e: FAILED":
                self.assertIn(c[4], e2e, c[0])  # 멈춰야 하는 글은 e2e 가 실제로 내는 실패 글
        every = {c[0] for c in rs.CASES} | set(rb.rules()) | set(re2.rules())
        self.assertEqual((len(rb.CASES), len(rb.rules()), len(re2.CASES), len(re2.rules()), len(every)), (54, 50, 8, 9, 108))
        std = os.path.join(os.path.dirname(ROOT), "makeground-studio", "Studio_devkit", "docs", "ARCHITECTURE_STANDARD.md")
        if os.path.exists(std):
            import rules
            st = rules.compare(std, ROOT)["state"]
            self.assertEqual(every, {i for i, v in st.items() if v in ("check", "table")})

    def test_not_applicable_ledger_is_not_stale(self):
        # 해당 없음 장부(rules_na.json): 줄마다 이유가 있고, 기준에 없는 번호나 이미 검사·표 짝이 있는 번호가 남아 있지 않다
        import rules
        na = rules.load_na()
        self.assertTrue(all(len(v) > 10 for v in na.values()))
        std = os.path.join(os.path.dirname(ROOT), "makeground-studio", "Studio_devkit", "docs", "ARCHITECTURE_STANDARD.md")
        if os.path.exists(std):
            s = rules.compare(std, ROOT)
            self.assertEqual(s["na_stale"], [])
            self.assertEqual(sorted(i for i, v in s["state"].items() if v == "na"), sorted(na))

    STD = """# 기준
## 3. 원칙
### A. 구조
| # | 원칙 | 요구 | 우선 | 재는 법 | 출처 | 층 |
|---|---|---|---|---|---|---|
| A1 | 한 방향 | 반드시 | 중 | 0 | x | 기본 |
| A2 | 판단은 한 곳 | 반드시 | 상 | 1 | x | 기본 |
| A3 | 공개 입구 | 반드시 | 중 | 0 | x | 기본 |
| A4 | 인터페이스 | 권장 | 하 | 0 | x | 기본 |
| A5 | 순환 없음 | 반드시 | 중 | 0 | x | 팩: 돈 |
| B5 | 대기 상한 | 반드시 | 중 | 0 | x | 기본 |
| B8 | 감시 밖 스레드 | 반드시 | 중 | 0 | x | 기본 |
## 4. 대응
| A9 | 여기는 원칙 표가 아니다 | 반드시 | 중 | 0 | x | 기본 |
"""

    def test_rules_pairing_states(self):
        import rules
        with tempfile.TemporaryDirectory() as d:
            files = {
                "dev/test_workers.py": '"""한 방향(아키텍처 기준 A1)"""\n# 장부(기준 B5)\n# 감시 밖 스레드(B8) 장부, 함수 f(A4) 는 표시가 아니다\ndef test_named(): pass\n',
                "docs/requirements-tests.md": "# 요구 ↔ 시험 (아키텍처 기준 A5)\n| ID | 요구 | 시험 |\n|---|---|---|\n| A2 | 판단 | `test_named` |\n| A3 | 입구 | `test_gone` |\n"
                                              "| A1 | 방향 | `test_named` |\n",
                "gateway/src/a.cpp": "// 인터페이스(기준 A4)\n// 순환(A5) 은 검사 코드 밖이라 짧은 표시로 읽지 않는다\nint a;\n",
                "docs/layers.md": "기준 A5 를 따른다\n",
                "dev/map/test_x.py": "# 기준 A5 — 측정 도구의 시험은 저장소의 검사가 아니다\n",
            }
            for rel, text in files.items():
                os.makedirs(os.path.dirname(os.path.join(d, rel)), exist_ok=True)
                open(os.path.join(d, rel), "w").write(text)
            std = os.path.join(d, "std.md")
            open(std, "w").write(self.STD)
            subprocess.run(["git", "init", "-q", d], check=True)
            subprocess.run(["git", "-C", d, "add", "-A", "--", *files], check=True)
            s = rules.compare(std, d)
            self.assertEqual(list(s["std"]), ["A1", "A2", "A3", "A4", "A5", "B5", "B8"])  # §3 밖의 표는 원칙이 아니다
            self.assertEqual(s["std"]["A5"]["layer"], "팩: 돈")
            # A1 검사 코드 표시 · A2 표에만(이름 있음) · A3 표의 이름이 코드에 없음 · A4 제품 주석만 · A5 문서·측정 도구만 · B5·B8 묶음 표시
            self.assertEqual(s["state"], {"A1": "check", "A2": "table", "A3": "table_broken", "A4": "code_only", "A5": "code_only",
                                          "B5": "check", "B8": "check"})
            self.assertEqual(s["hits"]["A5"]["other"], {("docs/layers.md", 1)})  # 측정 도구(dev/map)의 글은 세지 않는다

    def test_rules_marks_in_this_repo(self):
        # 이 저장소의 검사 표시: 요구↔시험 표의 시험 이름은 전부 코드에 있고(table_broken 0), A19·A12·A3 은 검사 코드가 직접 적는다
        import rules
        ids = {i: {} for i in ("A3", "A12", "A19", "B5", "B8", "Q2", "S16", "D1")}
        hits, _ = rules.scan(ROOT, ids)
        for i in ("A3", "A12", "A19", "B5", "B8"):
            self.assertTrue(hits[i]["check"], i)
        self.assertFalse(hits["D1"]["check"] or hits["D1"]["other"])
        table = rules.load_table(ROOT, ids)
        self.assertIn("test_changed_byte_is_refused_even_with_new_sums", table["S16"])
        have = rules.names_in_code(ROOT, [n for ns in table.values() for n in ns])
        self.assertEqual({n for ns in table.values() for n in ns} - have, set())
