"""channels.py 의 통로 측정기 일부(파일 크기 상한 800줄 때문에 나눔). 뜻은 channels.py 머리말."""
import collections  # noqa: F401
import json
import os
import re

from channels_base import _ln, _mln, strip_cpp, strip_py, strip_js, strip_sh, files, is_test, _walk, _func_end  # noqa: F401


# ---------------------------------------------------------------- env

ENV_NAME = r"[A-Z][A-Z0-9_]{2,}"
# 운영 체제가 주는 환경 변수 — 우리 셸이 자식에게 다시 넘겨도(env HOME=… gateway) 우리 통로로 세지 않는다(chan_cmp 도 같은 목록)
SYSTEM_ENV = {"HOME", "HOSTNAME", "LOGNAME", "MAIL", "SHELL", "USER", "PATH", "PWD", "TERM", "LANG", "TMPDIR", "TZ"}
SH_LOCAL_HINT = re.compile(r"^(WORKSPACE_|WORKER_|MEDIA_|REST_|MANAGER_|GW_|PM_|NOTIFY_|XDG_|LD_|PYTHON|SOURCE_DATE|SUDO_|JETSON|BOARD|PROFILE|DATA|ROOT)")


def ch_env(inv, C):
    c = C.add("env", "환경 변수", "channels.ch_env")
    for f in files(inv, {"cpp"}):
        t = strip_cpp(inv.read(f.path))
        for m in re.finditer(r'getenv\(\s*"(' + ENV_NAME + r')"\s*\)', t):
            c.take(m.group(1), f.module, f.path, _mln(t, m))
        for m in re.finditer(r'getenv\(\s*([a-z_][\w.]*)\s*\)', t):
            c.miss("cpp.getenv(변수)", f.path, _mln(t, m), m.group(0))
        for m in re.finditer(r'"(' + ENV_NAME + r')=', t):
            if m.group(1) in ("READY", "WATCHDOG", "STOPPING", "STATUS", "MAINPID", "ERRNO"):  # notify 줄 키(환경 변수 아님)
                continue
            c.give(m.group(1), f.module, f.path, _mln(t, m))
        for m in re.finditer(r'setenv\(\s*"(' + ENV_NAME + r')"', t):
            c.give(m.group(1), f.module, f.path, _mln(t, m))
        # 게이트웨이 설정 표: 이름 글로 workspace.env 키를 읽고 씀
        for m in re.finditer(r'"(WORKSPACE_[A-Z0-9_]+)"', t):
            c.take(m.group(1), f.module, f.path, _mln(t, m))
    for f in files(inv, {"py"}):
        t = strip_py(inv.read(f.path))
        for m in re.finditer(r'environ(?:\.get)?[\[(]\s*["\'](' + ENV_NAME + r')["\']', t):
            c.take(m.group(1), f.module, f.path, _mln(t, m))
        for m in re.finditer(r'getenv\(\s*["\'](' + ENV_NAME + r')["\']', t):
            c.take(m.group(1), f.module, f.path, _mln(t, m))
        for m in re.finditer(r'environ(?:\.get)?[\[(]\s*([a-z_]\w*)\s*[\],)]', t):
            c.miss("py.environ(변수)", f.path, _mln(t, m), m.group(0))
        for m in re.finditer(r'''(?:env|environ)\[\s*["'](''' + ENV_NAME + r''')["']\s*\]\s*=|["'](''' + ENV_NAME + r''')["']\s*:\s*(?=[^,}]*[,}])''', t):
            n = m.group(1) or m.group(2)
            if m.group(2) and not re.search(r'env|ENV|environ', t[max(0, m.start() - 300): m.start()]):
                continue
            c.give(n, f.module, f.path, _mln(t, m))
    for f in files(inv, {"sh"}) :
        t = strip_sh(inv.read(f.path))
        for m in re.finditer(r'environ(?:\.get)?[\[(]\s*["\'](' + ENV_NAME + r')["\']', t):
            c.take(m.group(1), f.module, f.path, _mln(t, m))  # 셸 속 python3 - <<EOF 조각
        exported = set()
        for m in re.finditer(r'(?m)(?:^|[\s;&(])(?:export\s+|local\s+|readonly\s+)?(' + ENV_NAME + r')=', t):
            n = m.group(1)
            if "export" in m.group(0) or SH_LOCAL_HINT.match(n):
                c.give(n, f.module, f.path, _mln(t, m))
                exported.add(n)
        for m in re.finditer(r'\$\{?(' + ENV_NAME + r')\b', t):
            n = m.group(1)
            if SH_LOCAL_HINT.match(n) or n in exported:
                c.take(n, f.module, f.path, _mln(t, m))
    # 이름 머리 규칙 밖의 환경 변수: 한 셸이 읽기만 하고(자기 파일에 대입 없음) 다른 우리 파일이 대입해 넘긴 이름
    # (apply.sh 의 tls_env=(RENDER_TLS_CERT=… ) → env "${tls_env[@]}" render.sh 가 $RENDER_TLS_CERT,
    #  시험의 env=dict(os.environ, CERT_IPS=…) → make-cert.sh 가 ${CERT_IPS-…})
    assigned, reads = collections.defaultdict(list), collections.defaultdict(list)
    for f in files(inv, {"sh"}):
        t = strip_sh(inv.read(f.path))
        own = {m.group(1) for m in re.finditer(r'(?m)(?:^|[\s;&(])(?:export\s+|local\s+|readonly\s+|declare\s+-\w+\s+)?(' + ENV_NAME + r')\+?=', t)}
        own |= {m.group(1) for m in re.finditer(r'\b(?:for|read(?:\s+-\w+)*)\s+(' + ENV_NAME + r')\b', t)}
        for m in re.finditer(r'(?m)(?:^|[\s;&(])(' + ENV_NAME + r')=', t):
            assigned[m.group(1)].append((f, _mln(t, m)))
        for m in re.finditer(r'\$\{?(' + ENV_NAME + r')\b', t):
            if m.group(1) not in own:
                reads[m.group(1)].append((f, _mln(t, m)))
    for f in files(inv, {"py"}):
        t = strip_py(inv.read(f.path))
        for d in re.finditer(r'dict\(\s*os\.environ\s*,([^)]*)\)', t):
            for m in re.finditer(r'\b(' + ENV_NAME + r')\s*=', d.group(1)):
                assigned[m.group(1)].append((f, _mln(t, d)))
    for n, rs in reads.items():
        gs = [(g, ln) for (g, ln) in assigned.get(n, []) if all(g.path != r.path for (r, _l) in rs)]
        if not gs or SH_LOCAL_HINT.match(n) or n in SYSTEM_ENV:
            continue
        for (r, ln) in rs:
            c.take(n, r.module, r.path, ln)
        for (g, ln) in gs:
            c.give(n, g.module, g.path, ln)
    for f in inv.ours({"conf"}):
        t = inv.read(f.path)
        if f.path.endswith(".env") or ".env" in os.path.basename(f.path):
            for m in re.finditer(r'(?m)^\s*#?\s*(' + ENV_NAME + r')=', t):
                c.give(m.group(1), f.module, f.path, _mln(t, m))
        for m in re.finditer(r'Environment="?(' + ENV_NAME + r')=', t):
            c.give(m.group(1), f.module, f.path, _mln(t, m))
        for m in re.finditer(r'\$\{?(' + ENV_NAME + r')\b', t):
            c.take(m.group(1), f.module, f.path, _mln(t, m))
    for f in inv.ours({"other", "conf"}):
        if f.path.startswith(".github/"):
            t = inv.read(f.path)
            for m in re.finditer(r'(?m)^\s+(' + ENV_NAME + r'):', t):
                c.give(m.group(1), f.module, f.path, _mln(t, m))
    c.notes.append("방향 없는 집계: 쓰기·읽기를 글 모양으로만 가른다(셸 지역 변수와 환경 변수를 가르지 못해, 셸은 이름 머리 규칙 SH_LOCAL_HINT 로 거름)")
    return c


