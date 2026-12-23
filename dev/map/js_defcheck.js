// 두 번째 방법 대조(JS): 부르는 자리마다 TypeScript 형 검사기의 기호 풀기(정의로 가기) ↔ 정적 지도(js_ast.js, acorn).
//   리눅스(node + typescript): node /src/dev/map/js_defcheck.js /src /out/js_files.txt > /out/jsdef.json
//   맥: python3 dev/map/ws_map.py jsdef <그 JSON> [-v]
// js_ast.js 의 규칙과 독립된 분석기다. 부르기·new 마다 부른 식의 기호를 풀어(별칭은 끝까지) 선언 자리를 적는다.
//   저장소 안 함수 선언 → [파일, 몸 시작 줄, 열]   (맥에서 그 자리를 품은 가장 작은 노드로 맞춘다)
//   lib.*.d.ts(내장·DOM)   → "ext"
//   못 풂                   → 빈 목록
"use strict";
const fs = require("fs");
const path = require("path");
const ts = require("typescript");

const ROOT = path.resolve(process.argv[2]);
const FILES = fs.readFileSync(process.argv[3], "utf8").split("\n").filter(Boolean);
const program = ts.createProgram(FILES.map((f) => path.join(ROOT, f)), {
  allowJs: true, checkJs: false, noEmit: true, target: ts.ScriptTarget.ES2021, module: ts.ModuleKind.ESNext,
  moduleResolution: ts.ModuleResolutionKind.NodeJs, lib: ["lib.es2021.d.ts", "lib.dom.d.ts", "lib.dom.iterable.d.ts"],
});
const checker = program.getTypeChecker();
// 내장 형(lib)을 못 읽으면 Set·Map·DOM 이 전부 '모름'이 되어 대조 범위가 조용히 준다 — 멈춘다
if (!program.getSourceFiles().some((f) => /lib\.dom\.d\.ts$/.test(f.fileName)) ||
    program.getOptionsDiagnostics().length || program.getGlobalDiagnostics().length) {
  console.error("lib 를 못 읽음:", program.getOptionsDiagnostics().concat(program.getGlobalDiagnostics()).map((d) => ts.flattenDiagnosticMessageText(d.messageText, " ")).slice(0, 3));
  process.exit(1);
}
const isFn = (n) => n && (ts.isFunctionDeclaration(n) || ts.isFunctionExpression(n) || ts.isArrowFunction(n) || ts.isMethodDeclaration(n) ||
  ts.isGetAccessorDeclaration(n) || ts.isSetAccessorDeclaration(n) || ts.isConstructorDeclaration(n));

function fnOf(decl) {
  // 선언 → 함수 몸을 가진 마디(변수·속성이면 그 초기값)
  if (isFn(decl)) return decl;
  if ((ts.isVariableDeclaration(decl) || ts.isPropertyAssignment(decl) || ts.isPropertyDeclaration(decl)) && isFn(decl.initializer)) return decl.initializer;
  if (ts.isBinaryExpression(decl) && isFn(decl.right)) return decl.right;                 // a.b = function …
  if (ts.isBinaryExpression(decl.parent || {}) && isFn(decl.parent.right)) return decl.parent.right;
  if (ts.isClassDeclaration(decl) || ts.isClassExpression(decl)) return decl.members.find((m) => ts.isConstructorDeclaration(m)) || null;
  return null;
}

const rows = [];
let sites = 0;
for (const rel of FILES) {
  const sf = program.getSourceFile(path.join(ROOT, rel));
  if (!sf) { rows.push([rel, 0, 0, "!nofile", []]); continue; }
  (function walk(n) {
    if (ts.isCallExpression(n) || ts.isNewExpression(n)) {
      sites++;
      const callee = n.expression;
      const nameNode = ts.isPropertyAccessExpression(callee) ? callee.name : callee;
      const pos = sf.getLineAndCharacterOfPosition(n.getStart(sf));
      const got = [];
      let sym = null;
      try { sym = checker.getSymbolAtLocation(nameNode); } catch (e) { got.push(["!error", 0, 0]); }
      if (sym && (sym.flags & ts.SymbolFlags.Alias)) { try { sym = checker.getAliasedSymbol(sym); } catch (e) { /* 풀지 못한 별칭은 그대로 */ } }
      for (const d of (sym && sym.declarations) || []) {
        const dsf = d.getSourceFile();
        const drel = path.relative(ROOT, dsf.fileName);
        if (drel.startsWith("..") || dsf.isDeclarationFile) { got.push(["ext", 0, 0]); continue; }
        if (ts.isParameter(d)) { got.push(["param", 0, 0]); continue; }
        const f = fnOf(d);
        if (!f || !f.body) { got.push(["value", 0, 0]); continue; }   // 함수가 아닌 값(객체·부르기 결과)을 담은 이름
        const p = dsf.getLineAndCharacterOfPosition(f.body.getStart(dsf));
        got.push([drel, p.line + 1, p.character + 1]);
      }
      rows.push([rel, pos.line + 1, pos.character + 1, nameNode.getText(sf).slice(0, 60), got]);
    }
    ts.forEachChild(n, walk);
  })(sf);
}
process.stdout.write(JSON.stringify({ files: FILES, sites, rows }));
