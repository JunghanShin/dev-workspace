"""모듈 사이 통로(코드 선이 아닌 것) 측정기. 통로마다 '주는 쪽'(만들기·처리·선언)과 '받는 쪽'(보내기·읽기)을
이름으로 짝짓고, 이름을 글로 못 읽는 자리를 '이름 모름'(놓친 몫)으로 센다.

통로(종류 = 키):
  op       Manager API op         처리: manager `op == "x"` / 보내기: {"op","x"}·"op": "x"·게이트웨이 경로 표 op 칸
  rest     게이트웨이 REST 경로     처리: 경로 표·match·path ==·starts_with / 부르기: 화면 fetch·api·시험 URL·셸 curl·nginx
  cmd      워커 명령(명령 소켓)      선언: io/*.json commands / 처리: Module::handle `cmd == "x"`(모듈 이름.x)·호스트 내장 /
                                   보내기: CommandClient.send("x")·화면 command(ctx,"x")·{cmd:"x"}·시험 "cmd": "x"
  topic    스트림 주제              선언: io topics / 발행: {"topics",{{"x"}}·stream_line(..,{{"x"}}) / 구독: topics["x"]·contains("x")
  metric   heartbeat 지표          선언: io metrics / 냄: Metrics set("x")(모듈 접두)·core set_float("x") / 읽기: fault 규칙 metric.name
  event    이벤트 code              냄: event(..,"code",..)·{"code","x"} / 읽기: 규칙·화면·시험이 그 code 글
  data     프레임 버스              선언: io data / 열기: default_socket(id,"x")
  env      환경 변수                쓰기: "X=" 리터럴·export X=·env["X"]·env 파일 / 읽기: getenv·os.environ·셸 $X (방향 없음 집계도)
  path     데이터 폴더 파일·소켓     같은 상대 경로 글(config/…, run/…, state/…, records/…, *.sock)을 둘 이상 모듈이 씀
  launch   프로세스 띄우기          systemd ExecStart·셸이 부르는 스크립트·C++ 가 띄우는 실행 파일·worker-types exec
  i18n     화면 글 아이디           읽기: tr("x") / 정의: lang/*.json 키
  signal   신호                     보냄: kill(..,SIGX)·kill -X / 받음: signal·sigaction·sigaddset

출력 칸: 주는 이름 수, 받는 이름 수, 짝 맞음, 주기만(아무도 안 받음), 받기만(주는 곳 없음), 이름 모름(놓친 몫), 모듈 짝.
'주기만'·'받기만'은 결함 후보이거나 측정기가 못 본 자리다 — 장부에서 손으로 가른다.
"""
import collections
import json
import os
import re

import inventory
from channels_base import *  # noqa: F401,F403
from channels_base import _ln, _mln, _walk, _func_end  # noqa: F401
from channels_contract import ch_contract  # noqa: F401
from channels_misc import ch_env, ch_path, ch_launch, ch_i18n, ch_signal, ch_errcode  # noqa: F401

# ---------------------------------------------------------------- op

def ch_op(inv, C):
    c = C.add("op", "Manager API op(Unix 소켓 JSON)", "channels.ch_op")
    for f in files(inv, {"cpp"}):
        t = strip_cpp(inv.read(f.path))
        if f.path.startswith("manager/src/app.cpp"):
            for m in re.finditer(r'\bop\s*[!=]=\s*"([a-z_]+)"', t):
                c.give(m.group(1), f.module, f.path, _mln(t, m))
            for m in re.finditer(r'kConfigOps[^;]*?\{([^}]*)\}', t):
                pass
        for m in re.finditer(r'\{\s*"op"\s*,\s*"([a-z_]+)"\s*\}|\["op"\]\s*=\s*"([a-z_]+)"', t):
            c.take(m.group(1) or m.group(2), f.module, f.path, _mln(t, m))
        for m in re.finditer(r'\["op"\]\s*=\s*([a-z_][\w.]*)\s*;|\{\s*"op"\s*,\s*([a-z_][\w.>-]*)\s*\}\s*,\s*\{\s*"id"', t):
            c.miss("cpp.op=변수", f.path, _mln(t, m), m.group(0))  # 둘째 모양: payload 가 받은 op 를 그대로 넘김
        if f.path == "gateway/core/routes.cpp":
            for m in re.finditer(r'\{"(GET|PUT|POST|DELETE)",\s*\{[^}]*\},\s*"([a-z_]+)"', t):
                c.take(m.group(2), f.module, f.path, _mln(t, m))
    for f in files(inv, {"py"}):
        t = strip_py(inv.read(f.path))
        for m in re.finditer(r'["\']op["\']\s*:\s*["\']([a-z_]+)["\']', t):
            c.take(m.group(1), f.module, f.path, _mln(t, m))
        for m in re.finditer(r'["\']op["\']\s*:\s*([a-z_]\w*)\s*[,}]', t):
            c.miss("py.op=변수", f.path, _mln(t, m), m.group(0))
    # 구독(subscribe)으로 Manager 가 미는 사건 이름: {"event": "worker_status"|"system"|"command"|…}
    s = C.add("sub", "Manager 구독 사건(subscribe 줄 event)", "channels.ch_op")
    for f in files(inv, {"cpp"}):
        t = strip_cpp(inv.read(f.path))
        if f.module == "manager":
            for m in re.finditer(r'\["event"\]\s*=\s*"([a-z_]+)"|listener\(\s*"([a-z_]+)"', t):
                s.give(m.group(1) or m.group(2), f.module, f.path, _mln(t, m))
            for m in re.finditer(r'listener\(\s*([a-z_]\w*)\s*,', t):
                s.miss("cpp.listener(사건=변수)", f.path, _mln(t, m), m.group(0))
        elif not is_test(f.path):
            for m in re.finditer(r'\b(?:e|ev|event)\s*[!=]=\s*"([a-z_]+)"', t):
                s.take(m.group(1), f.module, f.path, _mln(t, m))
    for f in files(inv, {"py", "js"}):
        t = strip_py(inv.read(f.path)) if f.lang == "py" else strip_js(inv.read(f.path))
        for m in re.finditer(r'''(?:\["event"\]|\.get\(\s*["']event["']\s*\)|\.event)\s*[!=]==?\s*["']([a-z_]+)["']|["']event["']\s*:\s*["']([a-z_]+)["']''', t):
            s.take(m.group(1) or m.group(2), f.module, f.path, _mln(t, m))
    return c


