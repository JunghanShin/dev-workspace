// JS 함수 연결도(dev/map) — acorn AST. 리눅스 컨테이너(node 12 + node-acorn)에서:
//   node dev/map/js_ast.js <저장소 뿌리> <파일 목록 파일> > js_graph.json
// 노드: "경로::qual" — 함수 선언·함수 값 변수(name)·객체 속성(X.key)·클래스 메서드(C.m)·안쪽 함수(f.<locals>.g)·
//       이름 없는 함수(λ@줄), 파일 맨 위 코드는 <module>.
// 선(how): name(같은 파일·감싼 함수의 이름) · import(다른 파일 export) · ns(import * as m 의 m.f) · obj(맨 위 객체 속성) ·
//          this(클래스 메서드) · ctx(shell.js 가 패널에 넘기는 ctx 객체의 속성) · dynamic(동적 import 후보 파일의 export) ·
//          iife · ref(함수를 값으로 넘김 — 콜백 등록) · defines(품은 함수 → 안쪽 함수)
// 매개변수로 받은 콜백(callback): act(label, fn) 안 fn() → 부르는 자리들이 그 칸에 넘긴 함수
// 매개변수로 받은 화면 도구(ctx.ui·h 를 도우미에 넘김) — 부르는 자리가 모두 같은 도구를 넘길 때만
// 만들기 함수가 돌려준 값의 메서드(factory): const r = readout(); r.set() · els.x = makeCard(); els.x.show() → readout.<locals>.r.set
// 못 이은 자리(shape): param_call(매개변수로 받은 함수) · member_unknown · builtin_like(흔한 DOM·배열·문자열 메서드 이름) ·
//          name_unknown · dynamic_import(후보 파일 못 정함) · value_call
"use strict";
const fs = require("fs");
const path = require("path");

const ROOT = process.argv[2];
const FILES = fs.readFileSync(process.argv[3], "utf8").split("\n").filter(Boolean);
const WEB_ROOT = "ui/web";  // "/kit.js" 처럼 / 로 시작하는 import 는 게이트웨이가 내주는 ui/web 기준

const { GLOBALS, BUILTIN_METHODS, parse, kids, isFn, memberText, collectParams } = require(path.join(__dirname, "js_ast_base.js"));
const CTX_PARAM = "ctx";

function resolveImport(from, spec) {
  if (!spec || !(spec.startsWith("/") || spec.startsWith("."))) return null;
  const p = spec.startsWith("/") ? path.posix.join(WEB_ROOT, spec) : path.posix.join(path.posix.dirname(from), spec);
  return path.posix.normalize(p);
}

const nodes = [], edges = [], misses = [];
let ext = 0;
const files = {};  // path → {top: name→binding, exports: name→id, dyn: [patterns], fnOf: Map(ast→id)}
const seenIds = new Set();

function addNode(file, qual, n, kind) {
  let id = file + "::" + qual;
  if (seenIds.has(id)) id = id + "@" + n.loc.start.line;
  seenIds.add(id);
  nodes.push({ id, file, qual, line: n.loc.start.line, end: n.loc.end.line, col: n.loc.start.column + 1, end_col: n.loc.end.column + 1, kind });
  return id;
}

