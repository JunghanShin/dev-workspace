# 두 번째 방법(GCC)으로 C++ 부르기 그래프: 컴파일 명령마다 -fcallgraph-info 를 붙여 .ci(VCG) 를 남긴다.
#   docker exec <컨테이너> bash /src/dev/map/linux/gcc_cg.sh            → /out/cg/<프로젝트>/<번호>.ci
# 정적 지도(cpp_ast.py, libclang)와 앞단이 다르다 — 맥에서 python3 dev/map/ws_map.py cgcheck <출력>/cg 로 대조.
# -O0 -fno-inline: 인라인이 부른 쪽을 바꾸지 않게(소멸자·잠금·임시 값도 부르기로 남는다).
set -u
OUT=${DWMAP_CG:-/out/cg}; BUILD=${DWMAP_BUILD:-/out/build}
rm -rf "$OUT"; mkdir -p "$OUT"
python3 - "$OUT" "$BUILD" <<'PY'
import json, os, shlex, subprocess, sys
out, build = sys.argv[1:3]
bad = 0
for proj in sorted(os.listdir(build)):
    cc = os.path.join(build, proj, "compile_commands.json")
    if not os.path.isfile(cc):
        continue
    os.makedirs(os.path.join(out, proj), exist_ok=True)
    for i, c in enumerate(json.load(open(cc))):
        args = shlex.split(c["command"]) if "command" in c else list(c["arguments"])
        if "-o" in args:
            k = args.index("-o")
            del args[k:k + 2]
        args += ["-O0", "-fno-inline", "-fcallgraph-info", "-w", "-o", os.path.join(out, proj, f"{i}.o")]
        r = subprocess.run(args, cwd=c["directory"], capture_output=True, text=True)
        if r.returncode:
            bad += 1
            print("FAIL", proj, c["file"], r.stderr[-300:], flush=True)
        else:
            os.remove(os.path.join(out, proj, f"{i}.o"))
            with open(os.path.join(out, proj, f"{i}.src"), "w") as fh:
                fh.write(c["file"])
print("done, failed", bad)
PY
