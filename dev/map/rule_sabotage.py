"""기준 원칙 ↔ 검사 짝이 실제로 막는가(13-3 의 '표시만 쟀다'를 닫는 도구): 원칙을 어기는 코드를 **복제본**에 넣고
그 원칙의 검사가 실패하는지 본다. 이 파일은 dev/test_workers.py 가 검사인 원칙 묶음(정적 검사·맥에서 도는 실행 검사).

쓰는 법:
  git clone -q --local <저장소> <복제본>
  python3 dev/map/rule_sabotage.py <복제본> [원칙 …]     # 복제본 안 파일을 바꿨다가 되돌린다 — 저장소 본체는 받지 않는다
출력: 잡음/놓침 원칙 검사 무엇을 어겼나, 끝에 잡은 수/전체. 원본이 그 환경에서 통과하지 않는 검사는 '건너뜀'."""
import json, os, re, subprocess, sys

R = os.path.abspath(sys.argv[1]) if len(sys.argv) > 1 else ""
ONLY = set(sys.argv[2:])
HOME = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # 이 도구가 든 저장소


def p(rel):
    return os.path.join(R, rel)


def append(rel, text):
    def f():
        open(p(rel), "a").write("\n" + text + "\n")
    return rel, f


def new(rel, text):
    def f():
        os.makedirs(os.path.dirname(p(rel)), exist_ok=True)
        open(p(rel), "w").write(text)
    return rel, f


def sub(rel, old, newt, count=1, regex=False):
    def f():
        s = open(p(rel)).read()
        t = re.sub(old, newt, s, count=count, flags=re.M) if regex else s.replace(old, newt, count)
        assert t != s, "바꿀 글을 못 찾음: %s %r" % (rel, old)
        open(p(rel), "w").write(t)
    return rel, f


def jsonedit(rel, fn):
    def f():
        d = json.load(open(p(rel)))
        fn(d)
        json.dump(d, open(p(rel), "w"), ensure_ascii=False, indent=2)
    return rel, f


def stable_link():
    """A16: 가장 안정적인 라이브러리가 가장 불안정한 라이브러리에 링크하게"""
    import collections
    rels = subprocess.run(["git", "-C", R, "ls-files", "*CMakeLists.txt"], capture_output=True, text=True).stdout.split()
    txt = {r: open(p(r)).read() for r in rels if "third_party" not in r and not re.match(r"(managers/[a-z]+|monitor|workers/replay|gateway|manager)/lib/libworker/", r)}
    libs = {n: r for r, t in txt.items() for n in re.findall(r"add_library\((\w+)", t)}
    edges = collections.defaultdict(set)
    for t in txt.values():
        for m in re.finditer(r"target_link_libraries\((\w+)\s+([^)]*)\)", t):
            if m.group(1) in libs:
                edges[m.group(1)] |= {b for b in re.findall(r"[\w:]+", m.group(2)) if b in libs and b != m.group(1)}
    ca = collections.Counter(b for a in edges for b in edges[a])
    a = max(libs, key=lambda l: (ca[l] - len(edges[l]), l))            # 많이 기대어지고 제는 안 기댐
    b = max((l for l in libs if l != a and a not in edges[l]), key=lambda l: (len(edges[l]) - ca[l], l))
    rel = libs[a]
    open(p(rel), "a").write("\ntarget_link_libraries(%s PRIVATE %s)\n" % (a, b))
    return rel


def a16():
    rel = "__a16__"
    return rel, stable_link


def settings_key(d):
    d["groups"][0]["fields"].append({"key": "WORKSPACE_ZZ_NEW", "label": "x", "type": "string", "apply": "live", "default": ""})


def mission_uses_fault(d):
    d["uses"]["fault"] = {"required": False, "from": "fault", "version": "1.0", "commands": ["fault.ack"], "description": "x"}


def io_unknown(d):
    d["zz_unknown"] = 1


def role_changed(d):
    d["zz_added_without_bump"] = {"x": 1}


