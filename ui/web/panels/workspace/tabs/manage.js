// 워크스페이스 › 관리(ui/workspace-screen.md): 제품 빌드, 이 보드 정보, 화면에서 바꾸지 않는 값(읽기 전용),
// 설정 파일 출처, 화면 연결 상태(접어 둠). 바꾸는 값은 설정 탭. 데이터: REST GET /system/workspace
import { t as tr } from "/i18n.js";
const RELOAD_MS = 15000;
// 잘못 바꾸면 화면이 끊기는 값: 설정 탭에 없고 여기서 보기만(ui/workspace-screen.md 2장)
const LOCKED = ["WORKSPACE_REST_BIND", "WORKSPACE_REST_PORT", "WORKSPACE_REST_TOKEN", "WORKSPACE_UI"];

const ORIGIN = {
  profile: ["check", tr("panel.workspace.manage.001"), "ok"],
  default: ["check", tr("panel.workspace.manage.002"), "idle"],
  changed: ["wrench", tr("panel.workspace.manage.003"), "warn"],
  missing: [null, tr("panel.workspace.manage.004"), "idle"],
  unknown: [null, tr("panel.workspace.manage.005"), "idle"],
};
const FILE_DESC = {
  "network.conf": tr("panel.workspace.manage.006"),
  "manager.json": tr("panel.workspace.manage.007"),
  "workspace.env": tr("panel.workspace.manage.008"),
  "mediamtx.yml": tr("panel.workspace.manage.009"),
};

let els = {};
let timer = null;

export default {
  mount(el, ctx) {
    const { ui, h } = ctx;
    els.link = ui.pill("link", "—", "idle");
    els.prof = ui.pill("sliders", "—", "idle");
    els.summary = ui.kvList();
    els.env = h("tbody");
    els.files = h("div");
    els.state = ui.kvList();
    els.err = h("div", { class: "muted" });
    els.buildInfo = ui.kvList();
    els.buildBtn = ui.iconButton({ icon: "play", label: tr("panel.workspace.manage.010"), kind: "primary",
      title: tr("panel.workspace.manage.011"), onClick: () => openBuild(ctx) });
    els.buildDl = h("a", { class: "ib", href: "/api/board/system/product-build/download", download: "", style: "display:none" },
      ui.icon("rx"), h("span", { class: "ib-label" }, tr("panel.workspace.manage.012")));
    els.buildDlg = buildDialog(ctx);
    const fold = (title, body) => h("details", { class: "cfg-item", style: "margin-top:12px" },
      h("summary", {}, h("b", {}, title)), h("div", { style: "margin-top:8px" }, body));
    el.append(
      ui.panelHead({ title: tr("panel.workspace.manage.013"), badges: [els.prof, els.link],
        actions: [ui.iconButton({ icon: "refresh", title: tr("panel.workspace.manage.014"), onClick: () => load(ctx) })] }),
      els.err,
      ui.card(tr("panel.workspace.manage.010"), els.buildInfo,
        h("div", { class: "hint", style: "margin-top:6px" },
          tr("panel.workspace.manage.015")
          + tr("panel.workspace.manage.016")),
        h("div", { class: "btnrow", style: "margin-top:8px" }, els.buildBtn, els.buildDl)),
      h("div", { style: "margin-top:12px" }, ui.card(tr("panel.workspace.manage.017"), els.summary)),
      h("div", { style: "margin-top:12px" }, ui.card(tr("panel.workspace.manage.018"),
        h("table", {}, h("thead", {}, h("tr", {}, [tr("panel.workspace.manage.019"), tr("panel.workspace.manage.020"), tr("panel.workspace.manage.021")].map((t) => h("th", {}, t)))), els.env),
        h("div", { class: "hint", style: "margin-top:6px" },
          tr("panel.workspace.manage.022")
          + tr("panel.workspace.manage.023")))),
      fold(tr("panel.workspace.manage.024"), els.files),
      fold(tr("panel.workspace.manage.025"), els.state),
    );
    load(ctx);
    timer = setInterval(() => load(ctx), RELOAD_MS);
  },

  update(state) {
    els.auth = state.auth;
    // 모드는 머리 배지와 같은 값(셸이 /api/auth/me로 5초마다 읽음)이 바뀌면 다시 읽는다
    const ui = state.ui || {};
    const ago = (sec) => (sec ? tr("panel.workspace.manage.026", Math.round(Date.now() / 1000 - sec)) : "—");
    els.link.set("link", state.connected ? tr("panel.workspace.manage.027") : tr("panel.workspace.manage.028"), state.connected ? "ok" : "bad");
    els.state.set([
      [tr("panel.workspace.manage.029"), location.host],
      [tr("panel.workspace.manage.030"), ago(ui.rest_last_ok)],
      [tr("panel.workspace.manage.031"), ui.rest_last_error || "—"],
      [tr("panel.workspace.manage.032"), (ui.media && ui.media.url) || "—"],
      [tr("panel.workspace.manage.033"), state.system ? Object.entries(state.system.clients || {}).map(([k, v]) => `${k}: ${v}`).join(", ") : "—"],
    ]);
  },

  unmount() {
    clearInterval(timer);
    timer = null;
    clearInterval(els.buildTimer);
    if (els.buildDlg) els.buildDlg.dispose();
    els = {};
  },
};

