"""제품 묶음 만들기(워크스페이스 design.md 11.4). 표준 라이브러리만.

워크스페이스(개발 작업대)에서 개발 부품을 걷어내고 장비에 올릴 결과물 하나를 만든다:
  넣음: 확정 워커 실행 파일(workspace/bin, 소스와 같은지 확인), Manager·게이트웨이·시스템 모니터·매니저(C++ 확정 실행 파일),
        잠근 설정(워커마다 고른 프리셋 하나), 프로필, 시작 셸, 제품 설치 스크립트(서비스·되돌리기),
        기본 화면(셸 + 시스템 모니터 + 워커 패널, product.json ui=true일 때), 전원 모드(설치가 맞춤, power_mode), 로그인(기본 넣음, 빼려면 login false·--login off)
  뺌:   소스·깃·문서·배포 키·빌드 도구, 가짜 장치(*-sim, libfake_*), 다른 프리셋, 개발 빌드 후보(build/),
        진단·설정 화면(로그·명령 이력·워크스페이스)
결과: <out>/<이름>-<버전>.tar.gz (풀어서 sudo bash install.sh --owner <계정>)

Python 부분 컴파일(Nuitka)과 심볼 제거는 aarch64에서 해야 한다:
  - 보드에서 실행하면(화면의 "제품 빌드" 버튼 = REST가 --local로 부름) 그 자리에서
  - PC에서 실행하면(dev/build-product.sh) dev/board.env의 WORKSPACE_BOARD에 보내 임시 폴더에서 하고 결과만 가져온다
    (보드의 워크스페이스는 건드리지 않음)

    python3 dev/build_product.py <프로필> [--out dist] [--local] [--replace] [--power-mode <이름|keep>] [--login on|off] [--allow-dirty] [--skip-compile]
    python3 dev/build_product.py <프로필> --check [--json] [--local]     # 빌드 전 점검만
    python3 dev/build_product.py --profiles                              # product.json이 있는 프로필 목록(JSON)

진행 상황은 표준 출력 줄 "##PROGRESS <0~100> <글 JSON>", 끝나면 "##RESULT <JSON>", 실패하면 "##ERROR <글 JSON>"(화면이 읽음).
글 JSON = {"id": 언어팩 아이디(ui/web/lang), "args": [...], "message": 영어} — 화면은 아이디로 찾고 명령줄·로그는 영어(기준 I6).
"""
import argparse
import glob
import hashlib
import json
import os
import platform
import re
import shutil
import signal
import subprocess
import sys
import tarfile
import tempfile
import threading
import time

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
APPS = {  # app/<모듈>/<모듈>: 컴파일한 Python 앱 자리(지금 없음 — 시작 셸도 띄우지 않는다)
    # Manager·게이트웨이·시스템 모니터·매니저는 C++ 확정 실행 파일을 그대로 넣는다(PLATFORM_BINS).
    # 예전 workspace_logger는 record-manager가 대신한다(managers/record). 지금 컴파일할 Python 앱은 없다
}
def platform_bins():
    """C++ 확정 실행 파일(release-worker.sh): Manager·게이트웨이·시스템 모니터 + managers/* 전부(손 목록 없음, 기준 A17)"""
    bins = {"manager/bin": ["process-manager", "BUILD"], "gateway/bin": ["gateway", "BUILD"], "monitor/bin": ["sysmon", "BUILD"]}
    for m in sorted(glob.glob(os.path.join(ROOT, "managers", "*", "CMakeLists.txt"))):
        name = os.path.basename(os.path.dirname(m))
        bins["managers/%s/bin" % name] = ["%s-manager" % name, "BUILD"]
    return bins


PLATFORM_BINS = platform_bins()


def source_changed(root, src_commit, folder):
    """확정(BUILD source_commit) 뒤 그 폴더의 소스가 바뀌었나. 확정본(bin/)·문서(.md)는 빼고 본다"""
    if not src_commit:
        return True
    r = subprocess.run(["git", "-C", root, "diff", "--quiet", src_commit, "HEAD", "--", folder,
                        ":(exclude)%s/bin" % folder, ":(exclude)%s/workspace" % folder, ":(exclude,glob)%s/**/*.md" % folder,
                        ":(exclude,glob)%s/*.md" % folder], capture_output=True)
    return r.returncode != 0


DEV_ONLY = ("-sim", "libfake_")  # 가짜 장치 부품(제품에서 뺌)
DEPS = "$HOME/.cache/workspace-product/nuitka-deps"  # 컴파일 도구(Nuitka) 받아 두는 곳(컴파일하는 계정의 홈)
MIN_FREE_GB = 1.5


def msg(id_, english, *args):
    """화면에 갈 글 하나(아키텍처 기준 I6): 언어팩 아이디(ui/web/lang) + 채울 값 + 영어 설명(로그·명령줄용)"""
    text = english
    for i, a in enumerate(args):
        text = text.replace("{%d}" % i, str(a))
    return {"id": id_, "args": [str(a) for a in args], "message": text}


def txt(m):
    return m["message"] if isinstance(m, dict) else str(m)


def git_dirty(root):
    """커밋 안 한 파일 목록. 저장소가 아니면(git 이 실패하면) None"""
    r = subprocess.run(["git", "-C", root, "status", "--porcelain"], capture_output=True, text=True)
    if r.returncode != 0:
        return None
    return [l[3:] for l in r.stdout.splitlines() if l.strip()]  # "XY 경로"(앞 공백을 지우면 안 됨)


class BuildError(Exception):
    """실패 하나: 화면에는 아이디(msg), 명령줄·로그에는 영어"""

    def __init__(self, id_, english, *args):
        self.msg = msg(id_, english, *args)
        super().__init__(self.msg["message"])


def progress(pct, id_, english, *args):
    print("##PROGRESS %d %s" % (pct, json.dumps(msg(id_, english, *args), ensure_ascii=False)), flush=True)


