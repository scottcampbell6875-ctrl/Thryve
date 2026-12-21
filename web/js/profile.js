// Profile: athlete details and data sources, plus the Passport and family/privacy tabs.
import { api, day, el, lookup, section, sentence, small, time, when, withUnit } from "./lib.js";
import { chip, icon, tabs } from "./ui.js";
import { CONFIDENCE_TONE, SOURCE_KIND } from "./labels.js";
import * as family from "./family.js";
import { devices } from "./family.js";
import * as passport from "./passport.js";

const SOURCE_STATUS = { warning: ["Warning", "protect", "alert"], received: ["Received", "ready", "check"], stale: ["Out of date", "modified", "clock"], waiting: ["Waiting for data", "", "clock"] };

const PARTS = { profile: ["Profile and data", "user"], passport: ["Passport", "card"], family: ["Family and privacy", "shield"] };

/** Profile tabs: details and data, Passport, family and privacy. */
export async function render(ctx) {
  const order = ctx.person.role === "guardian" ? ["family", "profile", "passport"] : ["profile", "passport", "family"];
  const safely = (make) => make().catch((error) => el("section", { className: "empty" }, icon("lock"), el("h2", {}, error.message)));
  const bodies = await Promise.all(order.map((part) => safely({ profile: () => details(ctx), passport: () => passport.render(ctx), family: () => family.render(ctx) }[part])));
  // #passport/#family pick the tab; otherwise keep the last chosen tab across redraws.
  const asked = location.hash.slice(1);
  return tabs("profile", order.map((part, i) => [...PARTS[part], bodies[i]]), ["passport", "family"].includes(asked) ? order.indexOf(asked) : undefined);
}

async function details(ctx) {
  const [status, sources, linked] = await Promise.all([api(`${ctx.base}/onboarding`), api(`${ctx.base}/sources`), api(`${ctx.base}/devices`)]);
  return el("div", { className: "stack" }, about(status.profile, ctx), dataCentre(sources), devices(linked, ctx.person.role, ctx));
}

export function feet(inches) { return `${Math.floor(inches / 12)} ft ${inches % 12} in`; }

function about(p, ctx) {
  const facts = [["Age", `${p.age}`], ["Sport", p.sport], ["Position", p.position], ["Level", p.level ?? "Not set"],
    ["Experience", p.experience_years === null ? "Not set" : `${p.experience_years} year${p.experience_years === 1 ? "" : "s"}`], ["Height", feet(p.height_in)], ["Weight", `${p.weight_lb} lb`]];
  const mine = ctx.person.role === "athlete";
  const form = mine ? profileForm(p, (change) => ctx.act(() => api(`${ctx.base}/profile`, "PUT", change), "Profile saved.")) : null;
  return section("Athlete profile",
    el("dl", { className: "profile-facts" }, facts.map(([k, v]) => el("div", {}, el("dt", {}, k), el("dd", {}, v)))),
    form ? el("details", {}, el("summary", {}, "Edit details"), form) : null,
    small(mine ? "Age comes from the record and decides which choices need a guardian, so it is not edited here." : "Only the athlete can change these details."));
}

/** Shared with onboarding. Calls `save` with only the changed fields. */
export function profileForm(p, save, label = "Save") {
  const select = (name, options, value) => el("select", { name }, options.map((o) => el("option", { value: o, selected: o === value }, o)));
  const form = el("form", { className: "profile-form" },
    el("label", {}, "Position", select("position", p.positions, p.position)),
    el("label", {}, "Level", select("level", ["Not set", ...p.levels], p.level ?? "Not set")),
    el("label", {}, "Years playing", el("input", { name: "experience_years", type: "number", min: 0, max: 25, value: p.experience_years ?? "" })),
    el("label", {}, "Height (inches)", el("input", { name: "height_in", type: "number", min: 48, max: 96, value: p.height_in })),
    el("label", {}, "Weight (lb)", el("input", { name: "weight_lb", type: "number", min: 60, max: 400, value: p.weight_lb })),
    el("div", { className: "buttons" }, el("button", { type: "submit", "data-focus": "profile-save" }, label)));
  /** Changed fields only. Setup calls this directly so it can await the save. */
  form.changes = () => {
    const f = form.elements, change = {};
    if (f.position.value !== p.position) change.position = f.position.value;
    if (f.level.value && f.level.value !== "Not set" && f.level.value !== p.level) change.level = f.level.value;
    for (const n of ["experience_years", "height_in", "weight_lb"]) if (f[n].value !== "" && Number(f[n].value) !== p[n]) change[n] = Number(f[n].value);
    return change;
  };
  form.onsubmit = (event) => { event.preventDefault(); save(form.changes()); };
  return form;
}