// ---- 제품 빌드(REST /system/product-build, design.md 11.4) ----------------------------------------------
// 모달 세 단계: 점검(프로필 고르기, 빌드 전 확인) → 진행(진행 막대·단계·로그, 취소) → 완료(내려받기) / 실패(이유·로그)

function buildDialog(ctx) {
  const { h, ui } = ctx;
  const b = {};
  b.profile = h("select", {});
  b.profile.addEventListener("change", () => { pickPower(); runCheck(ctx); });
  // 전원 모드: 장비에 설치할 때 맞출 nvpmodel 모드. 기본은 프로필 product.json의 power_mode
  b.power = h("select", { title: tr("panel.workspace.manage.034") });
  // 로그인: 제품에 넣을지(docs/modes.md). 기본은 product.json login(없으면 넣음)
  b.login = h("select", { title: tr("panel.workspace.manage.035") },
    h("option", { value: "off" }, tr("panel.workspace.manage.004")), h("option", { value: "on" }, tr("panel.workspace.manage.036")));
  b.checks = h("tbody");
  b.checkHint = h("div", { class: "hint" });
  b.start = ui.iconButton({ icon: "play", label: tr("panel.workspace.manage.037"), kind: "primary", onClick: () => startBuild(ctx) });
  b.recheck = ui.iconButton({ icon: "refresh", label: tr("panel.workspace.manage.038"), onClick: () => runCheck(ctx) });
  b.checkBox = h("div", {},
    h("div", { class: "btnrow", style: "align-items:center" }, h("span", { class: "muted" }, tr("panel.workspace.manage.039")), b.profile,
      h("span", { class: "muted", style: "margin-left:12px" }, tr("panel.workspace.manage.040")), b.power,
      h("span", { class: "muted", style: "margin-left:12px" }, tr("panel.workspace.manage.041")), b.login),
    h("table", { style: "margin-top:8px" }, b.checks), b.checkHint,
    h("div", { class: "btnrow", style: "margin-top:10px" }, b.start, b.recheck));
  b.step = h("div", { class: "muted" });
  b.fill = h("span", { class: "mtr-f" });
  b.pct = h("span", { class: "hint" });
  b.cancel = ui.iconButton({ icon: "stop", label: tr("panel.workspace.manage.042"), kind: "danger", onClick: () => cancelBuild(ctx) });
  b.runBox = h("div", {}, b.step,
    h("div", { class: "mtr-b", style: "margin:8px 0 4px" }, b.fill), b.pct,
    h("div", { class: "btnrow", style: "margin-top:10px" }, b.cancel));
  b.result = ui.kvList();
  b.dl = h("a", { class: "ib primary", href: "/api/board/system/product-build/download", download: "" },
    ui.icon("rx"), h("span", { class: "ib-label" }, tr("panel.workspace.manage.043")));
  b.again = ui.iconButton({ icon: "refresh", label: tr("panel.workspace.manage.044"), onClick: () => showCheck(ctx) });
  b.doneBox = h("div", {}, b.result,
    h("div", { class: "hint", style: "margin-top:6px" }, tr("panel.workspace.manage.045")),
    h("div", { class: "btnrow", style: "margin-top:10px" }, b.dl, b.again));
  b.log = h("pre", { class: "log", style: "max-height:30vh; margin:0" });
  b.logBox = h("details", {}, h("summary", { class: "muted" }, tr("panel.workspace.manage.046")), b.log);
  const d = ui.dialog(tr("panel.workspace.manage.010"), b.checkBox, b.runBox, b.doneBox, b.logBox);
  d.style.width = "min(560px, 94vw)";
  d.b = b;
  d.addEventListener("close", () => { clearInterval(els.buildTimer); els.buildTimer = null; });
  return d;
}

