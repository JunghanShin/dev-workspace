// 매니저 주제 받기(ui/system-panel.md 2장). 건강 띠(shell.js)와 패널 "시스템"이 함께 쓴다(ES 모듈 하나 = 화면에 하나).
//
//   찾기: GET /workers에서 kind "manager"인 워커마다 계약 GET /workers/{id}/io를 한 번 읽어, 내보내는 역할
//         (system·fault·mission·payload·config)의 매니저를 안다. record는 역할이 없어 type "record-manager"로
//   받기: 그 매니저가 떠 있으면 스트림을 구독해(streams.js, 화면 하나에 연결 하나 /streams?ids=…, docs/stream-mux.md)
//         hz 2로 주제를 합친다. 꺼지면 구독을 끊는다
//   get(role) → null(설치 안 됨) | {worker, state: "running"|…, up, got, topic, events}
//   늘 받는 것은 띠에 쓰는 system·fault 둘. 나머지는 want()한 동안만(패널)

import { t as tr } from "/i18n.js";
import { subscribe } from "/streams.js";

export const ROLES = ["system", "fault", "mission", "payload", "config"];
const HZ = 2;
const MAX_EVENTS = 20;
const ALWAYS = new Set(["system", "fault"]);
const wanted = {};     // 역할 → want() 횟수
let lastState = null, lastApi = null;

const roles = {};      // 역할 → 워커 id
const probed = {};     // 워커 id → "pending" | "done"
const feeds = {};      // 워커 id → {off, up, got, topics, events}
let workers = {};      // 워커 id → /workers 한 줄

function closeFeed(id) {
  const f = feeds[id];
  if (f && f.off) f.off();
  delete feeds[id];
}

function openFeed(id) {
  if (feeds[id]) return;
  const f = { off: null, up: false, got: false, topics: null, events: [] };
  feeds[id] = f;
  // 끊김·연결 오류는 streams.js가 {stream: "down"}으로 알린다(다시 붙는 것도 streams.js)
  f.off = subscribe(id, HZ, (msg) => {
    if (feeds[id] !== f) return;
    if (msg.stream === "down") { f.up = false; f.topics = null; return; }
    if (msg.kf || !f.topics) f.topics = { ...(msg.topics || {}) };
    else Object.assign(f.topics, msg.topics || {});
    f.up = true;
    f.got = true;
    if (Array.isArray(msg.events) && msg.events.length) {
      const seen = new Set(f.events.map((e) => `${e.source}|${e.seq}`));
      for (const e of msg.events) if (!seen.has(`${e.source}|${e.seq}`)) f.events.push(e);
      if (f.events.length > MAX_EVENTS) f.events.splice(0, f.events.length - MAX_EVENTS);
    }
  });
}

async function probe(id, api) {
  probed[id] = "pending";
  try {
    const io = await api("GET", `/workers/${encodeURIComponent(id)}/io`);
    const provides = io && typeof io.provides === "object" && io.provides ? Object.keys(io.provides) : [];
    for (const r of provides) if (ROLES.includes(r)) roles[r] = id;
    probed[id] = "done";
  } catch {
    delete probed[id];  // 다음 갱신 때 다시
  }
}

// 셸 갱신마다 부름: 새 매니저는 계약을 읽고, 떠 있는 것만 스트림을 연다
export function sync(state, api) {
  lastState = state;
  lastApi = api;
  workers = state.byId || {};
  const managers = (state.workers || []).filter((w) => w.kind === "manager");
  for (const w of managers) if (!probed[w.id]) probe(w.id, api);
  for (const [r, id] of Object.entries(roles)) if (!workers[id]) delete roles[r];  // 지워진 매니저
  const want = new Set(Object.entries(roles).filter(([r, id]) => (ALWAYS.has(r) || wanted[r] > 0) &&
    workers[id] && workers[id].actual_state === "running").map(([, id]) => id));
  for (const id of Object.keys(feeds)) if (!want.has(id)) closeFeed(id);
  for (const id of want) openFeed(id);
}

// 패널이 열려 있는 동안 더 받을 역할(띠에 안 쓰는 것). 돌려준 함수로 그만 받음
export function want(list) {
  for (const r of list) wanted[r] = (wanted[r] || 0) + 1;
  if (lastState) sync(lastState, lastApi);
  return () => {
    for (const r of list) wanted[r] = Math.max(0, (wanted[r] || 0) - 1);
    if (lastState) sync(lastState, lastApi);
  };
}

export function get(role) {
  const id = roles[role];
  if (!id || !workers[id]) return null;
  const w = workers[id];
  const f = feeds[id];
  return { worker: id, state: w.actual_state, up: !!(f && f.up), got: !!(f && f.got), topic: f && f.topics ? f.topics[role] || null : null,
           events: f ? f.events : [] };
}

// record-manager: 주제가 없어 /workers 한 줄(지표)
export function record() {
  return Object.values(workers).find((w) => w.kind === "manager" && w.type === "record-manager") || null;
}

// 띠·패널 공용 글자
export const HEALTH = {
  ok: ["check", tr("system.001"), "ok"], degraded: ["alert", tr("system.002"), "warn"], fault: ["alert", tr("system.003"), "bad"],
  starting: ["refresh", tr("system.004"), "info"], off: ["stop", tr("system.005"), "idle"],
};
export const SEVERITY = { warning: [tr("system.002"), "warn"], error: [tr("system.006"), "bad"], critical: [tr("system.007"), "bad"], none: [tr("system.008"), "ok"] };

// 매니저 카드의 상태 글자: null(정상 = 주제 있음) 또는 [글자, kind]
export function feedState(f, role) {  // role: ROLES 의 이름 — 매니저 이름은 화면이 적지 않는다(계약으로 찾은 것만 안다)
  if (!f) return [tr("system.009", role), "idle"];
  if (f.state !== "running") return [tr("system.010", f.worker, f.state || "—"), "idle"];
  if (!f.got) return [tr("system.011"), "idle"];
  if (!f.up || !f.topic) return [tr("system.012", f.worker), "warn"];
  return null;
}