# ---------------------------------------------------------------- path

PATH_RE = re.compile(r'''["'`/]((?:config|run|state|records|logs|cache|tmp)/[A-Za-z0-9_.<>{}$*/-]*[A-Za-z0-9_>}*]|[a-z][a-z0-9_.-]*\.(?:sock|jsonl?|env|yml|lock|pid|csv)|\.[a-z][a-z0-9_-]*\.sock)(?=["'`\s),;])''')  # 끝 .x.sock = 이름+접미


def norm_path(p):
    while p.endswith("}") and p.count("}") > p.count("{"):
        p = p[:-1]  # "${X:-$data/run/nginx}" 의 닫는 괄호
    p = re.sub(r"\$\{[^}]*\}|\$\w+|<[^>]*>|\{[^}]*\}|%s|\*", "*", p)
    p = re.sub(r"\*+", "*", p)
    return p


SH_VAR_PATH = re.compile(r'(?m)^[ \t]*(?:local\s+)?([A-Za-z_]\w*)="?([^"\n]*?)"?[ \t]*(?:$|;|#)')
DATA_DIR_RE = re.compile(r'((?:config|run|state|records|logs|cache|tmp)(?:/[A-Za-z0-9_.-]+)*)\}?$')


def sh_var_paths(c, f, t):
    """셸 변수로 이은 경로: dir="${X:-$data/run/nginx}" … "$dir/nginx.conf" → run/nginx/nginx.conf,
    for f in config/mode state/x.bak; do … "$DATA/$f" → 목록의 각 경로. (PATH_RE 는 글자 그대로의 경로만 본다)"""
    var = {}
    for m in SH_VAR_PATH.finditer(t):
        d = DATA_DIR_RE.search(m.group(2).rstrip("}"))
        if d and "$" in m.group(2):  # 데이터 폴더 변수에 붙인 폴더
            var[m.group(1)] = d.group(1)
    for name, base in var.items():
        for m in re.finditer(r'\$\{?' + name + r'\}?/([A-Za-z0-9_.-]+)', t):
            if m.group(1) not in ("*",):
                c.take(norm_path(base + "/" + m.group(1)), f.module, f.path, _ln(t, m.start()))
    for m in re.finditer(r'(?s)\bfor\s+(\w+)\s+in\s+([^;\n]+);\s*do(.{0,600}?)\bdone\b', t):
        v, words, body = m.group(1), m.group(2).split(), m.group(3)
        if re.search(r'/\$\{?' + v + r'\b', body):
            for w in words:
                if "/" in w and "$" not in w and DATA_DIR_RE.match(w):
                    c.take(w, f.module, f.path, _ln(t, m.start(2)))


