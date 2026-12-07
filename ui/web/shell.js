// 워크스페이스 UI 틀: 왼쪽 패널 목록, 상단 상태줄, 주기 갱신, 패널 불러오기.
//
// 패널 = web/panels/<이름>/ 폴더 하나 (README "패널 추가").
//   panel.json  {"title", "group", "order", "worker_types"?: [워커 type...]}
//   panel.js    export default { mount(el, ctx), update(state, ctx), unmount?() }
// worker_types가 있으면 보드에 그 type 워커가 있을 때마다 왼쪽 목록에 항목이 하나씩 생기고,
// ctx.workerId로 어느 워커인지 받는다.
// 실시간 값은 ctx.stream(id, hz, onLine) → 끊기 함수(streams.js: 화면 하나에 스트림 연결 하나, docs/stream-mux.md).
// mount에서 부르고 unmount에서 돌려받은 함수를 부른다(빠뜨려도 셸이 패널을 내릴 때 끊는다).

import { t as tr, addPanelPack, addTexts } from "/i18n.js";
import * as ui from "/kit.js";
import * as sys from "/system.js";
import * as streams from "/streams.js";
import * as tip from "/tip.js";

const HISTORY = 180;          // 워커별 지표 기록 개수(그래프용)
const nav = document.getElementById("nav");
const main = document.getElementById("main");
tip.install();                // title 툴팁을 공용 모양으로(tip.js)

let panels = [];              // panel.json 목록
const modules = {};           // id → 불러온 panel.js
let state = { system: null, workers: [], byId: {}, connected: false, error: null, ui: null };
const history = {};           // workerId → [{t, actual_state, metrics, resources}]
let current = null;           // {key, panel, workerId, mod, ctx, offs}
let refreshMs = 1000;

// ---- 공용 도구 (패널이 ctx로 받는다) --------------------------------------------------

// 신분 확인(게이트웨이 GET /api/auth/me, docs/gateway.md 3장): {auth: "on"|"off", name, role, mode}.
// auth on인데 세션이 없으면 로그인 창을 먼저 띄운다. 이 엔드포인트가 없는 REST(Python 판)면 auth "none"
let auth = null;
const ROLE_KO = { viewer: tr("shell.001"), operator: tr("shell.002"), maintainer: tr("shell.003") };

async function loadAuth() {
  let r;
  try { r = await fetch("/api/auth/me"); } catch { return "down"; }
  if (r.status === 404) { auth = { auth: "none" }; return "ok"; }
  let data = null;
  try { data = await r.json(); } catch { /* 빈 답 */ }
  if (r.status === 401 && data && data.auth === "on") { auth = { auth: "on" }; return "login"; }
  if (r.status === 401) { auth = { auth: "none" }; return "ok"; }  // 토큰 판(WORKSPACE_REST_TOKEN): 아래 needToken이 묻는다
  if (r.status === 503) return "unavailable";  // 제품 모드인데 사용자가 없음
  if (!r.ok || !data) { auth = { auth: "none" }; return "ok"; }
  auth = data;
  return "ok";
}

// 세션이 끝났으면(12시간 쉼, 비밀번호 바꿈 등) 다시 불러와 로그인 창으로
function sessionLost(r) {
  if (r.status !== 401 || !auth || auth.auth !== "on") return false;
  location.reload();
  return true;
}

