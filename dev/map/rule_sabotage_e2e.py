"""기준 원칙 ↔ 검사 짝 깨 보기 — 검사가 실기동 e2e(dev/e2e-product.sh)인 원칙.

리눅스 컨테이너 안에서 root 로 돌린다(설치·계정·포트·네트워크 이름공간 — 이름공간을 못 만드는 컨테이너에서는 O10 을 못 본다).
복제본을 한 자리(<작업 폴더>/ws)에 새로 복사하고, 제품 코드를 원칙을 어기게 한 줄 바꾼 뒤 e2e 를 돌려
그 원칙의 단계에서(EXPECT 의 실패 글로) 멈추는지 본다. 바꾸지 않은 판(base)은 끝까지 통과해야 한다.

    python3 rule_sabotage_e2e.py <복제본> [<작업 폴더>] [원칙 …]      (linux/reaper.py 가 이 파일 곁에 있어야 한다)

저장소 실행 파일(workers/replay/workspace/bin)이 libworker 0.24.0 빌드라 소스(0.24.1)와 달라 지금 e2e 는 3단계 판 검사에서
멈춘다(장부 결함 후보 18). 뒤 단계에 닿으려고 사본의 e2e 에서만 그 판 검사를 기록 줄로 돌린다(PATCH) — 저장소는 그대로.
"""
import os
import shutil
import subprocess
import sys
import time

# `docker run … sleep infinity` 컨테이너는 1번이 좀비를 거두지 않아 e2e 의 고장 행렬(F09)이 환경 탓으로 멈춘다 — 거두미 아래에서 돌린다
REAPER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "linux", "reaper.py")

PATCH = ('lw_ok || { fail "MANIFEST worker libworker version differs from the running worker"; }',
         'lw_ok || echo "e2e: (recorded, not failed) MANIFEST worker libworker version differs from the running worker"')

# (원칙들, 파일, 옛 글, 새 글, e2e 가 멈춰야 하는 글, 무엇을 어겼나)
CASES = [
    (("Q2",), "gateway/src/main.cpp", "int main(int argc, char** argv) {",
     "int main(int argc, char** argv) {\n    if (argc > 0 && argv) return 1;", "e2e: FAILED", "게이트웨이가 뜨자마자 끝남 — 실제로 띄워 보는 검사"),
    (("O12",), "dev/build_product.py", '{"name": "cpp-httplib", "version"', '{"name": "httplib", "version"',
     "SBOM or binary hashes missing", "구성 요소 목록(SBOM)에서 부품 이름이 빠짐"),
    (("C9", "O8"), "gateway/src/main.cpp", "int main(int argc, char** argv) {",
     "char* g_e2e_hog = nullptr;\nint main(int argc, char** argv) {\n    g_e2e_hog = new char[300u << 20];\n"
     "    for (unsigned i = 0; i < (300u << 20); i += 4096) g_e2e_hog[i] = 1;", "over the 256 MB budget", "쉬는 플랫폼이 메모리 예산을 넘김"),
    (("O10",), "workspace-start.sh", "#!/bin/bash\n", "#!/bin/bash\nip route get 192.0.2.1 >/dev/null 2>&1 || exit 1\n",
     "does not run without an outside network", "바깥망으로 가는 길이 없으면 시작하지 않음"),
    (("C14",), "install/product/install.sh", '      if [[ "$p" == "$q" ]]; then', "      if false; then",
     "taken port", "다른 제품이 쓰는 포트를 그대로 깖(막지 않으면 설치는 건강 확인에서 멈춘다 — e2e 는 '포트를 짚어 말하지 않았다'로 잡는다)"),
    (("U5",), "install/product/install.sh", '&& "$new_t" < "$cur_t" ]]', '&& "$new_t" < "0" ]]',
     "older bundle installed without --allow-downgrade", "낮은 판 묶음을 그냥 깖"),
    (("O4",), "install/product/install.sh", '    if [[ -n "$prev" && -d "$PREFIX/releases/$prev" ]]; then\n      log "error: $VERSION did not become healthy',
     '    if false; then\n      log "error: $VERSION did not become healthy', "no rollback", "고장 난 갱신을 되돌리지 않음"),
    (("Q3",), "docs/fault-matrix.md", "| F01 |", "| F91 |", "has no row in docs/fault-matrix.md", "장애 행렬 표에서 한 행이 빠짐(시험은 있는데 표에 없음)"),
]


