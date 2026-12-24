// Workspace UI 공통 부품. 모든 패널이 같은 모양·동작을 쓰도록 여기서만 만든다 (README "패널 디자인 규칙").
// 패널은 ctx.ui로 받는다. 스타일은 shell.css의 "공통 부품" 절.
//
//   icon(name)                     아이콘(SVG). 이름은 아래 ICONS
//   iconButton(opts)               아이콘 버튼. 글자 대신 쓰고 이름은 title(마우스 올리면 표시)
//   holdButton(opts)               누르고 있는 동안 동작(onStart), 떼면 정지(onStop)
//   tapHoldButton(opts)            짧게 누름 = onTap(미세 조정), 길게 = onHoldStart/onHoldStop(연속)
//   pill(icon, text, kind)         상태 배지. kind: ok | warn | bad | info | idle
//   iconTag(icon, text, tone)      표 안의 아이콘 + 짧은 글자(송신·수신 등). tone은 pill과 같은 색
//   readout(label, unit)           큰 숫자 + 작은 이름표. .set(value, digits)
//   slider(opts)                   값 슬라이더(양끝 아이콘·버튼). 끄는 동안은 상태 갱신이 값을 덮지 않는다
//   jog(opts)                      가운데로 돌아오는 슬라이더. 왼쪽/오른쪽으로 끄는 동안 onDir(-1|1), 놓으면 onDir(0)
//   segmented(options, onPick)     아이콘 묶음 선택. .set(value)
//   dialog(title, ...children)     대화창. .show() .close(), 열림 여부 .open
//   kvList(rows)                   [[이름, 값]...] 작은 키·값 목록
//   select(options, value, onChange, title)  드롭다운([[값, 이름]...]). 항목이 많은 선택(예: 시스템 모니터 보기). .set(options, value)
//   media(opts)                    16:9 영상 틀(iframe). .setUrl(url) .setMessage(text), onPoint(xr, yr) 클릭 위치(0~1)
//   panelHead(opts)                패널 머리 { title, hint, badges: [요소], actions: [요소] }. tool: 제목 없는 도구 줄(탭 안, 비면 숨김)
//   panelTabs(tabs, opts)          워커 패널 탭(운용·상태·도구, ui/worker-panels.md). 주소 ?tab=, 제품 모드면 devOnly 탭 뺌
//   formRows(rows)                 [[이름, 입력 요소, 단위?]...] 설정 폼
//   block(title, ...children)      오른쪽 열(side)의 제목 달린 묶음. 제목은 짧게(예: "짐벌", "줌 · 초점")
//   section(title, ...children)    대화창 안의 제목 달린 묶음
//   card(title, ...children)       본문의 제목 달린 판(표·목록·그래프)
//   tile(label, unit)              요약 숫자 판. .set(value, digits). tiles(...)로 한 줄에 배치
//   meter(label)                   가로 막대 게이지(이름, 막대, 값 글자). .set(pct 0~100, text). 70%↑ 주황, 90%↑ 빨강
//   download(name, text, type)     파일로 내려받기(CSV 등)
//   workerPill(state)              워커 상태 배지(running·starting·stopped·exited·error·disabled). .set(state)
//   workerControls(ctx, id, opts)  시작/정지 아이콘 버튼(목록에서는 {autostart: true}로 자동 시작 버튼도), 가짜 장치 모드면 "가상". .update(worker)
//   autostartRow(ctx, id)          설정 창의 "보드를 켤 때 자동 시작" 줄. .update(worker)
//   toggleRow(label, hint, onChange), actions(...)  설정 창의 스위치 줄, 아래쪽 버튼 줄
//   workerSettings(ctx, id, opts)  워커 설정 창: 자동 시작 + 워커 스키마(config_schema)로 만든 설정 폼(design.md 6.10).
//                                  opts.before/after: 패널 전용 묶음(section). .show() .update(worker) .dispose()
//   settingsButton(dlg, title)     설정 창을 여는 아이콘 버튼. 패널은 iconButton 대신 이것을 쓴다(제품 모드면 null)
//   setProduct(on), isProduct()    제품 모드(셸이 /api/ui "product"로 정함): 설정 창·프리셋·워커 시작/정지·자동 시작을 그리지 않음
//   setMode(mode), isDevMode()     운용/개발 모드(셸이 /api/auth/me "mode"로): 운용 모드면 시작/정지·자동 시작·설정 저장 버튼을 흐리게
//   lastCommand(st)                get_status의 last_command → "명령 · 보낸 곳 · 결과" 글(없으면 "—")
//   inputRows(w)                   워커 상태 inputs(입력 연결, design.md 6.6.7.4) → kvList 줄 [[입력, "상대 · 방법 · 문제"], ...]

import { t as tr, addTexts } from "/i18n.js";
import { checkObject, optVal } from "/config_check.js";
import { ICONS } from "/icons.js";

export { ICONS };
const SVG = "http://www.w3.org/2000/svg";

export function icon(name, size) {
  const svg = document.createElementNS(SVG, "svg");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("class", "icon");
  svg.setAttribute("aria-hidden", "true");
  if (size) svg.style.width = svg.style.height = size + "px";
  const def = ICONS[name] || ICONS.info;
  const parts = typeof def === "string" ? [["path", { d: def }]] : def;
  for (const [tag, attrs] of parts) {
    const el = document.createElementNS(SVG, tag);
    for (const [k, v] of Object.entries(attrs)) el.setAttribute(k, v);
    svg.appendChild(el);
  }
  return svg;
}

function el(tag, cls, ...children) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  for (const c of children.flat()) {
    if (c === null || c === undefined || c === false) continue;
    e.appendChild(c instanceof Node ? c : document.createTextNode(String(c)));
  }
  return e;
}

// { icon, title, onClick, kind: ""|"primary"|"danger"|"accent", size: ""|"lg", label?: 짧은 글자(아이콘 옆) }
export function iconButton({ icon: name, title, onClick, kind = "", size = "", label } = {}) {
  const b = el("button", ["ib", kind, size].filter(Boolean).join(" "), icon(name), label ? el("span", "ib-label", label) : null);
  b.type = "button";
  // 이름(기준 I7): 보이는 글자(label)가 없으면 title 을 접근 이름으로도. 나중에 바꿀 때는 setName(둘이 어긋나지 않게)
  b.setName = (t) => { b.title = t; if (!label) b.setAttribute("aria-label", t); };
  if (title) b.setName(title);
  if (onClick) b.addEventListener("click", onClick);
  b.setOn = (on) => b.classList.toggle("on", !!on);
  return b;
}

