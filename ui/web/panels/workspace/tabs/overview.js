// 워크스페이스 › 개요(ui/workspace-screen.md, ui/system-panel.md 3장): 매니저 6개의 상태를 한눈에, 문제 있는 것부터. 주제는 /system.js가 받은 매니저 스트림에서,
// record는 /workers 지표, 명령 임대는 패널이 열려 있을 때만 5 s마다 워커 get_status(읽기 명령)의 leases.
// 공통 부품(ctx.ui)으로만 그린다
import { t as tr } from "/i18n.js";
import * as sys from "/system.js";

const LEASE_MS = 5000;
let els = {};
let leaseTimer = null;
let leases = {};       // 워커 id → {역할: {cmd, from, origin, left_ms}}
let leaseAt = 0;
let unwant = null;     // 띠에 안 쓰는 매니저 스트림(mission·payload·config)은 패널이 열려 있는 동안만

function ago(ms) {
  if (typeof ms !== "number") return "—";
  const s = Math.round(ms / 1000);
  return s < 60 ? tr("panel.workspace.overview.001", s) : s < 3600 ? tr("panel.workspace.overview.002", Math.floor(s / 60), s % 60) : tr("panel.workspace.overview.003", Math.floor(s / 3600), Math.floor((s % 3600) / 60));
}

function bytes(n) {
  if (typeof n !== "number") return "—";
  return n < 1024 ? `${n} B` : n < 1048576 ? `${(n / 1024).toFixed(1)} KB` : n < 1073741824 ? `${(n / 1048576).toFixed(1)} MB` : `${(n / 1073741824).toFixed(2)} GB`;
}

function table(h, head, rows, empty) {
  if (!rows.length) return h("div", { class: "hint" }, empty);
  return h("table", {}, h("thead", {}, h("tr", {}, head.map((t) => h("th", {}, t)))),
    h("tbody", {}, rows.map((r) => h("tr", {}, r.map((c) => h("td", {}, c))))));
}

// 카드 하나 = 상태 배지 + 본문. 매니저가 없거나 꺼졌으면 본문 대신 그 글자
function makeCard(ui, h, title) {
  const pill = ui.pill(null, "", "idle");
  const body = h("div");
  const c = ui.card(title, h("div", { class: "row" }, pill), body);
  c.show = (bad, nodes) => {
    if (bad) { pill.set(bad[1] === "idle" ? "stop" : "alert", bad[0], bad[1]); pill.hidden = false; body.replaceChildren(); return; }
    pill.hidden = true;
    body.replaceChildren(...nodes);
  };
  c.pill = pill;
  return c;
}

async function loadLeases(ctx) {
  const st = ctx.state();
  const ids = (st.workers || []).filter((w) => w.actual_state === "running").map((w) => w.id);
  const got = {};
  await Promise.all(ids.map(async (id) => {
    try {
      const d = await ctx.api("POST", `/workers/${encodeURIComponent(id)}/command`, { cmd: "get_status", args: {} });
      if (d && d.leases && typeof d.leases === "object" && Object.keys(d.leases).length) got[id] = d.leases;
    } catch { /* 응답 없는 워커는 건너뜀 */ }
  }));
  leases = got;
  leaseAt = Date.now();
  if (els.root) render(ctx.state(), ctx);
}

function healthPill(ui, health) {
  const [icon, text, kind] = sys.HEALTH[health] || ["info", health || "—", "idle"];
  return ui.pill(icon, text, kind);
}