def rules():
    return sorted({r for c in CASES for r in c[0]})


def clean_board():
    """앞 판이 깐 제품(/opt/e2e*·서비스 단위·떠 있는 프로세스)을 걷는다 — e2e 는 깨끗한 장비를 전제한다."""
    for sig in ("-TERM", "-KILL"):
        subprocess.run(["pkill", sig, "-f", "[/]opt/e2e"], capture_output=True)
        time.sleep(2)
    subprocess.run("rm -rf /opt/e2e /opt/e2eb /opt/e2ec /etc/systemd/system/e2e*.service /tmp/e2e-*", shell=True)


def run_e2e(clone, work, mutate=None):
    ws = os.path.join(work, "ws")
    shutil.rmtree(ws, True)
    subprocess.run(["cp", "-a", clone, ws], check=True)
    sh = os.path.join(ws, "dev", "e2e-product.sh")
    t = open(sh).read()
    assert PATCH[0] in t, "e2e 의 판 검사 줄이 바뀌었다 — PATCH 를 맞춘다"
    open(sh, "w").write(t.replace(PATCH[0], PATCH[1], 1))
    if mutate:
        rel, old, new = mutate
        p = os.path.join(ws, rel)
        src = open(p).read()
        if old not in src:
            return None, "못찾음: %s 에 %r 없음" % (rel, old[:50])
        open(p, "w").write(src.replace(old, new, 1))
    clean_board()
    env = dict(os.environ)
    if shutil.which("ccache"):  # 같은 소스를 여러 번 빌드한다 — 있으면 쓴다(검사 내용은 그대로)
        env.update(CMAKE_CXX_COMPILER_LAUNCHER="ccache", CMAKE_C_COMPILER_LAUNCHER="ccache")
    try:
        r = subprocess.run([sys.executable, REAPER, "bash", sh], cwd=ws, env=env, capture_output=True, text=True, timeout=2400)
        rc, out = r.returncode, r.stdout + r.stderr
    except subprocess.TimeoutExpired as e:
        rc, out = 124, (e.stdout or b"").decode("utf-8", "replace") + "\ne2e: 시간 초과"
    clean_board()
    return rc, out


def e2e_lines(out):
    return [l for l in out.split("\n") if l.startswith("e2e:") or l.startswith("offline:")]


def main(argv):
    clone = os.path.abspath(argv[0])
    rest = argv[1:]
    work = os.path.abspath(rest.pop(0)) if rest and "/" in rest[0] else "/root/e2e-sab"
    only = set(rest)
    if os.path.realpath(clone) == os.path.realpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")):
        sys.exit("이 도구가 든 저장소 자체에는 돌리지 않는다 — 복제본을 준다")
    if os.geteuid() != 0 or sys.platform != "linux":
        sys.exit("리눅스 root 에서만 돈다(컨테이너)")
    os.makedirs(work, exist_ok=True)
    rc, out = run_e2e(clone, work)
    lines = e2e_lines(out)
    print("base rc=%s — %s" % (rc, " / ".join(l[:90] for l in lines[-3:])), flush=True)
    if rc != 0:
        print("\n".join(lines[-12:]))
        sys.exit("바꾸지 않은 판이 통과하지 않는다 — 깨 볼 수 없다")
    offline = not any("offline step skipped" in l for l in lines)
    caught = total = 0
    for rs, rel, old, new, expect, what in CASES:
        if only and not (only & set(rs)):
            continue
        name = "·".join(rs)
        if "O10" in rs and not offline:
            print("못봄 %-6s 이 컨테이너는 네트워크 이름공간을 못 만든다 — e2e 가 그 단계를 건너뛴다" % name, flush=True)
            continue
        total += 1
        rc, out = run_e2e(clone, work, (rel, old, new))
        if rc is None:
            print("%s %s" % (name, out), flush=True)
            continue
        hit = rc != 0 and expect in out
        caught += hit
        tail = [l for l in e2e_lines(out) if "FAILED" in l][-1:] or e2e_lines(out)[-1:]
        print("%s %-6s %-28s %s%s" % ("잡음" if hit else "놓침", name, rel, what, "" if hit else "  ← rc=%s %s" % (rc, " ".join(tail)[:200])), flush=True)
    print("%d/%d" % (caught, total))
    return 0 if caught == total else 1


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    sys.exit(main(sys.argv[1:]))
