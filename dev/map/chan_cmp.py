"""통로 실행 대조(dev/map): 정적 통로 측정기 이름 ↔ 실행 기록(chan_hook.so·chanpy)이 본 이름.

  python3 dev/map/ws_map.py chantrace <기록 폴더>   (리눅스 dev/map/linux/chan_all.sh 가 만든 k-*.txt)
칸
  정적 이름     측정기가 본 이름(분모)
  실행이 지남   그 가운데 시험을 돌리는 동안 실제로 오간 이름(분모 대비)
  실행에만 — 시험이 만든 이름   글이 시험 파일에만 있음(가짜 명령·임시 파일)
            — 시스템            표준 환경 변수(HOME 등)·저장소 밖 프로그램(awk·nginx)
            — 글에 없음          라이브러리·임시 폴더가 만든 이름
            — 측정기 후보        시험 밖 저장소 글에 있는데 측정기가 못 본 이름(손 판정 대상)
셸 쪽 환경 변수는 trace/chansh/bash_env.sh(BASH_ENV + DEBUG trap)가 내보낸 변수 읽기를 기록한다(bash 스크립트만, sh 는 아님). i18n 은 화면(JS) 통로라 js_trace 가 본다.
"""
import collections
import fnmatch
import glob
import os
import re
import subprocess

import channels
import inventory

SIGNUM = {1: "SIGHUP", 2: "SIGINT", 3: "SIGQUIT", 6: "SIGABRT", 9: "SIGKILL", 10: "SIGUSR1", 12: "SIGUSR2", 13: "SIGPIPE",
          14: "SIGALRM", 15: "SIGTERM", 17: "SIGCHLD", 18: "SIGCONT", 19: "SIGSTOP", 20: "SIGTSTP", 24: "SIGXCPU"}  # 리눅스 번호


def _ours_proc(exe, ours_exe):
    """기록을 남긴 프로세스가 우리 프로그램인가(셸·timeout·nginx·ps·가짜 gst 는 아님). Python 은 우리 코드를 돌린다."""
    return exe in ours_exe or exe.startswith(("test_", "python3", "py-", "sh:"))  # sh: = 우리 셸 스크립트(bash_env.sh)


def load(trace_dir, ours_exe=None):
    rows = collections.defaultdict(set)  # (갈래, 방향) → 값
    procs = 0
    for f in glob.glob(os.path.join(trace_dir, "k-*.txt")):
        exe = os.path.basename(f).split("-", 2)[2][:-4]
        if ours_exe is not None and not _ours_proc(exe, ours_exe):
            continue
        procs += 1
        with open(f, errors="replace") as fh:
            for ln in fh:
                p = ln.rstrip("\n").split("\t")
                if len(p) == 3 and p[2]:  # 빈 값(끝이 / 인 경로 "dir/" 에서 기록기가 남긴 빈 이름)은 뺀다
                    rows[(p[0], p[1])].add(p[2])
    return rows, procs


def _vals(rows, kind, key=None):
    out = set()
    for (k, d), vs in rows.items():
        if k != kind:
            continue
        for v in vs:
            if key is None:
                out.add(v)
            elif v.startswith(key + "="):
                out.add(v.split("=", 1)[1])
    return out


TEST_RE = re.compile(r"(^|/)(test|tests)/|(^|/)test_[^/]*$|_test\.[a-z]+$|(^|/)dev/(check|e2e)|/io/common\.json$")
from channels_misc import SYSTEM_ENV  # noqa: E402 — 정적 측정기와 같은 목록


def _in_repo(inv, names):
    """실행에만 본 이름 → 그 글이 있는 저장소 파일들(측정기 폴더·문서 빼고). 없으면 빠짐."""
    found = {}
    for n in sorted(names):
        if len(n) < 3:
            continue
        r = subprocess.run(["git", "-c", "safe.directory=*", "-C", inv.root, "grep", "-lIF", n, "--", ".", ":!dev/map", ":!*.md"],
                           capture_output=True, text=True)
        if r.returncode == 0:
            found[n] = r.stdout.split()
    return found