def ch_path(inv, C):
    c = C.add("path", "데이터 폴더 파일·소켓 경로", "channels.ch_path")
    langs = {"cpp", "py", "js", "sh", "conf", "cmake"}
    c.notes.append("시험 파일(test/·test_*.py·rest/)은 뺀다 — 가짜 파일 이름이 섞여서")
    for f in files(inv, langs, lambda p: not is_test(p)):
        raw = inv.read(f.path)
        t = {"cpp": strip_cpp, "py": strip_py, "js": strip_js, "sh": strip_sh}.get(f.lang, lambda x: x)(raw)
        for m in PATH_RE.finditer(t):
            p = norm_path(m.group(1))
            if p.startswith("."):
                p = "*" + p  # worker_id + ".stream.sock"
            if p in ("*", "config/*", "run/*") or p.endswith(".json") and "/" not in p and p in ("package.json",):
                continue
            c.take(p, f.module, f.path, _mln(t, m))
        if f.lang == "sh":
            sh_var_paths(c, f, t)
    # 이름 하나로 '주는 쪽'을 가를 수 없어, 둘 이상 모듈이 같은 경로 글을 쓰면 통로로 본다(아래 summary 대체)
    return c


# ---------------------------------------------------------------- launch

def ch_launch(inv, C):
    c = C.add("launch", "프로세스 띄우기(systemd·스크립트·exec)", "channels.ch_launch")
    allp = set(inv.files)
    names = collections.defaultdict(list)
    for p in allp:
        names[os.path.basename(p)].append(p)
    # 실행 파일 이름 → 그 실행 파일을 만드는 모듈(add_executable)
    exe_owner = {}
    for f in inv.ours({"cmake"}):
        t = inv.read(f.path)
        for m in re.finditer(r'add_executable\(\s*([\w-]+)', t):
            exe_owner.setdefault(m.group(1), (f.module, f.path))
    for p in allp:
        f = inv.files[p]
        if f.kind == "bin" and os.path.basename(p) != "BUILD":
            exe_owner.setdefault(os.path.basename(p), (inv.canon_module(p), p))
    for n, (m, p) in exe_owner.items():
        c.give(n, m, p, 1)
    for p in allp:
        f = inv.files[p]
        if f.kind == "ours" and f.lang in ("sh", "py"):
            c.give(os.path.basename(p), f.module, p, 1)

    def target(tok, f, ln, snip):
        b = os.path.basename(tok.strip("\"'"))
        if b in exe_owner or (b in names and any(inv.files[x].kind == "ours" for x in names[b])):
            c.take(b, f.module, f.path, ln)
            return True
        return False

    for f in files(inv, {"sh", "conf", "other"}):
        t = strip_sh(inv.read(f.path))
        for m in re.finditer(r'''(?:^|[\s;&|(`"'=])((?:\$\{?\w+\}?|@\w+@|~|\.)?/?[\w@${}./-]*/([\w.-]+\.(?:sh|py)|[a-z][\w-]*-(?:manager|worker|cli)|gateway|sysmon|process-manager))\b''', t, re.M):
            target(m.group(2), f, _mln(t, m), m.group(1))
        for m in re.finditer(r'ExecStart=(\S+)\s*(\S*)', t):
            for tok in m.groups():
                if tok:
                    target(tok, f, _mln(t, m), m.group(0))
        for m in re.finditer(r'''\b(?:bash|sh|python3|exec|sudo)\s+("?\$[\w{}]+"?)(?=\s|$)''', t):
            c.miss("sh.실행=변수", f.path, _mln(t, m), m.group(0))
    for f in files(inv, {"cpp"}, lambda p: not is_test(p)):
        t = strip_cpp(inv.read(f.path))
        for m in re.finditer(r'"([^"\s]*?/)?([\w.-]+\.(?:sh|py)|workspace-[\w-]+|tegrastats|nginx|systemctl|mediamtx|ffmpeg|gst-launch-1\.0)"', t):
            if not target(m.group(2), f, _mln(t, m), m.group(0)):
                c.take("ext:" + m.group(2), f.module, f.path, _mln(t, m))
        for m in re.finditer(r'\b(?:posix_spawnp?|execvp?|execve|run_capture|spawn|run_cmd|run_child)\s*\(', t):
            seg = t[m.start(): m.start() + 160]
            if not re.search(r'"[\w./-]+"', seg.split(";")[0]):
                c.gen("cpp.실행=변수(인자 목록)", f.path, _mln(t, m), seg.split("\n")[0])
    for f in files(inv, {"py"}):
        t = strip_py(inv.read(f.path))
        for m in re.finditer(r'''["']([^"'\s]*/)?([\w.-]+\.(?:sh|py)|[a-z][\w-]*-(?:manager|worker|cli)|process-manager|gateway)["']''', t):
            target(m.group(2), f, _mln(t, m), m.group(0))
    # CMake add_test: ctest 가 띄우는 시험 실행 파일
    for f in inv.ours({"cmake"}):
        t = re.sub(r"#[^\n]*", "", inv.read(f.path))
        for m in re.finditer(r'add_test\(\s*(?:NAME\s+)?[\w-]+\s+(?:COMMAND\s+)?([\w-]+)', t):
            c.take(m.group(1), f.module, f.path, _mln(t, m))
    # worker-types.json exec: 워커 type 이 띄울 실행 파일(Manager 가 띄움)
    for f in inv.ours({"json"}):
        if not f.path.endswith("worker-types.json"):
            continue
        d = json.loads(inv.read(f.path))
        for tname, tv in (d.items() if isinstance(d, dict) else []):
            ex = tv.get("exec") if isinstance(tv, dict) else None
            if isinstance(ex, str):
                ex = [ex]
            if not ex:
                continue
            tok = next((x for x in ex if not x.startswith("-") and x not in ("python3", "bash", "sh", "/usr/bin/env")), ex[0])
            b = os.path.basename(tok.replace("{folder}", "").replace("${folder}", ""))
            c.take(b, "manager", f.path, 1)  # 띄우는 쪽은 Manager(선언은 워커 폴더)
            c.notes.append(f"worker-types exec: {f.path} {tname} → {b} (Manager 가 띄움)")
    return c