// 누르는 동안 onStart, 떼거나 벗어나면 onStop (줌·초점처럼 연속 동작)
export function holdButton({ icon: name, title, onStart, onStop, kind = "", size = "" } = {}) {
  const b = iconButton({ icon: name, title, kind, size });
  let active = false;
  const stop = () => { if (!active) return; active = false; b.classList.remove("on"); onStop && onStop(); };
  b.addEventListener("pointerdown", (e) => {
    e.preventDefault();
    b.setPointerCapture(e.pointerId);
    active = true;
    b.classList.add("on");
    onStart && onStart();
  });
  for (const ev of ["pointerup", "pointercancel", "lostpointercapture"]) b.addEventListener(ev, stop);
  return b;
}

// 짧게 누르면 onTap(미세 조정), holdMs 넘게 누르고 있으면 onHoldStart, 떼면 onHoldStop (줌·초점 끝 버튼, 방향 버튼과 같은 방식)
export function tapHoldButton({ icon: name, title, onTap, onHoldStart, onHoldStop, holdMs = 300, kind = "", size = "" } = {}) {
  const b = iconButton({ icon: name, title, kind, size });
  let timer = null, holding = false, down = false;
  const end = (fire) => {
    if (!down) return;
    down = false;
    clearTimeout(timer);
    b.classList.remove("on");
    if (holding) { holding = false; onHoldStop && onHoldStop(); }
    else if (fire) onTap && onTap();
  };
  b.addEventListener("pointerdown", (e) => {
    e.preventDefault();
    b.setPointerCapture(e.pointerId);
    down = true;
    b.classList.add("on");
    timer = setTimeout(() => { holding = true; onHoldStart && onHoldStart(); }, holdMs);
  });
  b.addEventListener("pointerup", () => end(true));
  b.addEventListener("pointercancel", () => end(false));
  b.addEventListener("lostpointercapture", () => end(false));
  return b;
}

export function pill(name, text, kind = "idle") {
  const p = el("span", "pill " + kind, name ? icon(name) : null, text ? el("span", "", text) : null);
  p.set = (n, t, k) => { p.replaceChildren(...[n ? icon(n) : null, t ? el("span", "", t) : null].filter(Boolean)); p.className = "pill " + (k || "idle"); };
  return p;
}

// 표 안의 아이콘 + 짧은 글자(테두리 없는 작은 표시). tone: ok | info | warn | bad | idle (색)
export function iconTag(name, text, tone = "idle") {
  return el("span", "itag " + tone, icon(name), text ? el("span", "", text) : null);
}

export function readout(label, unit = "") {
  const v = el("span", "ro-v", "—");
  const r = el("div", "ro", v, el("span", "ro-k", label));
  r.set = (value, digits = 1, u = unit) => {
    if (value === null || value === undefined || Number.isNaN(value)) { v.textContent = "—"; return; }
    v.replaceChildren(typeof value === "number" ? value.toFixed(digits) : String(value), u ? el("small", "", u) : "");
  };
  return r;
}

// { min, max, step, value, left, right: 아이콘 이름 또는 요소, format(v), onChange(v) 놓았을 때, onInput(v) }
export function slider({ min = 0, max = 100, step = 1, value = min, left, right, format, onChange, onInput } = {}) {
  const input = el("input", "range");
  Object.assign(input, { type: "range", min, max, step, value });
  const out = el("span", "sl-v", format ? format(Number(value)) : value);
  let dragging = false;
  input.addEventListener("pointerdown", () => { dragging = true; });
  input.addEventListener("input", () => { out.textContent = format ? format(Number(input.value)) : input.value; onInput && onInput(Number(input.value)); });
  input.addEventListener("change", () => { dragging = false; onChange && onChange(Number(input.value)); });
  const side = (x) => (typeof x === "string" ? el("span", "sl-i", icon(x)) : x || null);
  const box = el("div", "sl", side(left), input, side(right), out);
  box.input = input;
  // 상태 갱신용. 끄는 중이면 덮지 않는다
  box.set = (v, maxV) => {
    if (maxV !== undefined && Number(input.max) !== maxV) input.max = maxV;
    if (dragging || v === null || v === undefined) return;
    input.value = v;
    out.textContent = format ? format(Number(v)) : v;
  };
  return box;
}

// 가운데(0)로 돌아오는 슬라이더. 위치가 아니라 방향·속도를 주는 조작(위치를 알 수 없는 수동 초점 등)
export function jog({ left, right, onDir, dead = 0.25 } = {}) {
  const input = el("input", "range jog");
  Object.assign(input, { type: "range", min: -1, max: 1, step: 0.01, value: 0 });
  let dir = 0;
  const emit = (d) => { if (d !== dir) { dir = d; onDir && onDir(d); } };
  input.addEventListener("input", () => {
    const v = Number(input.value);
    emit(v <= -dead ? -1 : v >= dead ? 1 : 0);
  });
  const release = () => { input.value = 0; emit(0); };
  for (const ev of ["change", "pointerup", "pointercancel", "blur"]) input.addEventListener(ev, release);
  const side = (x) => (typeof x === "string" ? el("span", "sl-i", icon(x)) : x || null);
  const box = el("div", "sl", side(left), input, side(right));
  box.input = input;
  return box;
}

// options: [{ value, icon, title }]
export function segmented(options, onPick) {
  const box = el("div", "seg");
  const buttons = options.map((o) => {
    const b = iconButton({ icon: o.icon, title: o.title, onClick: () => onPick(o.value) });
    b.dataset.value = o.value;
    box.appendChild(b);
    return b;
  });
  box.set = (v) => { for (const b of buttons) b.classList.toggle("on", b.dataset.value === v); };
  box.buttons = buttons;
  return box;
}

export function dialog(title, ...children) {
  const close = iconButton({ icon: "close", title: tr("kit.001"), onClick: () => d.close() });
  const body = el("div", "dlg-body", ...children);
  const d = el("dialog", "dlg", el("div", "dlg-head", el("span", "dlg-title", title), close), body);
  d.addEventListener("click", (e) => { if (e.target === d) d.close(); });  // 바깥을 누르면 닫힘
  document.body.appendChild(d);
  d.body = body;
  d.show = () => { if (!d.open) d.showModal(); };  // 열려 있는지는 d.open(기본 속성)
  d.dispose = () => d.remove();
  return d;
}

// 드롭다운(항목이 많을 때). options: [[값, 이름]...]. .set(options, value) .value
export function select(options = [], value = "", onChange = null, title = "") {
  const s = el("select", "sel");
  if (title) s.title = title;
  s.set = (opts, v) => {
    const cur = v !== undefined ? v : s.value;
    s.replaceChildren(...opts.map(([val, label]) => { const o = el("option", null, label); o.value = val; return o; }));
    if (opts.some(([val]) => val === cur)) s.value = cur;
  };
  s.set(options, value);
  if (onChange) s.addEventListener("change", () => onChange(s.value));
  return s;
}