function showLogin(message) {
  nav.textContent = "";
  const name = h("input", { type: "text", autocomplete: "username", placeholder: tr("shell.004") });
  const pass = h("input", { type: "password", autocomplete: "current-password", placeholder: tr("shell.005") });
  // 다중 인증을 고른 계정(서버가 otp_required): 코드 칸을 보이고 다시
  const otp = h("input", { type: "text", inputmode: "numeric", autocomplete: "one-time-code", maxlength: "6",
    placeholder: tr("shell.036"), "aria-label": tr("shell.036") });
  const otpRow = ui.formRows([[tr("shell.036"), otp]]);
  let needOtp = false;
  otpRow.style.display = "none";
  const note = h("div", { class: "hint mt-snug" }, message || tr("shell.006"));
  const submit = async () => {
    if (!name.value || !pass.value) { note.textContent = tr("shell.007"); return; }
    let r;
    try {
      const body = { name: name.value.trim(), password: pass.value };
      if (needOtp && otp.value) body.otp = otp.value.trim();
      r = await fetch("/api/auth/login", { method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body) });
    } catch { note.textContent = tr("shell.008"); return; }
    if (r.ok) { location.reload(); return; }
    let code = "";
    try { code = ((await r.json()).error || {}).code || ""; } catch { /* 빈 답 */ }
    if (code === "otp_required") {
      needOtp = true;
      otpRow.style.display = "";
      note.textContent = tr("shell.037");
      otp.focus();
      return;
    }
    otp.value = "";
    if (!needOtp) pass.value = "";
    note.textContent = r.status === 429 ? tr("shell.009")
      : r.status === 401 ? (needOtp ? tr("shell.038") : tr("shell.010")) : tr("shell.011", r.status);
  };
  for (const i of [name, pass, otp]) i.addEventListener("keydown", (e) => { if (e.key === "Enter") submit(); });
  main.replaceChildren(h("div", { class: "login" },
    ui.card(tr("shell.012"), ui.formRows([[tr("shell.004"), name], [tr("shell.005"), pass]]), otpRow, note,
      h("div", { class: "btnrow end mt-item" },
        ui.iconButton({ icon: "lock", label: tr("shell.012"), kind: "primary", onClick: submit })))));
  name.focus();
}

async function logout() {
  try { await fetch("/api/auth/logout", { method: "POST" }); } catch { /* 그래도 다시 불러옴 */ }
  location.reload();
}

// 머리: 개발·제품 표시(누를 것 없음), 사용자(역할)·로그아웃 또는 "인증 꺼짐"
let whoSig = "";
function renderWho() {
  const sig = JSON.stringify([auth, state.ui && state.ui.product]);
  if (sig === whoSig) return;
  whoSig = sig;
  const modeEl = document.getElementById("mode"), whoEl = document.getElementById("who");
  modeEl.replaceChildren();
  whoEl.replaceChildren();
  if (!auth || auth.auth === "none") return;
  // 배지 원칙(ui/README.md): 워크스페이스는 늘 개발·로그인 없음이라 따로 알리지 않는다. 운용 미리보기만 알림
  if (auth.mode === "operation" && !(state.ui && state.ui.product)) modeEl.appendChild(ui.pill("lock", tr("shell.013"), "warn"));
  if (auth.auth === "on" && auth.name) {  // 로그인을 넣은 제품: 누구인지 글자로 + 로그아웃
    whoEl.append(h("span", { class: "muted" }, `${auth.name} · ${ROLE_KO[auth.role] || auth.role}`),
      ui.iconButton({ icon: "power", title: tr("shell.014"), onClick: logout }));
  }
}

async function refreshAuth() {
  const prev = auth && auth.auth;
  const res = await loadAuth();
  if (res === "login" && prev === "on") { location.reload(); return; }  // 세션 끝남
  state.auth = auth;
  ui.setMode(auth && auth.mode);
  renderWho();
}

// 보드가 토큰을 요구하면(신분 확인 꺼짐 + WORKSPACE_REST_TOKEN) 한 번 묻고 쿠키에 둔다. 스트림(EventSource)도 쿠키로 간다
let askedToken = false;
function needToken(r) {
  if (sessionLost(r)) return true;
  if (r.status !== 401 || askedToken) return false;
  askedToken = true;
  const t = window.prompt(tr("shell.015"));
  if (t) {
    document.cookie = `workspace_token=${encodeURIComponent(t.trim())}; path=/; SameSite=Strict`;
    location.reload();
  }
  return true;
}

// 두 번 확인(docs/command-confirm.md): 워커 계약(GET /workers/{id}/io)의 명령 정의에 "confirm"이 있으면 보내기 전에 묻는다.
// 계약은 워커마다 한 번 읽어 30 s 기억. 모든 패널·자동 화면이 이 길(api)로 명령을 보내므로 패널은 할 일이 없다
const ioCache = {};
async function confirmText(id, cmd) {
  let c = ioCache[id];
  if (!c || Date.now() - c.at > 30000) {
    let io = null;
    try {
      const r = await fetch(`/api/board/workers/${encodeURIComponent(id)}/io`);
      if (r.ok) io = await r.json();
    } catch { /* 계약을 못 읽으면 묻지 않음(게이트웨이·워커 검사는 그대로) */ }
    const defs = {};
    const add = (cmds) => { for (const [k, v] of Object.entries(cmds || {})) defs[k] = v; };
    if (io) {
      add((io.common || {}).commands);
      add((io.self || {}).commands);
      for (const part of Object.values(io.includes || {})) add((part || {}).commands);
      for (const role of Object.values(io.provides || {})) add((role || {}).commands);
    }
    try {  // 계약의 확인 글은 아이디(I6): 그 워커의 팩(get_schema texts)으로 찾는다
      const r = await fetch(`/api/board/workers/${encodeURIComponent(id)}/schema`);
      if (r.ok) addTexts((await r.json()).texts);
    } catch { /* 팩이 없으면 아이디 그대로 */ }
    c = ioCache[id] = { at: Date.now(), defs };
  }
  const d = c.defs[cmd];
  return d && typeof d.confirm === "string" && d.confirm.trim() ? tr(d.confirm) : null;
}

