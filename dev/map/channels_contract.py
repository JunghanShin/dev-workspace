"""channels.py 의 통로 측정기 일부(파일 크기 상한 800줄 때문에 나눔). 뜻은 channels.py 머리말."""
import collections  # noqa: F401
import json
import os
import re

from channels_base import _ln, _mln, strip_cpp, strip_py, strip_js, strip_sh, files, is_test, _walk, _func_end  # noqa: F401


# ---------------------------------------------------------------- io 정의(cmd·topic·metric·data 의 선언)

def io_defs(inv):
    """(파일, 모듈, dict) — 원본만(io/uses 사본 제외, 라이브러리 사본 제외)"""
    out = []
    for f in inv.files.values():
        if f.kind not in ("ours",) or not f.path.endswith(".json"):
            continue
        if re.search(r"(^|/)io/[^/]+\.json$", f.path):
            try:
                out.append((f.path, f.module, json.loads(inv.read(f.path))))
            except ValueError:
                pass
    return out


def worker_dir_of(path):
    for pre in ("workers/_template/lib/", "workers/"):
        pass
    parts = path.split("/")
    if parts[0] in ("workers", "managers"):
        return "/".join(parts[:2])
    return parts[0]


def module_names(inv):
    """C++ 모듈 이름(Module::name() 이 돌려주는 글) → 그 클래스가 사는 lib 폴더·모듈. 클래스 이름으로도 찾게"""
    by_class = {}
    for f in files(inv, {"cpp"}):
        if not f.path.endswith(".hpp"):
            continue
        t = strip_cpp(inv.read(f.path))
        for m in re.finditer(r'\bclass\s+(\w+)[^;{]*\{', t):
            body = t[m.end(): m.end() + 4000]
            nxt = re.search(r'\bclass\s+\w+[^;{]*\{', body)
            if nxt:
                body = body[: nxt.start()]
            n = re.search(r'name\(\)\s*const\s*(?:override)?\s*\{\s*return\s*"([a-z_]+)"', body)
            if n:
                by_class[(os.path.dirname(os.path.dirname(os.path.dirname(f.path))), m.group(1))] = n.group(1)
    return by_class