def _sort_run_only(key, inv, run_only):
    """실행에만 본 이름을 가른다: 시험이 만든 이름 · 시스템(표준 환경 변수·우리 것 아닌 프로그램) · 글에 없음 · 남은 것(측정기 후보)."""
    hits = _in_repo(inv, run_only)
    ours_base = {os.path.basename(p) for p in inv.files}
    out = {"test": [], "system": [], "nowhere": [], "candidate": [], "repo_file": [], "dir": []}
    for n in sorted(run_only):
        files = hits.get(n)
        if key == "path" and any(f == n or f.endswith("/" + n) for f in inv.files):
            out["repo_file"].append(n)  # 실행이 저장소 파일(화면 파일·스키마·템플릿)을 읽음 — 데이터 통로 아님
        elif key == "path" and (n.endswith((".h", ".hpp")) or any(x in SYSTEM_DOT for x in n.split("/"))):
            out["system"].append(n)  # 컴파일러가 여는 헤더(sys/socket.h — 저장소 파일이면 위 칸)·git·셸 점 파일
        elif key == "path" and "." not in n.split("/")[-1] and not n.endswith(("/mode", "/run", "/config")):
            out["dir"].append(n)  # 확장자 없는 마디 — 대개 폴더 열기(opendir)·임시 폴더
        elif key == "env" and n in SYSTEM_ENV:
            out["system"].append(n)
        elif key == "launch" and n not in ours_base and files and not all(TEST_RE.search(f) for f in files):
            out["system"].append(n)  # awk·sed·nginx 처럼 저장소 밖 프로그램(우리 스크립트가 부름)
        elif not files:
            out["nowhere"].append(n)
        elif all(TEST_RE.search(f) for f in files):
            out["test"].append(n)
        else:
            out["candidate"].append(n)
    return out


SYSTEM_DOT = {".git", ".gitignore", ".gitattributes", ".github", ".gitmodules", ".profile", ".bashrc", ".bash_profile",
              ".cache", ".config", ".local", ".npm", ".ssh", ".inputrc"}  # 우리 코드의 임시 이름(.x.tmp.<pid>)은 넣지 않는다

SCHEMA_WORDS = {"type", "description", "additionalProperties", "properties", "patternProperties", "items", "required",
                "enum", "minItems", "maxItems", "$ref", "default", "title"}


def runtime_names(rows):
    http = set()
    for v in _vals(rows, "http"):
        m = re.match(r"[A-Z]+ (/\S*)", v)
        if m:
            http.add(m.group(1))
    sig = {SIGNUM.get(int(v), "SIG" + v) for v in _vals(rows, "kill") | _vals(rows, "sig") if v.isdigit()}
    sig |= {"SIG" + v for v in _vals(rows, "sig") if v.isalpha() and v.isupper()}  # 셸 trap 이름(EXIT·INT …)
    codes = _vals(rows, "json", "code")
    return {
        # cfg get: 셸이 글 밖(. 로 읽은 설정 파일·printf -v)에서 받은 이름 — workspace.env·board.env 키도 env 통로 이름이다
        # get_unset: 읽었는데 값이 없음(getenv NULL·${X:-기본} 에서 X 없음) — 읽는 자리는 지났다
        "env": {v for (k, d), vs in rows.items() if k in ("env", "cfg") and d in ("get", "get_unset") for v in vs},
        "op": _vals(rows, "json", "op"),
        "cmd": _vals(rows, "json", "cmd"),
        # "topics": {…} 의 첫 깊이 키 — JSON 스키마 낱말(스키마 파일의 "topics": {"type": …})은 주제가 아니다
        "topic": _vals(rows, "json", "topic") - SCHEMA_WORDS,
        "event": _vals(rows, "json", "event") | codes,
        "errcode": codes,
        "sub": _vals(rows, "json", "sub") | _vals(rows, "json", "subscribe") | _vals(rows, "json", "event"),
        "metric": _vals(rows, "key") | _vals(rows, "mkey"),
        "rest": http,
        "launch": _vals(rows, "exec"),
        "path": _vals(rows, "open"),
        "signal": sig,
        # 데이터 버스: shm_open·memfd 이름, 그리고 버스 소켓 자리(default_socket(워커, 종류) → <종류>/<워커>.sock)의 종류 폴더
        "data": _vals(rows, "shm") | {v.split("/")[-2] for v in _vals(rows, "open") if v.endswith(".sock") and v.count("/") >= 1},
    }


def _match(key, static, ch, name):
    if key == "rest":
        return any(channels.norm_route(name) == channels.norm_route(s) or (ch.matcher and ch.matcher(name, s)) for s in static)
    if key == "path":  # 실행 기록은 끝 두 마디(폴더/이름) — 겹치는 끝 마디끼리 비교(* 는 한 마디 안)
        rp = name.split("/")
        for s in static:
            sp = re.sub(r"X{6,}", "*", s).split("/")  # mktemp 이름틀(tmp/e2e-XXXXXX) = 실제 임시 이름
            k = min(len(sp), len(rp))
            if all(fnmatch.fnmatchcase(a, b) for a, b in zip(rp[-k:], sp[-k:])):
                return True
        return False
    if key == "launch":  # python3 -m unittest test_x 는 모듈 이름으로 온다 → test_x.py
        last = name.split("/")[-1]
        # 밖 프로그램은 정적 이름이 ext:<이름>(nginx·tegrastats …)
        return name in static or last in static or (last + ".py") in static or ("ext:" + last) in static
    if key == "metric":  # <단계>_drops·stream_<송출>_fps·power_ 처럼 이름을 만들어 붙인 지표는 모양으로
        for st in static:
            if "<" in st or st.endswith("_"):
                pat = "^" + re.sub(r"<[^>]+>", "[a-z0-9_.-]+", re.escape(st).replace(r"\<", "<").replace(r"\>", ">"))
                pat += "$" if not st.endswith("_") else "[a-z0-9_]+$"
                if re.match(pat, name):
                    return True
            elif st == name:
                return True
        return False
    if key == "data":
        return any(s in name for s in static)
    if key == "cmd":  # "err_" + code 처럼 머리만 글인 명령 이름
        return name in static or any(s.endswith("_") and name.startswith(s) and len(name) > len(s) for s in static)
    return name in static