export function kvList(rows = []) {
  const box = el("div", "kvl");
  box.set = (rs) => box.replaceChildren(...rs.flatMap(([k, v]) => [el("span", "kvl-k", k), el("span", "kvl-v", v ?? "—")]));
  box.set(rows);
  return box;
}

// { title, message } → .setUrl(url) .setMessage(text) .onPoint = (xr, yr) => {}
export function media({ title = tr("kit.002") } = {}) {
  const frame = el("iframe");
  frame.setAttribute("allow", "autoplay; fullscreen");
  frame.title = title;
  const msg = el("div", "media-msg");
  const hit = el("div", "media-hit");
  const mark = el("div", "media-mark");
  const box = el("div", "media", frame, msg, hit, mark);
  box.onPoint = null;
  hit.addEventListener("click", (e) => {
    if (!box.onPoint) return;
    const r = hit.getBoundingClientRect();
    const xr = (e.clientX - r.left) / r.width, yr = (e.clientY - r.top) / r.height;
    mark.style.left = xr * 100 + "%";
    mark.style.top = yr * 100 + "%";
    mark.classList.remove("show"); void mark.offsetWidth; mark.classList.add("show");
    box.onPoint(xr, yr);
  });
  box.setUrl = (url) => {
    const want = url || "about:blank";
    if (frame.getAttribute("src") !== want) frame.src = want;
    frame.style.visibility = url ? "visible" : "hidden";
    hit.style.display = url && box.onPoint ? "block" : "none";
  };
  box.setMessage = (t) => { msg.textContent = t || ""; };
  box.stop = () => { frame.src = "about:blank"; };
  return box;
}

export function panelHead({ title, hint, tool, badges = [], actions = [] } = {}) {  // hint: 제목 옆 ⓘ
  // 제품 모드: 설정·시작 버튼이 빠지므로 구분선(ph-sep)도 뺀다
  if (PRODUCT) actions = actions.filter((a) => a && !(a.classList && a.classList.contains("ph-sep")));
  const b = el("div", "ph-badges", ...badges);
  const a = el("div", "ph-actions", ...actions);
  const head = el("div", tool ? "ph ph-tool" : "ph", el("span", "ph-title", tool ? "" : title, hint ? infoDot(hint) : null), b, a);
  if (tool && !badges.length && !actions.filter(Boolean).length) head.hidden = true;
  head.badges = b;
  head.actions = a;
  return head;
}

// 워커 패널 탭(ui/worker-panels.md): 운용 · 상태 · 도구. tabs = [{id, label, body, devOnly?}].
// 지금 탭은 주소 ?tab=(첫 탭이면 없음). 바꿔도 패널을 다시 띄우지 않는다(replaceState). 제품 모드면 devOnly 탭을 뺀다.
// 탭이 하나면 탭 줄을 그리지 않는다. .set(id) .current()
export function panelTabs(tabs, { initial, onChange } = {}) {
  const list = tabs.filter((t) => t && !(PRODUCT && t.devOnly));
  const want = new URLSearchParams(location.hash.split("?")[1] || "").get("tab");
  let cur = list.some((t) => t.id === want) ? want : initial || (list[0] && list[0].id);
  const links = {};
  const strip = el("div", "tabs");
  strip.setAttribute("role", "tablist");  // 탭(role=tab)은 tablist 안에(기준 I7)
  for (const t of list) {
    const a = el("a", "tab", t.label);
    a.href = "#";
    a.setAttribute("role", "tab");
    a.addEventListener("click", (e) => { e.preventDefault(); root.set(t.id); });
    links[t.id] = a;
    strip.appendChild(a);
  }
  const root = el("div", "ptabs", list.length > 1 ? strip : null, ...list.map((t) => t.body));
  root.set = (id) => {
    cur = id;
    for (const t of list) {
      t.body.style.display = t.id === id ? "" : "none";
      links[t.id].classList.toggle("on", t.id === id);
      links[t.id].setAttribute("aria-selected", t.id === id ? "true" : "false");
    }
    const [path, qs] = location.hash.split("?");
    const p = new URLSearchParams(qs || "");
    if (list[0] && id === list[0].id) p.delete("tab"); else p.set("tab", id);
    const s = p.toString();
    history.replaceState(null, "", path + (s ? "?" + s : ""));
    if (onChange) onChange(id);
  };
  root.current = () => cur;
  if (cur) root.set(cur);
  return root;
}

// 칸 이름을 입력에 잇는다(기준 I7: 화면 읽기 프로그램이 "이름 없는 입력"으로 읽지 않게) — 입력이거나 안에 입력이 있으면
let frmSeq = 0;
export function formRows(rows) {
  return el("div", "frm", ...rows.flatMap(([label, input, unit]) => {
    const k = el("label", "frm-k", label);
    const ctl = input && input.nodeType === 1
      ? (/^(INPUT|SELECT|TEXTAREA)$/.test(input.tagName) ? input : input.querySelector("input, select, textarea")) : null;
    if (ctl) {
      if (!ctl.id) ctl.id = "frm-" + (++frmSeq);
      k.htmlFor = ctl.id;
    }
    return [k, el("div", "frm-v", input, unit ? el("span", "frm-u", unit) : null)];
  }));
}

export function block(title, ...children) {
  return el("div", "blk", title ? el("div", "blk-t", title) : null, ...children);
}

// title: 문자열 또는 { title, hint, danger }. hint는 제목 옆 ⓘ 설명, danger는 위험한 동작 묶음(붉은 테두리)
export function section(title, ...children) {
  const o = typeof title === "string" ? { title } : title || {};
  return el("div", "dsec" + (o.danger ? " danger" : ""),
    el("div", "dsec-h", el("div", "dsec-t", o.title, o.hint ? infoDot(o.hint) : null)),  // 설명은 제목 옆 ⓘ(점검표 1)
    el("div", "dsec-b", ...children));
}

// 설정 창 아래쪽 버튼 줄(오른쪽 정렬)
export function actions(...children) {
  return el("div", "dsec-a", ...children);
}

// 설명 ⓘ: 화면에는 작은 표시만, 글은 마우스를 올리면(title). 설정 창이 칸 아래 설명 줄 대신 씀
export const infoDot = (text) => Object.assign(el("i", "cfg-i", "i"), { title: text });