// 같은 명령 한 번만(docs/command-path.md 4.3): 명령마다 request_id 를 붙이고, 답을 못 받고 끝난(504·망 오류) 같은 명령을
// 1분 안에 다시 누르면 같은 id 를 다시 쓴다 — 워커는 이미 한 것이면 기억한 답을, 아직 도는 중이면 in_progress 를 준다
const pendingIds = new Map();  // "<경로>\n<본문>" → { id, at }
const RETRY_KEEP_MS = 60000;
function requestIdFor(path, body) {
  const key = path + "\n" + JSON.stringify(body);
  const now = Date.now();
  for (const [k, v] of pendingIds) if (now - v.at > RETRY_KEEP_MS) pendingIds.delete(k);
  const old = pendingIds.get(key);
  const id = old ? old.id : (crypto.randomUUID ? crypto.randomUUID() : String(now) + Math.random().toString(16).slice(2));
  return { key, id };
}

// opts.ifVersion: 설정 쓰기에 화면이 읽은 config_version — 그새 다른 곳이 바꿨으면 409 conflict(err.status)
async function api(method, path, body, opts = {}) {
  const m = method === "POST" && /^\/workers\/([^/]+)\/command$/.exec(path);
  if (m && body && typeof body.cmd === "string") {
    const text = await confirmText(decodeURIComponent(m[1]), body.cmd);
    if (text && !window.confirm(`${text}\n\n(${decodeURIComponent(m[1])} · ${body.cmd})`)) {
      const err = new Error(tr("shell.016"));
      err.cancelled = true;
      throw err;
    }
    if (text) body = { ...body, confirmed: true };  // 게이트웨이도 확인 표시를 본다(없으면 428)
  }
  let once = null;
  if (m && body && typeof body.cmd === "string" && !body.request_id) {
    once = requestIdFor(path, body);
    body = { ...body, request_id: once.id };
  }
  let r;
  try {
    r = await fetch("/api/board" + path, {
      method,
      headers: { "Content-Type": "application/json", ...(opts.ifVersion != null ? { "If-Match": String(opts.ifVersion) } : {}) },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  } catch (e) {
    if (once) pendingIds.set(once.key, { id: once.id, at: Date.now() });  // 닿았는지 모름: 다시 누르면 같은 id
    throw e;
  }
  if (once) {
    if (r.status === 504) pendingIds.set(once.key, { id: once.id, at: Date.now() });  // 답 없음: 워커는 했을 수 있다
    else pendingIds.delete(once.key);
  }
  needToken(r);
  // 워크스페이스(개발)는 명령 조건이 안 맞아도 보내고 알려 준다(docs/modes.md 3장)
  const adv = r.headers.get("X-Workspace-Advisory");
  if (adv) {
    let m = adv;
    try { m = JSON.parse(adv).message || adv; } catch { /* 그대로 */ }
    toast(tr("shell.017") + m, "warn");
  }
  const text = await r.text();
  let data = null;
  try { data = text ? JSON.parse(text) : null; } catch { data = { error: { message: text } }; }
  if (!r.ok) {
    // 운용 모드에서 막힘(docs/command-path.md 3장): 무엇을 하면 되는지 알려 준다
    if (r.status === 403 && data && data.need === "development") {
      const err = new Error(ui.DEV_ONLY_TITLE);
      err.detail = data.error;
      throw err;
    }
    // 화면 글은 오류 코드의 언어팩 글(err.<code>), 서버의 영어 설명은 뒤에 붙여 자세히(아이디가 없는 서버 글, I6)
    const e0 = data && data.error;
    const head = e0 && e0.code && tr.has("err." + e0.code) ? tr("err." + e0.code) : "";
    const err = new Error((head && e0.message ? head + ": " + e0.message : head || (e0 && (e0.message || e0.code))) || r.status);
    err.status = r.status;
    err.detail = data && data.error;  // 설정 검사 오류는 detail.fields {경로: 메시지}
    throw err;
  }
  return data;
}

async function remote(name, params = {}) {
  const r = await fetch("/api/remote/" + name + "?" + new URLSearchParams(params));
  needToken(r);
  const data = await r.json();
  if (!r.ok || !data.ok) throw new Error(data.error || r.status);
  return data.lines;
}

// 보드는 설정 전체를 바꾼다(PUT). 지금 설정을 읽어 바꾼 값만 합쳐 보낸다. null이면 그 키를 지움(기본값)
// 키는 맨 위 키("watchdog_sec") 또는 모듈 칸 경로("gimbal.center_yaw" → config.gimbal.center_yaw). 모듈 칸 설정은
// 경로로 써야 한다: 맨 위에 쓰면 워커가 읽지 않는다(design.md 6.10 묶음 section)
function mergeChanges(config, changes) {
  const cfg = { ...config };
  for (const [key, v] of Object.entries(changes)) {
    const dot = key.indexOf(".");
    const del = v === null || v === undefined || v === "";
    if (dot < 0) {
      if (del) delete cfg[key]; else cfg[key] = v;
      continue;
    }
    const sec = key.slice(0, dot), sub = key.slice(dot + 1);
    const part = { ...(cfg[sec] && typeof cfg[sec] === "object" ? cfg[sec] : {}) };
    if (del) delete part[sub]; else part[sub] = v;
    if (Object.keys(part).length) cfg[sec] = part; else delete cfg[sec];
  }
  return cfg;
}

async function mergeConfig(id, changes) {
  const cur = await api("GET", `/workers/${id}/config`);
  return api("PUT", `/workers/${id}/config`, mergeChanges(cur.config, changes), { ifVersion: cur.config_version });
}

// 알림은 popover(맨 위 층)로 띄운다 — 설정 창 같은 모달(dialog.showModal)이 열려 있어도 그 위에 보이게.
// 새 알림마다 다시 띄워(hide → show) 나중에 열린 모달보다도 위로 올린다. 다 사라지면 닫음
function toast(msg, kind = "") {
  const box = document.getElementById("toasts");
  const t = document.createElement("div");
  t.className = "toast " + kind;
  t.textContent = msg;
  box.appendChild(t);
  raiseToasts(box);
  setTimeout(() => {
    t.remove();
    if (!box.childElementCount && box.hidePopover && box.matches(":popover-open")) box.hidePopover();
  }, kind === "ok" ? 2000 : 4000);  // 성공 2초, 실패·경고 4초
}
function raiseToasts(box) {
  if (!box.showPopover) return;  // popover가 없는 브라우저: 예전처럼 화면 위(z-index)
  try {
    if (box.matches(":popover-open")) box.hidePopover();
    box.showPopover();
  } catch { /* 이미 닫히는 중 등 — 다음 알림 때 다시 */ }
}

// 명령 실행 + 결과 알림. 성공하면 바로 상태를 다시 읽는다
async function act(label, fn) {
  try { await fn(); toast(label + tr("shell.018"), "ok"); poll(); refreshAuth(); }
  catch (e) { if (!e.cancelled) toast(label + tr("shell.019") + e.message, "bad"); }  // 두 번 확인에서 취소: 알림 없음
}

function h(tag, attrs = {}, ...children) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (k === "class") el.className = v;
    else if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else if (v !== false && v !== null && v !== undefined) el.setAttribute(k, v === true ? "" : v);
  }
  for (const c of children.flat()) {
    if (c === null || c === undefined || c === false) continue;
    el.appendChild(c instanceof Node ? c : document.createTextNode(String(c)));
  }
  return el;
}

