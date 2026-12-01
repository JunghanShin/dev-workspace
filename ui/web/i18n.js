// 화면 글 언어팩(아키텍처 기준 I6): 코드에는 아이디만, 글은 한곳(lang/<언어>.json)에서.
//
//   import { t } from "/i18n.js";
//   t("kit.close")                 → "닫기"
//   t("kit.range", lo, hi)         → 팩 글 "{0} ~ {1} 사이여야 합니다" 의 {0}·{1} 을 채움
//   t.code(err)                    → 서버 오류 {code, message}: 팩에 "err.<code>" 가 있으면 그 글, 없으면 서버 message
//   t.msg({id, args, message})     → 서버가 보낸 화면 글 하나(설정 검사·빌드 진행 등), t.fields({칸: 그것}) 은 묶음째
//
// 언어: localStorage "workspace.lang" → <html lang> → "ko". 팩: /lang/<언어>.json(셸) + 패널마다
// /panels/<패널>/lang/<언어>.json(셸이 패널 목록을 받은 뒤 addPanelPack 으로 더함). 없는 아이디는 아이디 그대로 보인다
// (검사 dev/test_workers.py I18n 이 코드의 아이디와 팩 키가 짝인지 본다).

const dict = Object.create(null);

function pickLang() {
  try {
    const v = localStorage.getItem("workspace.lang");
    if (v) return v;
  } catch { /* 저장소를 못 쓰면 기본 */ }
  return document.documentElement.lang || "ko";
}

export const lang = pickLang();

async function load(url) {
  try {
    const r = await fetch(url, { cache: "no-cache" });  // 갱신 뒤 옛 팩이 남지 않게(바뀐 것만 다시 받음)
    if (!r.ok) return false;
    Object.assign(dict, await r.json());
    return true;
  } catch {
    return false;  // 팩이 없는 패널(옛 패널)은 글을 코드에 그대로 둔 것
  }
}

await load(`/lang/${lang}.json`);

// 서버가 함께 보낸 팩 {언어: {아이디: 글}}(워커 설정 스키마 texts 등)에서 지금 언어 것을 더한다
export function addTexts(texts) {
  const d = texts && (texts[lang] || texts.ko);
  if (d && typeof d === "object") Object.assign(dict, d);
}

export function addPanelPack(panelId) {
  return load(`/panels/${encodeURIComponent(panelId)}/lang/${lang}.json`);
}

export function t(id, ...args) {
  const s = dict[id];
  if (s === undefined) return id;
  return args.length ? s.replace(/\{(\d+)\}/g, (m, i) => (args[+i] === undefined ? m : String(args[+i]))) : s;
}

t.has = (id) => dict[id] !== undefined;
// 서버가 보낸 화면 글 하나 {id, args, message}(아이디 + 채울 값 + 영어 설명). 글자면 그대로, 팩에 없으면 message
t.msg = (m) => {
  if (m == null || typeof m !== "object") return m == null ? "" : String(m);
  return m.id && dict[m.id] !== undefined ? t(m.id, ...(m.args || [])) : (m.message || m.id || "");
};
// {칸: 화면 글} 묶음(설정 검사 fields 등)을 글로
t.fields = (f) => Object.fromEntries(Object.entries(f || {}).map(([k, v]) => [k, t.msg(v)]));
t.code = (err, fallback) => {
  const code = err && (err.code || (err.error && err.error.code));
  if (code && dict["err." + code] !== undefined) return dict["err." + code];
  return (err && (err.message || (err.error && err.error.message))) || fallback || code || "";
};