// 켜기·끄기 한 줄: 이름(+ 설명 ⓘ) + 스위치. onChange(checked)
export function toggleRow(label, hint, onChange) {
  const input = el("input");
  input.type = "checkbox";
  input.addEventListener("change", () => onChange && onChange(input.checked));
  const row = el("label", "tgl", el("span", "tgl-t", el("span", "tgl-l", label, hint ? infoDot(hint) : null)),
    el("span", "switch", input));
  row.input = input;
  row.set = (v) => { input.checked = !!v; };
  return row;
}

// 워커 "보드를 켤 때 자동 시작" 설정 줄. update(state)에서 .update(worker)
export function autostartRow(ctx, id) {
  const row = toggleRow(tr("kit.003"), tr("kit.004"),
    (on) => ctx.act(tr("kit.005"), () => ctx.api("PUT", `/workers/${id}/autostart`, { autostart: on })));
  row.update = (w) => {
    if (w && document.activeElement !== row.input) row.set(w.autostart);
    if (row.input) row.input.disabled = !DEV;  // 운용 모드: 바꾸지 못함(개발 모드에서)
  };
  return row;
}

export function card(title, ...children) {  // title: 글자 또는 { title, hint } — hint는 제목 옆 ⓘ(화면에 설명 문장을 늘어놓지 않음)
  const o = title && typeof title === "object" && !(title instanceof Node) ? title : { title };
  return el("div", "card2", o.title ? el("div", "card2-t", o.title, o.hint ? infoDot(o.hint) : null) : null, ...children);
}

export function tile(label, unit = "") {
  const r = readout(label, unit);
  r.classList.add("tile2");
  return r;
}

export function tiles(...items) {
  return el("div", "tiles", ...items);
}

const WORKER_STATE = {
  running: ["check", tr("kit.006"), "ok"], starting: ["refresh", tr("kit.007"), "info"], stopped: ["stop", tr("kit.008"), "idle"],
  exited: ["alert", tr("kit.009"), "warn"], error: ["alert", tr("kit.010"), "bad"], disabled: ["stop", tr("kit.011"), "idle"],
};
export function workerPill(state) {
  const p = pill(null, "", "idle");
  p.set = ((orig) => (st) => { const [n, t, k] = WORKER_STATE[st] || ["info", st || "—", "idle"]; orig(n, t, k); })(p.set);
  p.set(state);
  return p;
}

// ---- 제품 모드(보드 REST WORKSPACE_PRODUCT → /api/ui "product", design.md 11.4) -----------------------------
// 제품 화면은 기본 화면(시스템 모니터 + 워커 패널)만. 설정 창·프리셋·워커 시작/정지·자동 시작 부품은 그리지 않는다
// (설정은 잠겨 있고 워커는 서비스가 항상 띄운다). 셸이 패널을 띄우기 전에 setProduct를 부른다
let PRODUCT = false;
export function setProduct(on) { PRODUCT = !!on; }
export function isProduct() { return PRODUCT; }

// 운용/개발 모드(워크스페이스 docs/command-path.md 3장): 운용 모드에서는 시작/정지·설정 저장이 막힌다.
// 셸이 /api/auth/me의 mode로 알려 준다. 모르면(예전 게이트웨이) 막지 않는다
let DEV = true;
export const DEV_ONLY_TITLE = tr("kit.012");
export function setMode(mode) { DEV = mode !== "operation"; }
export function isDevMode() { return DEV; }

// 마지막 명령(get_status 공통 칸 last_command, docs/command-path.md 5장): 누가 무엇을 보냈나
const FROM_KO = { screen: tr("kit.013") };
const HOW_KO = { declared: tr("kit.014"), auto: tr("kit.015"), config: tr("kit.016") };
export function inputRows(w) {
  const ins = (w && w.inputs) || {};
  return Object.keys(ins).sort().map((name) => {
    const x = ins[name];
    const parts = [x.from || tr("kit.017"), HOW_KO[x.how] || (x.how ? x.how : "")].filter(Boolean);
    if (x.error) parts.push(tr("kit.018") + x.error);
    else if (!x.how && !x.required) parts.push(tr("kit.019"));
    return [name + (x.required ? tr("kit.020") : ""), parts.join(" · ")];
  });
}

export function lastCommand(st) {
  const c = st && st.last_command;
  if (!c) return "—";
  const from = c.from ? (FROM_KO[c.from] || (c.from.startsWith("remote:") ? tr("kit.021") + c.from.slice(7) : c.from)) : tr("kit.022");
  const ok = c.ok === true ? tr("kit.023") : c.ok === false ? tr("kit.024") : tr("kit.025");
  return `${c.cmd} · ${from} · ${ok}`;
}

// 워커 설정 창을 여는 버튼(패널 머리·워커 표). 제품 모드면 null(panelHead·h가 null을 건너뜀)
export function settingsButton(dlg, title = tr("kit.016")) {
  if (PRODUCT) return null;
  return iconButton({ icon: "sliders", title, onClick: () => dlg.show() });
}

// 워커 머리의 공통 버튼: 자동 시작(전원 아이콘, 켜지면 강조), 시작/정지. 제품 모드면 빈 칸
export function workerControls(ctx, id, { startLabel = tr("kit.026"), stopLabel = tr("kit.027"), autostart = false } = {}) {
  if (PRODUCT) {
    const none = el("span", null);
    none.update = () => {};
    return none;
  }
  const auto = iconButton({ icon: "power", title: tr("kit.003") });
  const run = iconButton({ icon: "play", title: startLabel });
  // 가짜 장치 모드(워커 상태 sim, design.md 6.6.8): 실기와 헷갈리지 않게 머리에 "가상"
  const sim = el("span", "sim-badge", tr("kit.028"));
  sim.title = tr("kit.029");
  sim.hidden = true;
  const box = el("span", "seg", sim, autostart ? auto : null, run);
  box.update = (w) => {
    if (!w) return;
    sim.hidden = !(w.sim && w.actual_state === "running");
    const running = w.desired_state === "running";
    run.replaceChildren(icon(running ? "stop" : "play"));
    run.setName(running ? stopLabel : startLabel);
    run.className = "ib " + (running ? "danger" : "primary");
    run.onclick = () => ctx.act(running ? tr("kit.008") : tr("kit.030"), () => ctx.api("POST", `/workers/${id}/${running ? "stop" : "start"}`));
    run.disabled = !DEV;
    if (!DEV) run.setName((running ? stopLabel : startLabel) + ": " + DEV_ONLY_TITLE);
    auto.setOn(!!w.autostart);
    auto.disabled = !DEV;
    auto.setName(w.autostart ? tr("kit.031") : tr("kit.032"));
    auto.onclick = () => ctx.act(tr("kit.005"), () => ctx.api("PUT", `/workers/${id}/autostart`, { autostart: !w.autostart }));
  };
  return box;
}

