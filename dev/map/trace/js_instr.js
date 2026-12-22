// 화면 JS 실행 기록용 계측(dev/map) — 리눅스 컨테이너(node + acorn)에서, 저장소의 사본에만 쓴다.
//   node dev/map/trace/js_instr.js <사본 뿌리> <파일 목록>
// 함수 몸 맨 앞(같은 줄, 줄 번호를 안 바꿈)에 __dwT("<경로>:<줄>:<열>") 를 넣는다. 화살표 식 몸은 (__dwT(…), 식).
// 열(함수 시작, 1부터)이 있어야 한 줄에서 시작하는 함수 둘(box.set = (rs) => …flatMap(([k, v]) => …))을 가른다.
// ui/web/dwmap-trace.js 를 만들고 shell.html 머리에 붙인다: __dwT 는 Error().stack 의 부른 자리(주소:줄)를 모아
// window.__dwRec(부른 주소:줄|불린 경로:줄) 와 window.__dwRan(불린 경로:줄) 에 담는다. 주소 → 저장소 경로는
// 불린 함수가 자기 경로를 알려 줄 때 배운다(부른 함수도 계측되어 먼저 불렸으므로 대개 배워 둠).
"use strict";
const fs = require("fs");
const path = require("path");
const acorn = require("acorn");

const ROOT = process.argv[2];
const FILES = fs.readFileSync(process.argv[3], "utf8").split("\n").filter(Boolean);
const isFn = (n) => n && (n.type === "FunctionDeclaration" || n.type === "FunctionExpression" || n.type === "ArrowFunctionExpression");

function kids(n, f) {
  for (const k of Object.keys(n)) {
    const v = n[k];
    if (Array.isArray(v)) { for (const x of v) if (x && typeof x.type === "string") f(x); }
    else if (v && typeof v.type === "string" && k !== "loc") f(v);
  }
}

let total = 0;
const shift = {};
for (const file of FILES) {
  const full = path.join(ROOT, file);
  const src = fs.readFileSync(full, "utf8");
  let tree;
  try { tree = acorn.parse(src, { ecmaVersion: 2022, sourceType: "module", locations: true }); }
  catch (e) { tree = acorn.parse(src, { ecmaVersion: 2022, sourceType: "script", locations: true }); }
  const ins = [];  // [위치, 글]
  (function walk(n) {
    if (isFn(n)) {
      const tag = `__dwT(${JSON.stringify(file + ":" + n.loc.start.line + ":" + (n.loc.start.column + 1))})`;
      if (n.body.type === "BlockStatement") ins.push([n.body.start + 1, tag + ";"]);
      else { ins.push([n.body.start, "(" + tag + ", "]); ins.push([n.body.end, ")"]); }
      total++;
    }
    kids(n, walk);
  })(tree);
  // 넣은 글이 같은 줄 뒤쪽 열을 민다: 실행 기록의 열을 원본 열로 되돌릴 보정표(줄 → [[원본 열, 넣은 길이]…])
  for (const [pos, text] of ins) {
    const lc = acorn.getLineInfo(src, pos);
    (shift[file + ":" + lc.line] = shift[file + ":" + lc.line] || []).push([lc.column + 1, text.length]);
  }
  ins.sort((a, b) => b[0] - a[0]);
  let out = src;
  for (const [pos, text] of ins) out = out.slice(0, pos) + text + out.slice(pos);
  fs.writeFileSync(full, out);
}

const prelude = `// dev/map 화면 실행 기록(js_instr.js 가 만듦)
(function () {
  const rec = new Set(), ran = new Set(), url2file = {};
  const frameRe = /(?:\\(|at |@)(https?:\\/\\/[^/]+)?(\\/[^\\s()]*?):(\\d+):(\\d+)\\)?\\s*$/;
  const frame = (line) => { const m = frameRe.exec(line || ""); return m ? [m[2], +m[3], +m[4]] : null; };
  globalThis.__dwRec = rec; globalThis.__dwRan = ran; globalThis.__dwUrl = url2file;
  globalThis.__dwT = function (me) {
    ran.add(me);
    const st = (new Error().stack || "").split("\\n").filter((l) => /:\\d+:\\d+/.test(l));
    const self = frame(st[1]);
    if (self) url2file[self[0]] = me.split(":")[0];
    const up = frame(st[2]);
    rec.add((up ? (url2file[up[0]] || "url:" + up[0]) + ":" + up[1] + ":" + up[2] : "-") + "|" + me);
  };
})();
`;
fs.writeFileSync(path.join(ROOT, "ui/web/dwmap-trace.js"), prelude);
const shell = path.join(ROOT, "ui/web/shell.html");
const html = fs.readFileSync(shell, "utf8");
if (!html.includes("dwmap-trace.js")) fs.writeFileSync(shell, html.replace(/<head>/i, '<head><script src="/dwmap-trace.js"></script>'));
fs.writeFileSync(path.join(ROOT, "dwmap-shift.json"), JSON.stringify(shift));
console.log(`instrumented ${FILES.length} files, ${total} functions`);
