// Athlete state: per domain, what was observed, the trend, estimated condition and confidence.
import { api, el, list, lookup, section, sentence, small, when, withUnit } from "./lib.js";
import { chip, icon } from "./ui.js";
import { conflictCard, feed } from "./shared.js";
import { progressSection } from "./progress.js";

const READING_STATUS = { current: ["Current", "ready"], expired: ["Out of date", "modified"], missing: ["Missing", "protect"], never_measured: ["Not measured yet", ""] };
const DOMAIN_ICON = { physical: "jump", recovery: "moon", psychological: "mental", nutrition: "nutrition", skill: "player_development" };
const FEATURE = { information_only: ["Information only", ""], approved_for_development: ["Development only", "load"],
  approved_for_caution: ["May add caution", "ready"] };
const RISK = { signal: "Warning sign", held_from_expired: "Held from old data", needs_person: "Needs a person", conflict: "Sources disagree" };

export async function render(ctx) {
  const { base } = ctx;
  const [state, notes, events, progress] = await Promise.all([api(`${base}/state`), api(`${base}/notifications`), api(`${base}/events`),
    progressSection(ctx).catch(() => null)]); // only this part needs development history
  ctx.setClock(state.as_of);
  return el("div", { className: "stack" },
    el("p", { className: "intro" }, icon("trend"), el("span", {},
      "A model of the athlete that keeps observations, trends, estimates and doubts apart. It informs the coaches and the athlete; the plan itself comes from the rules alone. Readings are current and confidence is high unless a label says otherwise.")),
    el("section", { className: "state-head", "aria-label": "Summary" },
      fact("Readiness", sentence(state.band)), fact("Data confidence", state.confidence),
      fact("State revision", state.revision.slice(0, 8), `Changes when data arrives or time changes the state. Data revision ${state.data_revision}; next change on its own ${state.valid_until ? when(state.valid_until) : "not expected"}.`),
      fact("Open risks", String(state.unresolved_risks.length))),
    state.unresolved_risks.length ? el("section", { className: "alert", "aria-label": "Unresolved risks" }, icon("alert"),
      el("div", {}, el("h2", {}, "Unresolved"), el("ul", {}, state.unresolved_risks.map((r) => el("li", {}, el("strong", {}, RISK[r.kind] ?? sentence(r.kind)), el("span", {}, r.text)))))) : null,
    state.conflicts.map(conflictCard),
    el("div", { className: "domains" }, state.domains.map(domain)),
    progress,
    el("div", { className: "columns" },
      section("Training load", el("p", {}, el("strong", {}, `${state.training.acute_7d} units`), " in the last 7 days"), small(state.training.statement)),
      section("Competition", el("p", {}, state.competition.next_game ? el("strong", {}, when(state.competition.next_game)) : el("strong", {}, "No game ahead")),
        small(state.competition.statement))),
    state.missing.length ? section("Missing information", list(state.missing)) : null,
    el("div", { className: "columns" },
      section("Recent updates", feed(notes, 8, "Updates appear here a moment after something changes.")),
      section("How this is worked out", list(state.methods),
        el("h3", {}, "What each feature may decide"),
        el("ul", { className: "feed" }, state.features.map((f) => el("li", {},
          el("span", {}, chip(...lookup(FEATURE, f.status)), f.acting ? chip("Acting today", "modified", "alert") : null),
          small(f.evidence)))))),
    el("details", { className: "events" }, el("summary", {}, `Event log: ${events.length} domain events`),
      small("Every change is stored as an event in one envelope, written in the same transaction as the change. Sequence numbers have no gaps; one request shares one correlation id."),
      el("div", { className: "scroll", tabIndex: 0, role: "region", "aria-label": "Event log" }, el("table", {},
        el("thead", {}, el("tr", {}, ["#", "Event", "From", "Received", "Correlation"].map((h) => el("th", { scope: "col" }, h)))),
        el("tbody", {}, events.slice(-30).reverse().map((e) => el("tr", {}, el("th", { scope: "row" }, String(e.sequence)), el("td", {}, e.event_type),
          el("td", {}, sentence(e.source_type)), el("td", {}, when(e.received_at)), el("td", {}, el("code", {}, (e.correlation_id ?? "").slice(0, 8))))))))));
}

function fact(label, value, note) {
  return el("div", { className: "fact" }, el("span", {}, label), el("strong", {}, value), note ? small(note) : null);
}

function domain(d) {
  return el("section", { className: "domain", "aria-label": d.title },
    el("header", {}, el("h2", {}, icon(DOMAIN_ICON[d.id] ?? "trend"), d.title), d.confidence === "High" ? null : chip(`${d.confidence} confidence`, d.confidence === "Moderate" ? "modified" : "")),
    el("ul", {}, d.estimates.map(estimate)));
}

function estimate(e) {
  const [label, tone] = lookup(READING_STATUS, e.status);
  // The server explains the numbers; the method is in a tooltip.
  const lines = e.summary ? [e.summary] : [];
  if (e.usual?.detail && e.estimate === null) lines.push(e.usual.detail);
  const note = lines.length ? small(lines.join(" ")) : null;
  if (note && e.method !== "Latest reading") note.title = `Method: ${e.method}`;
  return el("li", {}, el("div", { className: "row" }, el("strong", {}, e.label), el("span", { className: "value" }, e.observed === null ? "–" : withUnit(e.observed, e.unit)), e.status === "current" ? null : chip(label, tone)),
    note,
    e.change_point ? el("p", { className: "shift" }, icon("trend"), e.change_point.statement) : null);
}