function fmt(v, digits = 0, unit = "") {
  if (v === null || v === undefined || Number.isNaN(v)) return "—";
  return (typeof v === "number" ? v.toFixed(digits) : v) + unit;
}

function stateBadge(s) { return h("span", { class: "badge st-" + (s || "idle") }, s || "—"); }

// 작은 꺾은선. values: 숫자 배열(null은 끊김)
function spark(canvas, values, { min = 0, max = null, color = "#3b82f6" } = {}) {
  const dpr = window.devicePixelRatio || 1;
  const w = canvas.clientWidth, hgt = canvas.clientHeight;
  if (!w || !hgt) return;
  canvas.width = w * dpr; canvas.height = hgt * dpr;
  const g = canvas.getContext("2d");
  g.scale(dpr, dpr);
  g.clearRect(0, 0, w, hgt);
  const nums = values.filter((v) => typeof v === "number");
  if (!nums.length) return;
  const hi = max ?? Math.max(...nums, min + 1e-9);
  const lo = min ?? Math.min(...nums);
  const span = hi - lo || 1;
  g.strokeStyle = "#2a2a2a"; g.lineWidth = 1;
  g.beginPath(); g.moveTo(0, hgt - 0.5); g.lineTo(w, hgt - 0.5); g.stroke();
  g.strokeStyle = color; g.lineWidth = 1.5; g.beginPath();
  let pen = false;
  values.forEach((v, i) => {
    if (typeof v !== "number") { pen = false; return; }
    const x = (i / Math.max(values.length - 1, 1)) * w;
    const y = hgt - 2 - ((Math.min(Math.max(v, lo), hi) - lo) / span) * (hgt - 4);
    pen ? g.lineTo(x, y) : g.moveTo(x, y);
    pen = true;
  });
  g.stroke();
}

