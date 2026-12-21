// UI building blocks: icons, dials, chips, tabs. No data rules here.
import { el, svg } from "./lib.js";

const PATHS = {
  home: "M4 11l8-7 8 7v9h-5v-6H9v6H4z",
  user: "M12 12a4 4 0 100-8 4 4 0 000 8M4.5 21c0-4 3.4-6.5 7.5-6.5s7.5 2.5 7.5 6.5",
  plan: "M3 12h4l3-8 4 16 3-8h4",
  trend: "M4 18l6-7 4 4 6-9M15 6h5v5",
  card: "M3 5h18v14H3zM8.5 12.5a2 2 0 100-4 2 2 0 000 4M5.5 16c.6-1.5 1.7-2 3-2s2.4.5 3 2M14.5 9.5h4M14.5 13.5h4",
  chat: "M4 5h16v11h-8l-5 4v-4H4zM8.5 10.5h7",
  shield: "M12 3l8 3v6c0 4.5-3.2 7.5-8 9-4.8-1.5-8-4.5-8-9V6zM9 12l2.2 2.2L15.5 10",
  campus: "M4 20V9l8-5 8 5v11M4 20h16M9 20v-6h6v6M9 10.5h.01M15 10.5h.01",
  review: "M7 4h10v17H7zM10 4V3h4v1M10 10h4M10 14h4",
  more: "M5 12h.01M12 12h.01M19 12h.01",
  performance: "M4 9v6M7 7v10M17 7v10M20 9v6M7 12h10",
  player_development: "M12 3a9 9 0 100 18 9 9 0 000-18M3 12h18M12 3v18M5.8 5.8c3.4 3.4 3.4 9 0 12.4M18.2 5.8c-3.4 3.4-3.4 9 0 12.4",
  nutrition: "M7 3v7a2 2 0 002 0V3M8 10v11M4.5 3v5c0 1.5 1 2 3.5 2s3.5-.5 3.5-2V3M17 3c-2 1.5-2.5 4-2.5 8H17zM17 11v10",
  mental: "M9 20v-3H6.5v-4L5 11.5 6.5 9C7 5.5 9.5 4 12.5 4 16 4 19 6.5 19 10c0 2.5-1.2 4-2.5 5.2V20M10 10c1.5-1.5 3.5-1.5 5 0",
  moon: "M20 14.5A8 8 0 019.5 4a8 8 0 1010.5 10.5z",
  bolt: "M13 3L5 14h6l-1 7 8-11h-6z",
  jump: "M12 20V5M6 11l6-6 6 6",
  balance: "M12 4v16M8 20h8M5 7h14M5 7l-2.5 6h5zM19 7l-2.5 6h5z",
  drop: "M12 3.5c3.5 4.5 5.5 7.2 5.5 10a5.5 5.5 0 01-11 0c0-2.8 2-5.5 5.5-10z",
  alert: "M12 4l9 16H3zM12 10v4M12 17h.01",
  check: "M5 12.5l4.5 4.5L19 7.5",
  ban: "M12 3.5a8.5 8.5 0 100 17 8.5 8.5 0 000-17M6 6l12 12",
  arrow: "M5 12h14M13 6l6 6-6 6",
  clock: "M12 3.5a8.5 8.5 0 100 17 8.5 8.5 0 000-17M12 7.5V12l3 2",
  lock: "M6 11h12v9H6zM8.5 11V8a3.5 3.5 0 017 0v3",
  trophy: "M8 4h8v6a4 4 0 01-8 0zM8 6H4.5c0 3 1 4.5 3.5 5M16 6h3.5c0 3-1 4.5-3.5 5M12 14v4M8.5 20h7",
  reset: "M5 12a7 7 0 107-7c-2.5 0-4.5 1.2-6 3M5.5 4v4.5H10",
  swap: "M4 8h14M14 4l4 4-4 4M20 16H6M10 12l-4 4 4 4",
  play: "M7 4l12 8-12 8z",
  pause: "M8 5v14M16 5v14",
  send: "M4 12l16-8-5 16-3.5-6.5z",
  calendar: "M4 6h16v14H4zM4 10h16M8 3v4M16 3v4",
  camera: "M4 8h3l2-3h6l2 3h3v11H4zM12 16.5a3.5 3.5 0 100-7 3.5 3.5 0 000 7",
  cpu: "M7 7h10v10H7zM10 10h4v4h-4zM10 3v4M14 3v4M10 17v4M14 17v4M3 10h4M3 14h4M17 10h4M17 14h4",
  edit: "M4 20h4L19 9l-4-4L4 16zM13 7l4 4",
  flag: "M6 21V4h11l-2 4 2 4H6",
  speak: "M4 10v4h3l5 4V6L7 10zM16 9c1.3 1.8 1.3 4.2 0 6",
  star: "M12 4l2.4 5 5.6.8-4 3.9.9 5.5L12 16.6 7.1 19.2 8 13.7 4 9.8 9.6 9z",
  pulse: "M3 12h3l2-5 4 10 3-7 2 2h4M12 3.5a8.5 8.5 0 100 17",
  layers: "M12 3l9 5-9 5-9-5zM3 13l9 5 9-5M3 17.5l9 5 9-5",
};
export const icon = (name, cls = "") => svg("svg", { viewBox: "0 0 24 24", class: `icon ${cls}`, "aria-hidden": "true" }, svg("path", { d: PATHS[name] ?? PATHS.more }));