# ---------------------------------------------------------------- i18n

def ch_i18n(inv, C):
    c = C.add("i18n", "화면 글 아이디(언어팩)", "channels.ch_i18n")
    c.matcher = lambda t, g: t == g or (t.endswith(".") and g.startswith(t))
    for f in inv.ours({"json"}):
        if "/lang/" in f.path:
            d = json.loads(inv.read(f.path))
            for k in _flat_keys(d):
                c.give(k, f.module, f.path, 1)
    keys = c.names("give")
    # 데이터가 든 글 아이디: schema.json label·hint, panel.json title, io 정의 confirm 등 — 화면이 tr(f.label) 로 읽는다
    for f in inv.ours({"json"}):
        if "/lang/" in f.path:
            continue
        try:
            d = json.loads(inv.read(f.path))
        except ValueError:
            continue
        for node in _walk(d):
            if isinstance(node, str) and node in keys:
                c.take(node, f.module, f.path, 1)
    for f in files(inv, {"js", "cpp", "py"}, lambda p: not is_test(p)):
        t = {"js": strip_js, "cpp": strip_cpp, "py": strip_py}[f.lang](inv.read(f.path))
        for m in re.finditer(r'''\btr\(\s*["'`]([A-Za-z0-9_.-]+)["'`]''', t):
            c.take(m.group(1), f.module, f.path, _mln(t, m))
        for m in re.finditer(r'''["'`]([a-z][a-z0-9_]*(?:\.[a-z0-9_]+)+\.?)["'`]''', t):
            k = m.group(1)
            if k in keys or (k.endswith(".") and any(x.startswith(k) for x in keys)):
                if not re.search(r'\btr\(\s*$', t[max(0, m.start() - 8): m.start()]):
                    c.take(k, f.module, f.path, _mln(t, m))
        for m in re.finditer(r'''\btr\(\s*(`[^`]*\$\{|[a-zA-Z_][\w.]*\s*[,)])''', t):
            c.miss("js.tr(변수·틀)", f.path, _mln(t, m), m.group(0))
    return c


