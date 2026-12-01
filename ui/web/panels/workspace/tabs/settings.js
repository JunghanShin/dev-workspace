// 워크스페이스 › 설정(ui/workspace-screen.md 2장): 워크스페이스 기능 설정을 기능별 폼으로 보고 바꾼다.
// 칸 정의는 install/config/workspace-settings.json(게이트웨이 GET /workspace/settings가 지금 값과 함께 줌).
// 저장 = PUT /workspace/settings(바뀐 칸만). apply "live"는 바로, "restart"는 워크스페이스를 다시 시작하면 적용
import { t as tr } from "/i18n.js";
let els = {};

function inputFor(ctx, f) {
  const { h } = ctx;
  const cur = f.value ?? "";
  let inp;
  if (f.type === "enum") {
    inp = h("select", {}, h("option", { value: "" }, tr("panel.workspace.settings.001", f.default ?? "—")),
      ...(f.enum || []).map((v) => h("option", { value: String(v) }, String(v))));
    inp.value = String(cur);
  } else {
    const num = f.type === "number" || f.type === "integer";
    inp = h("input", { type: num ? "number" : "text", placeholder: f.default === "" || f.default == null ? "" : tr("panel.workspace.settings.002", f.default),
                       min: f.min, max: f.max, step: f.type === "integer" ? 1 : num ? "any" : undefined,
                       style: num ? "width:120px" : "width:min(420px,100%)" });
    inp.value = String(cur);
  }
  inp.disabled = !ctx.ui.isDevMode();
  inp.addEventListener("input", () => mark(ctx));
  inp.addEventListener("change", () => mark(ctx));
  return inp;
}

// 입력 → 보낼 값(빈 칸 = null = 기본으로)
function read(f, inp) {
  const t = inp.value.trim();
  if (t === "") return null;
  if (f.type === "integer") return Number.isInteger(Number(t)) ? Number(t) : t;
  if (f.type === "number") return Number.isFinite(Number(t)) ? Number(t) : t;
  return t;
}

function changes() {
  const out = {};
  for (const r of els.rows || []) {
    const v = read(r.f, r.inp);
    if (v !== (r.f.value ?? null)) out[r.f.key] = v;
  }
  return out;
}

function mark(ctx) {
  const n = Object.keys(changes()).length;
  els.save.disabled = !n || !ctx.ui.isDevMode();
  els.undo.disabled = !n;
  els.status.textContent = n ? tr("panel.workspace.settings.003", n) : "";
  for (const r of els.rows || []) r.row.classList.toggle("changed", read(r.f, r.inp) !== (r.f.value ?? null));
}

function render(ctx, d) {
  const { h, ui } = ctx;
  els.rows = [];
  const pending = d.pending || [];
  els.pending.replaceChildren(...(pending.length ? [h("div", { class: "notice warn" },
    ui.icon("alert"), tr("panel.workspace.settings.004", pending.join(", ")))] : []));
  els.form.replaceChildren(...(d.groups || []).map((g) => ui.section({ title: tr(g.title || "") },
    ...g.fields.map((f) => {
      const inp = inputFor(ctx, f);
      // 모든 칸이 바로 적용(docs/live-settings.md)이라 알릴 것이 있을 때만 배지
      const tag = f.pending ? ui.pill("refresh", tr("panel.workspace.settings.005"), "warn")
        : f.apply !== "live" ? ui.pill("refresh", tr("panel.workspace.settings.006"), "info") : null;
      const err = h("div", { class: "field-err" });
      const row = h("div", { class: "set-row" },
        h("div", { class: "set-k" }, h("div", {}, tr(f.label || f.key)), h("div", { class: "mono faint" }, f.key)),
        h("div", { class: "set-v" }, h("div", { class: "btnrow", style: "align-items:center" }, inp, f.unit ? h("span", { class: "muted" }, f.unit) : null, tag),
          f.description ? h("div", { class: "hint" }, tr(f.description)) : null, err));
      els.rows.push({ f, inp, row, err });
      return row;
    }))));
  els.file.textContent = d.file ? tr("panel.workspace.settings.007", d.file) : "";
  mark(ctx);
}

async function load(ctx) {
  try {
    const d = await ctx.api("GET", "/workspace/settings");
    if (!els.form) return;
    els.err.textContent = "";
    render(ctx, d);
  } catch (e) {
    if (els.err) els.err.textContent = tr("panel.workspace.settings.008", e.message || e);
  }
}

async function save(ctx) {
  const body = changes();
  if (!Object.keys(body).length) return;
  for (const r of els.rows) r.err.textContent = "";
  try {
    const res = await ctx.api("PUT", "/workspace/settings", body);
    const live = (res.live || []).length, restart = (res.restart || []).length;
    ctx.toast(tr("panel.workspace.settings.011", [live ? tr("panel.workspace.settings.009", live) : "", restart ? tr("panel.workspace.settings.010", restart) : ""].filter(Boolean).join(" · ")), "ok");
    await load(ctx);
  } catch (e) {
    const fields = (e.detail && e.detail.fields) || {};
    for (const r of els.rows) if (fields[r.f.key]) r.err.textContent = fields[r.f.key];
    ctx.toast(tr("panel.workspace.settings.012") + e.message, "bad");
  }
}

export default {
  mount(el, ctx) {
    const { h, ui } = ctx;
    els.err = h("div", { class: "muted" });
    els.pending = h("div");
    els.form = h("div");
    els.status = h("span", { class: "hint" });
    els.file = h("div", { class: "hint", style: "margin-top:10px" });
    els.save = ui.iconButton({ icon: "check", label: tr("panel.workspace.settings.013"), kind: "primary", onClick: () => save(ctx) });
    els.undo = ui.iconButton({ icon: "refresh", label: tr("panel.workspace.settings.014"), onClick: () => load(ctx) });
    el.append(
      ui.panelHead({ title: tr("panel.workspace.settings.015"), badges: [els.status], actions: [els.undo, els.save] }),
      els.err, els.pending, els.form, els.file);
    load(ctx);
  },
  unmount() { els = {}; },
};
