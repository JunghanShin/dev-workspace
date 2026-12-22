// JS 함수 연결도(dev/map) 바탕 조각 — js_ast.js 가 쓰는 이름표·AST 도우미(acorn). 파일 하나 상한(800줄) 때문에 나눔
"use strict";
const acorn = require("acorn");

const GLOBALS = new Set(["window", "document", "console", "Math", "JSON", "Object", "Array", "Number", "String", "Promise",
  "location", "localStorage", "sessionStorage", "navigator", "history", "Date", "URL", "URLSearchParams", "EventSource",
  "WebSocket", "fetch", "setTimeout", "clearTimeout", "setInterval", "clearInterval", "requestAnimationFrame",
  "cancelAnimationFrame", "encodeURIComponent", "decodeURIComponent", "parseInt", "parseFloat", "isNaN", "isFinite",
  "Boolean", "Symbol", "Map", "Set", "WeakMap", "Error", "TypeError", "RegExp", "Intl", "performance", "alert", "confirm",
  "prompt", "atob", "btoa", "TextDecoder", "TextEncoder", "AbortController", "Blob", "FormData", "Image", "Event",
  "CustomEvent", "MutationObserver", "ResizeObserver", "IntersectionObserver", "getComputedStyle", "structuredClone",
  "queueMicrotask", "crypto", "HTMLElement", "Node", "Uint8Array", "DataView", "ArrayBuffer", "RTCPeerConnection",
  "MediaStream", "screen", "matchMedia", "globalThis", "import", "Function", "Reflect", "Proxy", "BigInt",
  "undefined", "NaN", "Infinity", "addEventListener", "removeEventListener", "dispatchEvent", "open", "close", "print"]);
const BUILTIN_METHODS = new Set(("appendChild append prepend replaceChildren removeChild remove insertBefore setAttribute " +
  "getAttribute removeAttribute addEventListener removeEventListener dispatchEvent querySelector querySelectorAll " +
  "getElementById closest contains focus blur click scrollIntoView scrollTo getBoundingClientRect toggle add " +
  "replace has get set delete clear forEach map filter reduce some every find findIndex includes indexOf push pop " +
  "shift unshift splice slice concat join sort reverse keys values entries flat flatMap fill split trim trimStart " +
  "trimEnd startsWith endsWith padStart padEnd toLowerCase toUpperCase toFixed toString toISOString toLocaleString " +
  "toLocaleTimeString toLocaleDateString localeCompare charAt charCodeAt match matchAll test exec repeat then catch " +
  "finally json text arrayBuffer blob abort send postMessage observe disconnect unobserve getContext fillRect " +
  "clearRect beginPath moveTo lineTo stroke fill arc closePath setTransform scale translate rotate measureText " +
  "fillText strokeText drawImage requestFullscreen play pause load getTime getHours getMinutes setHours now cloneNode " +
  "stopPropagation preventDefault setPointerCapture releasePointerCapture write read cancel getReader close " +
  "createElement createTextNode createElementNS item at assign freeze isArray from of parse stringify round floor " +
  "ceil max min abs sqrt pow log random trunc sign hypot atan2 cos sin isInteger addTrack getTracks createOffer " +
  "setLocalDescription setRemoteDescription addTransceiver splitText animate bind call apply").split(" "));

function parse(src) {
  const opt = { ecmaVersion: 2022, locations: true, allowHashBang: true };
  try { return acorn.parse(src, Object.assign({ sourceType: "module" }, opt)); }
  catch (e) { return acorn.parse(src, Object.assign({ sourceType: "script" }, opt)); }
}

function kids(n, f) {
  for (const k of Object.keys(n)) {
    if (k === "loc" || k === "start" || k === "end") continue;
    const v = n[k];
    if (Array.isArray(v)) { for (const x of v) if (x && typeof x.type === "string") f(x, k); }
    else if (v && typeof v.type === "string") f(v, k);
  }
}

const isFn = (n) => n && (n.type === "FunctionDeclaration" || n.type === "FunctionExpression" ||
  n.type === "ArrowFunctionExpression");

function memberText(m) {
  if (m.type === "Identifier") return m.name;
  if (m.type === "ThisExpression") return "this";
  if (m.type === "MemberExpression" && !m.computed) return memberText(m.object) + "." + m.property.name;
  return "?";
}

function collectParams(p, set) {
  if (!p) return;
  if (p.type === "Identifier") set.add(p.name);
  else if (p.type === "AssignmentPattern") collectParams(p.left, set);
  else if (p.type === "RestElement") collectParams(p.argument, set);
  else if (p.type === "ObjectPattern") for (const q of p.properties) collectParams(q.type === "RestElement" ? q.argument : q.value, set);
  else if (p.type === "ArrayPattern") for (const q of p.elements) collectParams(q, set);
}

module.exports = { GLOBALS, BUILTIN_METHODS, parse, kids, isFn, memberText, collectParams };