def _flat_keys(d, pre=""):
    if isinstance(d, dict):
        for k, v in d.items():
            if isinstance(v, dict):
                yield from _flat_keys(v, pre + k + ".")
            else:
                yield pre + k


# ---------------------------------------------------------------- signal

def ch_signal(inv, C):
    c = C.add("signal", "신호", "channels.ch_signal")
    for f in files(inv, {"cpp", "py"}, lambda p: not is_test(p)):
        t = strip_cpp(inv.read(f.path)) if f.lang == "cpp" else strip_py(inv.read(f.path))
        for m in re.finditer(r'\bkill(?:pg)?\([^;)]*?\b(?:signal\.)?(SIG[A-Z]+)', t):
            c.give(m.group(1), f.module, f.path, _mln(t, m))
        for m in re.finditer(r'\bkill(?:pg)?\(\s*[^,;]+,\s*([a-z_]\w*)\s*\)', t):
            c.miss("kill(신호=변수)", f.path, _mln(t, m), m.group(0))
        for m in re.finditer(r'(?:sigaddset\([^,]+,\s*|signal\(\s*|sigaction\(\s*|signal\.signal\(\s*signal\.)(SIG[A-Z]+)', t):
            c.take(m.group(1), f.module, f.path, _mln(t, m))
        # for (int s : {SIGCHLD, SIGTERM, …}) sigaddset(&mask, s) — 목록을 돌며 받는 신호(교차 확인이 찾은 모양)
        for m in re.finditer(r'for\s*\(\s*int\s+\w+\s*:\s*\{([^}]*)\}\s*\)\s*sigaddset', t):
            for n in re.findall(r'\b(SIG[A-Z]+)\b', m.group(1)):
                c.take(n, f.module, f.path, _mln(t, m))
    for f in files(inv, {"sh"}):
        t = strip_sh(inv.read(f.path))
        for m in re.finditer(r'\bkill\s+-(?:s\s+)?(SIG)?([A-Z]{3,})', t):
            c.give("SIG" + m.group(2), f.module, f.path, _mln(t, m))
        for m in re.finditer(r'\btrap\b[^\n]*', t):
            for s in re.findall(r'\b(?:SIG)?(TERM|INT|HUP|EXIT|USR1|USR2|CHLD|ALRM)\b', m.group(0)):
                c.take("SIG" + s, f.module, f.path, _mln(t, m))
    for f in inv.ours({"conf"}):
        t = inv.read(f.path)
        for m in re.finditer(r'KillSignal=(SIG[A-Z]+)', t):
            c.give(m.group(1), f.module, f.path, _mln(t, m))
    return c




