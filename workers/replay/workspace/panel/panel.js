// replay 워커 패널(워크스페이스 연동 ③층). 데이터 버스 녹화·재생.
// 공통 부품(ctx.ui)으로만 그린다(ui/README.md "패널 디자인 규칙"). 명령은 "replay.<명령>", 상태는 get_status의 replay 칸(2초마다).
import { t as tr } from "/i18n.js";
const STATUS_MS = 2000;
let els = {};
let timer = null;

async function command(ctx, cmd, args = {}) {
  return ctx.api("POST", `/workers/${ctx.workerId}/command`, { cmd, args });
}

async function refresh(ctx) {
  const w = ctx.state().byId[ctx.workerId];
  if (!w || w.actual_state !== "running") { render(ctx, null, null); return; }
  try {
    const [s, l] = await Promise.all([command(ctx, "get_status"), command(ctx, "replay.list")]);
    render(ctx, s && s.replay, l);
  } catch {
    render(ctx, null, null);
  }
}

function render(ctx, r, l) {
  const { h, ui, act } = ctx;
  const rec = r && r.recording, pl = r && r.playing;
  els.recPill.set(rec && rec.active ? "record" : null, rec && rec.active ? (rec.link ? tr("panel.replay.001") : tr("panel.replay.002")) : tr("panel.replay.003"),
    rec && rec.active ? (rec.link ? "bad" : "warn") : "idle");
  els.playPill.set(pl && pl.active ? "play" : null, pl && pl.active ? tr("panel.replay.004") : tr("panel.replay.005"), pl && pl.active ? "ok" : "idle");
  els.recFrames.set(rec ? rec.frames : null, 0);
  els.recMb.set(rec ? rec.mb : null, 1);
  els.playFrames.set(pl ? pl.frames : null, 0);
  els.consumers.set(pl ? pl.consumers : null, 0);
  els.state.set(r ? [
    [tr("panel.replay.006"), rec.name ? `${rec.name} ← ${rec.source}${rec.active ? "" : tr("panel.replay.007")}` : "—"],
    [tr("panel.replay.008"), rec.error || tr("panel.replay.009")],
    [tr("panel.replay.010"), pl.name ? tr("panel.replay.012", pl.name, pl.frames, pl.total, pl.speed, pl.loop ? tr("panel.replay.011", pl.loops) : "", pl.active ? "" : tr("panel.replay.007")) : "—"],
    [tr("panel.replay.013"), r.bus_socket],
    [tr("panel.replay.014"), l ? `${r.dir} · ${l.total_mb.toFixed(1)} / ${l.max_total_mb} MB` : r.dir],
  ] : [[tr("panel.replay.015"), tr("panel.replay.016")]]);
  const items = (l && l.recordings) || [];
  els.list.replaceChildren(...(items.length ? items.map((i) => h("tr", {},
    h("td", {}, i.name), h("td", {}, i.source), h("td", {}, i.created || "—"),
    h("td", {}, `${i.width}×${i.height} ${i.pixel}`), h("td", {}, String(i.frames)),
    h("td", {}, `${i.seconds.toFixed(1)} s`), h("td", {}, `${i.mb.toFixed(1)} MB`),
    h("td", {}, h("div", { class: "btnrow" },
      ui.iconButton({ icon: "play", title: tr("panel.replay.017"), onClick: () => act(tr("panel.replay.010"), () =>
        command(ctx, "replay.play_start", { name: i.name, speed: Number(els.speed.value) || 1, loop: els.loop.checked })) }),
      ui.iconButton({ icon: "trash", title: tr("panel.replay.018"), kind: "danger", onClick: () => {
        if (confirm(tr("panel.replay.019", i.name))) act(tr("panel.replay.018"), () => command(ctx, "replay.delete", { name: i.name }));
      } }))))) : [h("tr", {}, h("td", { colspan: 8, class: "hint" }, r ? tr("panel.replay.003") : tr("panel.replay.016")))]));
}

function stamp() {
  const d = new Date(), p = (n) => String(n).padStart(2, "0");
  return `rec-${d.getFullYear()}${p(d.getMonth() + 1)}${p(d.getDate())}-${p(d.getHours())}${p(d.getMinutes())}${p(d.getSeconds())}`;
}

