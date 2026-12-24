"""기준 원칙 ↔ 검사 짝 깨 보기 — 검사가 리눅스에서 빌드해 도는 시험(C++ ctest, 게이트웨이·Manager 수용 시험, nginx 앞단)인 원칙.

맥에서 돌린다. 복제본을 컨테이너에 /w 로 걸어 두고(rw), 복제본의 제품 코드를 원칙을 어기게 한 줄 바꾼 뒤
컨테이너에서 다시 빌드해 그 원칙의 시험이 실패하는지 본다. 경우는 rule_sabotage_box.json:
[원칙, 파일, 옛 글, 새 글, 빌드 명령, 시험 명령, 무엇을 어겼나] — 명령은 컨테이너의 bash 로 돈다.

    python3 rule_sabotage_box.py setup <컨테이너>              빌드 폴더(/b/…)·시험 계정을 만든다(한 번)
    python3 rule_sabotage_box.py <복제본> <컨테이너> [원칙 …]

컨테이너: ubuntu 22.04 에 g++ cmake make python3 git nginx curl iproute2 openssl util-linux.
  docker run -d --name <이름> -v <복제본>:/w ubuntu:22.04 sleep infinity   (B3 의 setarch -R 은 --privileged 여야 된다)
바꾼 파일은 끝나면 되돌린다. 이 도구가 든 저장소 자체는 받지 않는다(복제본만).
"""
import json
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
CASES = json.load(open(os.path.join(HERE, "rule_sabotage_box.json"), encoding="utf-8"))
TSAN = "-fsanitize=thread -g -O1"
SETUP = [  # (빌드 폴더, 소스, cmake 인자)
    ("/b/gateway", "/w/gateway", "-DCMAKE_BUILD_TYPE=Release"),
    ("/b/manager", "/w/manager", "-DCMAKE_BUILD_TYPE=Release"),
    ("/b/lw", "/w/workers/_template/lib/libworker", ""),
    ("/b/tpl", "/w/workers/_template", "-DWORKER_WORKSPACE=ON"),
    ("/b/tpl-off", "/w/workers/_template", "-DWORKER_WORKSPACE=OFF"),  # A8: 연동을 끈 빌드
    ("/b/m-fault", "/w/managers/fault", ""),
    ("/b/m-mission", "/w/managers/mission", ""),
    ("/b/m-record", "/w/managers/record", ""),
    ("/b/lw-tsan", "/w/workers/_template/lib/libworker",
     '-DCMAKE_BUILD_TYPE=Debug -DCMAKE_CXX_FLAGS="%s" -DCMAKE_C_FLAGS="%s" -DCMAKE_EXE_LINKER_FLAGS="%s" -DCMAKE_SHARED_LINKER_FLAGS="%s"' % ((TSAN,) * 4)),
]
SLOW = {"Q1": 3000}  # 재현 빌드 대조는 플랫폼 전체를 두 번 빌드한다


def rules():
    return sorted({c[0] for c in CASES})


def sh(box, cmd, timeout=900):
    try:
        r = subprocess.run(["docker", "exec", box, "bash", "-c", cmd], capture_output=True, text=True, timeout=timeout)
        return r.returncode, (r.stdout + r.stderr)[-600:]
    except subprocess.TimeoutExpired:
        return 124, "시간 초과"


def setup(box):
    sh(box, "id tester >/dev/null 2>&1 || useradd -m tester")  # nginx 앞단 시험은 root 가 아니어야 돈다
    for b, s, args in SETUP:
        rc, out = sh(box, "set -o pipefail; cmake -S %s -B %s %s 2>&1 | tail -3 && cmake --build %s -j8 2>&1 | tail -3" % (s, b, args, b), 2400)
        print("%s %s%s" % ("됨  " if rc == 0 else "안됨", b, "" if rc == 0 else "  ← " + out[-300:].replace("\n", " ")), flush=True)


def run(box, build, test, timeout):
    rc, out = sh(box, "set -o pipefail; cd /w && " + build + " 2>&1 | tail -12", timeout)
    if rc != 0:
        return "build", out
    rc, out = sh(box, "set -o pipefail; (" + test + "\n) 2>&1 | tail -8", timeout)
    return ("fail" if rc != 0 else "pass"), out


def main(clone, box, only):
    clone = os.path.abspath(clone)
    if os.path.realpath(clone) == os.path.realpath(os.path.join(HERE, "..", "..")):
        sys.exit("이 도구가 든 저장소 자체에는 돌리지 않는다 — 복제본을 준다")
    caught = total = 0
    for rule, rel, old, new, build, test, what in CASES:
        if only and rule not in only:
            continue
        path = os.path.join(clone, rel)
        if not os.path.exists(path):
            print("못찾음 %-4s 파일 없음 %s" % (rule, rel))
            continue
        src = open(path).read()
        if old not in src:
            print("못찾음 %-4s %s — %r" % (rule, rel, old[:60]))
            continue
        tmo = SLOW.get(rule, 900)
        st0, out0 = run(box, build, test, tmo)
        if st0 != "pass":
            print("건너뜀 %-4s 원본이 통과하지 않음(%s): %s" % (rule, st0, out0[-200:].replace("\n", " ")), flush=True)
            continue
        total += 1
        time.sleep(1.1)
        open(path, "w").write(src.replace(old, new, 1))
        subprocess.run(["docker", "exec", box, "touch", "/w/" + rel], check=True)  # 컨테이너 시계로 새 시각(맥과 시계가 어긋나도 다시 빌드되게)
        try:
            st, out = run(box, build, test, tmo)
        finally:
            time.sleep(1.1)
            open(path, "w").write(src)
            subprocess.run(["docker", "exec", box, "touch", "/w/" + rel], check=True)
        caught += st == "fail"
        print("%s %-4s %-52s %s%s" % ({"fail": "잡음", "pass": "놓침", "build": "빌드깨짐"}[st], rule, rel, what,
                                    "" if st == "fail" else "  ← " + out[-200:].replace("\n", " ")), flush=True)
    print("%d/%d" % (caught, total))
    return 0 if caught == total else 1


if __name__ == "__main__":
    a = sys.argv[1:]
    if len(a) == 2 and a[0] == "setup":
        setup(a[1])
    elif len(a) >= 2:
        sys.exit(main(a[0], a[1], set(a[2:])))
    else:
        sys.exit(__doc__)