// ---- 1차: 정의와 이름표
for (const file of FILES) {
  let tree;
  try { tree = parse(fs.readFileSync(path.join(ROOT, file), "utf8")); }
  catch (e) { misses.push({ file, line: 0, shape: "parse_error", what: String(e.message).slice(0, 80), owner: "" }); continue; }
  const F = { file, tree, top: {}, exports: {}, dyn: [], fnOf: new Map(), scopes: new Map(), mod: null };
  files[file] = F;
  F.mod = addNode(file, "<module>", tree, "module");

  function nameFor(fn, parentKey, parentNode) {
    if (fn.id && fn.id.name) return fn.id.name;
    return null;
  }

  function visit(n, owner, ownerQual, scope, ctxName) {
    // scope: 이 함수(또는 모듈) 안의 이름 → binding
    if (isFn(n) && !F.fnOf.has(n)) {
      const nm = n._name || (n.id && n.id.name) || ("λ@" + n.loc.start.line);
      const qual = ownerQual === "" ? nm : (n._member ? ownerQual + "." + nm : ownerQual + ".<locals>." + nm);
      const id = addNode(file, n._qual || qual, n, "function");
      F.fnOf.set(n, id);
      edges.push({ src: owner, dst: id, how: "defines" });
      const inner = { parent: scope, names: {}, params: new Set(), fnId: id, fnAst: n };
      F.scopes.set(n, inner);
      for (const p of n.params) collectParams(p, inner.params);
      if (n.id && n.type === "FunctionExpression") inner.names[n.id.name] = { kind: "fn", id };
      hoist(n.body, inner, id, n._qual || qual);
      visit(n.body, id, n._qual || qual, inner);
      return;
    }
    if (n.type === "ClassDeclaration" || n.type === "ClassExpression") {
      const cname = (n.id && n.id.name) || n._name || ("class@" + n.loc.start.line);
      const cq = ownerQual === "" ? cname : ownerQual + ".<locals>." + cname;
      for (const m of n.body.body) {
        if ((m.type === "MethodDefinition" || m.type === "PropertyDefinition") && isFn(m.value)) {
          const key = m.key.name || (m.key.value !== undefined ? String(m.key.value) : "?");
          m.value._name = key; m.value._qual = cq + "." + key; m.value._class = cq;
        }
      }
      kids(n, (c) => visit(c, owner, ownerQual, scope));
      return;
    }
    if (n.type === "ObjectExpression") {
      const base = n._name ? (ownerQual === "" ? n._name : ownerQual + ".<locals>." + n._name) : null;
      for (const p of n.properties) {
        if (p.type !== "Property") continue;
        const key = p.key.name || (p.key.value !== undefined ? String(p.key.value) : null);
        if (key && isFn(p.value) && !p.value._name) {
          p.value._name = key;
          // 이름 없는 객체 글자의 메서드: f.<locals>.{}.key — 돌려주거나 넘기는 객체(부르는 쪽은 형 모르는 값의 x.key())
          p.value._qual = base ? base + "." + key : (ownerQual === "" ? "{}." + key : ownerQual + ".<locals>.{}." + key);
        }
        if (key && p.value.type === "ObjectExpression" && base) p.value._name = (n._name + "." + key);
      }
      kids(n, (c) => visit(c, owner, ownerQual, scope));
      return;
    }
    if (n.type === "BlockStatement" && scope) hoist(n, scope, owner, ownerQual);  // if·try·for 안 블록의 선언(근사: 품은 함수 범위로)
    if (n.type === "VariableDeclarator" && n.init && n.id.type === "Identifier") {
      if (isFn(n.init) || n.init.type === "ObjectExpression" || n.init.type === "ClassExpression") n.init._name = n.id.name;
    }
    if (n.type === "AssignmentExpression" && n.right && isFn(n.right) && !n.right._name) {
      const l = n.left;
      if (l.type === "MemberExpression" && !l.computed && l.property.name) n.right._name = memberText(l);
      else if (l.type === "Identifier") n.right._name = l.name;
    }
    if (n.type === "ImportExpression") {
      const s = n.source;
      if (s.type === "Literal") F.dyn.push(resolveImport(file, s.value));
      else if (s.type === "TemplateLiteral") F.dyn.push({ pat: s.quasis.map((q) => q.value.cooked) });
      else misses.push({ file, line: n.loc.start.line, shape: "dynamic_import", what: "import(값)", owner });
    }
    kids(n, (c) => visit(c, owner, ownerQual, scope));
  }

  function hoist(body, scope, owner, ownerQual) {
    // 함수·모듈 몸의 맨 위 선언을 먼저 이름표에(호이스팅)
    const stmts = body.type === "Program" || body.type === "BlockStatement" ? body.body : [];
    for (const st of stmts) {
      let s = st;
      if ((s.type === "ExportNamedDeclaration" || s.type === "ExportDefaultDeclaration") && s.declaration) s = s.declaration;
      if (s.type === "FunctionDeclaration" && s.id) scope.names[s.id.name] = { kind: "fnast", ast: s };
      if (s.type === "ClassDeclaration" && s.id) scope.names[s.id.name] = { kind: "class", name: s.id.name, ast: s };
      if (s.type === "VariableDeclaration") {
        for (const d of s.declarations) {
          if (d.id.type === "ObjectPattern" && d.init && d.init.type === "Identifier" && d.init.name === CTX_PARAM) {
            for (const q of d.id.properties) {  // const { h, ui } = ctx — ctx 속성의 별칭
              if (q.type === "Property" && q.key.name && q.value.type === "Identifier") scope.names[q.value.name] = { kind: "ctxprop", key: q.key.name };
            }
            continue;
          }
          if (d.id.type !== "Identifier") { collectParams(d.id, scope.params); continue; }
          if (d.init && d.init.type === "MemberExpression" && memberText(d.init).split(".")[0] === CTX_PARAM &&
              memberText(d.init).split(".").length === 2) { scope.names[d.id.name] = { kind: "ctxprop", key: d.init.property.name }; continue; }
          if (d.init && isFn(d.init)) scope.names[d.id.name] = { kind: "fnast", ast: d.init };
          else if (d.init && d.init.type === "ObjectExpression") scope.names[d.id.name] = { kind: "obj", ast: d.init };
          else if (d.init && d.init.type === "ClassExpression") scope.names[d.id.name] = { kind: "class", ast: d.init };
          else scope.names[d.id.name] = { kind: "var", init: d.init };
        }
      }
    }
  }

  const topScope = { parent: null, names: {}, params: new Set() };
  F.scopes.set(tree, topScope);
  for (const st of tree.body) {
    if (st.type === "ImportDeclaration") {
      const target = resolveImport(file, st.source.value);
      for (const sp of st.specifiers) {
        if (sp.type === "ImportNamespaceSpecifier") topScope.names[sp.local.name] = { kind: "ns", file: target };
        else if (sp.type === "ImportDefaultSpecifier") topScope.names[sp.local.name] = { kind: "import", file: target, name: "default" };
        else topScope.names[sp.local.name] = { kind: "import", file: target, name: sp.imported.name };
      }
    }
  }
  hoist(tree, topScope, F.mod, "");
  for (const st of tree.body) {  // export default { mount() {…} } → default.mount
    if (st.type === "ExportDefaultDeclaration" && st.declaration.type === "ObjectExpression") st.declaration._name = "default";
  }
  kids(tree, (c) => visit(c, F.mod, "", topScope));
  // export 표
  for (const st of tree.body) {
    if (st.type === "ExportNamedDeclaration") {
      if (st.declaration) {
        const d = st.declaration;
        if (d.type === "FunctionDeclaration") F.exports[d.id.name] = { ast: d };
        if (d.type === "VariableDeclaration") for (const x of d.declarations) if (x.id.type === "Identifier") F.exports[x.id.name] = { name: x.id.name };
        if (d.type === "ClassDeclaration") F.exports[d.id.name] = { name: d.id.name };
      }
      for (const sp of st.specifiers || []) F.exports[sp.exported.name] = { name: sp.local.name };
    }
    if (st.type === "ExportDefaultDeclaration") {
      const d = st.declaration;
      F.exports["default"] = isFn(d) ? { ast: d } : d.type === "ObjectExpression" ? { obj: d } : { name: d.name };
    }
  }
}