# ---------------------------------------------------------------- rest

KEEP_API = ("/api/remote", "/api/panels", "/api/ui")


def norm_route(p):
    p = p.split("?")[0].split("#")[0]
    if p.startswith("/api/board/") or p == "/api/board":
        p = p[len("/api/board"):] or "/"
    elif p.startswith("/api/") and not p.startswith(KEEP_API):
        p = p[len("/api"):]
    p = re.sub(r"\$\{[^}]*\}|%s|%d|%\(\w+\)s|\{[a-z_]*\}|<[a-z_]+>", ":x", p)
    p = re.sub(r":(id|name)\b", ":x", p)
    if len(p) > 1 and not p.endswith("/*"):
        p = p.rstrip("/")
    return p


def js_template_variants(body):
    """`/workers/${id}/${a ? "stop" : "start"}` → 글 두 개(갈래), 나머지 ${} 는 :x"""
    m = re.search(r'\$\{[^{}]*?\?\s*["\']([^"\']*)["\']\s*:\s*["\']([^"\']*)["\']\s*\}', body)
    if m:
        out = []
        for alt in (m.group(1), m.group(2)):
            out += js_template_variants(body[:m.start()] + alt + body[m.end():])
        return out
    return [body]


def _route_match(take, give):
    if give.endswith("/*"):
        return take == give[:-2] or take.startswith(give[:-1])
    ts, gs = take.strip("/").split("/"), give.strip("/").split("/")
    if len(ts) != len(gs):
        return False
    return all(g == ":x" or t == ":x" or g == t or _seg_match(t, g) or _seg_match(g, t) for t, g in zip(ts, gs))


def _seg_match(a, pat):
    """한 마디 안의 :x — /lang/${lang}.json → :x.json 은 ko.json, e_${code} → e_:x 는 e_busy"""
    if ":x" not in pat or pat == ":x":
        return False
    return re.fullmatch(".*?".join(re.escape(p) for p in pat.split(":x")), a) is not None


