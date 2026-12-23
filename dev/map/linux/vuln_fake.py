"""함수 실행 기록(dev/map) 11차 — dev/vuln_check.py 를 망 없이 끝까지(장부 대조 accepted 까지) 지난다.
OSV 에 묻지 않는다: urllib.request.urlopen 을 가짜로 바꿔, 갈래 탐침(PROBES)은 걸리고 고정 부품 하나는 장부에 적힌 id,
하나는 장부에 없는 id 로 답한다(→ 종료 1). 나머지는 깨끗함. 저장소 코드는 그대로.
  python3 /src/dev/map/linux/vuln_fake.py <저장소 루트>"""
import io
import json
import re
import sys
import urllib.request

root = sys.argv[1] if len(sys.argv) > 1 else "/src"
sys.path.insert(0, root + "/dev")
import vuln_check  # noqa: E402

text = open(root + "/docs/supply-chain.md", encoding="utf-8").read()
known = re.findall(r"\b(?:CVE-\d{4}-\d+|GHSA-[0-9a-z]{4}-[0-9a-z]{4}-[0-9a-z]{4}|PYSEC-\d{4}-\d+)\b",
                   text.split("## 취약점 장부", 1)[1] if "## 취약점 장부" in text else "")


def fake_urlopen(req, timeout=None):
    n = len(json.loads(req.data)["queries"])
    res = [{} for _ in range(n)]
    res[0] = {"vulns": [{"id": known[0] if known else "CVE-2000-0001"}]}  # 장부에 적힌 것(받아들임)
    if n > 3:
        res[1] = {"vulns": [{"id": "CVE-2099-99999"}]}  # 장부에 없음 → NEW
    for k in range(n - len(vuln_check.PROBES), n):
        res[k] = {"vulns": [{"id": "GHSA-xxxx-yyyy-zzzz"}]}  # 탐침은 걸림

    class R(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False
    return R(json.dumps({"results": res}).encode())


urllib.request.urlopen = fake_urlopen
print("vuln_check rc:", vuln_check.main([]))
