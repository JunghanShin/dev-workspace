"""통로 측정기 공용(Site·Channel·주석 지우기·파일 고르기). 뜻은 channels.py 머리말."""
import collections
import os
import re

import inventory  # noqa: F401


Site = collections.namedtuple("Site", "name module path line role")  # role: give | take | decl


def _ln(text, pos):
    return text.count("\n", 0, pos) + 1


def _mln(text, m):
    """맞은 자리의 줄: 첫 잡힌 묶음(이름)의 줄. 앞 경계 [\\s;&(] 가 줄바꿈을 먹으면 m.start() 는 윗줄이다."""
    for i in range(1, (m.lastindex or 0) + 1):
        if m.start(i) >= 0:
            return _ln(text, m.start(i))
    return _ln(text, m.start())


def strip_cpp(text):
    text = re.sub(r"/\*.*?\*/", lambda m: "\n" * m.group(0).count("\n"), text, flags=re.S)
    return re.sub(r"(?<![:\"'])//[^\n]*", "", text)


def strip_py(text):
    # [ \t]* 이지 \s* 가 아니다: \s 는 줄바꿈까지 먹어 빈 줄 뒤 주석이면 줄 번호가 당겨진다
    return re.sub(r"(?m)^[ \t]*#[^\n]*", "", text)


def strip_js(text):
    text = re.sub(r"/\*.*?\*/", lambda m: "\n" * m.group(0).count("\n"), text, flags=re.S)
    return re.sub(r"(?m)(^|\s)//[^\n]*", r"\1", text)


def strip_sh(text):
    return re.sub(r"(?m)^[ \t]*#[^\n]*|[ \t]#[ \t][^\n]*", "", text)


class Channel:
    def __init__(self, key, title, meter):
        self.key, self.title, self.meter = key, title, meter
        self.sites = []
        self.unknown = collections.defaultdict(list)  # 모양 → [(path, line, snippet)]
        self.generic = collections.defaultdict(list)  # 이름 없이 '무엇이든' 나르는 자리(계약 따라) — 놓친 몫이 아님
        self.notes = []
        self.matcher = None

    def give(self, name, module, path, line):
        self.sites.append(Site(name, module, path, line, "give"))

    def take(self, name, module, path, line):
        self.sites.append(Site(name, module, path, line, "take"))

    def decl(self, name, module, path, line):
        self.sites.append(Site(name, module, path, line, "decl"))

    def miss(self, shape, path, line, snip):
        self.unknown[shape].append((path, line, snip.strip()[:90]))

    def gen(self, shape, path, line, snip):
        self.generic[shape].append((path, line, snip.strip()[:90]))

    def names(self, role):
        return {s.name for s in self.sites if s.role == role}

    def summary(self):
        give = self.names("give") | self.names("decl")
        take = self.names("take")
        if self.matcher:
            mt = {t: {g for g in give if self.matcher(t, g)} for t in take}
            matched_t = {t for t, gs in mt.items() if gs}
            matched_g = set().union(*mt.values()) if mt else set()
            pairs = collections.Counter()
            gmods = collections.defaultdict(set)
            for s in self.sites:
                if s.role in ("give", "decl"):
                    gmods[s.name].add(s.module)
            for s in self.sites:
                if s.role == "take":
                    for g in mt.get(s.name, ()):
                        for gm in gmods[g]:
                            if gm != s.module:
                                pairs[(gm, s.module)] += 1
            tests_only = {n for n in take - matched_t if all(is_test(s.path) for s in self.sites if s.name == n and s.role == "take")}
            return {"give": give, "take": take, "matched": matched_t, "give_only": give - matched_g, "take_only_test": tests_only,
                    "take_only": take - matched_t, "unknown": sum(len(v) for v in self.unknown.values()),
                    "pairs": pairs, "generic": sum(len(v) for v in self.generic.values())}
        matched = give & take
        pairs = collections.Counter()
        by_name_give = collections.defaultdict(set)
        for s in self.sites:
            if s.role in ("give", "decl"):
                by_name_give[s.name].add(s.module)
        for s in self.sites:
            if s.role == "take":
                for gm in by_name_give.get(s.name, ()):
                    if gm != s.module:
                        pairs[(gm, s.module)] += 1
        tests_only = {n for n in take - give if all(is_test(s.path) for s in self.sites if s.name == n and s.role == "take")}
        decl = self.names("decl")
        return {"give": give, "take": take, "matched": matched, "give_only": give - take, "take_only": take - give,
                "take_only_test": tests_only, "give_only_decl": (give - take) & decl,
                "unknown": sum(len(v) for v in self.unknown.values()), "pairs": pairs,
                "generic": sum(len(v) for v in self.generic.values())}


class Channels:
    def __init__(self, inv):
        self.inv = inv
        self.ch = collections.OrderedDict()

    def add(self, key, title, meter):
        c = Channel(key, title, meter)
        self.ch[key] = c
        return c

    def detach_report(self, module):
        out = ["  통로:"]
        for c in self.ch.values():
            mine_give = {s.name for s in c.sites if s.module == module and s.role in ("give", "decl")}
            mine_take = {s.name for s in c.sites if s.module == module and s.role == "take"}
            others_take = {s.name for s in c.sites if s.module != module and s.role == "take"} & mine_give
            others_give = {s.name for s in c.sites if s.module != module and s.role in ("give", "decl")}
            lost = sorted(others_take - others_give)  # 떼면 받는 쪽만 남는 이름
            if mine_give or mine_take:
                out.append(f"    {c.key:7} 이 모듈이 주는 {len(mine_give)}·받는 {len(mine_take)} — 떼면 남이 받다 끊기는 이름 {len(lost)}"
                           + (": " + ", ".join(lost[:8]) + (" …" if len(lost) > 8 else "") if lost else ""))
        return "\n".join(out)


# ---------------------------------------------------------------- 파일 고르기

def files(inv, langs, pred=None):
    for f in inv.ours(langs):
        if f.module == "map":
            continue
        if pred is None or pred(f.path):
            yield f


def is_test(path):
    b = os.path.basename(path)
    return "/test/" in path or b.startswith("test_") or "/rest/" in "/" + path



def _walk(x):
    yield x
    if isinstance(x, dict):
        for v in x.values():
            yield from _walk(v)
    elif isinstance(x, list):
        for v in x:
            yield from _walk(v)


def _func_end(t, start):
    i = t.find("{", start)
    if i < 0:
        return len(t)
    depth = 0
    for j in range(i, len(t)):
        if t[j] == "{":
            depth += 1
        elif t[j] == "}":
            depth -= 1
            if depth == 0:
                return j
    return len(t)