def ch_rest(inv, C):
    c = C.add("rest", "게이트웨이 REST 경로(HTTP, nginx 앞단 포함)", "channels.ch_rest")
    c.matcher = _route_match
    gw = [f for f in files(inv, {"cpp"}) if f.module == "gateway" and not is_test(f.path)]
    for f in gw:
        t = strip_cpp(inv.read(f.path))
        for m in re.finditer(r'\{"(?:GET|PUT|POST|DELETE)",\s*\{([^}]*)\}|\{\{("[^}]*)\},\s*"[a-z_]+"\}|match\(segs,\s*\{([^}]*)\}', t):
            body = m.group(1) or m.group(2) or m.group(3)
            segs = re.findall(r'"([^"]*)"', body)
            c.give(norm_route("/" + "/".join(segs)), f.module, f.path, _mln(t, m))
        for m in re.finditer(r'(?:trimmed|path|p|t)\s*==\s*"(/[^"]*)"|svr\.(?:Get|Post|Put|Delete)\(\s*"(/[^"]*)"', t):
            c.give(norm_route(m.group(1) or m.group(2)), f.module, f.path, _mln(t, m))
        for m in re.finditer(r'starts_with\(\s*(?:trimmed|path|p|rq\.path)\s*,\s*"(/[^"]*)"\)', t):
            r = m.group(1)
            if r in ("/api/board/", "/api/", "/api/remote/"):
                continue
            c.give(norm_route(r).rstrip("/") + "/*", f.module, f.path, _mln(t, m))
        fn = re.search(r'bool\s+remote_read_path\(', t)
        if fn:
            body = t[fn.end(): _func_end(t, fn.end())]
            for m in re.finditer(r'name\s*==\s*"([a-z_]+)"', body):
                c.give("/api/remote/" + m.group(1), f.module, f.path, _ln(t, fn.end() + m.start()))
    # 게이트웨이가 내주는 정적 파일: ui/web/* 와 워커 패널(/panels/<id>/...)
    for p, f in inv.files.items():
        if f.kind == "ours" and p.startswith("ui/web/") and f.lang in ("js", "web", "json", "svg", "other"):
            c.give("/" + p[len("ui/web/"):], "gateway", p, 1)
    c.give("/panels/*", "gateway", "gateway/src/ui.cpp", 1)
    c.give("/", "gateway", "gateway/core/routes.cpp", 1)
    # nginx 앞단(게이트웨이 nginx 틀·render.sh): location
    for f in inv.ours(None):
        if f.path.startswith("gateway/nginx/"):
            t = inv.read(f.path)
            for m in re.finditer(r'location\s+(\^~|=|~\*?)?\s*(/[^\s{]*)', t):
                mod, loc = m.group(1) or "", m.group(2)
                if loc.startswith("/_") or "?" in loc or "(" in loc:
                    continue
                name = norm_route(loc) if mod == "=" else norm_route(loc).rstrip("/") + "/*"
                if mod == "~" or mod == "~*":
                    continue
                c.give(name, "gateway", f.path, _mln(t, m))
    roots = {"/" + s.name.strip("/").split("/")[0] for s in c.sites if s.name not in ("/",)}
    roots |= {"/api"}
    root_re = "|".join(sorted(re.escape(r) for r in roots if len(r) > 1))
    for f in files(inv, {"js", "py", "sh"}):
        raw = inv.read(f.path)
        t = {"js": strip_js, "py": strip_py, "sh": strip_sh}[f.lang](raw)
        if f.lang == "js":
            for m in re.finditer(r'`((?:/[^`]*?))`', t):
                body = m.group(1)
                if not body.startswith(tuple(roots)):
                    continue
                if body.startswith("${"):
                    continue
                for v in js_template_variants(body):
                    c.take(norm_route(v), f.module, f.path, _mln(t, m))
        for m in re.finditer(r'''(["'])(/(?:[a-z_][\w.-]*)(?:/[^"'\s]*)?)\1''', t):
            r = m.group(2)
            if not r.startswith(tuple(roots)) or r.startswith(("/dev/", "/tmp", "/proc", "/sys/", "/usr", "/etc", "/opt", "/bin", "/run/", "/var", "/home")):
                continue
            # "/api/remote/" + name — 뒤에 이름을 붙이는 머리 글은 그 아래 경로 전부
            if r.endswith("/") and re.match(r"\s*\+", t[m.end():m.end() + 8]):
                c.take(norm_route(r).rstrip("/") + "/*", f.module, f.path, _mln(t, m))
                continue
            c.take(norm_route(r), f.module, f.path, _mln(t, m))
        if f.lang == "sh":
            # nginx 설정 글의 proxy_pass http://gateway/api/auth/check; — 끝 ; 는 설정 문법. 바깥 서버(이름에 점이 있는
            # 도메인 — 지도 타일 server.arcgisonline.com)로 가는 주소는 게이트웨이 REST 가 아니다
            for m in re.finditer(r'''https?://([^/\s"']+)(/[a-zA-Z][^\s"'?);]*)''', t):
                host = m.group(1).split(":")[0]
                if "." in host and not re.fullmatch(r"[\d.]+", host):
                    c.gen("sh.바깥서버주소", f.path, _mln(t, m), m.group(0)[:80])
                    continue
                c.take(norm_route(m.group(2)), f.module, f.path, _mln(t, m))
        if f.lang == "js":
            for m in re.finditer(r'''\b(?:ctx\.)?remote\(\s*["']([a-z_]+)["']''', t):
                c.take("/api/remote/" + m.group(1), f.module, f.path, _mln(t, m))
            for m in re.finditer(r'''\b(?:fetch|api|ctx\.api)\(\s*(?:"(?:GET|PUT|POST|DELETE)"\s*,\s*)?([a-zA-Z_][\w.]*)\s*[,)]''', t):
                c.miss("js.경로=변수", f.path, _mln(t, m), m.group(0))
            for m in re.finditer(r'`\$\{([a-zA-Z_]\w*)\}(/[^`]*)`', t):
                c.miss("js.경로=변수+글", f.path, _mln(t, m), m.group(0))
    return c