function reading(r, hoursToGame) {
  if (r.metric === "games") {
    const next = (r.value ?? []).map((g) => Date.parse(g)).sort((a, b) => a - b)[0];
    if (!r.value?.length) return "No games";
    const when = new Date(next).toISOString(), count = `${r.value.length} game${r.value.length > 1 ? "s" : ""}`;
    return hoursToGame != null && hoursToGame >= 0 && hoursToGame <= 48
      ? `First game in ${Math.round(hoursToGame)} hours · ${count}` : `${count}, first ${day(when)}, ${time(when)}`;
  }
  return `${r.label}: ${typeof r.value === "string" ? r.value : withUnit(r.value, r.unit)}`;
}

function dataCentre(sources) {
  const hours = sources.flatMap((s) => s.readings).find((r) => r.metric === "hours_to_next_game" && r.current)?.value;
  const row = (s) => {
    const [label, tone, name] = lookup(SOURCE_STATUS, s.status), [first, ...rest] = s.readings, [kind, kindIcon] = lookup(SOURCE_KIND, s.kind, [sentence(s.kind), "more"]);
    return el("tr", { "data-status": s.status },
      el("th", { scope: "row" }, el("strong", {}, s.title), s.device_id ? small(s.device_id) : null),
      el("td", { className: "wrap-cell" }, el("span", { className: "lead" }, first ? reading(first, hours) : "–"),
        first?.warning ? el("span", { className: "used" }, icon("alert"), "Used in today's plan") : null,
        rest.length ? el("details", {}, el("summary", {}, `${rest.length} more`), el("ul", { className: "reasons" }, rest.map((r) => el("li", {}, reading(r, hours), r.current ? "" : " (out of date)")))) : null),
      el("td", {}, chip(label, tone, name)),
      el("td", { className: "nowrap" }, when(s.last_update)),
      el("td", {}, el("span", { className: "lead" }, s.provenance), el("span", { className: "kind" }, icon(kindIcon), kind), s.simulated ? el("span", { className: "tag" }, "Simulated") : null),
      el("td", {}, chip(s.confidence, CONFIDENCE_TONE[s.confidence] ?? "")));
  };
  const warnings = sources.filter((s) => s.status === "warning").length, used = sources.filter((s) => s.affects_plan).length;
  return section("Data integration center",
    el("ul", { className: "source-summary" },
      el("li", {}, el("strong", {}, sources.filter((s) => s.status !== "waiting").length), " sources sending data"),
      el("li", { className: warnings ? "warn" : "" }, el("strong", {}, warnings), ` sensor ${warnings === 1 ? "warning" : "warnings"}`),
      el("li", {}, el("strong", {}, used), ` ${used === 1 ? "source shapes" : "sources shape"} today's plan`)),
    small("Warning means a connected sensor flagged something. Every source shows when it last reported, where the reading came from, how it was collected and how far it is trusted. All demo data is simulated."),
    el("div", { className: "scroll", tabIndex: 0, role: "region", "aria-label": "Data sources" }, el("table", { className: "data-sources" },
      el("thead", {}, el("tr", {}, ["Source", "Latest reading", "Status", "Last update", "Provenance and type", "Confidence"].map((h) => el("th", { scope: "col" }, h)))),
      el("tbody", {}, sources.map(row)))));
}

