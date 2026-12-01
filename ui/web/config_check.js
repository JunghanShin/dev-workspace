// 설정 값 검사(워커 설정 창, kit.js 에서 뗌): 스키마 칸마다 형식·범위. 서버(Manager schema.cpp)와 같은 규칙, 글은 언어팩
import { t as tr } from "/i18n.js";

const IPV4_RE = /^(25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)(\.(25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)){3}$/;
const HOST_RE = /^[A-Za-z0-9]([A-Za-z0-9.-]{0,251}[A-Za-z0-9])?$/;
const STREAM_URL_RE = /^(rtsp|rtsps|srt|udp|rtmp):\/\/[^/\s:]+(:\d{1,5})?(\/\S*)?$/;
export const optVal = (o) => (Array.isArray(o) ? o[0] : o);

function checkNum(f, v, integer) {
  if (typeof v !== "number" || !Number.isFinite(v) || (integer && !Number.isInteger(v))) return integer ? tr("kit.033") : tr("kit.034");
  const lo = f.min, hi = f.max;
  if ((lo != null && v < lo) || (hi != null && v > hi)) {
    if (lo != null && hi != null) return tr("kit.035", lo, hi);
    return lo != null ? tr("kit.036", lo) : tr("kit.037", hi);
  }
  return null;
}

function checkStr(f, v) {
  if (typeof v !== "string") return tr("kit.038");
  if (f.format === "ipv4" && !IPV4_RE.test(v)) return tr("kit.039");
  if (f.format === "host_port") {
    const i = v.lastIndexOf(":"), host = v.slice(0, i), port = v.slice(i + 1);
    if (i <= 0 || !/^\d+$/.test(port) || +port < 1 || +port > 65535 || !HOST_RE.test(host)) return tr("kit.040");
  }
  if (f.format === "stream_url" && !STREAM_URL_RE.test(v)) return tr("kit.041");
  if (f.format === "worker_id" && !/^[a-z0-9][a-z0-9_-]{0,63}$/.test(v)) return tr("kit.042");
  if (f.pattern && !new RegExp(f.pattern).test(v)) return tr("kit.043");
  return null;
}

function checkValue(f, v, path, errs) {
  let m = null;
  if (f.type === "string") m = checkStr(f, v);
  else if (f.type === "int" || f.type === "number") m = checkNum(f, v, f.type === "int");
  else if (f.type === "bool") m = typeof v === "boolean" ? null : tr("kit.044");
  else if (f.type === "enum") m = (f.options || []).some((o) => optVal(o) === v) ? null : tr("kit.045");
  else if (f.type === "list") {
    if (!Array.isArray(v)) m = tr("kit.046");
    else {
      const seen = new Set();
      v.forEach((item, i) => {
        const p = `${path}[${i}]`;
        if (!item || typeof item !== "object" || Array.isArray(item)) { errs[p] = tr("kit.047"); return; }
        checkObject(f.fields || [], item, p + ".", errs);
        const k = f.item_key && item[f.item_key];
        if (typeof k === "string") {
          if (seen.has(k)) errs[`${p}.${f.item_key}`] = tr("kit.048") + k;
          seen.add(k);
        }
      });
    }
  } else if (f.type === "map") {
    if (!v || typeof v !== "object" || Array.isArray(v)) m = tr("kit.049");
    else for (const [k, x] of Object.entries(v)) {
      const p = `${path}.${k}`;
      const num = f.value_type === "int" || f.value_type === "number";
      const e = f.key_pattern && !new RegExp(f.key_pattern).test(k) ? tr("kit.050") + (k || tr("kit.051"))
        : num ? checkNum(f, x, f.value_type === "int") : typeof x === "string" ? null : tr("kit.038");
      if (e) errs[p] = e;
    }
  }
  if (m) errs[path] = m;
}

export function checkObject(fields, obj, prefix, errs) {
  for (const f of fields) {
    const v = obj[f.key];
    if (v === undefined || v === null) { if (f.required) errs[prefix + f.key] = tr("kit.052"); continue; }
    checkValue(f, v, prefix + f.key, errs);
  }
  return errs;
}
