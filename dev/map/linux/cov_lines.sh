# 컨테이너 안: /out/cov 아래 .gcda(줄 기록 빌드·cov_run.sh 시험·cov_probe.py 판이 쌓은 것) → /out/cov/lines.json
# gcov → 돈 줄. 소스 경로는 /src/… 이므로 저장소 기준으로 바꾼다
python3 - <<'EOF'
import glob, gzip, json, os, subprocess, collections
lines = collections.defaultdict(set)
for gcda in glob.glob("/out/cov/**/*.gcda", recursive=True):
    d = os.path.dirname(gcda)
    r = subprocess.run(["gcov", "--json-format", "--stdout", gcda], cwd=d, capture_output=True, text=True)
    for doc in r.stdout.splitlines():
        try:
            j = json.loads(doc)
        except ValueError:
            continue
        for f in j.get("files", []):
            p = f["file"]
            if not p.startswith("/src/"):
                continue
            for ln in f["lines"]:
                if ln["count"] > 0:
                    lines[p[5:]].add(ln["line_number"])
json.dump({k: sorted(v) for k, v in sorted(lines.items())}, open("/out/cov/lines.json", "w"))
print("files", len(lines), "lines", sum(len(v) for v in lines.values()))
EOF
