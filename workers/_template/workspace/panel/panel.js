// 예제 워커 패널(워크스페이스 연동 ③층, 워커 폴더 workspace/panel/). 워크스페이스 화면이 이 폴더를 읽어 왼쪽 목록에 붙인다.
// 공통 부품(ctx.ui)으로만 그린다(ui/README.md "패널 디자인 규칙"). 명령은 "<모듈>.<명령>", 상태는 get_status의 모듈 칸.
// 실시간 값(source)은 텔레메트리 스트림(design.md 9.7)으로, 나머지는 2초마다 get_status.
// 스트림은 셸의 ctx.stream(화면 하나에 연결 하나, docs/stream-mux.md). 옛 길 EventSource("/workers/<id>/stream")도 그대로 된다
import { t as tr } from "/i18n.js";
const STATUS_MS = 2000;
const STREAM_HZ = 10;
let els = {};
let timer = null;

async function command(ctx, cmd, args = {}) {
  return ctx.api("POST", `/workers/${ctx.workerId}/command`, { cmd, args });
}

// 스트림: 첫 메시지는 기준 상태(kf, 모든 주제), 이후 바뀐 주제만. 워커가 꺼지거나 연결이 끊기면 {"stream": "down"}
function startStream(ctx) {
  const mine = els;
  els.unstream = ctx.stream(ctx.workerId, STREAM_HZ, (msg) => {
    if (els !== mine) return;
    if (msg.stream === "down") { els.topics = null; showSource(null); return; }
    if (msg.kf) els.topics = { ...msg.topics };
    else if (els.topics) Object.assign(els.topics, msg.topics);
    if (els.topics) showSource(els.topics.source);
  });
}

function showSource(s) {
  els.seq.set(s ? s.seq : null, 0);
  els.mean.set(s ? s.mean : null, 3);
  els.rate.set(s ? s.rate_hz : null, 1);
  els.live.set(s ? "rx" : null, s ? tr("panel._template.001") : tr("panel._template.002"), s ? "ok" : "idle");
}

async function refresh(ctx) {
  const w = ctx.state().byId[ctx.workerId];
  if (!w || w.actual_state !== "running") { render(null); return; }
  try {
    render(await command(ctx, "get_status"));
  } catch {
    render(null);
  }
}

function render(d) {
  const src = d && d.source, pr = d && d.processor, pe = d && d.peer;
  if (!els.topics) showSource(src || null);
  els.src.set(src ? [
    [tr("panel._template.003"), tr("panel._template.004", src.bus.socket, src.bus.consumers, src.bus.dropped)],
    [tr("panel._template.005"), src.helper.cmd ? tr("panel._template.008", src.helper.cmd, src.helper.running ? tr("panel._template.006") : tr("panel._template.007"), src.helper.restarts) : tr("panel._template.009")],
  ] : [[tr("panel._template.010"), tr("panel._template.011")]]);
  els.proc.set(pr ? [
    [tr("panel._template.012"), `${pr.count}/${pr.window}`],
    [tr("panel._template.013"), `${pr.avg.toFixed(3)} · ${pr.min.toFixed(3)} · ${pr.max.toFixed(3)}`],
    [tr("panel._template.014"), String(pr.total)],
  ] : [[tr("panel._template.010"), "—"]]);
  els.peer.set(pe && pe.peer ? [
    [tr("panel._template.015"), pe.peer],
    [tr("panel._template.016"), tr("panel._template.018", pe.data_link ? tr("panel._template.016") : tr("panel._template.017"), pe.stream_link ? tr("panel._template.016") : tr("panel._template.017"))],
    [tr("panel._template.019"), tr("panel._template.020", pe.received, pe.lost, pe.peer_restarts)],
    [tr("panel._template.021"), pe.peer_topics && pe.peer_topics.source ? `seq ${pe.peer_topics.source.seq} · ${pe.peer_topics.source.rate_hz} Hz` : "—"],
  ] : [[tr("panel._template.015"), tr("panel._template.022")]]);
  els.peerRate.disabled = !(pe && pe.peer);
}

export default {
  mount(el, ctx) {
    const { h, ui, act } = ctx;
    const id = ctx.workerId;
    els.pill = ui.workerPill(null);
    els.live = ui.pill(null, tr("panel._template.002"), "idle");
    els.controls = ui.workerControls(ctx, id);
    els.settings = ui.workerSettings(ctx, id, { title: tr("panel._template.023") });
    const settingsBtn = ui.settingsButton(els.settings, tr("panel._template.024"));
    els.seq = ui.tile(tr("panel._template.025"));
    els.mean = ui.tile(tr("panel._template.026"));
    els.rate = ui.tile(tr("panel._template.027"), "Hz");
    els.src = ui.kvList();
    els.proc = ui.kvList();
    els.peer = ui.kvList();
    const rateIn = h("input", { type: "text", inputmode: "decimal", placeholder: "Hz", style: "width:80px" });
    const setRate = ui.iconButton({ icon: "send", label: tr("panel._template.028"), title: tr("panel._template.029"),
      onClick: () => act(tr("panel._template.030"), () => command(ctx, "source.set_rate", { hz: Number(rateIn.value) })) });
    els.peerRate = ui.iconButton({ icon: "send", label: tr("panel._template.031"), title: tr("panel._template.032"),
      onClick: () => act(tr("panel._template.031"), () => command(ctx, "peer.set_rate", { hz: Number(rateIn.value) })) });
    const reset = ui.iconButton({ icon: "refresh", label: tr("panel._template.033"), title: "source.reset, processor.reset, peer.reset",
      onClick: () => act(tr("panel._template.033"), async () => {
        await command(ctx, "source.reset"); await command(ctx, "processor.reset"); await command(ctx, "peer.reset");
      }) });
    // 탭(ui/worker-panels.md): 운용 = 주 값과 운용 조작(역할 명령), 상태 = 모듈별 상세 값, 도구 = 정비·시험(개발할 때만)
    const run = h("div", {}, ui.tiles(els.seq, els.mean, els.rate),
      h("div", { style: "margin-top:12px" }, ui.card(tr("panel._template.030"), h("div", { class: "btnrow" }, rateIn, setRate, els.peerRate))));
    const status = h("div", { class: "cols2" },
      ui.card(tr("panel._template.034"), els.src),
      ui.card(tr("panel._template.035"), els.proc),
      ui.card(tr("panel._template.036"), els.peer));
    const tools = h("div", {}, ui.card(tr("panel._template.037"), h("div", { class: "btnrow" }, reset),
      h("div", { class: "hint", style: "margin-top:6px" }, tr("panel._template.038"))));
    el.append(
      ui.panelHead({ title: id, badges: [els.pill, els.live], actions: [settingsBtn, h("span", { class: "ph-sep" }), els.controls] }),
      ui.panelTabs([{ id: "run", label: tr("panel._template.039"), body: run }, { id: "status", label: tr("panel._template.010"), body: status },
                    { id: "tools", label: tr("panel._template.040"), body: tools, devOnly: true }]),
    );
    refresh(ctx);
    timer = setInterval(() => refresh(ctx), STATUS_MS);
    startStream(ctx);
  },

  update(state, ctx) {
    const w = state.byId[ctx.workerId];
    if (!w) return;
    els.pill.set(w.actual_state);
    els.controls.update(w);
    els.settings.update(w);
  },

  unmount() {
    if (els.unstream) els.unstream();
    clearInterval(timer);
    timer = null;
    if (els.settings) els.settings.dispose();
    els = {};
  },
};
