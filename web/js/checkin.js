// Check-in in the athlete's own words, plus the weekly brief. Nothing is saved until the athlete confirms.
import { api, busy, button, el, list, section, shortDay, small, uid, withUnit } from "./lib.js";
import { icon } from "./ui.js";
import { send } from "./shared.js";

export function ownWords(profile, ctx) {
  const text = el("textarea", { name: "words", rows: 3, maxLength: 600, required: true, placeholder: "Slept 6 hours, tired 7/10, skipped breakfast", "data-focus": "words" });
  const read = el("button", { type: "submit", className: "secondary", "data-focus": "read" }, "Read my check-in");
  const out = el("div", { className: "draft", "aria-live": "polite" });
  const form = el("form", {}, el("label", {}, "How are you feeling today?", text), read);
  form.onsubmit = async (event) => {
    event.preventDefault();
    if (!text.value.trim()) return;
    ctx.showError("");
    read.textContent = "Reading…";
    await busy(read, async () => {
      try { out.replaceChildren(...draft(await api(`${ctx.base}/checkin/draft`, "POST", { text: text.value.trim() }), profile, ctx)); }
      catch (error) { out.replaceChildren(); ctx.showError(error.message); }
    });
    read.textContent = "Read my check-in";
  };
  return el("div", { className: "words" }, form, out);
}

function draft(d, profile, ctx) {
  const notice = d.notice ? el("div", { className: "notice" }, el("h3", {}, icon("alert"), d.notice.headline), list(d.notice.suggestions)) : null;
  if (d.stop) return [notice];
  if (!d.readings.length) return [notice, el("p", { className: "note" }, "No readings found. Give numbers, such as \"slept 7 hours\", or use the sliders below.")].filter(Boolean);
  const picks = d.readings.map((r) => {
    const box = el("input", { type: "checkbox", checked: true, "data-focus": `pick-${r.payload_key}` });
    return { r, box, row: el("label", { className: "pick" }, box, el("span", {}, el("strong", {}, `${r.label}: ${withUnit(r.value, r.unit)}`),
      small(`From "${r.quote}"${r.found_by === "claude" ? ", read by Claude" : ""}`))) };
  });
  const save = () => {
    const bySource = {};
    for (const { r, box } of picks) if (box.checked) (bySource[r.source] ??= {})[r.payload_key] = r.value;
    const events = Object.entries(bySource).map(([source, payload]) => ({ event_id: uid("words"), source, observed_at: profile.as_of, payload }));
    if (events.length) send(ctx, events); else ctx.announce("Select at least one reading.");
  };
  return [notice, el("h3", {}, "Is this right?"), el("div", {}, picks.map((x) => x.row)),
    d.missing.length ? small(`Not mentioned: ${d.missing.join(" and ").toLowerCase()}.`) : null,
    el("div", { className: "buttons" }, button("Save these", save, { focus: "save-words" }))].filter(Boolean);
}

/** Counted facts show right away. The written paragraph is added only if Claude is on and the text passed the checks. */
export function week(brief, summary, title = "Your week") {
  const written = el("div", { hidden: true });
  const name = { "What happened": "check", "What we learned": "trend", "What is ahead": "calendar" };
  const facts = el("div", { className: "week" }, brief.parts.map((p) => el("div", {}, el("h3", {}, icon(name[p.title] ?? "more"), p.title), list(p.items))));
  const box = el("div", {}, facts);
  // The checked paragraph says the same thing, so fold the counted facts under it.
  summary?.then((s) => {
    if (s.source !== "claude") return;
    written.append(el("p", {}, s.text));
    written.hidden = false;
    box.replaceChildren(el("details", { className: "facts-fold" }, el("summary", {}, "The facts behind this summary"), facts,
      small("The paragraph was written by Claude from these facts, then checked against them.")));
  }, () => {}); // the facts stand on their own
  return section(title, small(`${shortDay(brief.since)} to ${shortDay(brief.until)}. ${brief.headline}`), written, box);
}