// Maps each reading to its policy signal. Colours come from the rules, not thresholds set here.
const SIGNAL = {
  sleep_hours: "sleep", fatigue: "fatigue", vertical_jump_in: "jump_drop", first_step_accel_change_pct: "first_step", loading_asymmetry_pct: "asymmetry",
  ground_contact_time: "ground_contact", breakfast: "breakfast", hydration: "hydration", lower_body_load: "heavy_lower",
};
export function tone(metric, reading, signals) {
  if (!reading || reading.value === null) return "unknown";
  const hit = signals.find((s) => s.id.startsWith(SIGNAL[metric] ?? "-"));
  return !hit || hit.severity === "context" ? "ready" : hit.severity === "high" ? "protect" : "modified";
}

/** A circular dial. `share` is 0 to 1. */
export function dial({ share, value, unit, label, tone: t, name }) {
  return el("div", { className: "dial", "data-tone": t },
    svg("svg", { viewBox: "0 0 120 120", "aria-hidden": "true" },
      svg("circle", { cx: 60, cy: 60, r: 52, class: "track" }),
      share > 0 ? svg("circle", { cx: 60, cy: 60, r: 52, class: "arc", pathLength: 100, "stroke-dasharray": `${Math.min(1, share) * 100} 200`, transform: "rotate(-90 60 60)" }) : null),
    el("p", { className: "dial-face" }, el("strong", {}, value), el("span", {}, unit)),
    el("p", { className: "dial-label" }, name ? icon(name) : null, label));
}

const BANDS = [["protect", "Protect"], ["modified", "Modified"], ["ready", "Ready"]];
/** Readiness has three bands, so the gauge shows three zones and no invented score. */
export function gauge(band, label) {
  const point = (deg) => { const r = (deg * Math.PI) / 180; return `${(110 - 92 * Math.cos(r)).toFixed(1)} ${(108 - 92 * Math.sin(r)).toFixed(1)}`; };
  return el("div", { className: "gauge", "data-tone": band },
    svg("svg", { viewBox: "0 0 220 124", "aria-hidden": "true" },
      BANDS.map(([id], i) => svg("path", { d: `M${point(i * 60 + 4)}A92 92 0 0 1 ${point(i * 60 + 56)}`, class: id === band ? "zone lit" : "zone", "data-tone": id }))),
    el("div", { className: "gauge-face" }, el("span", {}, "Readiness"), el("strong", { id: "band" }, label)));
}

export const chip = (text, t = "", name) => el("span", { className: "chip", "data-tone": t }, name ? icon(name) : null, text);
export const dots = (done, total, due = total) => el("div", { className: "dots", role: "img", "aria-label": `${done} of ${total} sessions recorded` },
  Array.from({ length: total }, (_, i) => el("i", { "data-on": i < done ? "done" : i < due ? "missed" : "later" })));

/** Tabs that remember the selection across redraws until sign-out. */
const chosen = {};
export const forgetTabs = () => { for (const key of Object.keys(chosen)) delete chosen[key]; };
export function tabs(id, given, start) {
  const items = given.filter(Boolean);
  const panels = items.map(([, , body], i) => el("div", { role: "tabpanel", id: `${id}-p${i}`, "aria-labelledby": `${id}-t${i}`, className: "panel", tabIndex: 0 }, body));
  const heads = items.map(([title, name], i) => el("button", { type: "button", role: "tab", id: `${id}-t${i}`, "aria-controls": `${id}-p${i}`, "data-focus": `${id}-t${i}`, onclick: () => pick(i),
    onkeydown: (e) => { const step = { ArrowRight: 1, ArrowLeft: -1 }[e.key]; if (step) { const n = (i + step + items.length) % items.length; pick(n); heads[n].focus(); } } }, icon(name), title));
  function pick(n) {
    chosen[id] = n;
    heads.forEach((h, i) => { h.setAttribute("aria-selected", String(i === n)); h.tabIndex = i === n ? 0 : -1; });
    panels.forEach((p, i) => { p.hidden = i !== n; });
  }
  pick(Math.min(start ?? chosen[id] ?? 0, items.length - 1));
  return el("section", { className: "tabs" }, el("div", { className: "tablist", role: "tablist" }, heads), panels);
}

/** Slider with a live value. With no reading it shows a dash until moved. */
export function slider(text, name, { min, max, step = 1, value, unit = "", start = min }) {
  const empty = value === "" || value === undefined;
  const out = el("output", {}, empty ? "–" : `${value}${unit}`);
  const input = el("input", { type: "range", name, min, max, step, "data-focus": `slide-${name}` });
  input.value = empty ? start : value;
  input.dataset.empty = String(empty);
  input.dataset.was = input.value;
  const paint = () => input.style.setProperty("--fill", `${((input.value - min) / (max - min)) * 100}%`);
  input.addEventListener("input", () => { input.dataset.empty = "false"; out.textContent = `${input.value}${unit}`; paint(); });
  paint();
  return el("label", { className: "slide" }, el("span", {}, text), out, input);
}