ERR = r"[a-z][a-z_]{2,}"


def ch_errcode(inv, C):
    """오류 응답 코드: 매니저 api_error·워커 error_reply·게이트웨이 json_error 가 만들고, 게이트웨이 HTTP 상태 표·화면·시험이 읽는다."""
    c = C.add("errcode", "오류 응답 코드(error.code)", "channels.ch_errcode")
    give = [r'(?:json_error\(\s*\d+\s*,|error_reply\(|api_error\(|\breturn\s+error\()\s*["\'](' + ERR + r')["\']',
            r'\{\s*"code"\s*,\s*"(' + ERR + r')"\s*\}\s*,\s*\{\s*"message"',
            r'\b[a-z]\.code\s*=\s*(?:[^;"]*?"(' + ERR + r')"\s*:\s*)?"(' + ERR + r')"',  # 판정 결과 v.code·r.code(삼항 두 갈래)
            r'["\']code["\']\s*:\s*["\'](' + ERR + r')["\']\s*,\s*["\']message["\']']
    take = [r'\b(?:c|code)\s*[!=]==?\s*["\'](' + ERR + r')["\']',
            r'\(\s*[45]\d\d\s*,\s*["\'](' + ERR + r')["\']',  # 시험: (상태, 코드) 짝
            r'\[["\']code["\']\]\s*,\s*["\'](' + ERR + r')["\']',
            r'\(\s*["\'](' + ERR + r')["\']\s*,\s*[45]\d\d\s*\)']
    for f in files(inv, {"cpp", "py", "js"}):
        raw = inv.read(f.path)
        t = strip_cpp(raw) if f.lang in ("cpp", "js") else strip_py(raw)
        for pat in give:
            for m in re.finditer(pat, t):
                for n in [x for x in m.groups() if x]:
                    (c.take if is_test(f.path) else c.give)(n, f.module, f.path, _mln(t, m))
        for pat in take:
            for m in re.finditer(pat, t):
                c.take(m.group(1), f.module, f.path, _mln(t, m))
        for m in re.finditer(r'(?:json_error\(\s*\d+\s*,|error_reply\(|api_error\()\s*([a-z_][\w.]*)\s*,', t):
            c.miss(f.lang + ".code=변수", f.path, _mln(t, m), m.group(0))
    for f in inv.ours({"json"}):
        if "/io/" in f.path or f.path.endswith("io.json"):  # 계약이 명령마다 적은 "errors": [...]
            t = inv.read(f.path)
            for m in re.finditer(r'"errors"\s*:\s*\[([^\]]*)\]', t):
                for n in re.findall(r'"(' + ERR + r')"', m.group(1)):
                    c.decl(n, f.module, f.path, t[:m.start()].count("\n") + 1)
        if f.path.startswith("ui/web/lang/"):  # 화면은 tr("err." + code) 로 코드마다 글을 찾는다(ui/web/i18n.js)
            for m in re.finditer(r'"err\.(' + ERR + r')"\s*:', inv.read(f.path)):
                c.take(m.group(1), f.module, f.path, inv.read(f.path)[:m.start()].count("\n") + 1)
    return c