# ---------------------------------------------------------------- 묶기·보고

def build(inv):
    C = Channels(inv)
    ch_op(inv, C)
    ch_rest(inv, C)
    ch_contract(inv, C)
    ch_env(inv, C)
    ch_path(inv, C)
    ch_launch(inv, C)
    ch_i18n(inv, C)
    ch_signal(inv, C)
    ch_errcode(inv, C)
    return C


def path_summary(c):
    by = collections.defaultdict(set)
    for s in c.sites:
        by[s.name].add(s.module)
    shared = {n: ms for n, ms in by.items() if len(ms) >= 2}
    return by, shared


def report(C, verbose=False, only=None):
    out = ["| 통로 | 측정기 | 주는 이름 | 받는 이름 | 짝 맞음 | 주기만 | 받기만 | 이름 모름(놓친 몫) | 계약 따라(이름 없이) | 모듈 짝 |",
           "|---|---|---|---|---|---|---|---|---|---|"]
    details = []
    for c in C.ch.values():
        if only and c.key != only:
            continue
        if c.key == "path":
            by, shared = path_summary(c)
            pairs = set()
            for n, ms in shared.items():
                for a in ms:
                    for b in ms:
                        if a < b:
                            pairs.add((a, b))
            out.append(f"| {c.key} {c.title} | {c.meter} | (방향 없음) 경로 글 {len(by)} | — | 둘 이상 모듈 {len(shared)} | — | 한 모듈만 {len(by) - len(shared)} | "
                       f"{sum(len(v) for v in c.unknown.values())} | — | {len(pairs)} |")
            if verbose or only == "path":
                details.append(f"\n### path — 둘 이상 모듈이 쓰는 경로 {len(shared)}")
                for n in sorted(shared):
                    details.append(f"  {n:45} {', '.join(sorted(shared[n]))}")
            continue
        s = c.summary()
        go, to = len(s['give_only']), len(s['take_only'])
        god, tot = len(s.get('give_only_decl', ())), len(s.get('take_only_test', ()))
        out.append(f"| {c.key} {c.title} | {c.meter} | {len(s['give'])} | {len(s['take'])} | {len(s['matched'])} | {go}"
                   + (f" (계약 선언 {god})" if god else "") + f" | {to}" + (f" (시험만 {tot})" if tot else "")
                   + f" | {s['unknown']} | {s['generic']} | {len(s['pairs'])} |")
        if verbose or only == c.key:
            details.append(f"\n### {c.key} — {c.title}")
            details.append("  받기만(주는 곳 못 찾음): " + ", ".join(sorted(s["take_only"])))
            if s.get("take_only_test"):
                details.append("    그중 시험에서만(가짜 워커·일부러 틀린 값): " + ", ".join(sorted(s["take_only_test"])))
            for n in sorted(s["take_only"] - s.get("take_only_test", set())):
                ws = [x for x in c.sites if x.name == n and x.role == "take"][:3]
                details.append(f"    {n}: " + "; ".join(f"{x.path}:{x.line}" for x in ws))
            details.append("  주기만(받는 곳 못 찾음): " + ", ".join(sorted(s["give_only"])))
            if s.get("give_only_decl"):
                details.append("    그중 계약(io)에 선언 — 계약 따라 읽는 화면·mission·외부가 닿을 수 있음: " + ", ".join(sorted(s["give_only_decl"])))
                details.append("    계약에도 없는 것: " + ", ".join(sorted(s["give_only"] - s["give_only_decl"])))
        if (verbose or only == c.key) and c.names("decl"):
            d, g = c.names("decl"), c.names("give")
            details.append(f"  계약 대조: 선언 {len(d)}, 코드가 처리·냄 {len(g)}, 둘 다 {len(d & g)}")
            details.append("    선언만(코드에서 못 찾음): " + ", ".join(sorted(d - g)))
            details.append("    코드만(선언 없음): " + ", ".join(sorted(g - d)))
            details.append("  모듈 짝(주는 → 받는: 자리): " + ", ".join(f"{a}→{b}:{n}" for (a, b), n in sorted(s["pairs"].items())))
        if verbose or only == c.key:
            for shape, lst in sorted(c.unknown.items()):
                details.append(f"  이름 모름 [{shape}] {len(lst)}")
                for p, ln, sn in lst[:40]:
                    details.append(f"      {p}:{ln}  {sn}")
            for shape, lst in sorted(c.generic.items()):
                details.append(f"  계약 따라 [{shape}] {len(lst)}")
                for p, ln, sn in lst[:20]:
                    details.append(f"      {p}:{ln}  {sn}")
            for n in c.notes[:30]:
                details.append("  ※ " + n)
    return "\n".join(out + details)