function render(state, ctx) {
  const { h, ui } = ctx;
  const S = sys.get("system"), F = sys.get("fault"), M = sys.get("mission"), P = sys.get("payload"), C = sys.get("config");
  const rec = sys.record();

  // 머리 타일
  const st = S && S.up ? S.topic : null;
  els.tHealth.set(st ? (sys.HEALTH[st.health] || [null, st.health])[1] : (S ? tr("panel.workspace.overview.004") : tr("panel.workspace.overview.005")));
  const ft = F && F.up ? F.topic : null;
  const nFault = ft && ft.active ? Object.keys(ft.active).length : null;
  els.tFault.set(F ? nFault : tr("panel.workspace.overview.005"), 0);
  const mt = M && M.up ? M.topic : null;
  els.tRefused.set(mt ? (mt.busy || 0) + (mt.forbidden || 0) : (M ? null : tr("panel.workspace.overview.005")), 0);
  els.tRecord.set(rec ? (rec.actual_state === "running" ? tr("panel.workspace.overview.006") : tr("panel.workspace.overview.007")) : tr("panel.workspace.overview.005"));

  // 상태
  els.status.show(sys.feedState(S, "status-manager"), st ? [
    ui.kvList([[tr("panel.workspace.overview.008"), healthPill(ui, st.health)], [tr("panel.workspace.overview.009"), (st.reasons || []).join(" · ") || tr("panel.workspace.overview.010")],
               ["process-manager", st.pm_link ? tr("panel.workspace.overview.011") : tr("panel.workspace.overview.012")]]),
    // 문제 있는 워커만 줄로(정상·설정상 꺼짐은 개수만)
    table(h, [tr("panel.workspace.overview.013"), tr("panel.workspace.overview.014"), tr("panel.workspace.overview.015")],
      Object.entries(st.workers || {}).filter(([, w]) => w.health !== "ok" && w.health !== "off")
        .sort(([a], [b]) => a.localeCompare(b)).map(([id, w]) => [
        h("span", { class: "mono" }, id), healthPill(ui, w.health),
        h("span", {}, w.state || "—", w.why ? h("span", { class: "muted" }, " · " + w.why) : null)]),
      (() => { const ws = Object.values(st.workers || {}); const n = (k) => ws.filter((w) => w.health === k).length;
               return ws.length ? tr("panel.workspace.overview.016", n("ok"), n("off")) : tr("panel.workspace.overview.017"); })()),
  ] : []);

  // 이상
  els.fault.show(sys.feedState(F, "fault-manager"), ft ? [
    table(h, [tr("panel.workspace.overview.018"), tr("panel.workspace.overview.019"), tr("panel.workspace.overview.020"), ""],
      Object.entries(ft.active || {}).map(([key, a]) => {
        const [text, kind] = sys.SEVERITY[a.severity] || [a.severity, "warn"];
        return [ui.pill("alert", text, kind),
          h("span", {}, a.text, h("span", { class: "muted mono" }, ` · ${a.rule}${a.worker ? " · " + a.worker : ""}`)), ago(a.age_ms),
          a.acked ? ui.pill("check", tr("panel.workspace.overview.021"), "idle")
            : ui.iconButton({ icon: "check", title: tr("panel.workspace.overview.022"), onClick: () =>
                ctx.act(tr("panel.workspace.overview.023"), () => ctx.api("POST", `/workers/${encodeURIComponent(F.worker)}/command`,
                  { cmd: "fault.ack", args: { id: key } })) })];
      }), tr("panel.workspace.overview.024")),
    // 잡아 둔 대응(워크스페이스는 대응을 보내지 않고 잡아 둠, docs/modes.md 3장): 하나씩 실행
    (ft.held_actions || []).length ? table(h, [tr("panel.workspace.overview.025"), tr("panel.workspace.overview.026"), tr("panel.workspace.overview.020"), ""],
      ft.held_actions.map((x) => [h("span", { class: "mono" }, `${x.id} · ${x.stage ? tr("panel.workspace.overview.027") + x.stage : tr("panel.workspace.overview.028")}`),
        h("span", { class: "mono" }, (x.actions || []).map((c) => `${c.target} ${c.cmd}`).join(", ")), ago(x.age_ms),
        ui.iconButton({ icon: "play", title: tr("panel.workspace.overview.029"), onClick: () =>
          ctx.act(tr("panel.workspace.overview.030"), () => ctx.api("POST", `/workers/${encodeURIComponent(F.worker)}/command`,
            { cmd: "fault.run_action", args: { id: x.id, stage: x.stage } })) })]), "") : null,
  ].filter(Boolean) : []);

  // 명령
  const mEvents = M ? M.events.filter((e) => /^command_(busy|forbidden|timeout)$/.test(e.code)).slice(-5).reverse() : [];
  els.mission.show(sys.feedState(M, "mission-manager"), mt ? [
    ui.kvList([[tr("panel.workspace.overview.031"), String(mt.sent ?? 0)], ["busy · timeout", `${mt.busy ?? 0} · ${mt.timeouts ?? 0}`],
               ["forbidden · unavailable", `${mt.forbidden ?? 0} · ${mt.unavailable ?? 0}`],
               [tr("panel.workspace.overview.032"), String(mt.would_block ?? 0)]]),
    table(h, [tr("panel.workspace.overview.033"), tr("panel.workspace.overview.034"), tr("panel.workspace.overview.035")],
      Object.entries(mt.queues || {}).map(([k, q]) => [h("span", { class: "mono" }, k), String(q.waiting ?? 0),
        q.inflight ? h("span", {}, h("span", { class: "mono" }, q.inflight.cmd),
          h("span", { class: "muted" }, ` · ${q.inflight.origin || "—"} · ${q.inflight.age_ms} ms`)) : "—"]),
      (mt.sent ?? 0) ? tr("panel.workspace.overview.036") : tr("panel.workspace.overview.037")),
    mEvents.length ? table(h, [tr("panel.workspace.overview.038"), tr("panel.workspace.overview.019")], mEvents.map((e) => [e.code.replace("command_", ""), h("span", { class: "muted" }, e.text)]), "") : null,
  ].filter(Boolean) : []);

  // 기록
  const rm = rec && rec.metrics ? rec.metrics : {};
  els.record.show(rec ? (rec.actual_state === "running" ? null : [tr("panel.workspace.overview.039", rec.id, rec.actual_state || "—"), "idle"])
                      : [tr("panel.workspace.overview.040"), "idle"], rec ? [
    ui.kvList([[tr("panel.workspace.overview.041"), `${rm.lines ?? "—"} · ${bytes(rm.bytes)}`], [tr("panel.workspace.overview.042"), `${rm.drops ?? 0} · ${rm.write_errors ?? 0}`],
               [tr("panel.workspace.overview.043"), String(rm.files ?? "—")], [tr("panel.workspace.overview.044"), rm.disk_free_mb !== undefined ? `${rm.disk_free_mb} MB` : "—"],
               [tr("panel.workspace.overview.045"), String(rm.subs ?? "—")]]),
  ] : []);

  // 모듈
  const pt = P && P.up ? P.topic : null;
  els.payload.show(sys.feedState(P, "payload-manager"), pt ? [
    // 모듈 하나하나는 왼쪽 "페이로드"에. 여기는 개수와 문제 있는 모듈만
    ui.kvList([[tr("panel.workspace.overview.046"), (() => { const ms = Object.values(pt.modules || {});
      return tr("panel.workspace.overview.047", ms.length, ms.filter((m) => m.state === "running").length, ms.filter((m) => m.state !== "running").length); })()]]),
    table(h, [tr("panel.workspace.overview.046"), tr("panel.workspace.overview.048"), tr("panel.workspace.overview.049"), tr("panel.workspace.overview.014")],
      Object.entries(pt.modules || {}).filter(([, m]) => (m.health && m.health !== "ok" && m.health !== "off") || (m.autostart && m.state !== "running"))
        .sort(([a], [b]) => a.localeCompare(b)).map(([id, m]) => [
        h("span", { class: "mono" }, id), ui.workerPill(m.state), m.autostart ? tr("panel.workspace.overview.050") : tr("panel.workspace.overview.051"), m.health ? healthPill(ui, m.health) : "—"]),
      tr("panel.workspace.overview.052")),
  ] : []);

  const ct = C && C.up ? C.topic : null;
  if (els.grid) {
    const problem = new Map([
      [els.status, st && st.health !== "ok"],
      [els.fault, !!(nFault || (ft && (ft.held_actions || []).length))],
      [els.mission, !!(mt && Object.values(mt.queues || {}).some((q) => q.waiting))],
      [els.lease, false],
      [els.payload, !!(pt && Object.values(pt.modules || {}).some((m) => (m.health && m.health !== "ok" && m.health !== "off") || (m.autostart && m.state !== "running")))],
      [els.record, !!(rec && (rec.actual_state !== "running" || (rm.write_errors || 0) > 0))],
      [els.config, !!(ct && ((ct.mismatch || []).length || ct.drift))],
    ]);
    const order = [...problem.keys()].sort((a, b) => Number(problem.get(b)) - Number(problem.get(a)));
    if (order.some((c, i) => els.grid.children[i] !== c)) els.grid.append(...order);
  }

  // 설정
  els.config.show(sys.feedState(C, "config-manager"), ct ? [
    ui.kvList([[tr("panel.workspace.overview.053"), (ct.mismatch || []).length ? (ct.mismatch || []).map((x) => typeof x === "string" ? x : JSON.stringify(x)).join(" · ") : tr("panel.workspace.overview.010")],
               [tr("panel.workspace.overview.054"), tr("panel.workspace.overview.055", (ct.snapshots || []).length)], [tr("panel.workspace.overview.056"), ct.drift ? tr("panel.workspace.overview.057") : tr("panel.workspace.overview.010")],
               [tr("panel.workspace.overview.058"), ct.profile ? (ct.profile.name || (ct.profile.error ? tr.msg(ct.profile.error) : JSON.stringify(ct.profile))) : "—"]]),
  ] : []);

  // 명령 임대
  const rows = [];
  for (const [id, ls] of Object.entries(leases))
    for (const [role, l] of Object.entries(ls))
      rows.push([h("span", { class: "mono" }, id), role, h("span", { class: "mono" }, l.cmd), l.origin || l.from || "—", `${l.left_ms} ms`]);
  els.lease.show(leaseAt ? null : [tr("panel.workspace.overview.059"), "idle"],
    [table(h, [tr("panel.workspace.overview.013"), tr("panel.workspace.overview.060"), tr("panel.workspace.overview.061"), tr("panel.workspace.overview.062"), tr("panel.workspace.overview.063")], rows, tr("panel.workspace.overview.064"))]);
}