function show(box) {
  const b = els.buildDlg.b;
  for (const k of ["checkBox", "runBox", "doneBox"]) b[k].hidden = b[k] !== box;
}

async function openBuild(ctx) {
  els.buildDlg.show();
  let s;
  try { s = await ctx.api("GET", "/system/product-build"); } catch (e) { ctx.toast(tr("panel.workspace.manage.047") + e.message, "bad"); return; }
  const b = els.buildDlg.b;
  b.profiles = s.profiles || [];
  b.profile.replaceChildren(...b.profiles.map((p) => ctx.h("option", { value: p.profile }, `${p.profile} (${p.name})`)));
  if (s.profile) b.profile.value = s.profile;
  let modes = [];
  try { modes = Object.values((await ctx.api("GET", "/system/power_modes")).modes || {}); } catch { /* Jetson이 아님 */ }
  b.power.replaceChildren(ctx.h("option", { value: "keep" }, tr("panel.workspace.manage.048")),
    ...modes.map((m) => ctx.h("option", { value: m }, m)));
  pickPower();
  if (s.state === "running") { renderBuild(ctx, s); poll(ctx); }
  else showCheck(ctx);
}

function pickPower() {
  const b = els.buildDlg.b;
  const p = (b.profiles || []).find((x) => x.profile === b.profile.value);
  const want = (p && p.power_mode) || "keep";
  if (![...b.power.options].some((o) => o.value === want)) b.power.append(new Option(want, want));
  b.power.value = want;
  b.login.value = (p && p.login) || "on";
}

function showCheck(ctx) {
  show(els.buildDlg.b.checkBox);
  els.buildDlg.b.logBox.hidden = true;
  runCheck(ctx);
}

async function runCheck(ctx) {
  const { h, ui } = ctx;
  const b = els.buildDlg.b;
  if (!b.profile.value) { b.checkHint.textContent = tr("panel.workspace.manage.049"); b.start.disabled = true; return; }
  b.checks.replaceChildren(h("tr", {}, h("td", { class: "muted" }, tr("panel.workspace.manage.050"))));
  b.checkHint.className = "hint";
  b.start.disabled = true;
  let c;
  try { c = await ctx.api("GET", "/system/product-build/check?profile=" + encodeURIComponent(b.profile.value)); }
  catch (e) { b.checks.replaceChildren(h("tr", {}, h("td", { class: "err" }, tr("panel.workspace.manage.051") + e.message))); return; }
  if (!els.buildDlg) return;
  b.checks.replaceChildren(...c.items.map((i) => h("tr", {},
    h("td", {}, ui.iconTag(i.ok ? "check" : "alert", "", i.ok ? "ok" : "bad")),
    h("td", { style: "white-space:nowrap" }, tr.msg(i.label)), h("td", { class: i.ok ? "muted" : "err" }, tr.msg(i.detail)))));
  b.start.disabled = !c.ok;
  b.checkHint.textContent = c.ok ? tr("panel.workspace.manage.052")
    : tr("panel.workspace.manage.053");
}

