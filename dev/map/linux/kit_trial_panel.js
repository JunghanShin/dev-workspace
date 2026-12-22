// 화면 JS 실행 기록(dev/map) — 부품 시험 패널: 저장소 화면에 부르는 곳이 없는 공통 부품(ui/web/kit.js)·셸 ctx 도구·
// 제품 모드 갈래를 실제 화면(계측 사본)에서 한 번씩 부르고 사건(누르기·끌기·바꾸기)을 보낸다. 작업 사본의 시험 워커 kitw 패널로만
// 쓰인다(kit_trial.sh 가 넣음) — 저장소 화면에는 붙지 않는다. 끝나면 window.__kitTrial = {done, steps, errors}
import { t as tr } from "/i18n.js";
import { subscribe, stats } from "/streams.js";
import { checkObject } from "/config_check.js";

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const ptr = (b, type) => b.dispatchEvent(new PointerEvent(type, { pointerId: 1, bubbles: true }));

export default {
  async mount(el, ctx) {
    const ui = ctx.ui;
    const log = { done: false, steps: [], errors: [] };
    window.__kitTrial = log;
    const step = async (name, fn) => {
      try { await fn(); log.steps.push(name); } catch (e) { log.errors.push(name + ": " + (e && e.message)); }
    };
    const box = ctx.h("div", { class: "kit-trial" });
    el.appendChild(box);
    const put = (...xs) => { for (const x of xs) if (x) box.appendChild(x); return xs[0]; };

    await step("holdButton", async () => {
      const b = put(ui.holdButton({ icon: "play", title: "hold", onStart() {}, onStop() {} }));
      ptr(b, "pointerdown"); ptr(b, "pointerup");
    });
    await step("tapHoldButton", async () => {
      const b = put(ui.tapHoldButton({ icon: "plus", title: "tap", holdMs: 30, onTap() {}, onHoldStart() {}, onHoldStop() {} }));
      ptr(b, "pointerdown"); ptr(b, "pointerup");            // 짧게: onTap
      ptr(b, "pointerdown"); await sleep(80); ptr(b, "pointerup");  // 길게: onHoldStart → onHoldStop
      ptr(b, "pointerdown"); ptr(b, "pointercancel");
      ptr(b, "pointerdown"); b.dispatchEvent(new PointerEvent("lostpointercapture", { pointerId: 1 }));
    });
    await step("slider", async () => {
      const s = put(ui.slider({ min: 0, max: 10, value: 2, left: "minus", right: "plus", format: (v) => v + "x", onChange() {}, onInput() {} }));
      s.input.dispatchEvent(new Event("pointerdown")); s.input.value = 5;
      s.input.dispatchEvent(new Event("input")); s.input.dispatchEvent(new Event("change"));
      s.set(3, 20); s.set(null);
    });
    await step("jog", async () => {
      const j = put(ui.jog({ left: "minus", right: "plus", onDir() {} }));
      j.input.value = 0.9; j.input.dispatchEvent(new Event("input"));
      j.input.dispatchEvent(new Event("change"));
    });
    await step("segmented", async () => {
      const g = put(ui.segmented([{ value: "a", icon: "play", title: "a" }, { value: "b", icon: "stop", title: "b" }], () => {}));
      g.buttons[1].click(); g.set("b");
    });
    await step("media", async () => {
      const m = put(ui.media({}));
      m.onPoint = () => {};
      m.setUrl("about:blank#x"); m.setMessage("x"); m.setUrl(""); m.stop();
      m.querySelector(".media-hit").dispatchEvent(new MouseEvent("click", { clientX: 1, clientY: 1 }));
    });
    await step("block·actions", async () => { put(ui.block("t", ctx.h("span", {}, "x")), ui.actions(ctx.h("span", {}, "y"))); });
    await step("panelTabs.current", async () => {
      const p = put(ui.panelTabs([{ id: "a", label: "a", body: ctx.h("div") }, { id: "b", label: "b", body: ctx.h("div") }]));
      p.current();
    });
    await step("panelHead.actions", async () => {
      ui.setProduct(true);
      try { put(ui.panelHead({ title: "x", actions: [ctx.h("span", { class: "ph-sep" }), ctx.h("span")] })); } finally { ui.setProduct(false); }
    });
    await step("product branches", async () => {
      ui.setProduct(true);
      try {
        ui.isProduct();
        const c = ui.workerControls(ctx, ctx.workerId); c.update({});
        const s = ui.workerSettings(ctx, ctx.workerId); s.show(); s.update({}); s.dispose();
      } finally { ui.setProduct(false); }
    });
    await step("workerControls.autostart", async () => {
      const c = put(ui.workerControls(ctx, ctx.workerId, { autostart: true }));
      c.update({ desired_state: "stopped", actual_state: "stopped", autostart: false });
      const auto = [...c.querySelectorAll("button")].find((b) => b.onclick && b !== c.querySelector(".primary"));
      if (auto) auto.onclick();
      await sleep(500);
    });
    await step("ctx tools", async () => {
      put(ctx.stateBadge("running"), ctx.stateBadge(""));
      await ctx.mergeConfig(ctx.workerId, { "zz.mode": "b", "zz.items": null });
    });
    await step("i18n", async () => {
      tr.code({ code: "not_found" }); tr.code({ error: { code: "zz_none", message: "m" } }, "f");
      tr.fields({ a: { id: "kit.044" }, b: { message: "x" } });
    });
    await step("config_check", async () => {
      const errs = {};
      checkObject([{ key: "m", type: "enum", options: [["a", "A"], "b"] }], { m: "b" }, "", errs);
      checkObject([{ key: "m", type: "enum", options: ["a"] }], { m: "z" }, "", errs);
    });
    await step("settings form", async () => {
      const s = ui.workerSettings(ctx, ctx.workerId, { title: "kitw" });
      await s.show();
      await sleep(1500);
      const dlg = [...document.querySelectorAll("dialog")].pop();
      if (dlg) {
        for (const sel of dlg.querySelectorAll(".cfg select")) {
          sel.value = sel.options[sel.options.length - 1].value; sel.dispatchEvent(new Event("change"));
        }
        for (const inp of dlg.querySelectorAll(".cfg input")) { inp.dispatchEvent(new Event("input")); }
        for (const d of dlg.querySelectorAll("details")) { d.open = true; d.dispatchEvent(new Event("toggle")); }
        await sleep(300);
        dlg.close && dlg.close();
      }
      s.dispose && s.dispose();
    });
    await step("streams", async () => {
      stats();
      const off = subscribe("zz-no-such-worker", 1, () => {});
      await sleep(4000);
      off();
    });
    log.done = true;
  },
  unmount() {},
};