def progress_echo(pct, id_, english, *args):
    """원격 셸 스크립트 안에서 낼 진행 줄(작은따옴표 안에 JSON)"""
    line = "##PROGRESS %d %s" % (pct, json.dumps(msg(id_, english, *args), ensure_ascii=True))
    return "echo '%s'\n" % line.replace("'", "")


def run(cmd, **kw):
    print("+ " + (cmd if isinstance(cmd, str) else " ".join(cmd)), flush=True)
    return subprocess.run(cmd, check=True, **kw)


def git(*args):
    return subprocess.run(["git", "-C", ROOT] + list(args), check=True, capture_output=True, text=True).stdout.strip()


def board_env():
    env = {}
    p = os.path.join(ROOT, "dev", "board.env")
    if os.path.exists(p):
        for line in open(p, encoding="utf-8"):
            line = line.split("#", 1)[0].strip()
            if "=" in line:
                k, v = line.split("=", 1)
                env[k.strip()] = v.strip().strip("'\"")
    env.update({k: v for k, v in os.environ.items() if k.startswith("WORKSPACE_BOARD")})
    return env


def profiles():
    out = []
    for pj in sorted(glob.glob(os.path.join(ROOT, "install", "profiles", "*", "product.json"))):
        try:
            p = json.load(open(pj, encoding="utf-8"))
        except ValueError:
            continue
        out.append({"profile": os.path.basename(os.path.dirname(pj)), "name": p.get("name"),
                    "workers": sorted(p.get("workers", {})), "ui": bool(p.get("ui")),
                    "power_mode": p.get("power_mode") or "keep", "login": login_of(p)})
    return out


def login_of(product):
    """제품에 로그인을 넣을지(docs/modes.md): product.json "login"(true/false, 기본 true) → "on"/"off".
    장비는 같은 망의 누구나 닿는 곳에 놓이므로 기본은 넣는다 — 빼는 것은 명시한 선택(false·--login off)만"""
    return "off" if product.get("login") is False else "on"


def load_product(profile):
    pj = os.path.join(ROOT, "install", "profiles", profile, "product.json")
    if not os.path.exists(pj):
        raise BuildError("srv.build.no_product", "no product.json for profile {0} (install/profiles/{0}/product.json)", profile)
    product = json.load(open(pj, encoding="utf-8"))
    product["_profile"] = profile
    return product


class Runner:
    """컴파일할 곳: 이 보드(local) 또는 PC에서 ssh로 보드. sh(명령)은 그곳의 bash에서 실행"""

    def __init__(self, local, benv):
        self.local = local
        if local:
            self.ssh, self.where = None, "this board"
        else:
            host = benv.get("WORKSPACE_BOARD")
            if not host:
                raise BuildError("srv.build.no_board", "set WORKSPACE_BOARD (dev/board.env) to an aarch64 board for compiling (Nuitka)")
            self.ssh = ["ssh", "-p", benv.get("WORKSPACE_BOARD_PORT", "22"), "-o", "BatchMode=yes",
                        "-o", "ConnectTimeout=10", host]
            self.where = host

    def sh(self, cmd, **kw):
        return run(self.ssh + [cmd] if self.ssh else ["bash", "-c", cmd], **kw)


def is_local(arg_local, benv):
    return arg_local or (platform.machine() in ("aarch64", "arm64") and not benv.get("WORKSPACE_BOARD"))


# ---- 빌드 전 점검(화면 1단계와 같은 것) ------------------------------------------------------------

def component_defs():
    """선택 부품 정의(install/components.json, docs/components.md). '_'로 시작하는 키는 설명"""
    d = json.load(open(os.path.join(ROOT, "install", "components.json"), encoding="utf-8"))
    return {k: v for k, v in d.items() if not k.startswith("_")}


def product_components(product):
    """(제품에 실을 부품 이름 목록, 모르는 이름 목록): 든 워커의 worker-types.json needs 합"""
    need = set()
    for w in product.get("workers", {}):
        tf = os.path.join(ROOT, "workers", w, "workspace", "worker-types.json")
        if os.path.exists(tf):
            for decl in json.load(open(tf, encoding="utf-8")).values():
                if isinstance(decl, dict):
                    need.update(n for n in decl.get("needs", []) if isinstance(n, str))
    defs = component_defs()
    return sorted(need & set(defs)), sorted(need - set(defs))


def worker_versions(wdir):
    """MANIFEST 워커 칸의 판(기준 U2): {"libworker": 워커가 든 libworker 사본 판, "io": {정의 이름: 판}}.
    보드에서는 READY·get_status 의 libworker 와 GET /workers/{id}/io 의 정의 판으로 같은지 본다. 모르면 칸을 뺀다"""
    out = {}
    cm = os.path.join(wdir, "lib", "libworker", "CMakeLists.txt")
    m = re.search(r"project\(\s*libworker\s+VERSION\s+([0-9.]+)", open(cm, encoding="utf-8").read()) if os.path.exists(cm) else None
    if m:
        out["libworker"] = m.group(1)
    io = {}
    for f in sorted(glob.glob(os.path.join(wdir, "io", "*.json"))):
        try:
            d = json.load(open(f, encoding="utf-8"))
        except ValueError:
            continue
        if isinstance(d, dict) and isinstance(d.get("name"), str) and isinstance(d.get("version"), str):
            io[d["name"]] = d["version"]
    if io:
        out["io"] = io
    return out