// ---- 이름 풀기
function lookup(F, scope, name) {
  for (let s = scope; s; s = s.parent) {
    if (Object.prototype.hasOwnProperty.call(s.names, name)) return s.names[name];
    if (s.params.has(name)) return paramAsCtx(s, name) || { kind: "param", scope: s, name };
  }
  return null;
}

// 매개변수로 받은 화면 도구: 부르는 자리가 모두 같은 ctx 도구(ctx.ui · const { h } = ctx)를 그 칸에 넘기면 그 도구로 본다
const paramCtx = new Map();  // 함수 id → [칸마다 ctx 키 | false(엇갈림)]
const paramFns = new Map();  // 함수 id → [칸마다 넘겨받은 함수 id 집합] — 매개변수로 받은 콜백 fn() 의 대상
// 칸마다 넘긴 값 {F, scope, a} 를 모아 두고 물을 때 푼다: 함수 글자·이름·ctx 도구, 받은 매개변수를 또 넘기면 그쪽으로(전달)
function paramCallees(b, depth) {
  if (!b || !b.scope || !b.scope.fnId || !paramFns.has(b.scope.fnId) || (depth || 0) > 6) return [];
  const i = b.scope.fnAst.params.findIndex((p) => (p.type === "Identifier" ? p : p.type === "AssignmentPattern" ? p.left : {}).name === b.name);
  const out = new Set();
  for (const { F, scope, a } of (i >= 0 && paramFns.get(b.scope.fnId)[i]) || []) {
    if (isFn(a)) { const t = F.fnOf.get(a); if (t) out.add(t); continue; }
    if (a.type === "Identifier") {
      const b2 = lookup(F, scope, a.name);
      if (b2 && b2.kind === "param") for (const t of paramCallees(b2, (depth || 0) + 1)) out.add(t);
      else { const t = bindingTarget(F, b2); if (t) out.add(t); }
    } else if (a.type === "MemberExpression" && !a.computed && a.object.type === "Identifier" && a.object.name === CTX_PARAM) {
      const cp = ctxProps[a.property.name];
      if (cp && cp.id) out.add(cp.id);
    } else if (typeof fnsOfValue === "function") {  // ((orig) => …)(p.set) 의 p.set · 부르기가 돌려준 함수
      for (const t of fnsOfValue(F, scope, a, (depth || 0) + 1)) out.add(t);
    }
  }
  return [...out];
}
function paramAsCtx(s, name) {
  if (!s.fnId || !paramCtx.has(s.fnId)) return null;
  const i = s.fnAst.params.findIndex((p) => p.type === "Identifier" && p.name === name);
  const key = i >= 0 ? paramCtx.get(s.fnId)[i] : null;
  return key ? { kind: "ctxprop", key } : null;
}

function bindingTarget(F, b) {
  // binding → 노드 id 목록(함수) 또는 null
  if (!b) return null;
  if (b.kind === "fnast") return F.fnOf.get(b.ast) || null;
  if (b.kind === "fn") return b.id;
  if (b.kind === "import") return exportTarget(b.file, b.name);
  if (b.kind === "ctxprop" && ctxProps[b.key] && ctxProps[b.key].id) return ctxProps[b.key].id;
  return null;
}

function exportTarget(file, name, depth) {
  const T = files[file];
  if (!T || (depth || 0) > 5) return null;
  let e = T.exports[name];
  if (!e && T.exports["default"]) {  // export default { mount, update } — 패널·탭이 내는 모양
    const d = T.exports["default"];
    const ob = d.obj ? { kind: "obj", ast: d.obj } : d.name ? T.scopes.get(T.tree).names[d.name] : null;
    return objProp(T, ob, name);
  }
  if (!e) return null;
  if (e.ast) return T.fnOf.get(e.ast) || null;
  const b = T.scopes.get(T.tree).names[e.name];
  return b ? bindingTarget(T, b) : null;
}

function objProp(F, b, prop) {
  if (!b || b.kind !== "obj") return null;
  for (const p of b.ast.properties) {
    if (p.type !== "Property") continue;
    const key = p.key.name || (p.key.value !== undefined ? String(p.key.value) : null);
    if (key !== prop) continue;
    if (isFn(p.value)) return F.fnOf.get(p.value) || null;
    if (p.value.type === "Identifier") return bindingTarget(F, lookup(F, F.scopes.get(F.tree), p.value.name));
  }
  return null;
}

// shell.js 가 패널에 넘기는 ctx 의 속성 → 함수(또는 ui 같은 이름공간)
const ctxProps = {};
(function findCtx() {
  const F = files["ui/web/shell.js"];
  if (!F) return;
  (function walk(n, scope) {
    if (F.scopes.has(n)) scope = F.scopes.get(n);
    if (n.type === "VariableDeclarator" && n.id.type === "Identifier" && n.id.name === CTX_PARAM && n.init && n.init.type === "ObjectExpression") {
      for (const p of n.init.properties) {
        if (p.type !== "Property") continue;
        const key = p.key.name;
        if (isFn(p.value)) ctxProps[key] = { id: F.fnOf.get(p.value) };
        else if (p.value.type === "Identifier") {
          const b = lookup(F, scope, p.value.name);
          ctxProps[key] = b && b.kind === "ns" ? { ns: b.file } : { id: bindingTarget(F, b) };
        }
      }
    }
    if (n.type === "AssignmentExpression" && n.left.type === "MemberExpression" && n.left.object.name === CTX_PARAM && isFn(n.right)) {
      ctxProps[n.left.property.name] = { id: F.fnOf.get(n.right) };
    }
    kids(n, (c) => walk(c, scope));
  })(F.tree, F.scopes.get(F.tree));
})();

