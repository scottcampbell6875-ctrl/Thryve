// Components used by more than one page. Pages import these from here, never from each other.
import { api, day, el, section, sentence, small, time, when, withUnit } from "./lib.js";
import { chip, icon } from "./ui.js";

/** Sends readings, reports whether the plan changed and lists any refused readings. */
export function send(ctx, events) {
  return ctx.act(async () => {
    const result = await api(`${ctx.base}/observations`, "POST", { events });
    const refused = result.events.filter((e) => e.status === "rejected");
    if (refused.length) throw new Error(`Not recorded: ${refused.map((e) => e.reason).join("; ")}.`);
    return result;
  }, (r) => (r.plan_changed ? `Plan updated. Readiness: ${r.plan.assessment.band_label}.` : "Saved. The plan stays the same."));
}

/** Items that need someone's attention. */
export function reviews(items) {
  return el("section", { className: "alert", "aria-label": "A person needs to look at this" }, icon("alert"),
    el("div", {}, el("h2", {}, "A person needs to look at this"),
      el("ul", {}, items.map((r) => el("li", {}, el("strong", {}, r.audience), el("span", {}, r.reason, small(r.evidence)))))));
}

/** Upcoming games and the season they belong to. */
export function games(list, season) {
  return section("Coming up",
    list.length ? el("ol", { className: "games" }, list.map((g) => el("li", {}, el("span", { className: "date" }, el("b", {}, day(g, { day: "numeric" })), day(g, { month: "short" })),
      el("span", {}, el("strong", {}, "Game"), `${day(g, { weekday: "long" })}, ${time(g)}`)))) : el("p", {}, "No games are scheduled."),
    season ? small(`${sentence(season.mode)}. ${season.reason}.`) : null);
}

/** Recent notifications. */
export function feed(notes, limit, empty) {
  return notes.length ? el("ul", { className: "feed" }, notes.slice(0, limit).map((n) => el("li", {}, el("span", {}, n.text), small(when(n.at))))) : small(empty);
}

/** Exercises and their doses. */
export const prescription = (items) => el("ul", { className: "prescription" }, items.map((x) => el("li", {}, el("span", {}, x.name), el("b", {}, x.dose))));

const FACTORS = { Q: "Quality", T: "Freshness", P: "Provenance", C: "Calibration", H: "Track record", M: "Directness" };

/** Conflicting sources: what each says, how trusted each is, and which value stands. */
export function conflictCard(c) {
  const open = c.status === "unresolved";
  return el("section", { className: "conflict", "data-tone": open ? "protect" : "ready", "aria-label": `Sources disagree: ${c.title}` },
    el("header", {}, el("h2", {}, icon("balance"), `Sources disagree: ${c.title}`),
      chip(open ? "Unresolved: cautious reading stands" : "Settled by reliability", open ? "protect" : "ready")),
    el("p", {}, c.outcome),
    el("div", { className: "scroll", tabIndex: 0, role: "region", "aria-label": "Reliability of each source" }, el("table", {},
      el("thead", {}, el("tr", {}, ["Reading", "Source", "Says"].map((h) => el("th", { scope: "col" }, h)), Object.entries(FACTORS).map(([k, name]) => el("th", { scope: "col", title: name }, k)), el("th", { scope: "col" }, "R"))),
      el("tbody", {}, c.readings.map((r) => el("tr", {}, el("th", { scope: "row" }, `${r.label}: ${withUnit(r.value, r.unit ?? "")}`), el("td", {}, sentence(r.source)),
        el("td", {}, chip(r.concern ? "Concern" : "Normal", r.concern ? "protect" : "ready")),
        ...Object.keys(FACTORS).map((k) => el("td", {}, (r.factors[k] ?? 0).toFixed(2))),
        el("td", {}, el("strong", {}, r.reliability.toFixed(2)))))))),
    small("R = Q quality × T freshness × P provenance × C calibration × H track record × M directness. Illustrative factors; they need calibration against real data."));
}