export function meter(label) {
  const fill = el("span", "mtr-f");
  const val = el("span", "mtr-v", "—");
  const box = el("div", "mtr", el("span", "mtr-k", label), el("span", "mtr-b", fill), val);
  box.set = (pct, text) => {
    const p = pct === null || pct === undefined || Number.isNaN(pct) ? 0 : Math.max(0, Math.min(100, pct));
    fill.style.width = p + "%";
    fill.className = "mtr-f" + (p >= 90 ? " bad" : p >= 70 ? " warn" : "");
    val.textContent = text ?? (pct == null ? "—" : Math.round(p) + "%");
  };
  return box;
}

export function download(name, text, type = "text/csv") {
  const url = URL.createObjectURL(new Blob([text], { type }));
  const a = el("a");
  a.href = url;
  a.download = name;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

// ---- 워커 설정 폼: 워커 type 선언의 config_schema로 그린다 (design.md 6.10) -------------------------
// 검사 규칙은 Manager(workspace_manager/schema.py)와 같다. 저장할 때 Manager가 같은 스키마로 다시 검사한다.
// 스키마에 없는 키(내부 값)는 폼에 나오지 않고 저장할 때 그대로 간다. 빈 칸 = 키를 지움(워커 기본값)
// 묶음에 "section": "<모듈>"이 있으면 그 칸들은 config["<모듈>"] 안에 있다(워커 모듈 구조, 경로 "<모듈>.<키>")
// 설정은 워커 폴더의 프리셋 파일(presets/<이름>.json, 깃)에 있다(design.md 6.3.1). 프리셋 고르기 = 칸을 그 파일 값으로 채우기만
// (워커는 그대로). 적용 = 칸 값으로 반영(파일은 그대로, 고른 프리셋이 다르면 그것을 사용 중으로) / 저장 = 고른 프리셋 파일에 쓰고 반영 /
// 새 이름으로 저장 / 이름 바꾸기 / 삭제. 창을 닫으면 적용 안 한 칸 값은 버림(다시 열면 지금 값). 칸 설명은 이름 옆 ⓘ(툴팁)

const optName = (o) => (Array.isArray(o) ? tr(String(o[1])) : String(o));  // 선택지 이름은 언어팩 아이디(워커 팩)
const presetShown = (x) => (!x || !x.label || (x.name === "default" && x.label === "default") ? tr("kit.preset_default") : tr(x.label));  // 프리셋 이름(I6)
const clone = (v) => (v === undefined ? undefined : JSON.parse(JSON.stringify(v)));
const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);
const groupsOf = (schema) => (schema && schema.groups) || [];

// 입력 글자 → 값. 숫자 칸에 숫자가 아닌 글자는 그대로 두어 오류로 보여 준다
function parseInput(raw, numType) {
  const s = raw.trim();
  if (s === "") return undefined;
  if (numType === "int" || numType === "number") { const n = Number(s); return Number.isFinite(n) ? n : s; }
  return s;
}