// ---- 상태 갱신 ---------------------------------------------------------------------------

async function poll() {
  try {
    const [system, workers] = await Promise.all([api("GET", "/system"), api("GET", "/workers")]);
    state = { ...state, system, workers, byId: Object.fromEntries(workers.map((w) => [w.id, w])),
              connected: true, error: null };
    const t = Date.now();
    for (const w of workers) {
      const hist = (history[w.id] ||= []);
      hist.push({ t, actual_state: w.actual_state, metrics: w.metrics, resources: w.resources });
      if (hist.length > HISTORY) hist.shift();
    }
    sys.sync(state, api);
  } catch (e) {
    state = { ...state, connected: false, error: e.message };
  }
  renderTop();
  renderHealth();
  renderNav();
  if (!current && state.connected && panels.length) { route(); return; }
  if (current && current.mod.update) {
    try { current.mod.update(state, current.ctx); } catch (e) { console.error(e); }
  }
}

async function pollUi() {
  try { state.ui = await (await fetch("/api/ui")).json(); } catch { /* 로컬 서버 꺼짐 */ }
  if (auth && auth.auth !== "none") refreshAuth();  // 모드(다른 사람이 바꿨을 수도)·세션
  // 화면 제목: 보드 REST의 WORKSPACE_UI_TITLE (기본 Workspace)
  const title = (state.ui && state.ui.title) || "Workspace";
  if (document.title !== title) {
    document.title = title;
    document.getElementById("brand-name").textContent = title;
    document.getElementById("brand-mark").textContent = title.charAt(0).toUpperCase();
  }
}

let topPills = null;
function renderTop() {
  if (!topPills) {
    topPills = { link: ui.pill("link", tr("shell.020"), "idle") };
    document.getElementById("link").replaceChildren(topPills.link);
  }
  if (state.connected) topPills.link.set("check", tr("shell.021"), "ok");  // 정상이면 숨김(shell.css 배지 원칙)
  else topPills.link.set("alert", tr("shell.008"), "bad");
  const d = new Date();
  document.getElementById("clock").textContent = [d.getHours(), d.getMinutes(), d.getSeconds()]
    .map((n) => String(n).padStart(2, "0")).join(":");
}