def check(product, local, allow_dirty=False, out=None):
    """[{key, label, ok, detail}] — 하나라도 ok=False면 빌드하지 않는다. info는 워커 정보(빌드가 씀)"""
    items, info = [], {}

    def add(key, label, ok, detail=""):
        items.append({"key": key, "label": label, "ok": bool(ok), "detail": detail})

    dirty = git_dirty(ROOT)
    if dirty is None:  # 저장소가 아닌 곳(사본·압축 풀기) — 예외 글이 아니라 점검 한 줄로
        add("git", msg("srv.build.chk.git", "git clean (build what is committed)"), False,
            msg("srv.build.chk.no_git", "not a git checkout: build from the repository (git clone), not from a copy"))
        dirty = []
    else:
        add("git", msg("srv.build.chk.git", "git clean (build what is committed)"), not dirty or allow_dirty,
            "" if not dirty else msg("srv.build.chk.git_dirty" if not allow_dirty else "srv.build.chk.git_dirty_allowed",
                                     "{0} uncommitted files: {1}" + (" (--allow-dirty)" if allow_dirty else ". commit, then build"),
                                     len(dirty), ", ".join(dirty[:4]) + (" …" if len(dirty) > 4 else "")))
    # 플랫폼 확정본도 확정 뒤 소스가 바뀌었으면 막는다(기준 A10 — 전에는 있는지만 봤다)
    for d, names in sorted(PLATFORM_BINS.items()):
        build = os.path.join(ROOT, d, "BUILD")
        folder = d[:-len("/bin")]
        if not os.path.exists(build):
            add("platform:" + folder, msg("srv.build.chk.release", "{0} release", folder), False,
                msg("srv.build.chk.no_release", "no released executable: dev/release-worker.sh {0}", folder.split("/")[-1]))
            continue
        src = next((l.split(":", 1)[1].strip() for l in open(build, encoding="utf-8") if l.startswith("source_commit:")), "")
        stale = source_changed(ROOT, src, folder)
        add("platform:" + folder, msg("srv.build.chk.release", "{0} release", folder), not stale or allow_dirty,
            msg("srv.build.chk.stale", "sources changed after release {0}: dev/release-worker.sh {1}", src, folder.split("/")[-1]) if stale
            else msg("srv.build.chk.source", "source {0}", src))
    for w, opt in sorted(product.get("workers", {}).items()):
        wdir = os.path.join(ROOT, "workers", w)
        build = os.path.join(wdir, "workspace", "bin", "BUILD")
        preset_name = opt.get("preset", "default")
        if not os.path.exists(build):
            add("worker:" + w, msg("srv.build.chk.release", "{0} release", w), False,
                msg("srv.build.chk.no_release", "no released executable: dev/release-worker.sh {0}", w))
            continue
        src = next((l.split(":", 1)[1].strip() for l in open(build, encoding="utf-8") if l.startswith("source_commit:")), "")
        changed = subprocess.run(["git", "-C", ROOT, "diff", "--quiet", src, "HEAD", "--", "workers/%s" % w,
                                  ":(exclude)workers/%s/workspace" % w, ":(exclude,glob)workers/%s/**/*.md" % w],
                                 capture_output=True).returncode  # 문서(.md)는 실행 파일과 무관
        preset = os.path.join(wdir, "workspace", "presets", preset_name + ".json")
        problem = ""
        if changed and not allow_dirty:
            problem = msg("srv.build.chk.stale", "sources changed after release {0}: dev/release-worker.sh {1}", src, w)
        elif not os.path.exists(preset):
            problem = msg("srv.build.chk.no_preset", "no preset {0}", preset_name)
        elif "sim" in json.load(open(preset, encoding="utf-8")).get("config", {}):
            problem = msg("srv.build.chk.sim_preset", "preset {0} is a fake-device (sim) preset", preset_name)
        add("worker:" + w, msg("srv.build.chk.release", "{0} release", w), not problem,
            problem or msg("srv.build.chk.source_preset", "source {0} · preset {1}", src, preset_name))
        info[w] = {"preset": preset_name, "autostart": bool(opt.get("autostart", True)), "source_commit": src,
                   **worker_versions(wdir)}
    comps, unknown = product_components(product)
    add("components", msg("srv.build.chk.components", "optional components (worker needs)"), not unknown,
        msg("srv.build.chk.unknown_component", "unknown component: {0} (install/components.json)", ", ".join(unknown)) if unknown
        else (", ".join(comps) or msg("srv.build.chk.no_components", "none")))
    if local and not APPS:  # 컴파일할 Python 앱이 없으면 Nuitka·pip·gcc 는 필요 없다 — 심볼 제거(strip)만
        missing = [t for t in ("strip",) if not shutil.which(t)]
        add("tools", msg("srv.build.chk.strip", "symbol removal (strip)"), not missing,
            msg("srv.build.chk.tools_missing", "missing: {0}", ", ".join(missing)) if missing else msg("srv.build.chk.ready", "ready"))
    elif local:
        have = os.path.exists(os.path.expandvars(DEPS + "/bin/nuitka"))
        tools = [t for t in ("gcc", "strip") if not shutil.which(t)]  # patchelf는 Nuitka와 함께 DEPS에 받는다
        pip = subprocess.run([sys.executable, "-m", "pip", "--version"], capture_output=True).returncode == 0
        ok = not tools and (have or pip)
        add("tools", msg("srv.build.chk.tools", "compile tools (Nuitka, gcc, strip)"), ok,
            msg("srv.build.chk.tools_missing", "missing: {0}", ", ".join(tools)) if tools else
            (msg("srv.build.chk.ready", "ready") if have else
             (msg("srv.build.chk.tools_first", "fetched on the first build (internet, 1-2 min)") if pip else
              msg("srv.build.chk.no_pip", "no pip: sudo apt install python3-pip"))))
    else:
        b = board_env().get("WORKSPACE_BOARD")
        add("tools", msg("srv.build.chk.board", "board to compile on (WORKSPACE_BOARD)"), bool(b),
            b or msg("srv.build.chk.board_hint", "WORKSPACE_BOARD in dev/board.env"))
    out = out or os.path.join(ROOT, "dist")
    os.makedirs(out, exist_ok=True)
    free = shutil.disk_usage(out).free / 1e9
    add("disk", msg("srv.build.chk.disk", "free space"), free >= MIN_FREE_GB, "%.1f GB (%s)" % (free, out))
    return items, info