T = "dev/test_workers.py"
CASES = [
    # (원칙, 검사, 깨뜨리기, 무엇을 어겼나)
    ("A1", "Layers.test_core_does_not_use_libworker", append("managers/fault/lib/fault/core/src/engine.cpp", '#include "worker/host.hpp"'), "코어가 libworker 를 include"),
    ("A1", "Layers.test_platform_core_includes_only_core", append("manager/core/peers.cpp", '#include "app.hpp"'), "플랫폼 코어가 core 밖 헤더를 include"),
    ("A2", "Layers.test_mode_decided_in_one_place", append("gateway/src/sys.cpp", 'static bool zz_mode(const std::string& m) { return m == "development"; }'), "모드 글자 비교를 새 자리에"),
    ("A3", "PublicEntrances.test_no_internal_includes", append("gateway/core/routes.cpp", '#include "../src/server.hpp"'), "다른 폴더 내부를 include"),
    ("A3", "PublicEntrances.test_cmake_include_dirs_stay_home", append("gateway/CMakeLists.txt", "include_directories(../manager/src)"), "CMake 가 남의 src 를 엶"),
    ("A4", "Layers.test_modules_know_only_ports", append("workers/_template/lib/peer/src/module.cpp", '#include "source/module.hpp"'), "모듈이 다른 모듈 헤더를 include"),
    ("A5", "Dependencies.test_code_uses_only_declared_inputs", append("managers/fault/lib/fault/src/module.cpp", 'static void zz_u(worker::Host& h) { h.uses("undeclared_input"); }'), "선언 안 한 입력을 코드가 씀"),
    ("A5", "Dependencies.test_command_graph_has_no_cycle", jsonedit("managers/mission/io.json", mission_uses_fault), "mission ↔ fault 명령 순환"),
    ("A6", "Layers.test_core_os_headers_are_ledgered", append("managers/fault/lib/fault/core/src/engine.cpp", "#include <unistd.h>"), "코어가 장부 밖 OS 헤더"),
    ("A7", "ThirdPartyCopies.test_json_copies_match", append("gateway/lib/third_party/nlohmann/json.hpp", "// changed"), "바깥 라이브러리 사본이 원본과 다름"),
    ("A9", "EngineAndRules.test_device_values_are_not_constants", append("gateway/src/sys.cpp", 'static const char* zz_addr = "192.168.0.10";'), "장비 주소를 코드 상수로"),
    ("A10", "PlatformBins.test_source_change_after_release_is_seen", sub("dev/build_product.py", "    return r.returncode != 0\n", "    return False\n"), "확정 뒤 소스 변경을 못 봄"),
    ("A11", "LibCopies.test_third_party_copies_match", append("manager/lib/third_party/nlohmann/json.hpp", "// changed"), "third_party 사본 판이 다름"),
    ("A11", "LibCopies.test_copies_match_template", append("managers/fault/lib/libworker/src/host.cpp", "// changed"), "libworker 사본이 원본과 다름"),
    ("A12", "StateOwners.test_data_files_have_one_owner", append("manager/src/app.cpp", 'static const char* zz_users = "users.json";'), "남의 데이터 파일을 직접 다룸"),
    ("A13", "DeadCode.test_public_functions_are_called", append("gateway/core/routes.hpp", "int zz_never_called(int a);"), "부르는 곳 없는 공개 함수"),
    ("A14", "PortSize.test_ports_stay_narrow", sub("manager/core/ports.hpp", "struct Clock {\n", "struct Clock {\n    virtual int zz_more() = 0;\n"), "포트 연산을 늘림"),
    ("A15", "CoChange.test_settings_keys_agree", jsonedit("install/config/workspace-settings.json", settings_key), "설정 키를 한 곳에만 더함"),
    ("A16", "Stability.test_dependencies_point_to_stability", a16(), "안정적인 라이브러리가 불안정한 쪽에 링크"),
    ("A17", "PlatformBins.test_every_manager_is_listed", sub("dev/build_product.py", '    for m in sorted(glob.glob(os.path.join(ROOT, "managers", "*", "CMakeLists.txt"))):', '    for m in sorted(glob.glob(os.path.join(ROOT, "managers", "[c-f]*", "CMakeLists.txt"))):'), "매니저 목록을 손으로 좁힘"),
    ("A19", "SizeRatchet.test_sizes", new("gateway/src/zz_big.cpp", "// x\n" * 801), "800줄 넘는 새 파일"),
    ("A19", "FunctionLength.test_long_functions_do_not_grow", new("gateway/src/zz_long.cpp", "void zz_long() {\n" + "    int a = 0;\n" * 125 + "}\n"), "120줄 넘는 새 함수"),
    ("B5", "WaitsAndThreads.test_raw_waits_are_ledgered", append("gateway/src/sys.cpp", "static void zz_w(std::condition_variable& cv, std::unique_lock<std::mutex>& lock) { cv.wait(lock); }"), "상한 없는 대기"),
    ("B6", "WaitsAndThreads.test_python_command_replies_are_bounded", sub("workers/_template/python/workspace_worker.py", "                        self._rep.get_nowait()\n                        self.dropped_replies += 1\n", "                        break\n"), "답 큐가 차면 버리지 않고 멈춤"),
    ("B8", "WaitsAndThreads.test_threads_are_watched_or_ledgered", append("gateway/src/sys.cpp", "static void zz_t() { std::thread([] {}).detach(); }"), "감시 밖 스레드"),
    ("B11", "RunUnits.test_table_matches_start_shell", append("workspace-start.sh", "sleep 100 &"), "표에 없는 것을 뒤로 띄움"),
    ("B15", "WaitsAndThreads.test_wall_clock_only_for_timestamps", append("gateway/core/routes.cpp", "static long zz_now() { return time(nullptr); }"), "벽시계를 새 자리에"),
    ("R2", "RealtimePath.test_stage_queue_has_no_forbidden_calls", append("workers/_template/lib/libworker/include/worker/queue.hpp", "inline void zz_q() { std::mutex m; }"), "실시간 큐에 보통 잠금"),
    ("D4", "AtomicWrites.test_rename_sites_also_fsync", new("gateway/src/zz_ren.cpp", '#include <cstdio>\nvoid zz_ren() { rename("a", "b"); }\n'), "fsync 없는 rename"),
    ("C11", "Swallowing.test_shell_or_true_has_a_reason", append("workspace-start.sh", "false || true"), "이유 없는 || true"),
    ("C11", "Swallowing.test_cpp_empty_catch_has_a_reason", append("gateway/src/sys.cpp", "static void zz_c() { try { } catch (...) {} }"), "빈 catch"),
    ("I1", "IoDefinitions.test_io_files", jsonedit("managers/fault/io.json", io_unknown), "입출력 정의에 모르는 항목"),
    ("I2", "IoDefinitions.test_changed_definitions_bump_version", jsonedit("managers/fault/io/fault.json", role_changed), "정의를 바꾸고 판을 안 올림"),
    ("I6", "I18n.test_no_hangul_in_screen_code", append("ui/web/shell.js", 'const zzText = "한글 글";'), "화면 코드에 한글 글"),
    ("I7", "Accessibility.test_icon_buttons_have_names", append("ui/web/shell.js", 'const zzBtn = () => iconButton({ icon: "x" });'), "이름 없는 아이콘 버튼"),
    ("I7", "Accessibility.test_buttons_come_from_the_kit", append("ui/web/shell.js", 'const zzB = () => h("button", {});'), "버튼을 직접 만듦"),
    ("S1", "EntryPoints.test_ports_match_the_table", sub("install/config/workspace.env", "WORKSPACE_REST_PORT=8080", "WORKSPACE_REST_PORT=9999"), "입구 표에 없는 포트"),
    ("S8", "EntryPoints.test_mediamtx_extras_stay_off", sub("install/config/mediamtx.yml", "api: false", "api: true"), "닫아 둔 기능을 켬"),
    ("S3", "Secrets.test_no_secrets_in_repo", new("gateway/src/zz_sec.cpp", 'static const char* pass' + 'word = "hunter2' + 'hunter2";\n'), "코드에 비밀번호 글자"),
    ("S4", "ProductDefaults.test_product_login_is_on_unless_turned_off", sub("dev/build_product.py", 'return "off" if product.get("login") is False else "on"', 'return "on" if product.get("login") is True else "off"'), "로그인 기본을 끔으로"),
    ("S10", "Outbound.test_no_outbound_client_in_platform", append("gateway/src/sys.cpp", 'static void zz_o() { httplib::Client c("example.com"); }'), "플랫폼이 바깥으로 요청"),
    ("S10", "Outbound.test_proxy_targets_are_fixed", append("gateway/nginx/nginx.conf.in", "            proxy_pass http://$arg_target;"), "요청 값으로 넘길 곳을 정함"),
    ("S16", "BundleSigning", sub("install/product/verify-bundle.sh", r'^openssl dgst -sha256 -verify "\$key" -signature "\$dir/SHA256SUMS.sig" "\$dir/SHA256SUMS" >/dev/null 2>&1 \\\n', "true \\\n", regex=True), "서명 확인을 건너뜀"),
    ("O11", "SupplyChain.test_actions_pinned_by_commit", sub(".github/workflows/check.yml", "actions/checkout@11bd71901bbe5b1630ceea73d27597364c9af683", "actions/checkout@v4"), "액션을 태그로"),
    ("Q8", "Traceability.test_listed_tests_exist", append("docs/requirements-tests.md", "| x | `test_zz_not_in_code` |"), "표에 없는 시험 이름"),
    ("S19", "Traceability.test_listed_tests_exist", append("docs/security-checklist.md", "| x | `test_zz_not_in_code` |"), "보안 점검표에 코드에 없는 시험 이름"),
    ("A20", "CommandGate.test_command_senders_are_ledgered", append("managers/status/lib/status/src/module.cpp", 'static void zz_bypass() { worker::send_command("/run/cmd/cam1.sock", "camera.zoom", {}); }'), "매니저가 mission 을 거치지 않고 워커 명령 소켓에 바로 보냄"),
    ("B1", "RunUnits.test_fault_table_covers_the_known_units", sub("design.md", r"^\| MediaMTX \| 상시 \| 1 \| systemd[^\n]*\n", "", regex=True), "서비스 파일은 있는데 실행 단위 표에 행이 없음"),
    ("B9", "ChannelPromises.test_every_socket_kind_has_a_promise_row", append("manager/src/main.cpp", 'static const char* kZzAlarm = "/alarm.sock";'), "새 소켓 종류가 생겼는데 약속 표에 행이 없음"),
    ("O6", "HostEntry.test_every_main_runs_on_the_host", sub("workers/replay/src/main.cpp", "return host.run(argc, argv);", "return 0;"), "워커 main 이 호스트를 돌리지 않음"),
    ("O9", "AlertDocs.test_default_rules_have_doc_rows", sub("managers/fault/presets/default.json", '"above": 85', '"above": 90'), "경보 임계값을 바꾸고 문서 행은 그대로"),
    ("O14", "AdminCommands.test_table_matches_the_commands", sub("install/product/install.sh", "    --status) ACTION=status ;;", "    --status) ACTION=status ;;\n    --wipe) ACTION=wipe ;;"), "관리 동작을 더하고 관리 명령 표에는 없음"),
    ("Q5", "DesignChecklist.test_checklist_asks_every_topic", sub("design.md", r"^\| 보안 \| 바깥에서 온 값[^\n]*\n", "", regex=True), "설계 점검 목록에서 보안 갈래를 뺌"),
    ("Q6", "DocsSayNow.test_design_docs_carry_no_dates", append("docs/gateway.md", "| 상태 | 구현(2026-12-24) |"), "설계 글에 구현 날짜를 적음"),
    ("C1", "StartShellRestarts", sub("workspace-start.sh", "  RESTART_DUE[$name]=$(( SECONDS + d ))", "  RESTART_DUE[$name]=$(( SECONDS + 100000 ))"), "죽은 게이트웨이를 다시 안 띄움(리눅스 root 에서만 돈다)"),
    ("C4", "StartShellRestarts", sub("workspace-start.sh", "  d=$(( d == 0 ? 2 : (d * 2 > 30 ? 30 : d * 2) ))", "  d=2"), "다시 띄우는 간격이 안 늘어남(리눅스 root 에서만 돈다)"),
    ("B10", "BuildOrphans", sub("dev/build_product.py", "            if os.getppid() != want:\n", "            if False:\n", count=2), "부모가 죽어도 빌드가 안 끝남"),
]