async function startBuild(ctx) {
  const b = els.buildDlg.b;
  b.start.disabled = true;
  try {
    renderBuild(ctx, await ctx.api("POST", "/system/product-build", { profile: b.profile.value, power_mode: b.power.value, login: b.login.value }));
    poll(ctx);
  } catch (e) {
    ctx.toast(tr("panel.workspace.manage.054") + e.message, "bad");
    b.start.disabled = false;
  }
}

async function cancelBuild(ctx) {
  if (!confirm(tr("panel.workspace.manage.055"))) return;
  try { await ctx.api("DELETE", "/system/product-build"); } catch (e) { ctx.toast(tr("panel.workspace.manage.056") + e.message, "bad"); }
}

function poll(ctx) {
  clearInterval(els.buildTimer);
  els.buildTimer = setInterval(async () => {
    if (!els.buildDlg || !els.buildDlg.open) return;
    try { renderBuild(ctx, await ctx.api("GET", "/system/product-build")); } catch { /* 다음에 */ }
  }, 1000);
}

const mmss = (sec) => `${Math.floor(sec / 60)}:${String(Math.floor(sec % 60)).padStart(2, "0")}`;

function renderBuild(ctx, s) {
  const b = els.buildDlg && els.buildDlg.b;
  if (!b) return;
  b.logBox.hidden = false;
  const atBottom = b.log.scrollTop + b.log.clientHeight >= b.log.scrollHeight - 4;
  b.log.textContent = (s.log || []).join("\n");
  if (atBottom) b.log.scrollTop = b.log.scrollHeight;
  if (s.state === "running") {
    show(b.runBox);
    b.step.textContent = `${s.profile} · ${tr.msg(s.step)} · ${mmss(s.elapsed || 0)}`;
    b.fill.style.width = `${s.pct || 0}%`;
    b.pct.textContent = `${s.pct || 0}%`;
    return;
  }
  clearInterval(els.buildTimer);
  els.buildTimer = null;
  if (s.state === "done" && s.result) {
    show(b.doneBox);
    b.result.set([
      [tr("panel.workspace.manage.057"), s.result.file],
      [tr("panel.workspace.manage.058"), `${s.result.mb} MB`],
      [tr("panel.workspace.manage.059"), mmss(s.elapsed || 0)],
      [tr("panel.workspace.manage.060"), s.result.stripped ? tr("panel.workspace.manage.061") : tr("panel.workspace.manage.062")],
      [tr("panel.workspace.manage.063"), s.result.power_mode === "keep" ? tr("panel.workspace.manage.048") : s.result.power_mode],
      [tr("panel.workspace.manage.041"), s.result.login === "on" ? tr("panel.workspace.manage.036") : tr("panel.workspace.manage.004")],
      ["SHA-256", s.result.sha256.slice(0, 16) + "…"],
    ]);
    load(ctx);
  } else if (s.state === "failed" || s.state === "cancelled") {
    show(b.checkBox);
    b.checkHint.textContent = (s.state === "cancelled" ? tr("panel.workspace.manage.064") : tr("panel.workspace.manage.065") + tr.msg(s.error)) + tr("panel.workspace.manage.066");
    b.checkHint.className = "hint bad";
    b.logBox.open = s.state === "failed";
    b.start.disabled = false;
  }
}