# ---- 묶음 만들기 ---------------------------------------------------------------------------------

def stage_tree(product, info, stage, version):
    def cp(rel, dst_rel=None):
        s, d = os.path.join(ROOT, rel), os.path.join(stage, dst_rel or rel)
        os.makedirs(os.path.dirname(d), exist_ok=True)
        if os.path.isdir(s):
            shutil.copytree(s, d, ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "build", "build*"))
        else:
            shutil.copy2(s, d)

    for f in ("workspace-start.sh", "workspace-stop.sh"):
        cp(f)
    cp("install/config")
    # Manager·게이트웨이(C++ 확정 실행 파일)와 nginx 설정 틀(시작 셸이 데이터 폴더에 설정을 만듦)
    for d, names in PLATFORM_BINS.items():
        for n in names:
            if not os.path.exists(os.path.join(ROOT, d, n)):
                raise BuildError("srv.build.no_release", "{0}/{1} is missing: release it with dev/release-worker.sh {2}", d, n, d.split("/")[-2])
            cp(os.path.join(d, n))
    cp("gateway/nginx")
    for f in ("workspace-network-apply", "workspace-tegrastats-collect", "workspace-power-mode"):
        cp("install/bin/" + f)
    # 프로필: 장비 config로 처음 한 번 들어간다(install.sh). product.json·문서는 넣지 않음
    pdir = os.path.join(ROOT, "install", "profiles", product["_profile"])
    for f in sorted(os.listdir(pdir)):
        if f in ("README.md", "product.json", "docs") or os.path.isdir(os.path.join(pdir, f)):
            continue
        cp(os.path.join("install", "profiles", product["_profile"], f), os.path.join("profile", f))
    # 워커: workspace/만(설치·준비·type·확정 실행 파일·고른 프리셋). 가짜 장치·다른 프리셋·화면(선택) 뺌
    for w, i in info.items():
        src = os.path.join(ROOT, "workers", w, "workspace")
        dst = os.path.join(stage, "workers", w, "workspace")
        os.makedirs(dst, exist_ok=True)
        for name in os.listdir(src):
            if name in ("presets", "config.json") or (name == "panel" and not product.get("ui")):
                continue
            s = os.path.join(src, name)
            if name == "bin":
                os.makedirs(os.path.join(dst, "bin"))
                for b in os.listdir(s):
                    if not any(t in b for t in DEV_ONLY):
                        shutil.copy2(os.path.join(s, b), os.path.join(dst, "bin", b))
            elif os.path.isdir(s):
                shutil.copytree(s, os.path.join(dst, name))
            else:
                shutil.copy2(s, os.path.join(dst, name))
        os.makedirs(os.path.join(dst, "presets"))
        shutil.copy2(os.path.join(src, "presets", i["preset"] + ".json"), os.path.join(dst, "presets", i["preset"] + ".json"))
        with open(os.path.join(dst, "config.json"), "w", encoding="utf-8") as f:
            json.dump({"active": i["preset"], "autostart": i["autostart"]}, f, indent=2)
        # 입출력 정의(design.md 6.6.7.1): 보드가 계약을 내줌(REST GET /workers/{id}/io). io.json, io/, self.json의 include 조각
        wdir = os.path.join(ROOT, "workers", w)
        if os.path.exists(os.path.join(wdir, "io.json")):
            shutil.copy2(os.path.join(wdir, "io.json"), os.path.join(stage, "workers", w, "io.json"))
            shutil.copytree(os.path.join(wdir, "io"), os.path.join(stage, "workers", w, "io"))
            sp = os.path.join(wdir, "io", "self.json")
            for inc in (json.load(open(sp, encoding="utf-8")).get("include", []) if os.path.exists(sp) else []):
                d = os.path.join(stage, "workers", w, inc)
                os.makedirs(os.path.dirname(d), exist_ok=True)
                shutil.copy2(os.path.join(wdir, inc), d)
            # 공통 정의: Manager 가 워커의 libworker 사본 것(없으면 틀 것)을 읽는다(supervisor get_io) — 같은 자리에
            rel = os.path.join("lib", "libworker", "io", "common.json")
            src = os.path.join(wdir, rel) if os.path.exists(os.path.join(wdir, rel)) else os.path.join(ROOT, "workers", "_template", rel)
            common = os.path.join(stage, "workers", "_template", rel)
            os.makedirs(os.path.dirname(common), exist_ok=True)
            shutil.copy2(src, common)
    # 시스템 모니터(기본 탑재): C++ 확정 실행 파일(monitor/bin/sysmon, 위 PLATFORM_BINS로 들어감). 개발 빌드 후보는 뺀다
    if product.get("system_monitor", True):
        mon = os.path.join(stage, "monitor")
        os.makedirs(mon, exist_ok=True)
        t = json.load(open(os.path.join(ROOT, "monitor", "worker-types.json"), encoding="utf-8"))
        for v in t.values():
            v["exec"] = ["@WORKSPACE_ROOT@/monitor/bin/sysmon"]
            v.pop("exec_candidates", None)
        json.dump(t, open(os.path.join(mon, "worker-types.json"), "w", encoding="utf-8"), indent=2, ensure_ascii=False)
        for f in ("config.json", "presets"):
            cp(os.path.join("monitor", f))
    # 매니저(기본 탑재, docs/managers.md): 늘 넣는다. C++ 확정 실행 파일(위 PLATFORM_BINS), 개발 빌드 후보는 뺀다
    for m in sorted(os.listdir(os.path.join(ROOT, "managers"))):
        src = os.path.join(ROOT, "managers", m, "worker-types.json")
        if not os.path.isfile(src):
            continue
        dst = os.path.join(stage, "managers", m)
        os.makedirs(dst, exist_ok=True)
        t = json.load(open(src, encoding="utf-8"))
        for v in t.values():
            v.pop("exec_candidates", None)
        json.dump(t, open(os.path.join(dst, "worker-types.json"), "w", encoding="utf-8"), indent=2, ensure_ascii=False)
        for f in ("config.json", "presets"):
            cp(os.path.join("managers", m, f))
    if product.get("ui"):
        # 기본 화면만: 셸·공통 부품 + 워커에 딸린 패널(worker_types: 시스템 모니터). 진단(로그·명령 이력)·설정(워크스페이스)
        # 패널은 파일째 뺀다(주소로도 못 엶). 워커 패널은 위에서 워커 폴더와 함께 들어갔다. 별도 제어 UI는 REST로 만든다
        cp("ui/web")
        pdir = os.path.join(stage, "ui", "web", "panels")
        for name in sorted(os.listdir(pdir)):
            p = os.path.join(pdir, name)
            mf = os.path.join(p, "panel.json")
            if os.path.isfile(mf) and "worker_types" in json.load(open(mf, encoding="utf-8")):
                continue
            shutil.rmtree(p) if os.path.isdir(p) else os.remove(p)
    # 선택 부품(docs/components.md): 정의는 늘(Manager가 needs를 확인), 파일은 든 워커가 선언한 부품만(깃에 올린 것만)
    cp("install/components.json")
    comps = product_components(product)[0]
    defs = component_defs()
    for c in comps:
        for rel in defs[c].get("files", []):
            for f in git("ls-files", "--", rel).splitlines():
                cp(f)
    with open(os.path.join(stage, "COMPONENTS"), "w") as f:
        for c in comps:
            f.write("%s\t%s\n" % (c, defs[c]["install"]))
    cp("install/product/install.sh", "install.sh")
    cp("install/product/verify-bundle.sh", "verify-bundle.sh")
    for name, val in (("PRODUCT_NAME", product["name"]), ("VERSION", version),
                      ("PRODUCT_UI", "1" if product.get("ui") else "0"),
                      ("PRODUCT_POWER_MODE", product.get("power_mode") or "keep"),
                      ("PRODUCT_LOGIN", login_of(product)),
                      ("PRODUCT_CONFIG_WRITE", "1" if product.get("config_write") else "0")):
        open(os.path.join(stage, name), "w").write(val + "\n")
    # 포트(기준 C14): 같은 보드의 다른 제품과 겹치지 않게 제품이 선언한다. install.sh 가 처음 한 번 넣고 겹침을 검사
    ports = product.get("ports") or {}
    with open(os.path.join(stage, "PRODUCT_PORTS"), "w") as f:
        for key, env in (("rest", "WORKSPACE_REST_PORT"), ("https", "WORKSPACE_HTTPS_PORT")):
            if key in ports:
                f.write("%s=%d\n" % (env, ports[key]))