def ch_contract(inv, C):
    cmd = C.add("cmd", "워커 명령(명령 소켓 JSON)", "channels.ch_contract")
    topic = C.add("topic", "스트림 주제(스트림 소켓)", "channels.ch_contract")
    metric = C.add("metric", "heartbeat 지표(notify 소켓)", "channels.ch_contract")
    data = C.add("data", "프레임 버스 데이터(공유 메모리)", "channels.ch_contract")
    event = C.add("event", "이벤트 code(스트림 events)", "channels.ch_contract")
    for path, mod, d in io_defs(inv):
        base = os.path.basename(path)
        for k in (d.get("commands") or {}):
            cmd.decl(k, mod, path, 1)
        for k in (d.get("topics") or {}):
            topic.decl(k, mod, path, 1)
        for k in (d.get("metrics") or {}):
            metric.decl(k, mod, path, 1)
        for k in (d.get("data") or {}):
            data.decl(k, mod, path, 1)
    # io.json uses: 쓰는 쪽이 계약으로 받겠다고 적은 이름
    for f in inv.ours({"json"}):
        if not f.path.endswith("/io.json"):
            continue
        d = json.loads(inv.read(f.path))
        for inp, u in (d.get("uses") or {}).items():
            for k in u.get("topics") or []:
                topic.take(k, f.module, f.path, 1)
            for k in u.get("commands") or []:
                cmd.take(k, f.module, f.path, 1)
            for k in u.get("data") or []:
                data.take(k, f.module, f.path, 1)
            if u.get("from") == "*":
                topic.gen("io.uses from=*(모든 워커 스트림)", f.path, 1, inp)

    classes = module_names(inv)
    derived_module = set()
    for f in files(inv, {"cpp"}):
        if f.path.endswith(".hpp"):
            t = strip_cpp(inv.read(f.path))
            for m in re.finditer(r'\bclass\s+(\w+)\s*(?:final\s*)?:\s*public\s+(?:worker::)?Module\b', t):
                derived_module.add((os.path.dirname(os.path.dirname(os.path.dirname(f.path))), m.group(1)))
    for f in files(inv, {"cpp"}, lambda p: not is_test(p)):
        t = strip_cpp(inv.read(f.path))
        libdir = os.path.dirname(os.path.dirname(f.path)) if "/src/" in f.path else os.path.dirname(f.path)
        # 처리: bool <Class>::handle(...) { ... cmd == "x" ... }
        for m in re.finditer(r'bool\s+(\w+)::handle\(\s*const\s+std::string&\s*(\w+)', t):
            cls, var = m.group(1), m.group(2)
            name = classes.get((libdir, cls))
            end = _func_end(t, m.end())
            body = t[m.end():end]
            found = False
            for n in re.finditer(r'\b' + var + r'\s*[!=]=\s*"([a-z_.]+)"', body):
                found = True
                full = n.group(1) if "." in n.group(1) or not name else name + "." + n.group(1)
                cmd.give(full, f.module, f.path, _ln(t, m.end() + n.start()))
            if name is None:
                if (libdir, cls) in derived_module:
                    cmd.miss("cpp.handle 모듈 이름 못 찾음", f.path, _mln(t, m), cls)
                else:
                    for n in re.finditer(r'\b' + var + r'\s*[!=]=\s*"([a-z_.]+)"', body):
                        pass
                    cmd.gen("cpp.모듈 아닌 클래스의 handle(안쪽 위임)", f.path, _mln(t, m), cls + "::handle")
                    for s in [s for s in cmd.sites if s.path == f.path and s.role == "give" and s.line >= _mln(t, m) and s.line <= _ln(t, end)]:
                        cmd.sites.remove(s)
                continue
            if not found:
                cmd.miss("cpp.handle 안 이름 비교 없음", f.path, _mln(t, m), cls + "::handle")
        if f.path.endswith("libworker/src/host.cpp"):
            for n in re.finditer(r'\bcmd\s*==\s*"([a-z_.]+)"', t):
                cmd.give(n.group(1), f.module, f.path, _mln(t, n))
        # 보내기
        for n in re.finditer(r'(?:->|\.)send\(\s*"([a-z_][a-z0-9_.]*)"', t):
            cmd.take(n.group(1), f.module, f.path, _mln(t, n))
        for n in re.finditer(r'\{\s*"cmd"\s*,\s*"([a-z_][a-z0-9_.]*)"\s*\}', t):
            cmd.take(n.group(1), f.module, f.path, _mln(t, n))
        for n in re.finditer(r'(?:->|\.)send\(\s*([a-z_][\w.\->]*(?:\(\))?)\s*,', t):
            cmd.gen("cpp.send(변수) — 받은 명령을 나름", f.path, _mln(t, n), n.group(0))
        # 주제 발행
        for n in re.finditer(r'\{\s*"topics"\s*,\s*\{\s*\{\s*"([a-z_]+)"', t):
            topic.give(n.group(1), f.module, f.path, _mln(t, n))
        for n in re.finditer(r'stream_line\(\s*host\(\)[^;]*?\{\s*\{\s*"([a-z_]+)"', t, re.S):
            topic.give(n.group(1), f.module, f.path, _mln(t, n))
        for n in re.finditer(r'(?:->|\.)publish\((?=[^,;]*\);)', t):
            seg = t[max(0, n.start() - 600): n.start() + 200]
            if not re.search(r'"topics"\s*,\s*\{\s*\{\s*"|stream_line\([^;]*\{\s*\{\s*"', seg, re.S) and f.module != "libworker":
                topic.miss("cpp.publish 주제 이름 못 읽음", f.path, _mln(t, n), t[n.start(): n.start() + 60])
        # 주제 구독
        for n in re.finditer(r'topics(?:\.|->)(?:contains|value|find|at)\(\s*"([a-z_]+)"|topics\[\s*"([a-z_]+)"\s*\]', t):
            topic.take(n.group(1) or n.group(2), f.module, f.path, _mln(t, n))
        # 지표: Module::metrics(Metrics& m) 안 m.set("x") → <모듈이름>_x
        for m in re.finditer(r'void\s+(\w+)::metrics\(\s*(?:worker::)?Metrics&\s*(\w+)\s*\)\s*const', t):
            cls, var = m.group(1), m.group(2)
            name = classes.get((libdir, cls))
            end = _func_end(t, m.end())
            body = t[m.end():end]
            for n in re.finditer(r'\b' + var + r'\.(?:set|set_text|set_int|set_float)\(\s*"([a-z0-9_]+)"', body):
                k = n.group(1)
                full = k if not name or k.startswith(name + "_") else name + "_" + k
                metric.give(full, f.module, f.path, _ln(t, m.end() + n.start()))
            for n in re.finditer(r'\b' + var + r'\.(?:set|set_text)\(\s*([^"\s][^,]*),', body):
                metric.miss("cpp.metric 이름=식", f.path, _ln(t, m.end() + n.start()), n.group(0))
            for n in re.finditer(r'\b' + var + r'\.raw\(', body):
                metric.miss("cpp.metric raw(이름이 글 덩어리)", f.path, _ln(t, m.end() + n.start()), n.group(0))
        for n in re.finditer(r'\.(?:set_float|set_int)\(\s*"([a-z0-9_]+)"', t):
            if "::metrics(" not in t[max(0, n.start() - 3000): n.start()]:
                metric.give(n.group(1), f.module, f.path, _mln(t, n))
        for n in re.finditer(r'\.(?:set_float|set_int)\(\s*("[a-z_]+"\s*\+[^,]+),', t):
            metric.miss("cpp.metric 이름=글+식", f.path, _mln(t, n), n.group(1))
        # 이벤트 code
        for n in re.finditer(r'\b(?:push_)?event\(\s*(?:(?:"[a-z_]+"|[a-z_]\w*(?:\(\))?)\s*,\s*)?"(?:info|notice|warning|error|critical)"\s*,\s*"([a-z_]+)"', t):
            event.give(n.group(1), f.module, f.path, _mln(t, n))
        for n in re.finditer(r'\{\s*"severity"\s*,[^{}]*\}\s*,\s*\{\s*"code"\s*,\s*"([a-z_]+)"\s*\}', t):
            event.give(n.group(1), f.module, f.path, _mln(t, n))
        if f.path.endswith("libworker/src/host.cpp"):
            for n in re.finditer(r'" (host_[a-z_]+)="', t):
                metric.give(n.group(1), f.module, f.path, _mln(t, n))
        for n in re.finditer(r'\bevent\(\s*"(?:info|notice|warning|error|critical)"\s*,\s*([a-z_]\w*)\s*,', t):
            event.miss("cpp.event code=변수", f.path, _mln(t, n), n.group(0))
        # 데이터 버스
        for n in re.finditer(r'default_socket\([^,()]+,\s*"([a-z_]+)"', t):
            data.give(n.group(1), f.module, f.path, _mln(t, n))
    # 화면·Python·셸: 명령 보내기
    for f in files(inv, {"js"}):
        t = strip_js(inv.read(f.path))
        for n in re.finditer(r'''\bcommand\(\s*ctx\s*,\s*["']([a-z_][a-z0-9_.]*)["']|\bcmd:\s*["']([a-z_][a-z0-9_.]*)["']''', t):
            cmd.take(n.group(1) or n.group(2), f.module, f.path, _mln(t, n))
        for n in re.finditer(r'''\.topics(?:\?\.)?\.([a-z_]+)|topics\[\s*["']([a-z_]+)["']\s*\]''', t):
            topic.take(n.group(1) or n.group(2), f.module, f.path, _mln(t, n))
        for n in re.finditer(r'''topics\[\s*([a-z_]\w*)\s*\]''', t):
            topic.gen("js.topics[변수] — 계약 따라 읽음", f.path, _mln(t, n), n.group(0))
        for n in re.finditer(r'''\bcmd:\s*([a-z_]\w*)\b''', t):
            if n.group(1) != "cmd":
                cmd.gen("js.cmd: 변수", f.path, _mln(t, n), n.group(0))
    for f in files(inv, {"py"}):
        t = strip_py(inv.read(f.path))
        for n in re.finditer(r'''["']cmd["']\s*:\s*["']([a-z_][a-z0-9_.]*)["']|\b(?:command|send_command|cmd|call_cmd)\(\s*[^,()]*,\s*["']([a-z_][a-z0-9_]*\.[a-z0-9_.]+|get_status|lease\.renew)["']''', t):
            cmd.take(n.group(1) or n.group(2), f.module, f.path, _mln(t, n))
        for n in re.finditer(r'''\[["']topics["']\]\s*\[\s*["']([a-z_]+)["']\]|["']topics["'],\s*\{\}\)\.get\(\s*["']([a-z_]+)["']''', t):
            topic.take(n.group(1) or n.group(2), f.module, f.path, _mln(t, n))
    for f in files(inv, {"sh"}):
        t = strip_sh(inv.read(f.path))
        for n in re.finditer(r'worker-cli\S*\s+\S+\s+(?:cmd|command)\s+([a-z_][a-z0-9_.]*)', t):
            cmd.take(n.group(1), f.module, f.path, _mln(t, n))
    # 규칙 데이터(fault 프리셋·연동 선언): metric 이름, 이벤트 code, 주제
    for f in inv.ours({"json"}):
        if not (("presets/" in f.path) or f.path.endswith("worker-types.json") or f.path.endswith("config.json")):
            continue
        try:
            d = json.loads(inv.read(f.path))
        except ValueError:
            continue
        for node in _walk(d):
            if isinstance(node, dict):
                mm = node.get("metric")
                if isinstance(mm, dict) and isinstance(mm.get("name"), str):
                    metric.take(mm["name"], f.module, f.path, 1)
                ev = node.get("event")
                if isinstance(ev, dict) and isinstance(ev.get("code"), str):
                    event.take(ev["code"], f.module, f.path, 1)
                if isinstance(node.get("topic"), str) and "interval_ms" in node:
                    topic.take(node["topic"], f.module, f.path, 1)
    # 매니저 자기 스트림 주제: pub_.offer({"workers", …}) 가 내고, 구독 요청 ["topics"] = Json::array({"workers", …}) 가 받는다
    # (계약 io/*.json 밖, 코드에만 있는 주제)
    for f in files(inv, {"cpp"}, lambda p: not is_test(p) and "/lib/libworker/" not in p):
        t = strip_cpp(inv.read(f.path))
        for n in re.finditer(r'\boffer\(\{\s*"([a-z_]+)"', t):
            topic.give(n.group(1), f.module, f.path, _mln(t, n))
        for n in re.finditer(r'\["topics"\]\s*=\s*Json::array\(\{([^}]*)\}', t):
            for q in re.finditer(r'"([a-z_]+)"', n.group(1)):
                topic.take(q.group(1), f.module, f.path, _ln(t, n.start(1) + q.start()))
    # 이벤트 code 를 글로 읽는 자리(화면·규칙·시험 아님): 엔진이 code 를 비교
    for f in files(inv, {"cpp", "js"}, lambda p: not is_test(p)):
        t = strip_cpp(inv.read(f.path)) if f.lang == "cpp" else strip_js(inv.read(f.path))
        for n in re.finditer(r'''code\s*===?\s*["']([a-z_]+)["']|\["code"\]\s*==\s*"([a-z_]+)"|value\("code",\s*""\)\s*==\s*"([a-z_]+)"''', t):
            event.take(n.group(1) or n.group(2) or n.group(3), f.module, f.path, _mln(t, n))
    return cmd