export default {
  mount(el, ctx) {
    const { h, ui, act } = ctx;
    const id = ctx.workerId;
    els.pill = ui.workerPill(null);
    els.recPill = ui.pill(null, tr("panel.replay.003"), "idle");
    els.playPill = ui.pill(null, tr("panel.replay.005"), "idle");
    els.controls = ui.workerControls(ctx, id);
    els.settings = ui.workerSettings(ctx, id, { title: tr("panel.replay.020") });
    const settingsBtn = ui.settingsButton(els.settings, tr("panel.replay.021"));
    els.recFrames = ui.tile(tr("panel.replay.022"));
    els.recMb = ui.tile(tr("panel.replay.023"), "MB");
    els.playFrames = ui.tile(tr("panel.replay.024"));
    els.consumers = ui.tile(tr("panel.replay.025"));
    els.state = ui.kvList();

    const source = h("input", { type: "text", placeholder: tr("panel.replay.026"), style: "width:150px" });
    const name = h("input", { type: "text", placeholder: tr("panel.replay.027"), style: "width:170px" });
    const seconds = h("input", { type: "text", inputmode: "decimal", placeholder: tr("panel.replay.028"), style: "width:80px" });
    const recStart = ui.iconButton({ icon: "record", label: tr("panel.replay.006"), title: tr("panel.replay.029"),
      onClick: () => act(tr("panel.replay.006"), () => {
        const args = { source: source.value.trim(), name: name.value.trim() || stamp() };
        if (seconds.value.trim()) args.seconds = Number(seconds.value);
        return command(ctx, "replay.record_start", args);
      }) });
    const recStop = ui.iconButton({ icon: "stop", label: tr("panel.replay.030"), title: "replay.record_stop",
      onClick: () => act(tr("panel.replay.030"), () => command(ctx, "replay.record_stop")) });
    els.speed = h("input", { type: "text", inputmode: "decimal", value: "1", title: tr("panel.replay.031"), style: "width:60px" });
    els.loop = h("input", { type: "checkbox" });
    const playStop = ui.iconButton({ icon: "stop", label: tr("panel.replay.032"), title: "replay.play_stop",
      onClick: () => act(tr("panel.replay.032"), () => command(ctx, "replay.play_stop")) });
    els.list = h("tbody");

    // 탭(ui/worker-panels.md): 운용 = 녹화·재생·녹화 목록, 상태 = 셈 타일·상태. 개발 도구라 도구 탭 없음
    const run = h("div", {},
      h("div", { class: "cols2" },
        ui.card(tr("panel.replay.006"), h("div", { class: "btnrow" }, source, name, seconds, recStart, recStop),
          h("div", { class: "hint", style: "margin-top:6px" }, tr("panel.replay.033"))),
        ui.card(tr("panel.replay.010"), h("div", { class: "btnrow" }, h("span", {}, tr("panel.replay.034")), els.speed,
          h("label", {}, els.loop, tr("panel.replay.035")), playStop),
          h("div", { class: "hint", style: "margin-top:6px" }, tr("panel.replay.036")))),
      h("div", { style: "margin-top:12px" }, ui.card(tr("panel.replay.037"), h("table", {},
        h("thead", {}, h("tr", {}, [tr("panel.replay.038"), tr("panel.replay.039"), tr("panel.replay.040"), tr("panel.replay.041"), tr("panel.replay.042"), tr("panel.replay.043"), tr("panel.replay.044"), ""].map((t) => h("th", {}, t)))),
        els.list))));
    const status = h("div", {}, ui.tiles(els.recFrames, els.recMb, els.playFrames, els.consumers),
      h("div", { style: "margin-top:12px" }, ui.card(tr("panel.replay.015"), els.state)));
    el.append(
      ui.panelHead({ title: id, badges: [els.pill, els.recPill, els.playPill],
        actions: [settingsBtn, h("span", { class: "ph-sep" }), els.controls] }),
      ui.panelTabs([{ id: "run", label: tr("panel.replay.045"), body: run }, { id: "status", label: tr("panel.replay.015"), body: status }]),
    );
    refresh(ctx);
    timer = setInterval(() => refresh(ctx), STATUS_MS);
  },

  update(state, ctx) {
    const w = state.byId[ctx.workerId];
    if (!w) return;
    els.pill.set(w.actual_state);
    els.controls.update(w);
    els.settings.update(w);
  },

  unmount() {
    clearInterval(timer);
    timer = null;
    if (els.settings) els.settings.dispose();
    els = {};
  },
};
