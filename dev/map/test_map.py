"""dev/map 측정기 시험: 정답 조각(손으로 git grep 해 확인한 사실이 지도에 있나) + 양방향 사보타주(선을 끊거나 더하면 숫자가 그쪽으로 움직이나).

사보타주는 저장소를 임시 폴더로 git clone --shared 해서 그 사본만 고친다(이 저장소는 건드리지 않음).
  python3 -m unittest dev/map/test_map.py
"""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import callgraph  # noqa: E402
import channels  # noqa: E402
import inventory  # noqa: E402
import modmap  # noqa: E402
import trace_cmp  # noqa: E402

INV = inventory.Inventory()


def _write(path, text):
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


def sites(ch, name, role):
    return {(s.module, s.path) for s in ch.sites if s.name == name and s.role == role}


def mod_pairs(g):
    out = {}
    for e in g.edges:
        out[(e.src, e.dst)] = out.get((e.src, e.dst), 0) + 1
    return out


class AnswerPieces(unittest.TestCase):
    """정답 조각 — 각 줄은 git grep 으로 본 실제 자리."""

    @classmethod
    def setUpClass(cls):
        cls.ch = channels.build(INV)
        cls.mm = modmap.build(INV)
        cls.cg = callgraph.build(INV)

    def test_inventory_kinds(self):
        self.assertEqual(INV.files["gateway/lib/third_party/nlohmann/json.hpp"].kind, "third_party")
        f = INV.files["managers/config/lib/libworker/src/host.cpp"]
        self.assertEqual((f.kind, f.canon), ("copy", "workers/_template/lib/libworker/src/host.cpp"))
        self.assertEqual(INV.files["workers/_template/lib/libworker/src/host.cpp"].kind, "ours")

    def test_module_edges(self):
        p = mod_pairs(self.mm)
        self.assertIn(("gateway", "libworker"), p)  # gateway/src/auth.cpp:10 #include "worker/fs.hpp"
        self.assertIn(("rest", "logger"), p)
        self.assertNotIn(("libworker", "gateway"), p)  # 라이브러리는 위로 안 부름

    def test_op_channel(self):
        op = self.ch.ch["op"]
        self.assertIn(("manager", "manager/src/app.cpp"), sites(op, "set_autostart", "give"))  # app.cpp:420
        self.assertIn(("gateway", "gateway/core/routes.cpp"), sites(op, "set_autostart", "take"))  # routes.cpp:94

    def test_env_channel(self):
        env = self.ch.ch["env"]
        self.assertIn(("gateway", "gateway/src/main.cpp"), sites(env, "WORKSPACE_GATEWAY_SOCKET", "take"))
        self.assertIn(("start", "workspace-start.sh"), sites(env, "WORKSPACE_GATEWAY_SOCKET", "give"))
        # 이름 머리 규칙 밖: apply.sh:67 tls_env=(RENDER_TLS_CERT=…) → render.sh:81 $RENDER_TLS_CERT
        self.assertTrue(any(p == "gateway/nginx/render.sh" for _m, p in sites(env, "RENDER_TLS_CERT", "take")))
        self.assertTrue(any(p == "gateway/nginx/apply.sh" for _m, p in sites(env, "RENDER_TLS_CERT", "give")))
        # 시험의 env=dict(os.environ, CERT_IPS=…) → make-cert.sh:15 ${CERT_IPS-…}
        self.assertTrue(any(p == "gateway/nginx/make-cert.sh" for _m, p in sites(env, "CERT_IPS", "take")))
        # 반대쪽: 자기 파일에서 대입하는 셸 지역 변수·셸 내장 이름은 환경 변수가 아니다
        names = {x.name for x in env.sites}
        self.assertFalse(names & {"BASH_REMATCH", "PIPESTATUS", "CERT_DAYS"})
        # 이름 머리가 맞아도 한 파일 안 지역 변수(install.sh ROOT=…·DATA=…, workspace-start.sh GW_SOCK=…)는 아니다
        self.assertFalse(names & {"ROOT", "DATA", "GW_SOCK", "PROFILES_DIR", "WORKER_WORKSPACE"})
        # 글 속 'set WORKSPACE_NGINX=off'(log 문구)는 대입이 아니다 → workspace-start.sh:327 ${WORKSPACE_NGINX:-on} 은 읽기
        self.assertIn(("start", "workspace-start.sh"), sites(env, "WORKSPACE_NGINX", "take"))
        # 명령 앞 대입(X=v 명령)은 그 명령에 넘김: check.sh … PYTHONDONTWRITEBYTECODE=1 python3
        self.assertTrue(any(p == "dev/check.sh" for _m, p in sites(env, "PYTHONDONTWRITEBYTECODE", "give")))

    def test_launch_worker_exec_placeholder(self):
        la = self.ch.ch["launch"]
        # worker-types.json "exec": ["@WORKER_EXEC@"] — prepare.sh:13 EXE="example-worker" 가 고른 실행 파일을 Manager 가 띄운다
        self.assertIn(("manager", "workers/_template/workspace/worker-types.json"), sites(la, "example-worker", "take"))
        self.assertNotIn("@WORKER_EXEC@", {x.name for x in la.sites})
        # import 만 되는 모듈(__main__·#! 없음)은 띄우는 대상이 아니다 — 시험이 경로 글로 읽어도
        self.assertFalse({"io_contract.py", "reference_profile.py", "workspace_worker.py"} & {x.name for x in la.sites})
        self.assertIn("workspace_history.py", {x.name for x in la.sites})  # __main__ 있음(logger/workspace_history.py:99)

    def test_env_read_names_comments_wrappers(self):
        env = self.ch.ch["env"]
        names = {x.name for x in env.sites}
        # install_workspace.sh:97 mapfile -t PROFILE_NAMES, :103 read -r -p "…" PROFILE_ARG 뒤 :104 PROFILE_ARG="${PROFILE_ARG:-default}"
        # — 지역 변수. mediamtx.yml:43 은 주석 처리한 줄의 $RTSP_PORT·$MTX_PATH
        self.assertFalse(names & {"PROFILE_NAMES", "PROFILE_ARG", "RTSP_PORT", "MTX_PATH"})
        # 바깥 값을 받는 X="${X:-…}" 는 그대로: install_mediamtx.sh:33 MEDIA_HOME="${MEDIA_HOME:-$HERE/mediamtx}"
        self.assertIn("MEDIA_HOME", names)
        # C++ 도우미 env("XDG_RUNTIME_DIR")(workspace.cpp:15 이 getenv(name)) — 도우미를 부르는 자리가 읽는 자리
        self.assertIn(("libworker", "workers/_template/lib/libworker/src/workspace/workspace.cpp"), sites(env, "XDG_RUNTIME_DIR", "take"))

    def test_env_assign_inside_message_quotes(self):
        env = self.ch.ch["env"]
        # render.sh:169 echo "… (RENDER_MAPS_ALLOW_PRIVATE=1 for …)" 은 메시지 글: 대입이 아니라 :168 의 읽기가 산다
        self.assertIn(("gateway", "gateway/nginx/render.sh"), sites(env, "RENDER_MAPS_ALLOW_PRIVATE", "take"))
        # check.sh:54 out="$(cd … && MANAGER_BIN=… python3 …)" — 명령 치환 속은 따옴표가 새로 시작: 대입 그대로
        self.assertIn(("dev", "dev/check.sh"), sites(env, "MANAGER_BIN", "give"))
        from channels_misc import in_dq
        t = 'echo "a (XXX=1 b)"\nout="$(cd d && YYY=v cmd)"\n'
        self.assertEqual((in_dq(t, t.index("XXX=")), in_dq(t, t.index("YYY="))), (True, False))
        from channels_misc import sh_assigns
        self.assertEqual([n for n, _p, _x in sh_assigns(t)], ["YYY"])  # 문장 머리 ( 가 따옴표 글 속이면 대입 아님

    def test_read_names(self):
        from channels_misc import read_names
        t = 'read -rp "q" AAA BBB\nmapfile -d "" -t CCC < x\nread -t 5 DDD\necho read EEE\n'
        self.assertEqual(read_names(t), {"AAA", "BBB", "CCC", "DDD"})

    def test_sh_assigns(self):
        from channels_misc import sh_assigns
        t = 'cd x && AAA=1 BBB="$y" python3 -m z\nCCC=2\nlog "set DDD=off"\nEEE=1 \\\n  cmd\n'
        self.assertEqual(sh_assigns(t), [("AAA", 8, True), ("BBB", 14, True), ("CCC", 36, False), ("EEE", 60, True)])

    def test_errcode_channel(self):
        ec = self.ch.ch["errcode"]
        self.assertIn(("gateway", "gateway/src/auth.cpp"), sites(ec, "otp_required", "give"))  # auth.cpp:223 r.code = …
        self.assertIn(("ui", "ui/web/shell.js"), sites(ec, "otp_required", "take"))  # shell.js:80
        self.assertIn(("manager", "manager/core/supervisor.cpp"), sites(ec, "not_found", "give"))  # api_error("not_found"

    def test_cpp_call(self):
        if not any(v.get("lang") == "cpp" for v in self.cg.nodes.values()):
            self.skipTest("C++ 정적 그래프(docs/audit/cpp_graph.json) 없음")
        names = {(self.cg.nodes[a]["name"], self.cg.nodes[b]["name"]) for a, b, _ in self.cg.edges if b in self.cg.nodes}
        self.assertIn(("gw::make_password_hash", "gw::base64_encode"), names)  # gateway/core/access.cpp:35

    def test_py_call(self):
        names = {(self.cg.nodes[a]["name"], self.cg.nodes[b]["name"], self.cg.nodes[b]["file"]) for a, b, _ in self.cg.edges
                 if b in self.cg.nodes}
        self.assertIn(("run_check", "send_command", "workers/_template/python/workspace_worker.py"), names)

    def test_member_kind(self):
        self.assertEqual(trace_cmp._member_kind("pm::FileOp::~FileOp()"), "dtor")
        self.assertEqual(trace_cmp._member_kind("(anonymous namespace)::Reg::Reg(char const*)"), "ctor")
        self.assertEqual(trace_cmp._member_kind("worker::Queue<int>::operator=(worker::Queue<int> const&)"), "assign")
        self.assertIsNone(trace_cmp._member_kind("gw::base64_encode(std::string const&)"))