// 건강 띠(ui/system-panel.md 4장): status-manager의 system 주제 health + fault 주제의 이상 수. 누르면 워크스페이스 › 개요.
// status-manager가 없으면 띠 없음
let healthEls = null;
function renderHealth() {
  const box = document.getElementById("health");
  if (!box) return;
  const s = sys.get("system");
  if (!s) { if (healthEls) { box.replaceChildren(); healthEls = null; } return; }
  if (!healthEls) {
    healthEls = { main: ui.pill("info", tr("shell.022"), "idle"), faults: ui.pill("alert", "", "warn") };
    const a = h("a", { href: panels.some((p) => p.id === "workspace") ? "#/workspace/overview" : null, class: "health-band", title: "" }, healthEls.main, healthEls.faults);
    healthEls.link = a;
    box.replaceChildren(a);
  }
  const t = state.connected && s.state === "running" && s.up ? s.topic : null;
  if (!t) {
    healthEls.main.set("info", tr("shell.022"), "idle");
    healthEls.link.title = s.state !== "running" ? `${s.worker} ${s.state || tr("shell.023")}` : tr("shell.024");
  } else {
    const [icon, text, kind] = sys.HEALTH[t.health] || ["info", t.health, "idle"];
    const n = (t.reasons || []).length;
    healthEls.main.set(icon, text + (t.health !== "ok" && n ? ` · ${n}` : ""), kind);
    healthEls.link.title = (t.reasons || []).join("\n") || tr("shell.025");
  }
  const f = sys.get("fault");
  const ft = f && f.up ? f.topic : null;
  const count = ft && ft.active ? Object.keys(ft.active).length : 0;
  if (count) {
    const [, kind] = sys.SEVERITY[ft.worst] || ["", "warn"];
    healthEls.faults.set("alert", tr("shell.026", count), kind);
    healthEls.faults.style.display = "";
  } else {
    healthEls.faults.style.display = "none";
  }
}

// ---- 왼쪽 목록 ---------------------------------------------------------------------------

// 자동 상태 화면(panels/auto): 자기 화면이 없는 워커를 워커 계약(io/self.json)대로 그린다. panel.json이 없어
// 공용 목록에는 안 나오고, 여기서 그런 워커마다 항목을 만든다. 기본 탑재 워커(시스템 모니터 등)는 뺀다
const AUTO_PANEL = { id: "auto", title: "shell.auto.title", group: "payload", icon: "list" };

// 왼쪽 목록(ui/workspace-screen.md): 맨 위(묶음 제목 없음) = 공용 패널(시스템 모니터, 워크스페이스), 묶음 "페이로드" =
// 워커 패널(들어간 모듈)과 자동 화면, "개발 도구" = 개발할 때만 쓰는 워커 패널. 묶음은 이 셋뿐(panel.json group)
// 묶음은 코드(panel.json group: "" | "payload" | "dev"), 보이는 이름은 언어팩 shell.group.<코드>. 제목(panel.json title)도 아이디
const GROUPS = ["", "payload", "dev"];
function groupOf(p) {
  if (p.id === "auto") return "payload";
  if (GROUPS.includes(p.group || "")) return p.group || "";
  console.warn(tr("shell.030", p.id, p.group));
  return "payload";
}

function navItems() {
  const items = [];
  const covered = new Set();
  for (const p of panels) {
    if (p.worker_types) {
      for (const w of state.workers.filter((w) => p.worker_types.includes(w.type))) {
        covered.add(w.id);
        items.push({ key: `${p.id}/${w.id}`, panel: p, workerId: w.id, label: w.id, sub: tr(p.title),
                     dot: w.actual_state, icon: p.icon });
      }
    } else {
      items.push({ key: p.id, panel: p, label: tr(p.title), icon: p.icon });
    }
  }
  for (const w of state.workers) {
    if (covered.has(w.id) || w.builtin) continue;
    items.push({ key: `auto/${w.id}`, panel: AUTO_PANEL, workerId: w.id, label: w.id, sub: tr(AUTO_PANEL.title),
                 dot: w.actual_state, icon: AUTO_PANEL.icon });
  }
  // 묶음 순서대로(같은 묶음 안은 panel.json order 순서 그대로, sort는 안정 정렬)
  for (const it of items) it.group = groupOf(it.panel);
  items.sort((a, b) => GROUPS.indexOf(a.group) - GROUPS.indexOf(b.group));
  return items;
}

let navSig = "";
function renderNav() {
  const items = navItems();
  const sig = JSON.stringify(items.map((i) => [i.key, i.dot])) + (current && current.key);
  if (sig === navSig) return;
  navSig = sig;
  nav.textContent = "";
  let group = null;
  for (const it of items) {
    const g = it.group;
    if (g !== group) { if (g) nav.appendChild(h("div", { class: "group" }, tr("shell.group." + g))); group = g; }
    // 항목: 아이콘(panel.json icon) + 이름(워커면 id, 아래에 패널 이름) + 워커 상태 점
    nav.appendChild(h("a", { href: "#/" + it.key, class: current && current.key === it.key ? "active" : "" },
      h("span", { class: "nav-i" }, ui.icon(it.icon || "info")),
      h("span", { class: "nav-t" }, h("span", { class: "nav-l" }, it.label),
        it.sub && it.workerId ? h("span", { class: "nav-s" }, it.sub) : null),
      it.dot !== undefined ? h("span", { class: "dot " + (it.dot || ""), title: it.dot || "" }) : null));
  }
}