def compare(trace_dir, inv=None, C=None):
    inv = inv or inventory.Inventory()
    C = C or channels.build(inv)
    ours_exe = {os.path.basename(s.name) for s in C.ch["launch"].sites} | {"process-manager", "gateway"}
    rows, procs = load(trace_dir)
    rt = runtime_names(rows)
    # 신호·환경 변수는 셸·timeout·nginx·ps 도 많이 남긴다 — 우리 프로그램·Python 이 남긴 것만(셸 스크립트의 변수는 getenv 로 안 읽혀 어차피 안 보임)
    own_rows, own_procs = load(trace_dir, ours_exe)
    own = runtime_names(own_rows)
    rt["signal"], rt["env"] = own["signal"], own["env"]
    out = []
    for key, run in rt.items():
        ch = C.ch.get(key)
        if ch is None:
            continue
        static = {s.name for s in ch.sites}
        seen_static = {s for s in static if any(_match(key, {s}, ch, r) for r in run)}
        run_only = {r for r in run if not _match(key, static, ch, r)}
        if key == "env":  # 값 없이 읽은 이름(get_unset)은 정적 읽는 자리를 지난 증거로만 — 스크립트 지역 ${X:-}·파이썬 내부 읽기는 통로가 아니다
            run_only -= {v for (k, d), vs in own_rows.items() if d == "get_unset" for v in vs} - \
                {v for (k, d), vs in own_rows.items() if k in ("env", "cfg") and d == "get" for v in vs}
        if key == "metric":  # 키 이름은 모든 JSON 키 — 지표 이름만 대조(실행에만 칸은 세지 않음)
            run_only = set()
        if key == "data":  # 소켓 종류 폴더(stream·cmd 등)는 데이터 버스가 아닐 수 있다 — 정적 이름과 맞은 것만 센다
            run_only = set()
        if key in ("event", "sub"):  # code·event 값은 event·errcode·sub 가 나눠 가짐 — 다른 통로 이름이면 실행에만이 아님
            others = {s.name for k in ("event", "errcode", "sub") for s in C.ch[k].sites}
            run_only -= others
        if key == "errcode":
            run_only -= {s.name for s in C.ch["event"].sites}
        sorted_ = _sort_run_only(key, inv, run_only)
        out.append({"key": key, "static": len(static), "seen": len(seen_static), "run": len(run),
                    "run_only": sorted_, "unseen": sorted(static - seen_static)})
    return out, (procs, own_procs)


def report(trace_dir, verbose=False):
    rows, procs = compare(trace_dir)
    lines = [f"기록 프로세스 {procs[0]}(신호·환경 변수는 우리 프로그램·Python·시험 {procs[1]}개만)",
             "| 통로 | 정적 이름 | 실행이 지남(분모 대비) | 실행에서 본 이름 | 실행에만: 시험이 만든 이름 | 시스템 | 저장소 파일 읽기 | 폴더 | 글에 없음 | 측정기 후보 |",
             "|---|---|---|---|---|---|---|---|---|---|"]
    for r in rows:
        o = r["run_only"]
        lines.append(f"| {r['key']} | {r['static']} | {r['seen']} ({100 * r['seen'] / max(1, r['static']):.0f}%) | {r['run']} | "
                     f"{len(o['test'])} | {len(o['system'])} | {len(o['repo_file'])} | {len(o['dir'])} | {len(o['nowhere'])} | "
                     f"{len(o['candidate'])} |")
    lines.append("| i18n | — | 화면 실행(js_trace)이 본다 | | | | | | | |")
    for r in rows:
        if r["run_only"]["candidate"]:
            lines.append(f"\n{r['key']} 측정기 후보(시험 밖 저장소 글에 있음): " + ", ".join(r["run_only"]["candidate"][:60]))
        if verbose and r["unseen"]:
            lines.append(f"{r['key']} 시험이 안 지난 정적 이름: " + ", ".join(r["unseen"][:60]))
    return "\n".join(lines)