# ---- 공급망(기준 O11·O12): 구성 요소 목록(SBOM)과 실행 파일 해시 ------------------------------------------------
THIRD_PARTY = [  # 사본으로 넣은 바깥 라이브러리 — 판을 바꾸면 여기와 docs/supply-chain.md 를 함께
    {"name": "nlohmann-json", "version": "3.11.3", "license": "MIT", "path": "workers/_template/lib/libworker/third_party/nlohmann",
     "repo": "https://github.com/nlohmann/json"},  # repo: 정기 취약점 대조(dev/vuln_check.py)가 태그 v<판>으로 찾는다
    {"name": "cpp-httplib", "version": "0.66.0", "license": "MIT", "path": "gateway/lib/third_party/httplib",
     "repo": "https://github.com/yhirose/cpp-httplib"},
]


def _release_hashes(stage):
    """확정본 BUILD 의 sha256(시험한 바이트, 심볼 있음) — 이름 → 해시"""
    out = {}
    for build in glob.glob(os.path.join(stage, "**", "bin", "BUILD"), recursive=True):
        rel_dir = os.path.relpath(os.path.dirname(build), stage)
        for line in open(build, encoding="utf-8"):
            m = re.match(r"^\s+([0-9a-f]{64})\s+(\S+)$", line)
            if m:
                out[os.path.join(rel_dir, m.group(2))] = m.group(1)
    return out


def binaries_and_sbom(stage, product, version, commit):
    """MANIFEST 의 binaries(넣은 바이트 해시 + 확정본 해시)와 SBOM.json(CycloneDX 1.5). 넣은 바이트 = strip(확정본)"""
    import hashlib
    release = _release_hashes(stage)
    bins = {}
    for root, _dirs, names in os.walk(stage):
        if os.path.basename(root) != "bin":
            continue
        for n in names:
            f = os.path.join(root, n)
            if n == "BUILD" or not os.access(f, os.X_OK) or open(f, "rb").read(4) != b"\x7fELF":
                continue
            rel = os.path.relpath(f, stage)
            bins[rel] = {"sha256": hashlib.sha256(open(f, "rb").read()).hexdigest(), "release_sha256": release.get(rel)}
    comps = [{"type": "library", "name": t["name"], "version": t["version"], "licenses": [{"license": {"id": t["license"]}}]}
             for t in THIRD_PARTY]
    for rel, b in sorted(bins.items()):
        comps.append({"type": "application", "name": rel, "version": version, "hashes": [{"alg": "SHA-256", "content": b["sha256"]}]})
    carried = product_components(product)[0]  # 실은 선택 부품만(docs/components.md)
    mm = re.search(r"^VERSION=(\S+)", open(os.path.join(ROOT, "install", "install_mediamtx.sh"), encoding="utf-8").read(), re.M)
    if mm and "media" in carried:
        comps.append({"type": "application", "name": "mediamtx", "version": mm.group(1), "licenses": [{"license": {"id": "MIT"}}],
                      "description": "component media (install/install_mediamtx.sh, sha256 pinned)"})
    if "media_relay" in carried:
        comps.append({"type": "application", "name": "ffmpeg", "version": "system package", "licenses": [{"license": {"id": "LGPL-2.1-or-later"}}],
                      "description": "component media_relay (board OS package)"})
    comps.append({"type": "application", "name": "nginx", "version": "system package", "licenses": [{"license": {"id": "BSD-2-Clause"}}],
                  "description": "board OS package (front web server)"})
    sbom = {"bomFormat": "CycloneDX", "specVersion": "1.5", "version": 1,
            "metadata": {"timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", build_clock()),
                         "component": {"type": "application", "name": product["name"], "version": version,
                                       "properties": [{"name": "commit", "value": commit}]}},
            "components": comps}
    with open(os.path.join(stage, "SBOM.json"), "w", encoding="utf-8") as f:
        json.dump(sbom, f, indent=2, ensure_ascii=False)
    return bins