// ---- 패널 전환 ---------------------------------------------------------------------------

async function loadModule(id) {
  if (!modules[id]) modules[id] = (await import(`/panels/${id}/panel.js`)).default;
  return modules[id];
}

let routeSeq = 0;
async function route() {
  const seq = ++routeSeq;  // 빠르게 연달아 바뀌면 마지막 것만 그린다
  // "#/<패널>/<워커>?view=..." — 물음표 뒤는 패널이 읽는 값(예: 시스템 모니터 보기), 경로가 아님
  const key = decodeURIComponent(location.hash.replace(/^#\//, "").split("?")[0]);
  const items = navItems();
  // "#/<패널>/<탭>"(예 #/workspace/logs): 워커 패널이 아니면 뒤는 패널이 읽는 탭(ctx.sub)
  const head = key.split("/")[0], sub = key.includes("/") ? key.slice(head.length + 1) : "";
  const it = items.find((i) => i.key === key) || items.find((i) => i.key === head && !i.workerId)
    || (key ? null : items.find((i) => i.key === "workspace") || items[0]);  // 처음 열리는 화면: 워크스페이스(개요)
  if (current && current.mod.unmount) { try { current.mod.unmount(current.ctx); } catch {} }
  if (current) for (const off of [...current.offs]) off();  // 패널이 끊지 않은 스트림 구독
  current = null;
  if (!it) {
    // 워커 패널인데 아직 워커 목록이 없으면(보드 연결 전) poll()이 다시 시도한다
    main.replaceChildren(h("div", { class: "empty" }, state.connected ? tr("shell.031") : tr("shell.032")));
    renderNav();
    return;
  }
  let mod;
  try { mod = await loadModule(it.panel.id); }
  catch (e) {
    if (seq === routeSeq) main.replaceChildren(h("div", { class: "empty err" }, tr("shell.033", it.panel.id, e.message)));
    return;
  }
  if (seq !== routeSeq) return;
  const el = h("div");
  main.replaceChildren(el);
  const ctx = { workerId: it.workerId, panel: it.panel, sub: it.key === key ? "" : sub, api, remote, mergeConfig, act, toast, h, fmt,
                stateBadge, spark, ui, history: (id) => history[id] || [], state: () => state, stream: null };
  const offs = new Set();
  ctx.stream = (id, hz, onLine) => {
    const off = streams.subscribe(id, hz, onLine);
    const once = () => { offs.delete(once); off(); };
    offs.add(once);
    return once;
  };
  current = { key: it.key, panel: it.panel, workerId: it.workerId, mod, ctx, offs };
  navSig = "";
  renderNav();
  try { mod.mount(el, ctx); if (mod.update) mod.update(state, ctx); }
  catch (e) { el.appendChild(h("div", { class: "empty err" }, tr("shell.034") + e.message)); console.error(e); }
}

async function start() {
  const a = await loadAuth();
  if (a === "login") { showLogin(); return; }
  if (a === "unavailable") {
    main.replaceChildren(h("div", { class: "empty err" },
      tr("shell.035")));
    return;
  }
  state.auth = auth;
  ui.setMode(auth && auth.mode);
  renderWho();
  await pollUi();
  ui.setProduct(state.ui && state.ui.product);  // 제품 모드: 패널을 띄우기 전에(kit.js 제품 모드)
  refreshMs = (state.ui && state.ui.refresh_ms) || 1000;
  const pr = await fetch("/api/panels");
  if (needToken(pr)) return;  // 토큰을 넣으면 다시 불러온다
  panels = await pr.json();
  await Promise.all([...panels.map((p) => addPanelPack(p.id)), addPanelPack("auto")]);  // 패널 제목·글 언어팩(목록을 그리기 전에)
  await poll();
  window.addEventListener("hashchange", route);
  await route();
  setInterval(poll, refreshMs);
  setInterval(pollUi, 5000);
}

start();