// 패널이 탭에 넘기는 덧씌운 ctx: const tctx = { ...ctx, ui: tabUi(ui) } 를 동적 import 한 탭의 mount 에 넘기고,
// tabUi 가 Object.assign({}, ui, { panelHead() {…} }) 를 돌려주면 그 탭 파일의 ctx.ui.panelHead()·ui.panelHead() 는 덧씌운 쪽
const ctxOverride = {};  // 탭 파일 → { ctx 키 → { 메서드 → 노드 id } }
function findSubCtx() {
  for (const F of Object.values(files)) {
    const fnRet = {};
    (function walk(n) {
      if (n.type === "FunctionDeclaration" && n.id) {
        const meth = {};
        (function w2(m) {
          if (m !== n && isFn(m)) return;  // 안쪽 함수의 return 은 이 함수의 값이 아님
          if (m.type === "ReturnStatement" && m.argument) {
            const o = m.argument, objs = [];
            if (o.type === "CallExpression" && o.callee.type === "MemberExpression" && memberText(o.callee) === "Object.assign") {
              for (const a of o.arguments) if (a.type === "ObjectExpression") objs.push(a);
            } else if (o.type === "ObjectExpression") objs.push(o);
            for (const ob of objs) {
              for (const p of ob.properties) {
                if (p.type === "Property" && p.key && p.key.name && isFn(p.value) && F.fnOf.get(p.value)) meth[p.key.name] = F.fnOf.get(p.value);
              }
            }
          }
          kids(m, w2);
        })(n);
        if (Object.keys(meth).length) fnRet[n.id.name] = meth;
      }
      kids(n, walk);
    })(F.tree);
    if (!Object.keys(fnRet).length) continue;
    (function walk(n) {
      if (n.type === "ObjectExpression" &&
          n.properties.some((p) => p.type === "SpreadElement" && p.argument.type === "Identifier" && p.argument.name === CTX_PARAM)) {
        for (const p of n.properties) {
          if (p.type === "Property" && p.key && p.key.name && p.value.type === "CallExpression" &&
              p.value.callee.type === "Identifier" && fnRet[p.value.callee.name]) {
            for (const df of dynFiles(F)) (ctxOverride[df] = ctxOverride[df] || {})[p.key.name] = fnRet[p.value.callee.name];
          }
        }
      }
      kids(n, walk);
    })(F.tree);
  }
}