def staged_workers(stage):
    """묶음에 든 워커 폴더 이름. 워커 없는 제품(product.json workers 가 빔)은 workers/ 폴더가 없다"""
    d = os.path.join(stage, "workers")
    return sorted(os.listdir(d)) if os.path.isdir(d) else []


def compile_apps(stage, version, runner):
    """aarch64(이 보드 또는 ssh 보드)의 임시 폴더에서 Nuitka로 컴파일·심볼 제거하고 결과만 가져온다. 진행률 15~92"""
    remote = "/tmp/workspace-product-%s" % version
    work = tempfile.mkdtemp(prefix="wsprod-src-")
    try:
        os.makedirs(os.path.join(work, "src"), exist_ok=True)  # 컴파일할 앱이 없어도 묶음 모양은 같게
        for name, a in APPS.items():
            d = os.path.join(work, "src", a["src"])
            if not os.path.exists(d):
                shutil.copytree(os.path.join(ROOT, a["src"]), d,
                                ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "test_*.py", "*.md", "*.json", "presets"))
            with open(os.path.join(work, "src", "main_%s.py" % name), "w") as f:
                f.write("import sys\n%s\nsys.exit(main())\n" % a["entry"])
        script = r'''set -e
R=%(remote)s; DEPS=%(deps)s
mkdir -p "$DEPS"
if [ ! -x "$DEPS/bin/nuitka" ]; then
  %(fetch)s  python3 -m pip install -q --target "$DEPS" nuitka==4.4 patchelf==0.19.3.0 ordered-set==4.1.0
fi
export PYTHONPATH="$DEPS" PATH="$DEPS/bin:$PATH"
cd "$R/src"
''' % {"remote": remote, "deps": DEPS, "fetch": progress_echo(16, "srv.build.p.fetch_tools", "fetching compile tools (first time)")}
        n = len(APPS)
        for k, (name, a) in enumerate(APPS.items()):
            pp = "$R/src/%s" % a["src"] + (":$R/src/%s" % a["extra_path"] if a.get("extra_path") else "")
            inc = " ".join(["--include-package=%s" % a["pkg"]] if a["pkg"] else []) + "".join(
                " --include-module=%s" % m for m in a.get("include", []))
            script += progress_echo(18 + k * 66 // n, "srv.build.p.compile_app", "compiling app {0}/{1} · {2}", k + 1, n, name)
            script += ('PYTHONPATH="%s:$DEPS" python3 -m nuitka --standalone --assume-yes-for-downloads --quiet --remove-output '
                       '--output-dir=$R/out --output-filename=%s %s main_%s.py\n'
                       'rm -rf $R/app/%s && mkdir -p $R/app && mv $R/out/main_%s.dist $R/app/%s\n') % (pp, name, inc, name, name, name, name)
        # 심볼 제거: 워커 실행 파일과 컴파일한 실행 파일에서 함수·파일 이름을 지운다(역분석을 어렵게). aarch64 strip
        bins = os.path.join(work, "bins")
        for w in staged_workers(stage):
            b = os.path.join(stage, "workers", w, "workspace", "bin")
            for f in os.listdir(b) if os.path.isdir(b) else ():
                if f != "BUILD":
                    os.makedirs(os.path.join(bins, "workers", w, "workspace", "bin"), exist_ok=True)
                    shutil.copy2(os.path.join(b, f), os.path.join(bins, "workers", w, "workspace", "bin", f))
        script += progress_echo(85, "srv.build.p.strip", "removing symbols")
        for d, names in PLATFORM_BINS.items():
            for n in names:
                if n != "BUILD":
                    os.makedirs(os.path.join(bins, d), exist_ok=True)
                    shutil.copy2(os.path.join(stage, d, n), os.path.join(bins, d, n))
        script += ('cd $R && for f in $(find bins -type f) %s; do strip --strip-unneeded "$f"; done\n'
                   % " ".join("app/%s/%s" % (a, a) for a in APPS))
        script += "cd $R && mkdir -p app && tar czf app.tgz app && tar czf bins.tgz -C bins .\n"
        tar = os.path.join(work, "src.tgz")
        with tarfile.open(tar, "w:gz") as t:
            t.add(os.path.join(work, "src"), arcname="src")
            t.add(bins, arcname="bins")
        progress(15, "srv.build.p.compile_prep", "preparing compile ({0})", runner.where)
        runner.sh("rm -rf %s && mkdir -p %s" % (remote, remote))
        with open(tar, "rb") as f:
            runner.sh("tar xzf - --warning=no-timestamp -C %s" % remote, stdin=f)
        t0 = time.time()
        runner.sh("bash -s", input=script.encode())
        print("compiled on %s in %.0f s" % (runner.where, time.time() - t0), flush=True)
        progress(90, "srv.build.p.fetch_result", "fetching results")
        for name in ("app.tgz", "bins.tgz"):
            with open(os.path.join(work, name), "wb") as f:
                runner.sh("cat %s/%s" % (remote, name), stdout=f)
        with tarfile.open(os.path.join(work, "app.tgz")) as t:
            t.extractall(stage)
        with tarfile.open(os.path.join(work, "bins.tgz")) as t:
            t.extractall(stage)  # 심볼을 지운 워커 실행 파일로 바꿔 놓음
    finally:
        shutil.rmtree(work, ignore_errors=True)
        try:
            runner.sh("rm -rf %s" % remote)
        except Exception:
            pass


def signing_key():
    """묶음 서명 키(ECDSA P-256, PEM). WORKSPACE_RELEASE_KEY 또는 ~/.config/workspace/release-signing.pem, 없으면 만든다.
    이 키로 처음 설치한 장비는 이 키가 서명한 묶음만 받는다(install/product/verify-bundle.sh) — 잃으면 장비마다 다시 설치해야 한다"""
    key = os.environ.get("WORKSPACE_RELEASE_KEY") or os.path.join(os.path.expanduser("~"), ".config", "workspace",
                                                                 "release-signing.pem")
    if not os.path.exists(key):
        os.makedirs(os.path.dirname(key), mode=0o700, exist_ok=True)
        old = os.umask(0o077)
        try:
            subprocess.run(["openssl", "ecparam", "-name", "prime256v1", "-genkey", "-noout", "-out", key], check=True,
                           capture_output=True)
        finally:
            os.umask(old)
        print("warning: created a new bundle signing key at %s — back it up; devices installed from bundles it signs"
              " accept only bundles signed by it" % key, flush=True)
    return key


def sign(stage, key):
    """SHA256SUMS 서명(SHA256SUMS.sig, DER)과 공개 키(release.pub). 공개 키는 sums 전에 놓아 목록에도 들어간다"""
    subprocess.run(["openssl", "dgst", "-sha256", "-sign", key, "-out", os.path.join(stage, "SHA256SUMS.sig"),
                    os.path.join(stage, "SHA256SUMS")], check=True, capture_output=True)


def write_public_key(stage, key):
    subprocess.run(["openssl", "ec", "-in", key, "-pubout", "-out", os.path.join(stage, "release.pub")], check=True,
                   capture_output=True)


def build_clock():
    """묶음 시각(늘 UTC). SOURCE_DATE_EPOCH(재현 빌드 관례, 초)가 있으면 그 시각, 없으면 지금(UTC).
    판 이름 앞부분이 이 시각이라 장비의 낮은 판 거절(install.sh, 기준 U5)이 이것으로 순서를 본다"""
    e = os.environ.get("SOURCE_DATE_EPOCH", "")
    if not e:
        return time.gmtime()
    if not e.isdigit():
        raise BuildError("srv.build.bad_epoch", "bad SOURCE_DATE_EPOCH: {0} (seconds since 1970)", repr(e))
    return time.gmtime(int(e))


def sums(stage):
    lines = []
    for dp, _, fs in os.walk(stage):
        for f in sorted(fs):
            p = os.path.join(dp, f)
            rel = os.path.relpath(p, stage)
            if rel in ("SHA256SUMS", "SHA256SUMS.sig") or os.path.islink(p):
                continue
            h = hashlib.sha256(open(p, "rb").read()).hexdigest()
            lines.append("%s  %s" % (h, rel))
    open(os.path.join(stage, "SHA256SUMS"), "w").write("\n".join(sorted(lines, key=lambda l: l[66:])) + "\n")


def build(a):
    product = load_product(a.profile)
    if a.power_mode:  # 화면 빌드 모달에서 고른 값이 product.json보다 우선
        product["power_mode"] = a.power_mode
    if a.login:  # 로그인 넣기(on/off): 고른 값이 product.json보다 우선
        product["login"] = a.login == "on"
    ports = product.get("ports") or {}
    if not isinstance(ports, dict) or set(ports) - {"rest", "https"} or \
            any(not isinstance(v, int) or isinstance(v, bool) or not 1 <= v <= 65535 for v in ports.values()) or \
            len(set(ports.values())) != len(ports):
        raise BuildError("srv.build.bad_ports", "bad ports: {0} (rest, https: distinct integers 1-65535)", repr(product.get("ports")))
    if not re.match(r"^[A-Za-z0-9_]{1,32}$", product.get("power_mode") or "keep"):
        raise BuildError("srv.build.bad_power_mode", "bad power_mode: {0}", repr(product.get("power_mode")))
    benv = board_env()
    local = is_local(a.local, benv)
    if login_of(product) == "off":  # 뺀 것은 묶음 결과와 로그에 남긴다(조용히 열린 제품이 나가지 않게)
        print("warning: login is off for this product — the screen, REST and video are open to anyone on the network"
              " unless WORKSPACE_REST_TOKEN is set", flush=True)
    progress(1, "srv.build.p.check", "checks")
    items, info = check(product, local, a.allow_dirty, a.out)
    bad = [i for i in items if not i["ok"]]
    if bad:
        raise BuildError("srv.build.checks_failed", "checks failed: {0}", "; ".join("%s: %s" % (txt(i["label"]), txt(i["detail"])) for i in bad))
    runner = Runner(local, benv) if not a.skip_compile else None
    commit = git("rev-parse", "--short", "HEAD")
    clock = build_clock()
    version = time.strftime("%Y%m%d-%H%M", clock) + "-" + commit
    name = "%s-%s" % (product["name"], version)
    stage = os.path.join(a.out, name)
    out = os.path.join(a.out, name + ".tar.gz")
    shutil.rmtree(stage, ignore_errors=True)
    os.makedirs(stage)
    try:
        progress(8, "srv.build.p.stage", "staging the bundle")
        stage_tree(product, info, stage, version)
        if runner:
            compile_apps(stage, version, runner)
        progress(93, "srv.build.p.sums", "manifest and checksums")
        manifest = {"name": product["name"], "version": version, "commit": commit, "profile": a.profile,
                    "created": time.strftime("%Y-%m-%dT%H:%M:%SZ", clock), "ui": bool(product.get("ui")),
                    "config_write": bool(product.get("config_write")), "power_mode": product.get("power_mode") or "keep",
                    "login": login_of(product), "workers": info, "components": product_components(product)[0],
                    "compiled": not a.skip_compile, "stripped": not a.skip_compile,
                    "note": "binaries[].sha256 = shipped bytes (stripped when compiled); release_sha256 = the tested release (BUILD)",
                    "binaries": binaries_and_sbom(stage, product, version, commit)}
        json.dump(manifest, open(os.path.join(stage, "MANIFEST.json"), "w", encoding="utf-8"), indent=2, ensure_ascii=False)
        key = signing_key()
        write_public_key(stage, key)
        sums(stage)
        sign(stage, key)  # 장비는 미리 둔 공개 키로 이 서명을 확인한 뒤에만 설치한다(기준 S16)
        progress(96, "srv.build.p.pack", "compressing")
        with tarfile.open(out + ".part", "w:gz") as t:
            t.add(stage, arcname=name)
        os.replace(out + ".part", out)
    finally:
        shutil.rmtree(stage, ignore_errors=True)
        if os.path.exists(out + ".part"):
            os.remove(out + ".part")
    if a.replace:  # 마지막 묶음 하나만 둔다(화면 빌드: 90 MB씩 쌓이지 않게)
        for old in glob.glob(os.path.join(a.out, "*.tar.gz")):
            if os.path.abspath(old) != os.path.abspath(out):
                os.remove(old)
    sha = hashlib.sha256(open(out, "rb").read()).hexdigest()
    result = {"file": os.path.basename(out), "path": out, "mb": round(os.path.getsize(out) / 1e6, 1), "sha256": sha,
              "version": version, "profile": a.profile, "stripped": not a.skip_compile,
              "power_mode": product.get("power_mode") or "keep", "login": login_of(product)}
    progress(100, "srv.build.p.done", "done")
    print("##RESULT " + json.dumps(result, ensure_ascii=False), flush=True)
    print("product bundle: %s (%.1f MB)" % (out, os.path.getsize(out) / 1e6))
    print("install on the device: tar xzf %s.tar.gz && sudo bash %s/install.sh --owner <user>" % (name, name))


def on_term(*_):
    """끝내기: 이 빌드가 그룹 우두머리면(게이트웨이가 새 세션으로 띄움) 그룹 전체(Nuitka·gcc)에도 알리고 끝낸다"""
    if os.getpgrp() == os.getpid():
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        try:
            os.killpg(os.getpgrp(), signal.SIGTERM)
        except OSError:
            pass
    sys.exit(143)


def watch_parent(parent):
    """게이트웨이가 띄운 빌드: 게이트웨이가 갑자기 죽어 부모가 바뀌면 1 s 안에 스스로 끝낸다(고아 빌드 금지, 기준 B10)"""
    if not parent or not parent.isdigit():
        return
    want = int(parent)
    if os.getppid() != want:  # 띄우자마자 죽었다
        os.kill(os.getpid(), signal.SIGTERM)
        return

    def loop():
        while True:
            time.sleep(1)
            if os.getppid() != want:
                print("build-product: gateway (pid %d) went away; stopping" % want, file=sys.stderr, flush=True)
                os.kill(os.getpid(), signal.SIGTERM)
                return

    threading.Thread(target=loop, name="parent-watch", daemon=True).start()


def main():
    ap = argparse.ArgumentParser(description="build a product bundle from the workspace")
    ap.add_argument("profile", nargs="?")
    ap.add_argument("--out", default=os.path.join(ROOT, "dist"))
    ap.add_argument("--local", action="store_true", help="compile here (this machine is the aarch64 board)")
    ap.add_argument("--replace", action="store_true", help="after success, remove other bundles in --out")
    ap.add_argument("--power-mode", help="power mode the device install sets (e.g. MAXN_SUPER, 25W, keep); default product.json power_mode")
    ap.add_argument("--login", choices=("on", "off"), help="put login into the product (default product.json login, else on)")
    ap.add_argument("--check", action="store_true", help="only run the pre-build checks")
    ap.add_argument("--json", action="store_true", help="with --check: print JSON")
    ap.add_argument("--profiles", action="store_true", help="list profiles that have product.json (JSON)")
    ap.add_argument("--allow-dirty", action="store_true", help="uncommitted changes / changed worker sources (test only)")
    ap.add_argument("--skip-compile", action="store_true", help="no Python compile (test only: bundle needs app/)")
    a = ap.parse_args()
    signal.signal(signal.SIGTERM, on_term)  # 취소(화면): finally에서 임시 폴더를 지운다
    watch_parent(os.environ.get("WORKSPACE_BUILD_PARENT"))
    if a.profiles:
        print(json.dumps(profiles(), ensure_ascii=False))
        return 0
    if not a.profile:
        ap.error("profile is required")
    try:
        if a.check:
            items, _ = check(load_product(a.profile), is_local(a.local, board_env()), a.allow_dirty, a.out)
            ok = all(i["ok"] for i in items)
            if a.json:
                print(json.dumps({"ok": ok, "profile": a.profile, "items": items}, ensure_ascii=False))
            else:
                for i in items:
                    print("%-4s %-34s %s" % ("OK" if i["ok"] else "FAIL", txt(i["label"]), txt(i["detail"])))
            return 0 if ok else 1
        build(a)
        return 0
    except (BuildError, subprocess.CalledProcessError, OSError) as e:
        m = e.msg if isinstance(e, BuildError) else msg("srv.build.failed", "{0}", str(e))
        print("##ERROR %s" % json.dumps(m, ensure_ascii=False), flush=True)
        print("build-product: %s" % e, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