export function workerSettings(ctx, id, { title = tr("kit.016"), before = [], after = [] } = {}) {
  if (PRODUCT) return { show() {}, update() {}, dispose() {} };  // 제품 모드: 설정 잠김(창 없음, 스키마도 안 읽음)
  const st = { schema: null, liveKeys: [], saved: {}, current: {}, draft: {}, version: 0, worker: null,
               preset: null, sel: null, presets: [], temp: false, files: null,
               rows: {}, top: {}, serverErrs: {}, openItems: new Set() };
  const auto = autostartRow(ctx, id);
  const form = el("div", "cfg");
  const extraErr = el("div", "cfg-err");
  const status = el("span", "hint");
  // 프리셋 줄: 고르기(칸만 그 프리셋 값으로) + 새 이름으로 저장 / 이름 바꾸기 / 삭제(아이콘만, 뜻은 툴팁)
  const presetSel = el("select", null);
  presetSel.addEventListener("change", () => selectPreset(presetSel.value));
  const saveAs = iconButton({ icon: "plus", title: tr("kit.054"), onClick: () => savePresetAs() });
  const rename = iconButton({ icon: "wrench", title: tr("kit.055"), onClick: () => renamePreset() });
  const del = iconButton({ icon: "trash", title: tr("kit.056"), onClick: () => deletePreset() });
  const presetBox = section({ title: tr("kit.057") }, el("div", "cfg-prow", presetSel, saveAs, rename, del));
  const applyBtn = iconButton({ icon: "play", label: tr("kit.061"), title: tr("kit.062"), onClick: () => save(false) });
  const saveBtn = iconButton({ icon: "check", label: tr("kit.063"), kind: "primary", title: tr("kit.064"), onClick: () => save(true) });
  const foot = el("div", "cfg-foot", status, el("span", "spacer"), applyBtn, saveBtn);
  const d = dialog(title, section({ title: tr("kit.065") }, auto), presetBox, ...before, form, extraErr, foot, ...after);

  // 프리셋 값(파일). 고른 것이 사용 중이면 저장된 값(st.saved), 아니면 목록에 온 그 파일 값
  const presetCfg = (name) => (name === st.preset ? st.saved : fill(clone((st.presets.find((x) => x.name === name) || {}).config || {})));
  const switching = () => st.sel !== null && st.sel !== st.preset;
  const sectionObj = (cfg, g) => (g.section ? cfg[g.section] || {} : cfg);
  // 모듈 칸이 아직 없으면 빈 객체로 둔다(입력하면 그 안에 들어간다. 바뀐 것으로 보지 않음)
  const fill = (cfg) => groupsOf(st.schema).reduce((c, g) => ((g.section && (typeof c[g.section] !== "object" || c[g.section] === null)) && (c[g.section] = {}), c), cfg);
  const errors = () => {
    const errs = {};
    for (const g of groupsOf(st.schema)) {
      const obj = sectionObj(st.draft, g);
      if (typeof obj !== "object" || Array.isArray(obj)) { errs[g.section] = tr("kit.066"); continue; }
      checkObject(g.fields || [], obj, g.section ? g.section + "." : "", errs);
    }
    return Object.assign(errs, st.serverErrs);
  };
  // 바뀐 칸 경로("<키>" 또는 "<모듈>.<키>"). 기준: base(기본은 고른 프리셋의 파일 값)
  const changedKeys = (base = presetCfg(st.sel)) => groupsOf(st.schema).flatMap((g) => (g.fields || [])
    .filter((f) => !same(sectionObj(base, g)[f.key], sectionObj(st.draft, g)[f.key]))
    .map((f) => (g.section ? g.section + "." : "") + f.key));

  function edited() { st.serverErrs = {}; refresh(); }

  function refresh() {
    const errs = errors();
    const used = new Set();
    for (const [path, r] of Object.entries(st.rows)) {
      const m = errs[path] || "";
      if (m) used.add(path);
      r.err.textContent = m;
      r.row.classList.toggle("bad", !!m);
      if (r.show) r.row.hidden = !r.show();
    }
    for (const d of form.querySelectorAll("details.cfg-adv")) d.hidden = ![...d.querySelectorAll(".cfg-row")].some((r) => !r.hidden);  // 보일 칸이 없으면 "고급"도 숨김
    // 칸이 없는 오류(목록 항목 전체 등)는 폼 아래 한 줄로
    extraErr.textContent = Object.entries(errs).filter(([p]) => !used.has(p)).map(([p, m]) => `${p}: ${m}`).join(" · ");
    const changed = changedKeys();
    for (const [k, row] of Object.entries(st.top)) row.classList.toggle("chg", changed.includes(k));
    const pending = changedKeys(st.current);  // 워커가 지금 쓰는 값과 다른 칸
    const live = pending.length && pending.every((k) => st.liveKeys.includes(k));
    const n = Object.keys(errs).length;
    const label = presetShown(st.presets.find((x) => x.name === st.sel) || { label: st.sel });
    status.textContent = n ? tr("kit.067", n)
      : (switching() ? tr("kit.122", label) : `${changed.length ? tr("kit.068", changed.length) : tr("kit.069", label)}`)
        + (pending.length ? tr("kit.072", live ? tr("kit.070") : tr("kit.071")) : "")
        + (st.temp && !switching() ? tr("kit.073") : "");
    status.className = n ? "hint bad" : st.temp || switching() ? "hint warn" : "hint";
  }

  // 칸 한 줄. holder(): 값을 가진 객체(설정 전체 또는 목록 항목)
  function scalarRow(f, holder, path, isTop) {
    const cur = holder()[f.key];
    let input, control;
    if (f.type === "bool") {
      input = el("input");
      input.type = "checkbox";
      input.checked = cur ?? f.default ?? false;
      input.addEventListener("change", () => { holder()[f.key] = input.checked; edited(); });
      control = el("label", "switch", input);
    } else if (f.type === "enum") {
      const opts = f.options || [];
      // 기본값이 있으면 그 값이 골라진 채로(가짜 "기본 (…)" 줄 없음). 기본값이 없는 칸만 "비움" 줄
      const defIdx = opts.findIndex((o) => optVal(o) === f.default);
      const none = defIdx < 0 ? Object.assign(el("option", null, f.empty_label ? tr(f.empty_label) : tr("kit.075")), { value: "" }) : null;
      input = el("select", null, none, ...opts.map((o, i) => { const op = el("option", null, optName(o)); op.value = String(i); return op; }));
      const idx = opts.findIndex((o) => optVal(o) === cur);
      input.value = idx >= 0 ? String(idx) : defIdx >= 0 ? String(defIdx) : "";
      input.addEventListener("change", () => {
        if (input.value === "") delete holder()[f.key]; else holder()[f.key] = optVal(opts[+input.value]);
        edited();
      });
      control = input;
    } else {
      input = el("input");
      input.type = "text";
      if (f.type === "int" || f.type === "number") input.inputMode = "decimal";
      input.value = cur === undefined || cur === null ? "" : String(cur);
      input.placeholder = f.default !== undefined ? String(f.default) : tr(f.placeholder || f.empty_label || "");
      if (f.format === "worker_id") {
        // 워커 간 통신 상대: 이 보드의 워커 id를 고를 수 있게(직접 써도 됨)
        const dl = el("datalist", null, ...Object.keys((ctx.state() || {}).byId || {}).filter((x) => x !== id)
          .map((x) => { const o = el("option", null); o.value = x; return o; }));
        dl.id = `wid-${id}-${path}`.replace(/[^A-Za-z0-9_-]/g, "_");
        input.setAttribute("list", dl.id);
        control = el("span", null, input, dl);
      }
      input.addEventListener("input", () => {
        const v = parseInput(input.value, f.type);
        if (v === undefined) delete holder()[f.key]; else holder()[f.key] = v;
        edited();
      });
      control = control || input;
    }
    const err = el("div", "cfg-err");
    const row = el("div", "cfg-row",
      el("label", "cfg-k", f.label ? tr(f.label) : f.key, f.required ? " *" : "", f.hint ? infoDot(tr(f.hint)) : null),
      el("div", "cfg-v", control, f.unit ? el("span", "frm-u", f.unit) : null), err);
    // show_if {칸: [값...]}: 같은 모듈 칸의 그 칸 값(없으면 기본값)이 목록에 있을 때만 보임(예: 암호 방식을 고르면 키 칸)
    const base = path.slice(0, path.length - f.key.length), show = f.show_if && (() => Object.entries(f.show_if).every(([k, vs]) => vs.includes(holder()[k] ?? st.defaults[base + k])));
    st.rows[path] = { row, err, show, has: () => holder()[f.key] !== undefined };
    if (isTop) st.top[path] = row;
    return row;
  }

  function mapEditor(f, holder, path, isTop) {
    const map = () => (holder()[f.key] && typeof holder()[f.key] === "object" ? holder()[f.key] : null);
    const rows = Object.entries(map() || {}).map(([name, v]) => {
      const key = el("input");
      key.value = name;
      key.placeholder = f.key_label || tr("kit.078");
      const val = el("input");
      val.value = String(v);
      val.inputMode = "decimal";
      key.addEventListener("change", () => {  // 이름 바꾸기: 순서를 지키며 새 객체로
        const out = {};
        for (const [k, x] of Object.entries(map())) out[k === name ? key.value.trim() : k] = x;
        holder()[f.key] = out;
        render();
      });
      val.addEventListener("input", () => { map()[name] = parseInput(val.value, f.value_type) ?? ""; edited(); });
      const del = iconButton({ icon: "trash", title: tr("kit.079"), onClick: () => {
        delete map()[name];
        if (!Object.keys(map()).length) delete holder()[f.key];
        render();
      } });
      const err = el("div", "cfg-err");
      const r = el("div", "cfg-mrow", key, val, f.unit ? el("span", "frm-u", f.unit) : null, del, err);
      st.rows[`${path}.${name}`] = { row: r, err, has: () => true };
      return r;
    });
    const add = iconButton({ icon: "plus", label: tr("kit.080"), onClick: () => {
      if (!map()) holder()[f.key] = {};
      if (!("" in map())) map()[""] = f.min ?? 0;
      render();
    } });
    const err = el("div", "cfg-err");
    const row = el("div", "cfg-row",
      el("label", "cfg-k", f.label ? tr(f.label) : f.key, f.hint ? infoDot(tr(f.hint)) : null),
      el("div", "cfg-map", ...rows, el("div", "cfg-mrow", add)), err);
    st.rows[path] = { row, err, has: () => holder()[f.key] !== undefined };
    if (isTop) st.top[path] = row;
    return row;
  }

  function listEditor(f, holder, path, isTop) {
    const arr = Array.isArray(holder()[f.key]) ? holder()[f.key] : [];
    const label = f.item_label || tr("kit.081");
    const second = (f.fields || []).find((x) => x.required && x.key !== f.item_key);
    const cards = arr.map((item, i) => {
      const p = `${path}[${i}]`;
      const del = iconButton({ icon: "trash", title: tr("kit.082", label), onClick: (e) => {
        e.preventDefault();
        arr.splice(i, 1);
        if (!arr.length) delete holder()[f.key];
        st.openItems.delete(p);
        render();
      } });
      const card = el("details", "cfg-item",
        el("summary", "cfg-sum", el("span", "cfg-sum-t", item[f.item_key] || tr("kit.083", label)),
          el("span", "cfg-sum-d", second && item[second.key] ? String(item[second.key]) : ""), del),
        el("div", "cfg-in", ...fieldRows(f.fields || [], () => item, p + ".", false)));
      card.open = st.openItems.has(p);
      card.addEventListener("toggle", () => { if (card.open) st.openItems.add(p); else st.openItems.delete(p); });
      return card;
    });
    const add = iconButton({ icon: "plus", label: tr("kit.084", label), onClick: () => {
      if (!Array.isArray(holder()[f.key])) holder()[f.key] = [];
      const list = holder()[f.key];
      const item = {};
      if (f.item_key) {
        let n = list.length + 1;
        while (list.some((x) => x[f.item_key] === `new${n}`)) n++;
        item[f.item_key] = `new${n}`;
      }
      list.push(item);
      st.openItems.add(`${path}[${list.length - 1}]`);
      render();
    } });
    const err = el("div", "cfg-err");
    const row = el("div", "cfg-list", ...cards, el("div", "cfg-mrow", add, f.hint ? infoDot(tr(f.hint)) : null), err);
    st.rows[path] = { row, err, has: () => holder()[f.key] !== undefined };
    if (isTop) st.top[path] = row;
    return row;
  }

  function fieldRow(f, holder, path, isTop) {
    if (f.type === "list") return listEditor(f, holder, path, isTop);
    if (f.type === "map") return mapEditor(f, holder, path, isTop);
    return scalarRow(f, holder, path, isTop);
  }

  function folding(key, summary, rows, cls = "cfg-adv", body = "cfg-in") {
    const det = el("details", cls, el("summary", null, summary), el("div", body, ...rows));
    det.open = st.openItems.has(key);
    det.addEventListener("toggle", () => { if (det.open) st.openItems.add(key); else st.openItems.delete(key); });
    return det;
  }

  // 칸 목록 → 줄들. advanced 칸은 접힌 "고급" 안으로
  function fieldRows(fields, holder, prefix, isTop) {
    const basic = fields.filter((f) => !f.advanced), adv = fields.filter((f) => f.advanced);
    const out = basic.map((f) => fieldRow(f, holder, prefix + f.key, isTop));
    if (adv.length) out.push(folding("adv:" + prefix, tr("kit.085", adv.length), adv.map((f) => fieldRow(f, holder, prefix + f.key, isTop))));
    return out;
  }

  function render() {
    st.rows = {};
    st.top = {};
    foot.style.display = st.schema ? "" : "none";
    if (!st.schema) return form.replaceChildren(section({ title: tr("kit.016"), hint: tr("kit.086") }));
    // 묶음 설명은 제목 옆 ⓘ. 고급 묶음(추가 설정)은 같은 모듈 칸 상자 안 "고급"에 접어 둠(join한 상자 포함). 상자가 없으면 그 묶음 이름으로 상자
    const titled = (g) => (g.hint ? el("span", null, tr(g.title || ""), infoDot(tr(g.hint))) : tr(g.title || ""));
    const groups = st.schema.groups || [], basic = groups.filter((g) => !g.advanced), adv = groups.filter((g) => g.advanced);
    const holderOf = (g) => (g.section ? () => st.draft[g.section] : () => st.draft), prefixOf = (g) => (g.section ? g.section + "." : "");
    st.defaults = Object.fromEntries(groups.flatMap((g) => (g.fields || []).map((f) => [prefixOf(g) + f.key, f.default])));  // show_if가 봄
    const out = [], boxOf = {}, extra = new Map();  // join: 앞 묶음 상자에 이어 붙임(설정 칸 위치는 그대로, 화면에서만 한 묶음)
    for (const g of basic) { const rows = fieldRows(g.fields || [], holderOf(g), prefixOf(g), true), prev = out[out.length - 1];
      if (g.join && prev) prev.querySelector(".dsec-b").append(el("div", "cfg-sub", titled(g)), ...rows); else out.push(section({ title: titled(g) }, ...rows));
      boxOf[g.section || ""] = out[out.length - 1]; }
    for (const g of adv) { const at = g.into || g.section || ""; let box = boxOf[at];  // into: 다른 모듈 칸 상자의 고급에
      if (!box) out.push(box = boxOf[at] = section({ title: titled(g) }));
      const e = extra.get(box) || { key: g.section, n: 0, groups: [] }; extra.set(box, e); e.n += (g.fields || []).length;
      e.groups.push([g, (g.fields || []).map((f) => fieldRow(f, holderOf(g), prefixOf(g) + f.key, true))]); }
    for (const [box, e] of extra) box.querySelector(".dsec-b").append(folding("adv:" + e.key, tr("kit.085", e.n),  // 묶음이 둘 이상이면 소제목
      e.groups.flatMap(([g, rows]) => (e.groups.length > 1 ? [el("div", "cfg-sub", titled(g)), ...rows] : rows))));
    form.replaceChildren(...out);
    refresh();
  }

  function renderPresets() {
    // 사용 중인 것에 ●. 파일 경로는 고르기 칸 툴팁으로
    presetSel.replaceChildren(...st.presets.map((x) => Object.assign(el("option", null, (x.name === st.preset ? "● " : "") + presetShown(x)
      + (x.unreadable ? " " + tr("kit.preset_unreadable") : "")), { value: x.name, disabled: !!x.unreadable })));
    if (!st.presets.some((x) => x.name === st.preset)) {  // 파일이 아직 없는 프리셋(type 기본값으로 도는 중)
      const o = el("option", null, "● " + tr("kit.088", st.preset));
      o.value = st.preset;
      presetSel.prepend(o);
    }
    presetSel.value = st.sel;
    presetSel.title = st.files ? tr("kit.089", st.files, st.sel) : "";
    del.disabled = st.presets.length <= 1;
  }

  // 409: 다른 화면·도구가 먼저 바꿨다. 고친 칸은 그대로 두고 알린다(다시 열면 새 값)
  const CHANGED_ELSEWHERE = tr("kit.090");

  async function load() {
    const [s, c] = await Promise.all([ctx.api("GET", `/workers/${id}/schema`), ctx.api("GET", `/workers/${id}/config`)]);
    addTexts(s.texts);  // 워커 설정 스키마 글(아이디)의 팩
    st.schema = s.schema;  // presets {title, fixed}: 워커가 프리셋 칸 이름을 바꾸고(예: 모드), fixed면 추가·이름 바꾸기·삭제를 숨김
    const pm = st.schema.presets || {}; presetBox.querySelector(".dsec-t").firstChild.textContent = tr(pm.title || "kit.057"); for (const b of [saveAs, rename, del]) b.hidden = !!pm.fixed;
    st.liveKeys = s.live_keys || [];
    st.saved = fill(c.saved || c.config || {});
    st.current = fill(c.config || {});
    st.draft = clone(st.current);
    st.version = c.config_version;
    st.preset = c.preset || "default";
    st.sel = st.preset;
    st.presets = c.presets || [];
    st.temp = !!c.temp; st.files = c.files;
    st.serverErrs = tr.fields(c.config_errors);  // 파일을 직접 고쳐 스키마에 안 맞는 값
    renderPresets();
    render();
  }

  const running = () => st.worker && st.worker.actual_state === "running";

  // 프리셋 고르기: 칸만 그 프리셋 파일 값으로 채움(워커는 그대로, 적용·저장해야 반영)
  function selectPreset(name) {
    st.sel = name;
    st.draft = clone(presetCfg(name));
    st.serverErrs = {};
    renderPresets();
    render();
  }

  async function savePresetAs() {
    if (Object.keys(errors()).length) { ctx.toast(tr("kit.096"), "bad"); return; }
    const label = prompt(tr("kit.097"));
    if (!label) return;
    let name = prompt(tr("kit.098"), label.toLowerCase().replace(/[^a-z0-9_-]+/g, "-").replace(/^-+|-+$/g, "") || "preset");
    if (!name) return;
    name = name.trim();
    try {
      await ctx.api("POST", `/workers/${id}/presets`, { name, label, config: st.draft }, { ifVersion: st.version });
      ctx.toast(tr("kit.099", label), "ok");
      await load();
    } catch (e) { ctx.toast(tr("kit.100") + (e.status === 409 ? CHANGED_ELSEWHERE : e.message), "bad"); }
  }

  async function renamePreset() {
    const cur = st.presets.find((x) => x.name === st.sel);  // 고른 프리셋
    if (!cur) { ctx.toast(tr("kit.101")); return; }
    const label = prompt(tr("kit.102"), cur.label);
    if (!label) return;
    const name = prompt(tr("kit.103"), cur.name);
    if (!name) return;
    try {
      await ctx.api("PUT", `/workers/${id}/presets/${cur.name}`, { name: name.trim(), label });
      ctx.toast(tr("kit.104"), "ok");
      await load();
    } catch (e) { ctx.toast(tr("kit.105") + e.message, "bad"); }
  }

  async function deletePreset() {
    const others = st.presets.filter((x) => x.name !== st.preset);
    if (!others.length) { ctx.toast(tr("kit.106")); return; }
    const name = prompt(tr("kit.107", st.preset, others.map((x) => `${x.name}(${x.label})`).join(", ")));
    if (!name) return;
    if (!confirm(tr("kit.108", name))) return;
    try {
      await ctx.api("DELETE", `/workers/${id}/presets/${name.trim()}`);
      ctx.toast(tr("kit.109"), "ok");
      await load();
    } catch (e) { ctx.toast(tr("kit.110") + e.message, "bad"); }
  }

  async function save(persist) {
    const errs = errors();
    const n = Object.keys(errs).length;
    if (n) {
      ctx.toast(tr("kit.111", n), "bad");
      const first = Object.keys(errs).find((p) => st.rows[p]);
      if (first) st.rows[first].row.scrollIntoView({ block: "center" });
      return;
    }
    const pending = changedKeys(st.current);
    const sw = switching();
    if (!sw && !persist && !pending.length && same(st.current, st.draft)) { ctx.toast(tr("kit.112")); return; }
    if (!sw && persist && !st.temp && !changedKeys().length && same(st.saved, st.draft)
        && st.presets.some((x) => x.name === st.preset)) { ctx.toast(tr("kit.113")); return; }
    const live = pending.every((k) => st.liveKeys.includes(k));
    if (running() && pending.length && !live
        && !confirm(tr("kit.115", pending.length, persist ? tr("kit.114") : ""))) return;
    try {
      // 읽은 판을 같이 보낸다: 그새 다른 화면·도구가 바꿨으면 덮지 않고 409. 다른 프리셋을 골랐으면 그 프리셋으로 바꿔서
      const base = sw ? `/workers/${id}/presets/${st.sel}` : `/workers/${id}`;
      if (persist) await ctx.api("PUT", `${base}/config`, st.draft, { ifVersion: st.version });
      else await ctx.api("POST", sw ? `${base}/apply` : `${base}/config/apply`, st.draft, { ifVersion: st.version });
      ctx.toast(persist ? tr("kit.116") : tr("kit.117"), "ok");
      await load();
    } catch (e) {
      st.serverErrs = tr.fields(e.detail && e.detail.fields);
      refresh();
      ctx.toast((persist ? tr("kit.063") : tr("kit.061")) + tr("kit.118") + (e.status === 409 ? CHANGED_ELSEWHERE : e.message), "bad");
    }
  }

  const showDialog = d.show;
  d.show = () => {
    showDialog();
    if (!st.schema) { form.replaceChildren(el("div", "hint", tr("kit.119"))); foot.style.display = "none"; }
    load().catch((e) => {
      form.replaceChildren(section({ title: tr("kit.016"), hint: tr("kit.120") + e.message }));
      foot.style.display = "none";
    });
  };
  d.update = (w) => {
    if (!w) return;
    st.worker = w;
    auto.update(w);
    // 운용 모드: 보기만(저장·적용·프리셋 바꾸기는 개발 모드에서)
    for (const b of [saveBtn, applyBtn]) { b.disabled = !DEV; if (!DEV) b.title = DEV_ONLY_TITLE; }
    presetSel.disabled = !DEV;
    if (!DEV && !status.textContent) status.textContent = tr("kit.121");
    if (DEV && status.textContent === tr("kit.121")) status.textContent = "";
  };
  return d;
}
