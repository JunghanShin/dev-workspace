# 고립 C++ 함수 확인(dev/map): 지도에서 들어오는 선이 없는 함수 이름(/out/none_cpp.txt, 한 줄에 하나)을
# 모든 TU 에서 clang 으로 가리키는 자리(DECL_REF·MEMBER_REF·OVERLOADED_DECL_REF)를 찾는다. 이름만 맞추므로 오버로드는 손으로 가른다.
# docker exec dwmap python3 /src/dev/map/linux/refscan.py > /out/refscan.json
import clang.cindex as ci, glob, json, sys, os
ci.Config.set_library_file('/usr/lib/llvm-14/lib/libclang.so.1')
want = set(open('/out/none_cpp.txt').read().split())
def qn(c):
    parts = []
    while c is not None and c.kind != ci.CursorKind.TRANSLATION_UNIT:
        if c.spelling: parts.append(c.spelling)
        c = c.semantic_parent
    return "::".join(reversed(parts))
hits = {}
seen = set()
for bd in sorted(glob.glob('/out/build/*/')):
    try: db = ci.CompilationDatabase.fromDirectory(bd)
    except Exception: continue
    for cmd in db.getAllCompileCommands():
        if cmd.filename in seen or '/third_party/' in cmd.filename: continue
        seen.add(cmd.filename)
        args = [a for a in list(cmd.arguments)[1:] if a not in ('-c', cmd.filename) and not a.startswith('-o')]
        os.chdir(cmd.directory)
        tu = ci.Index.create().parse(cmd.filename, args=args)
        for c in tu.cursor.walk_preorder():
            if c.kind in (ci.CursorKind.DECL_REF_EXPR, ci.CursorKind.MEMBER_REF_EXPR, ci.CursorKind.OVERLOADED_DECL_REF) and c.referenced is not None:
                q = qn(c.referenced)
                if q in want and c.location.file and '/third_party/' not in c.location.file.name:
                    hits.setdefault(q, set()).add(f"{c.location.file.name}:{c.location.line}")
json.dump({k: sorted(v)[:5] for k, v in hits.items()}, sys.stdout, indent=1)
print("\nTU", len(seen), file=sys.stderr)