async function loadBuild(ctx) {
  let s;
  try { s = await ctx.api("GET", "/system/product-build"); } catch { return; }
  if (!els.buildInfo) return;
  els.buildInfo.set([
    [tr("panel.workspace.manage.067"), s.last ? `${s.last.file} · ${s.last.mb} MB · ${s.last.created.replace("T", " ")}` : tr("panel.workspace.manage.004")],
    [tr("panel.workspace.manage.068"), s.state === "running" ? tr("panel.workspace.manage.069", s.pct || 0, tr.msg(s.step)) : s.state === "failed" ? tr("panel.workspace.manage.070", tr.msg(s.error)) : "—"],
  ]);
  els.buildDl.style.display = s.last ? "" : "none";  // .ib는 display를 정해 hidden 속성이 안 먹음
}

async function load(ctx) {
  loadBuild(ctx);
  const { h } = ctx;
  let r;
  try {
    r = await ctx.api("GET", "/system/workspace");
  } catch (e) {
    if (els.err) els.err.textContent = tr("panel.workspace.manage.071", e.message || e);
    return;
  }
  if (!els.summary) return;  // 그 사이 화면을 떠남
  els.err.textContent = "";
  const p = r.profile;
  const ws = r.workspace || {};
  if (!p) els.prof.set("sliders", tr("panel.workspace.manage.072"), "idle");
  else if (p.guessed) els.prof.set("sliders", tr("panel.workspace.manage.073", p.name), "info");
  else els.prof.set("sliders", tr("panel.workspace.manage.074", p.name), "ok");

  const changed = (r.files || []).filter((f) => f.origin === "changed").map((f) => f.name);
  els.summary.set([
    [tr("panel.workspace.manage.039"), p ? `${p.name}${p.guessed ? tr("panel.workspace.manage.075", p.matching_files) : ""}` : tr("panel.workspace.manage.076")],
    [tr("panel.workspace.manage.077"), p ? p.source : "—"],
    [tr("panel.workspace.manage.078"), p && !p.guessed ? `${p.applied_at}${p.reset_config ? " (--reset-config)" : ""}${p.workspace_commit ? tr("panel.workspace.manage.079", p.workspace_commit) : ""}` : "—"],
    [tr("panel.workspace.manage.080"), `${ws.root || "—"} · ${ws.branch || "?"} ${ws.commit || ""}${ws.dirty ? tr("panel.workspace.manage.081") : ws.dirty === null ? tr("panel.workspace.manage.082") : ""}`],
    [tr("panel.workspace.manage.083"), r.data_dir || "—"],
    [tr("panel.workspace.manage.084"), changed.length ? changed.join(", ") : tr("panel.workspace.manage.004")],
  ]);

  els.env.replaceChildren(...(r.env || []).filter((e) => LOCKED.includes(e.key)).map((e) => {
    const val = e.value != null ? e.value : (e.default != null ? tr("panel.workspace.manage.085", e.default) : tr("panel.workspace.manage.086"));
    return h("tr", {}, h("td", { class: "mono" }, e.key),
      h("td", { class: "mono" + (e.value == null ? " faint" : "") }, val), h("td", { class: "muted" }, e.desc || "—"));
  }));

  els.files.replaceChildren(...(r.files || []).map((f) => {
    const [icon, text, kind] = ORIGIN[f.origin] || ORIGIN.unknown;
    const badge = ctx.ui.pill(icon, text, kind);
    const head = h("summary", {}, h("span", { class: "mono" }, f.name), " ", badge,
      h("span", { class: "muted" }, ` ${FILE_DESC[f.name] || ""}`));
    const body = f.exists
      ? h("pre", { class: "log", style: "max-height:40vh" }, f.text + (f.truncated ? tr("panel.workspace.manage.087") : ""))
      : h("div", { class: "muted" }, tr("panel.workspace.manage.088"));
    const keep = els.open && els.open.has(f.name);
    const d = h("details", { class: "cfg-item", style: "margin-top:6px" }, head,
      h("div", { class: "muted", style: "margin:6px 0" }, f.path), body);
    if (keep) d.open = true;
    d.addEventListener("toggle", () => {
      els.open = els.open || new Set();
      if (d.open) els.open.add(f.name); else els.open.delete(f.name);
    });
    return d;
  }));
}