class Sabotage(unittest.TestCase):
    """양방향: 끊으면 받기만/주기만이 생기고, 더하면 새 이름·새 선이 생긴다."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="dwmap-sab-")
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
        _write(full, t.replace(old, new, 1))
        self.addCleanup(_write, full, t)

    def add_file(self, path, text):
        full = os.path.join(self.root, path)
        _write(full, text)
        subprocess.check_call(["git", "-C", self.root, "add", path])
        self.addCleanup(lambda: (subprocess.check_call(["git", "-C", self.root, "rm", "-q", "--cached", path]),
                                 os.remove(full)))

    def inv(self):
        return inventory.Inventory(self.root)

    def test_cut_op_handler(self):
        before = channels.build(self.inv()).ch["op"]
        self.assertTrue(sites(before, "set_autostart", "give"))
        self.edit("manager/src/app.cpp", 'op == "set_autostart"', 'op == "set_autostart_x"')
        after = channels.build(self.inv()).ch["op"]
        self.assertNotIn(("manager", "manager/src/app.cpp:420"), {(s.module, f"{s.path}:{s.line}") for s in after.sites
                                                                    if s.name == "set_autostart" and s.role == "give"})
        self.assertTrue(sites(after, "set_autostart_x", "give"))  # 새 이름은 주기만으로 보인다
        self.assertFalse(sites(after, "set_autostart_x", "take"))

    def test_cut_include(self):
        before = mod_pairs(modmap.build(self.inv()))[("gateway", "libworker")]
        self.edit("gateway/src/auth.cpp", '#include "worker/fs.hpp"', '// cut')
        after = mod_pairs(modmap.build(self.inv())).get(("gateway", "libworker"), 0)
        self.assertEqual(after, before - 1)

    def test_export_many_and_awk_environ(self):
        # gateway/nginx/render.sh:222 export RENDER_PART_UILOC="$uiloc" RENDER_PART_ZONE="$zone" … / :224 awk ENVIRON["RENDER_PART_ZONE"]
        r = sites(channels.build(INV).ch["env"], "RENDER_PART_ZONE", "give"), sites(channels.build(INV).ch["env"], "RENDER_PART_ZONE", "take")
        self.assertEqual(r, ({("gateway", "gateway/nginx/render.sh")}, {("gateway", "gateway/nginx/render.sh")}))
        self.edit("gateway/nginx/render.sh", 'zone = ENVIRON["RENDER_PART_ZONE"]', 'zone = ENVIRON["RENDER_PART_ZONEX"]')
        self.edit("gateway/nginx/render.sh", ' RENDER_PART_ZONE="$zone"', ' RENDER_PART_ZONEQ="$zone"')
        after = channels.build(self.inv()).ch["env"]
        self.assertFalse(sites(after, "RENDER_PART_ZONE", "give") | sites(after, "RENDER_PART_ZONE", "take"))
        self.assertTrue(sites(after, "RENDER_PART_ZONEX", "take"))  # 받는 이름만 바뀌면 받기만 남는다
        self.assertTrue(sites(after, "RENDER_PART_ZONEQ", "give"))

    def test_add_env_and_cross_module_call(self):
        before = channels.build(self.inv()).ch["env"]
        self.assertFalse(before.names("take") & {"WORKSPACE_SABOTAGE_X"})
        self.add_file("rest/zz_sabotage.py", "import os\nimport workspace_worker\n\n\ndef f():\n"
                      "    os.environ.get('WORKSPACE_SABOTAGE_X')\n    workspace_worker.send_command('a', 'b')\n")
        inv = self.inv()
        after = channels.build(inv).ch["env"]
        self.assertIn("WORKSPACE_SABOTAGE_X", after.names("take"))
        g = callgraph.build(inv, cpp_json="/nonexistent/cpp_graph.json")
        hit = [(a, b) for a, b, _ in g.edges if b in g.nodes and g.nodes[a]["file"] == "rest/zz_sabotage.py"
               and g.nodes[b]["name"] == "send_command"]
        self.assertTrue(hit)
        self.assertIn(("rest", "pyworker"), mod_pairs(modmap.build(inv)))


class TraceCompare(unittest.TestCase):
    """실행 대조 사보타주: 정적 선을 지우면 실행에만 칸이 늘고, 없는 선을 더하면 지난 몫 분모만 는다."""

    def graph(self, edges):
        g = callgraph.Graph()
        for n, (a, b) in {"A": (1, 10), "B": (20, 30), "C": (40, 50)}.items():
            g.node(n, name=n, file="x/y.cpp", line=a, end=b, module="m", lang="cpp", mangled="_Z" + n, kind="FUNCTION_DECL")
        for e in edges:
            g.edges[e] += 1
        return g

    def rows(self):
        def r(callee_line, site_line, name):
            return {"callee": ["_Z" + name, name + "()", "/src/x/y.cpp", callee_line],
                    "site": ["_ZA", "A()", "/src/x/y.cpp", site_line], "procs": 1}
        return {"rows": [r(21, 5, "B"), r(41, 6, "C")], "procs": {"t": 1}}

    def test_both_directions(self):
        s = trace_cmp.compare_cpp(self.graph([("A", "B", "direct"), ("A", "C", "direct")]), self.rows())
        self.assertEqual((s["run_pairs"], s["run_matched"], s["run_only"]), (2, 2, 0))
        s = trace_cmp.compare_cpp(self.graph([("A", "B", "direct")]), self.rows())  # 정적 선 하나 끊음
        self.assertEqual((s["run_matched"], s["run_only"], s["shapes"].get("run_only.other")), (1, 1, 1))
        s = trace_cmp.compare_cpp(self.graph([("A", "B", "direct"), ("A", "C", "direct"), ("B", "C", "direct")]), self.rows())
        self.assertEqual((s["static_pairs"], s["static_seen"]), (3, 2))  # 안 돈 정적 선은 분모에만


if __name__ == "__main__":
    unittest.main()