def run(test):
    r = subprocess.run([sys.executable, "-W", "ignore", T, test], cwd=R, capture_output=True, text=True)
    return r.returncode, (r.stderr.strip().splitlines() or [""])[-1]


def is_clone(path):
    """복제본만 받는다: git 저장소이고, 이 도구가 든 저장소가 아니다"""
    return bool(path) and os.path.isdir(os.path.join(path, ".git")) and not os.path.samefile(path, HOME)


def clean():
    assert is_clone(R)
    subprocess.run(["git", "-C", R, "reset", "-q", "--hard"], check=True)
    subprocess.run(["git", "-C", R, "clean", "-qfd"], check=True)


def main():
    if not is_clone(R):
        sys.exit("복제본 폴더를 준다(저장소 본체는 받지 않는다).\n" + __doc__)
    clean()
    caught = total = 0
    for rule, test, (_rel, mut), what in CASES:
        if ONLY and rule not in ONLY:
            continue
        rc0, t0 = run(test)
        if rc0 != 0 or "skipped" in t0:
            print("건너뜀 %-4s %s — 원본이 이 환경에서 %s" % (rule, test, t0))
            continue
        total += 1
        try:
            mut()
            rc, t = run(test)
        except AssertionError as e:
            rc, t = 0, "깨뜨리기 실패: %s" % e
        finally:
            clean()
        caught += rc != 0
        print("%s %-4s %-58s %s%s" % ("잡음" if rc else "놓침", rule, test, what, "" if rc else "  ← " + t))
    print("%d/%d" % (caught, total))


if __name__ == "__main__":
    main()