export default {
  mount(el, ctx) {
    const { h, ui } = ctx;
    els.root = el;
    els.tHealth = ui.tile(tr("panel.workspace.overview.014"));
    els.tFault = ui.tile(tr("panel.workspace.overview.065"));
    els.tRefused = ui.tile(tr("panel.workspace.overview.066"));
    els.tRecord = ui.tile(tr("panel.workspace.overview.067"));
    els.status = makeCard(ui, h, tr("panel.workspace.overview.068"));
    els.fault = makeCard(ui, h, tr("panel.workspace.overview.069"));
    els.mission = makeCard(ui, h, tr("panel.workspace.overview.070"));
    els.record = makeCard(ui, h, tr("panel.workspace.overview.071"));
    els.payload = makeCard(ui, h, tr("panel.workspace.overview.072"));
    els.config = makeCard(ui, h, tr("panel.workspace.overview.073"));
    els.lease = makeCard(ui, h, tr("panel.workspace.overview.074"));
    el.append(
      ui.panelHead({ title: tr("panel.workspace.overview.075"), actions: [ui.iconButton({ icon: "refresh", title: tr("panel.workspace.overview.076"), onClick: () => loadLeases(ctx) })] }),
      h("div", { class: "stack" },  // 숫자 줄과 카드들 사이 block(점검표 5)
        ui.tiles(els.tHealth, els.tFault, els.tRefused, els.tRecord),
        els.grid = h("div", { class: "cols2" }, els.status, els.fault, els.mission, els.lease, els.payload, els.record, els.config)));
    unwant = sys.want(["mission", "payload", "config"]);
    loadLeases(ctx);
    leaseTimer = setInterval(() => loadLeases(ctx), LEASE_MS);
  },

  update(state, ctx) { render(state, ctx); },

  unmount() {
    if (unwant) unwant();
    unwant = null;
    clearInterval(leaseTimer); leaseTimer = null; els = {}; leases = {}; leaseAt = 0; },
};