function dynFiles(F) {
  const out = new Set();
  for (const d of F.dyn) {
    if (typeof d === "string") { if (files[d]) out.add(d); continue; }
    if (!d) continue;
    const parts = d.pat;
    const base = parts[0].startsWith("/") ? WEB_ROOT + "/" : "";
    const re = new RegExp("^" + parts.map((s) => s.replace(/^\.\//, "").replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join("[^/]+") + "$");
    for (const f of Object.keys(files)) {
      const rel = base ? f.slice(base.length) : f;
      if ((base ? f.startsWith(base) : true) && re.test(base ? "/" + rel : path.posix.basename(path.posix.dirname(f)) + "/" + path.posix.basename(f))) out.add(f);
      // 워커 패널(workers/*/workspace/panel/panel.js)도 게이트웨이가 /panels/<id>/panel.js 로 내준다
      if (parts.join("*").indexOf("/panels/") === 0 && /\/workspace\/panel\/panel\.js$/.test(f)) out.add(f);
    }
    if (!out.size) misses.push({ file: "?", line: 0, shape: "dynamic_import", what: parts.join("${…}"), owner: "" });
  }
  return [...out];
}

// 객체에 꽂은 메서드(X.m = function·{ m() {} })의 이름 → 노드 — 이름만으로 잇지는 않고 칸을 가른다
const methodIndex = {};
for (const nd of nodes) {
  const last = nd.qual.split(".").pop();
  if (nd.kind === "function" && nd.qual.indexOf(".") > 0 && !/^λ@/.test(last)) (methodIndex[last] = methodIndex[last] || []).push(nd.id);
}

findSubCtx();

// ---- 매개변수 칸에 넘긴 ctx 도구 모으기(2차 전에 모든 파일)
for (const F of Object.values(files)) {
  (function pc(n, scope) {
    if (!n || typeof n.type !== "string") return;
    if (F.fnOf.has(n)) scope = F.scopes.get(n) || scope;
    if (n.type === "CallExpression") {
      const t = simpleCallee(F, scope, n);  // act(…) · ctx.act(…) · ui.x(…)
      if (t) {
        const row = paramCtx.get(t) || [];
        const fr = paramFns.get(t) || [];
        n.arguments.forEach((a, i) => { (fr[i] = fr[i] || []).push({ F, scope, a }); });
        paramFns.set(t, fr);
        n.arguments.forEach((a, i) => {
          let key = null;
          if (a.type === "Identifier") { const b = lookup(F, scope, a.name); if (b && b.kind === "ctxprop") key = b.key; }
          else if (a.type === "MemberExpression" && !a.computed && a.object.type === "Identifier" && a.object.name === CTX_PARAM) key = a.property.name;
          row[i] = row[i] === undefined ? (key || false) : (row[i] === key ? key : false);
        });
        paramCtx.set(t, row);
      }
    }
    kids(n, (c) => pc(c, scope));
  })(F.tree, F.scopes.get(F.tree));
}

// ---- 만들기 함수가 돌려준 값: function pill() { const p = el(); p.set = …; return p } → pill().set 은 pill.<locals>.p.set
const nodeById = new Map(nodes.map((x) => [x.id, x]));
const astById = new Map();
for (const F of Object.values(files)) for (const [ast, id] of F.fnOf) astById.set(id, ast);
function returnedExprs(fn) {
  const out = [];
  if (fn.body.type !== "BlockStatement") { out.push(fn.body); return out; }
  (function w(n) {
    if (!n || typeof n.type !== "string") return;
    if (n !== fn && isFn(n)) return;  // 안쪽 함수의 return 은 아님
    if (n.type === "ReturnStatement" && n.argument) out.push(n.argument);
    kids(n, w);
  })(fn.body);
  return out;
}
function simpleCallee(F, scope, call) {  // 이름·ns·ctx 도구만(값 흐름 없이)
  const c = call.callee;
  if (isFn(c)) return F.fnOf.get(c) || null;  // ((orig) => …)(p.set) — 곧바로 부르는 함수
  if (c.type === "Identifier") return bindingTarget(F, lookup(F, scope, c.name));
  if (c.type === "MemberExpression" && !c.computed && c.object.type === "Identifier") {
    if (c.object.name === CTX_PARAM && ctxProps[c.property.name] && ctxProps[c.property.name].id) return ctxProps[c.property.name].id;
    let b = lookup(F, scope, c.object.name);
    if (b && b.kind === "ctxprop" && ctxProps[b.key] && ctxProps[b.key].ns) b = { kind: "ns", file: ctxProps[b.key].ns };
    if (b && b.kind === "ns") return exportTarget(b.file, c.property.name);
  }
  return null;
}
// 돌려준 값이 지역 변수 v 면 v.prop, 다른 부르기(return readout() · const d = ui.dialog(); return d)면 그 함수로 따라간다
function factoryMethods(fnId, prop, depth) {
  const nd = nodeById.get(fnId), ast = astById.get(fnId);
  if (!nd || !ast || (depth || 0) > 4) return [];
  const F = files[nd.file], scope = F.scopes.get(ast);
  const out = [];
  for (const r of returnedExprs(ast)) {
    let call = r.type === "CallExpression" ? r : null;
    if (r.type === "Identifier") {
      const t = nodes.find((x) => x.file === nd.file && x.qual === nd.qual + ".<locals>." + r.name + "." + prop);
      if (t) { out.push(t.id); continue; }
      // p.set = ((orig) => (st) => …)(p.set) 처럼 부르기 결과로 덮어썼으면 그 부르기가 돌려준 함수
      const over = (F.held && F.held[r.name + "." + prop] || []).filter((h) => h.scope === scope && isFn(h.call.callee));
      if (over.length) { for (const h of over) out.push(...returnedFns(F.fnOf.get(h.call.callee))); continue; }
      const b = scope && scope.names[r.name];
      if (b && b.kind === "var" && b.init && b.init.type === "CallExpression") call = b.init;
    }
    if (call) { const f = simpleCallee(F, scope, call); if (f && f !== fnId) out.push(...factoryMethods(f, prop, (depth || 0) + 1)); }
  }
  return out;
}

// 함수가 돌려주는 함수들: return () => … · const once = () => …; return once
function returnedFns(fnId) {
  const nd = nodeById.get(fnId), ast = astById.get(fnId);
  if (!nd || !ast) return [];
  const F = files[nd.file], scope = F.scopes.get(ast);
  const out = [];
  const alts = (r) => (r.type === "ConditionalExpression" ? [...alts(r.consequent), ...alts(r.alternate)]
    : r.type === "LogicalExpression" ? [...alts(r.left), ...alts(r.right)]
    : r.type === "SequenceExpression" ? alts(r.expressions[r.expressions.length - 1]) : [r]);  // c ? () => a : () => b
  for (const r of returnedExprs(ast).flatMap(alts)) {
    if (isFn(r)) { const t = F.fnOf.get(r); if (t) out.push(t); }
    else if (r.type === "Identifier") {
      const b = scope && lookup(F, scope, r.name);
      if (b && b.kind === "fnast") { const t = F.fnOf.get(b.ast); if (t) out.push(t); }
    }
  }
  return out;
}
// 지역 이름에 꽂은 메서드: box.set = (rs) => … 뒤 box.set(rows) — 부르는 함수와 그 바깥 함수들의 <locals> 에서 찾는다
function ownProp(file, owner, text) {
  let q = owner ? owner.slice(owner.indexOf("::") + 2) : "";
  for (;;) {
    const want = (q ? q + ".<locals>." : "") + text;
    const t = nodes.find((x) => x.file === file && x.qual === want);
    if (t) return t.id;
    if (!q) return null;
    const i = q.lastIndexOf(".<locals>.");
    q = i < 0 ? "" : q.slice(0, i);
  }
}
function scopeOwner(scope) { for (let s = scope; s; s = s.parent) if (s.fnId) return s.fnId; return null; }
// 값 글자 → 그 값이 될 수 있는 함수들(값 흐름 한두 걸음): 함수 글자 · 이름 · 매개변수 · 지역 이름의 메서드 ·
// 만들기 함수가 돌려준 값의 메서드(p = pill(); p.set) · 부르기가 돌려준 함수
function fnsOfValue(F, scope, a, depth) {
  if (!a || (depth || 0) > 4) return [];
  const d = (depth || 0) + 1;
  if (isFn(a)) { const t = F.fnOf.get(a); return t ? [t] : []; }
  if (a.type === "Identifier") {
    const b = lookup(F, scope, a.name);
    if (!b) return [];
    if (b.kind === "param") return paramCallees(b, d);
    if (b.kind === "var") return fnsOfValue(F, scope, b.init, d);
    const t = bindingTarget(F, b);
    return t ? [t] : [];
  }
  if (a.type === "MemberExpression" && !a.computed) {
    if (a.object.type === "Identifier" && a.object.name === CTX_PARAM) {
      const cp = ctxProps[a.property.name];
      return cp && cp.id ? [cp.id] : [];
    }
    // 값으로 잡을 때는 만들기 함수의 것이 먼저(const showDialog = d.show 는 뒤에서 d.show 를 덮기 전 값)
    if (a.object.type === "Identifier") {
      const b = lookup(F, scope, a.object.name);
      if (b && b.kind === "var" && b.init && b.init.type === "CallExpression") {
        const f = simpleCallee(F, scope, b.init);
        const ts = f ? factoryMethods(f, a.property.name) : [];
        if (ts.length) return ts;
      }
    }
    const own = a.object.type === "Identifier" ? ownProp(F.file, scopeOwner(scope), memberText(a)) : null;
    return own ? [own] : [];
  }
  if (a.type === "CallExpression") { const f = simpleCallee(F, scope, a); return f ? returnedFns(f) : []; }
  return [];
}

// ---- 값 자리 모으기(2차 전에 모든 파일): 다른 파일이 넘긴 els.settings 의 정체를 그 파일의 대입에서 찾는다
for (const file of Object.keys(files)) {
  const F = files[file];
  // 값 자리에 담긴 부르기: a.b = f() · x = { k: f() } · const x = { k: f() } (받는 쪽 글 → [{call, scope}])
  const held = F.held = Object.create(null);  // 글 키(toString·constructor 같은 이름도 오므로 원형 없이)
  const stored = F.stored = Object.create(null);  // 속성 이름 → 그 칸에 담긴 매개변수 바인딩들
  const hold = (text, call, scope) => { if (text && text.indexOf("?") < 0) (held[text] = held[text] || []).push({ call, scope }); };
  (function pre(n, scope) {
    if (!n || typeof n.type !== "string") return;
    if (F.fnOf.has(n)) scope = F.scopes.get(n) || scope;
    const put = (lhs, rhs) => {
      if (!rhs) return;
      if (rhs.type === "CallExpression") hold(lhs, rhs, scope);
      if (rhs.type === "ObjectExpression")
        for (const q of rhs.properties) if (q.type === "Property" && q.key && q.key.name && q.value.type === "CallExpression") hold(lhs + "." + q.key.name, q.value, scope);
    };
    if (n.type === "AssignmentExpression" && n.operator === "=") put(memberText(n.left), n.right);
    // feeds[id] = f — 표에 넣어 둔 지역 객체(나중에 const f = feeds[id] 로 꺼내 f.off())
    if (n.type === "AssignmentExpression" && n.operator === "=" && n.left.type === "MemberExpression" && n.left.computed &&
        n.left.object.type === "Identifier" && n.right.type === "Identifier")
      ((F.tableIn = F.tableIn || {})[n.left.object.name] = F.tableIn[n.left.object.name] || []).push([n.right.name, scope]);
    // st.rows[path] = { row, show, has: () => … } — 표에 넣은 행 객체의 함수 칸(나중에 for (const [p, r] of Object.entries(st.rows)) r.show())
    if (n.type === "AssignmentExpression" && n.operator === "=" && n.left.type === "MemberExpression" && n.left.computed &&
        n.right.type === "ObjectExpression") {
      const M = memberText(n.left.object);
      if (M)
        for (const q of n.right.properties) {
          if (q.type !== "Property" || !q.key || !q.key.name) continue;
          const ts = [];
          const fnsOf = (x) => {
            if (!x) return;
            if (isFn(x)) { const t = F.fnOf.get(x); if (t) ts.push(t); return; }
            if (x.type === "LogicalExpression") { fnsOf(x.left); fnsOf(x.right); }
            else if (x.type === "ConditionalExpression") { fnsOf(x.consequent); fnsOf(x.alternate); }
            else if (x.type === "Identifier") {
              const b = lookup(F, scope, x.name);
              if (b && b.kind === "fnast") fnsOf(b.ast);
              else if (b && b.kind === "var" && b.init && b.init.type !== "Identifier") fnsOf(b.init);
            }
          };
          fnsOf(q.value);
          if (ts.length) {
            const T = ((F.rowTable = F.rowTable || {})[M] = F.rowTable[M] || {});
            (T[q.key.name] = T[q.key.name] || []).push(...ts);
          }
        }
    }
    // for (const [k, r] of Object.entries(M)) · for (const r of Object.values(M)) — r 은 표 M 의 행
    if (n.type === "ForOfStatement" && n.left.type === "VariableDeclaration" && n.right.type === "CallExpression" &&
        n.right.arguments[0] && /^Object\.(entries|values)$/.test(memberText(n.right.callee) || "")) {
      const d = n.left.declarations[0].id, ent = memberText(n.right.callee) === "Object.entries";
      const v = !ent && d.type === "Identifier" ? d : ent && d.type === "ArrayPattern" && d.elements[1] && d.elements[1].type === "Identifier" ? d.elements[1] : null;
      const M = memberText(n.right.arguments[0]);
      if (v && M) (F.iterOf = F.iterOf || []).push([v.name, M, scope]);
    }
    if (n.type === "ObjectExpression")  // const s = { hz, onLine } — 받은 콜백을 객체에 담아 둠(나중에 s.onLine(msg))
      for (const q of n.properties)
        if (q.type === "Property" && q.key && q.key.name && q.value && q.value.type === "Identifier") {
          const b = lookup(F, scope, q.value.name);
          if (b && b.kind === "param") (stored[q.key.name] = stored[q.key.name] || []).push(b);
        }
    if (n.type === "VariableDeclarator" && n.id.type === "Identifier" && n.init && n.init.type === "ObjectExpression") put(n.id.name, n.init);
    kids(n, (c) => pre(c, scope));
  })(F.tree, F.scopes.get(F.tree));
}

// ---- 2차: 부르기
for (const file of Object.keys(files)) {
  const F = files[file];
  const dyn = dynFiles(F);
  const held = F.held, stored = F.stored;
  let depth = 0;
  function dryCall(n, scope) {  // 이 부르기가 잇는 함수들(선은 남기지 않음)
    if (depth > 3) return [];
    depth++;
    const e0 = edges.length, m0 = misses.length, x0 = ext;
    call(n, null, scope, null);
    const got = edges.slice(e0).map((e) => e.dst);
    edges.length = e0; misses.length = m0; ext = x0; depth--;
    return got;
  }
  function receiverCalls(obj, scope) {
    const out = [];
    if (obj.type === "Identifier") {
      const b = lookup(F, scope, obj.name);
      if (b && b.kind === "var" && b.init && b.init.type === "CallExpression") out.push({ call: b.init, scope });
    }
    const text = memberText(obj);
    if (text !== "?" && held[text]) out.push(...held[text]);
    return out;
  }
  function miss(shape, n, what, owner) { misses.push({ file, line: n.loc.start.line, shape, what: what.slice(0, 70), owner }); }
  function edge(src, dst, how) { if ((src || depth) && dst) edges.push({ src, dst, how }); }

  function call(n, owner, scope, cls) {
    const c = n.callee;
    if (isFn(c)) return edge(owner, F.fnOf.get(c), "iife");
    if (c.type === "Identifier") {
      const b = lookup(F, scope, c.name);
      if (!b) {
        if (GLOBALS.has(c.name)) { ext++; return; }
        return miss("name_unknown", n, c.name, owner);
      }
      if (b.kind === "param") {
        const ts = paramCallees(b);
        if (ts.length) { for (const t of ts) edge(owner, t, "callback"); return; }
        return miss("param_call", n, c.name + "()", owner);
      }
      if (b.kind === "ctxprop" && !(ctxProps[b.key] && ctxProps[b.key].id)) return miss("member_unknown", n, "ctx." + b.key + "()", owner);
      const t = bindingTarget(F, b);
      if (t) return edge(owner, t, b.kind === "import" ? "import" : "name");
      if (b.kind === "class") { ext++; return; }
      if (b.kind === "import") return miss("name_unknown", n, c.name + " (import)", owner);
      if (b.kind === "var") {  // const showDialog = d.show · unwant = system.want(…) 뒤 unwant()
        const ts = new Set(fnsOfValue(F, scope, b.init));
        for (const h of held[c.name] || []) {
          if (lookup(F, h.scope, c.name) !== b) continue;  // 같은 이름의 다른 변수
          const f = simpleCallee(F, h.scope, h.call);
          if (f) for (const t of returnedFns(f)) ts.add(t);
        }
        if (ts.size) { for (const t of ts) edge(owner, t, "value"); return; }
      }
      return miss("value_call", n, c.name + "()", owner);
    }
    if (c.type === "MemberExpression" && !c.computed) {
      const prop = c.property.name;
      const text = memberText(c);
      const root = text.split(".")[0];
      if (c.object.type === "ThisExpression" && cls) {
        const t = nodes.find((x) => x.file === file && x.qual === cls + "." + prop);
        if (t) return edge(owner, t.id, "this");
      }
      let b = c.object.type === "Identifier" ? lookup(F, scope, c.object.name) : null;
      const ovK = b && b.kind === "ctxprop" ? b.key : (/^ctx\.\w+$/.test(memberText(c.object)) ? c.object.property.name : null);
      if (ovK && ctxOverride[file] && ctxOverride[file][ovK] && ctxOverride[file][ovK][prop]) return edge(owner, ctxOverride[file][ovK][prop], "ctx");
      if (b && b.kind === "ctxprop" && ctxProps[b.key] && ctxProps[b.key].ns) b = { kind: "ns", file: ctxProps[b.key].ns };
      const rootB = /^[A-Za-z_$][\w$]*$/.test(root) ? lookup(F, scope, root) : null;
      if (b && b.kind === "ns") {
        const t = exportTarget(b.file, prop);
        if (t) return edge(owner, t, "ns");
        return miss("name_unknown", n, text, owner);
      }
      if (b && (b.kind === "import" || b.kind === "fnast")) {  // 함수에 꽂은 속성: t.has = function … 을 tr.has() 로
        const tf = b.kind === "import" ? b.file : file;
        const base = b.kind === "import" ? b.name : c.object.name;
        const t = nodes.find((x) => x.file === tf && x.qual === base + "." + prop);
        if (t) return edge(owner, t.id, b.kind === "import" ? "import" : "obj");
      }
      if (b && b.kind === "obj") {
        const t = objProp(F, b, prop);
        if (t) return edge(owner, t, "obj");
      }
      if (root === CTX_PARAM && rootB && rootB.kind === "param") {
        const chain = text.split(".");
        const cp = ctxProps[chain[1]];
        if (cp && chain.length === 2 && cp.id) return edge(owner, cp.id, "ctx");
        if (cp && chain.length === 3 && cp.ns) {
          const t = exportTarget(cp.ns, chain[2]);
          if (t) return edge(owner, t, "ctx");
        }
      }
      if (dyn.length) {
        const ts = dyn.map((f) => exportTarget(f, prop)).filter(Boolean);
        if (ts.length) { for (const t of ts) edge(owner, t, "dynamic"); return; }
      }
      const ret = new Set();  // f.off = subscribe(…) 뒤 f.off() · p.set = ((orig) => (st) => …)(p.set) 뒤 p.set(st)
      const rootOf = (sc) => (/^[A-Za-z_$][\w$]*$/.test(root) ? lookup(F, sc, root) : null);
      for (const h of held[text] || []) {
        if (rootOf(h.scope) !== rootOf(scope)) continue;  // 같은 글(p.set)이라도 다른 이름(URLSearchParams p)이면 아님
        const fs = isFn(h.call.callee) ? [F.fnOf.get(h.call.callee)] : dryCall(h.call, h.scope);
        for (const f of fs) if (f) for (const t of returnedFns(f)) ret.add(t);
      }
      const rb = rootOf(scope);  // const f = feeds[id] 뒤 f.off(): 표에 같은 표 이름으로 넣은 객체의 f.off = subscribe(…)
      if (!ret.size && rb && rb.kind === "var" && rb.init && rb.init.type === "MemberExpression" && rb.init.computed &&
          rb.init.object.type === "Identifier" && F.tableIn && F.tableIn[rb.init.object.name] &&
          lookup(F, scope, rb.init.object.name) === lookup(F, F.scopes.get(F.tree), rb.init.object.name)) {
        const rest = text.slice(root.length);
        for (const [X, sc2] of F.tableIn[rb.init.object.name]) {
          for (const h of held[X + rest] || []) {
            if (lookup(F, h.scope, X) !== lookup(F, sc2, X)) continue;
            const fs = isFn(h.call.callee) ? [F.fnOf.get(h.call.callee)] : dryCall(h.call, h.scope);
            for (const f of fs) if (f) for (const t of returnedFns(f)) ret.add(t);
          }
        }
      }
      if (ret.size) { for (const t of ret) edge(owner, t, "returned"); return; }
      if (c.object.type === "Identifier" && F.iterOf && F.rowTable) {  // 표 행 r 의 r.show()
        // for-of 의 묶음 이름은 이름 표에 없다(블록 칸) — 같은 이름이 함수 칸에 따로 없고, for 가 있는 칸 안에서 쓴 것만
        const ub = lookup(F, scope, c.object.name), rows = new Set();
        const inside = (sc2) => { for (let x = scope; x; x = x.parent) if (x === sc2) return true; return false; };
        if (!ub || ub.kind === "param")
          for (const [nm, M, sc2] of F.iterOf)
            if (nm === c.object.name && inside(sc2)) for (const t of (F.rowTable[M] || {})[prop] || []) rows.add(t);
        if (rows.size) { for (const t of rows) edge(owner, t, "table"); return; }
      }
      const made = [];
      for (const rc of receiverCalls(c.object, scope)) for (const f of dryCall(rc.call, rc.scope)) made.push(...factoryMethods(f, prop));
      if (made.length) { for (const t of new Set(made)) edge(owner, t, "factory"); return; }
      if (c.object.type === "Identifier") {
        const own = ownProp(file, owner || scopeOwner(scope), text);  // box.set = … 뒤 box.set(rows)
        if (own) return edge(owner, own, "ownprop");
      }
      if (b && b.kind === "param" && b.scope.fnId && paramFns.has(b.scope.fnId)) {  // settingsButton(dlg) 의 dlg.show() — 넘긴 값의 메서드
        const i = b.scope.fnAst.params.findIndex((p) => (p.type === "Identifier" ? p : p.type === "AssignmentPattern" ? p.left : {}).name === b.name);
        const ts = new Set();
        for (const v of (i >= 0 && paramFns.get(b.scope.fnId)[i]) || []) {
          const m = { type: "MemberExpression", computed: false, object: v.a, property: { name: prop } };
          if (v.a.type === "Identifier") for (const t of fnsOfValue(v.F, v.scope, m)) ts.add(t);
          if (v.a.type === "CallExpression") { const f = simpleCallee(v.F, v.scope, v.a); if (f) for (const t of factoryMethods(f, prop)) ts.add(t); }
          if (v.a.type === "MemberExpression")  // ui.settingsButton(els.settings) — els.settings = ui.workerSettings(…)
            for (const h of v.F.held[memberText(v.a)] || []) {
              const f = simpleCallee(v.F, h.scope, h.call);
              if (f) for (const t of factoryMethods(f, prop)) ts.add(t);
            }
        }
        if (ts.size) { for (const t of ts) edge(owner, t, "param_value"); return; }
      }
      if (stored[prop] && c.object.type === "Identifier") {  // s.onLine(msg) — subscribe(id, hz, onLine) 가 { hz, onLine } 로 담아 둔 콜백
        const ts = new Set();
        for (const pb of stored[prop]) for (const t of paramCallees(pb)) ts.add(t);
        if (ts.size) { for (const t of ts) edge(owner, t, "stored"); return; }
      }
      if (!b && GLOBALS.has(root)) { ext++; return; }
      if (BUILTIN_METHODS.has(prop)) return miss("builtin_like", n, text, owner);
      const cands = methodIndex[prop] || [];
      return miss(cands.length === 1 ? "member_one_candidate" : "member_unknown", n, text, owner);
    }
    miss("value_call", n, n.callee.type, owner);
  }

  function refs(n, owner, scope) {
    // 함수를 값으로 넘김(콜백 등록·속성에 꽂기): 인자·대입 오른쪽·배열·객체 값에 놓인 이름
    const vals = [];
    if (n.type === "CallExpression" || n.type === "NewExpression") vals.push(...n.arguments);
    if (n.type === "AssignmentExpression") vals.push(n.right);
    if (n.type === "Property" && n.value) vals.push(n.value);
    if (n.type === "ArrayExpression") vals.push(...n.elements.filter(Boolean));
    for (const v of vals) {
      if (v.type === "Identifier") {
        const b = lookup(F, scope, v.name);
        const t = b && b.kind !== "param" ? bindingTarget(F, b) : null;
        if (t) edge(owner, t, "ref");
      } else if (v.type === "MemberExpression" && !v.computed && v.object.type === "Identifier") {
        const b = lookup(F, scope, v.object.name);
        if (b && b.kind === "ns") { const t = exportTarget(b.file, v.property.name); if (t) edge(owner, t, "ref"); }
      }
    }
  }

  (function walk(n, owner, scope, cls) {
    if (F.fnOf.has(n)) { owner = F.fnOf.get(n); scope = F.scopes.get(n) || scope; if (n._class) cls = n._class; }
    if (n.type === "CallExpression" || n.type === "NewExpression") {
      if (n.type === "CallExpression") call(n, owner, scope, cls);
      else if (n.callee.type === "Identifier") { const t = bindingTarget(F, lookup(F, scope, n.callee.name)); if (t) edge(owner, t, "name"); else ext++; }
    }
    refs(n, owner, scope);
    kids(n, (c) => walk(c, owner, scope, cls));
  })(F.tree, F.mod, F.scopes.get(F.tree), null);
}

process.stdout.write(JSON.stringify({ nodes, edges, misses, ext, ctx: Object.keys(ctxProps) }));
