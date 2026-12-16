"""고정한 바깥 부품을 공개 취약점 DB(OSV, https://osv.dev)와 대조한다(아키텍처 기준 U8·O12). 표준 라이브러리만.

    python3 dev/vuln_check.py          대조 — 걸린 것이 장부(docs/supply-chain.md 「취약점 장부」)의 예외에 없으면 실패
    python3 dev/vuln_check.py --list   대조할 목록만

판은 고정한 자리에서 읽는다(여기 다시 적지 않음): C++ 사본 = dev/build_product.py THIRD_PARTY, MediaMTX = install/install_mediamtx.sh
VERSION, 제품 컴파일 도구 = dev/build_product.py 의 pip install ==판. C++ 사본·MediaMTX 는 저장소 태그(OSV GIT), 도구는 PyPI 로 찾는다.
찾는 꼴이 틀리면 OSV 는 오류 없이 "없음"을 돌려준다 — 그래서 갈래마다 취약하다고 알려진 옛 판(PROBES)을 같이 물어
걸리지 않으면 실패한다(대조가 실제로 도는지 매번 확인).
나가는 것: 부품 이름·판만(공개 정보). 종료 코드 0 깨끗함, 1 장부에 없는 취약점, 2 대조 실패(망·응답)
CI: .github/workflows/supply-chain.yml(월 1회·손으로)
"""
import json
import os
import re
import sys
import urllib.request

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
OSV = "https://api.osv.dev/v1/querybatch"
LEDGER = os.path.join(ROOT, "docs", "supply-chain.md")

# 갈래마다 알려진 취약 판: 이것이 안 걸리면 대조가 망가진 것
PROBES = [
    {"name": "probe:cpp-httplib", "ecosystem": "GIT", "package": "https://github.com/yhirose/cpp-httplib", "version": "v0.18.3"},
    {"name": "probe:nuitka", "ecosystem": "PyPI", "package": "nuitka", "version": "0.6.0"},
]


def read(rel):
    return open(os.path.join(ROOT, rel), encoding="utf-8").read()


def pinned():
    """[{name, ecosystem, package, version}] — 고정한 자리에서 읽은 대조 목록"""
    sys.path.insert(0, os.path.join(ROOT, "dev"))
    import build_product  # noqa: E402 (THIRD_PARTY 한 곳에서)
    out = [{"name": t["name"], "ecosystem": "GIT", "package": t["repo"], "version": "v" + t["version"]}
           for t in build_product.THIRD_PARTY]
    m = re.search(r"^VERSION=(v[0-9.]+)", read("install/install_mediamtx.sh"), re.M)
    if not m:
        raise SystemExit("vuln-check: MediaMTX VERSION not found in install/install_mediamtx.sh")
    out.append({"name": "mediamtx", "ecosystem": "GIT", "package": "https://github.com/bluenviron/mediamtx", "version": m.group(1)})
    pip = re.search(r"pip install [^\n]*", read("dev/build_product.py"))
    for name, ver in re.findall(r"([A-Za-z0-9_.-]+)==([0-9][^\s\"']*)", pip.group(0) if pip else ""):
        out.append({"name": name, "ecosystem": "PyPI", "package": name, "version": ver})
    return out


def query(items):
    """[[취약점 id, ...] 항목마다] — OSV querybatch 한 번"""
    body = json.dumps({"queries": [{"package": {"name": i["package"], "ecosystem": i["ecosystem"]}, "version": i["version"]}
                                   for i in items]}).encode()
    req = urllib.request.Request(OSV, data=body, headers={"Content-Type": "application/json", "User-Agent": "workspace-vuln-check"})
    with urllib.request.urlopen(req, timeout=60) as r:
        res = json.load(r).get("results", [])
    if len(res) != len(items):
        raise ValueError("OSV answered %d results for %d queries" % (len(res), len(items)))
    return [sorted(v["id"] for v in (x.get("vulns") or [])) for x in res]


def accepted():
    """장부 표 「취약점 장부」 줄에 적힌 취약점 id(CVE-·GHSA-·PYSEC-) — 알고 받아들인 것"""
    text = read("docs/supply-chain.md")
    part = text.split("## 취약점 장부", 1)[1] if "## 취약점 장부" in text else ""
    part = part.split("\n## ", 1)[0]
    return set(re.findall(r"\b(?:CVE-\d{4}-\d+|GHSA-[0-9a-z]{4}-[0-9a-z]{4}-[0-9a-z]{4}|PYSEC-\d{4}-\d+)\b", part))


def main(argv):
    items = pinned()
    if "--list" in argv:
        for i in items:
            print("%-14s %-5s %s %s" % (i["name"], i["ecosystem"], i["package"], i["version"]))
        return 0
    try:
        hits = query(items + PROBES)
    except Exception as e:  # 망·응답 오류는 "깨끗함"이 아니다
        print("vuln-check: query failed: %s" % e)
        return 2
    found, probes = hits[:len(items)], hits[len(items):]
    dead = [p["name"] for p, h in zip(PROBES, probes) if not h]
    if dead:
        print("vuln-check: known-vulnerable probe not found (%s): the query form no longer works" % ", ".join(dead))
        return 2
    ok = accepted()
    bad = 0
    for i, ids in zip(items, found):
        new = [x for x in ids if x not in ok]
        state = "ok" if not ids else ("NEW " + " ".join(new)) if new else "accepted " + " ".join(ids)
        print("%-14s %-9s %s" % (i["name"], i["version"], state))
        bad += bool(new)
    if bad:
        print("vuln-check: %d component(s) with vulnerabilities not in the ledger (docs/supply-chain.md): upgrade, or record"
              " why it does not apply" % bad)
        return 1
    print("vuln-check: OK (%d components, probes hit)" % len(items))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
