// Athlete home: readiness, current priorities, today's sessions and what's coming.
import { api, button, day, el, href, list, lookup, section, sentence, shortDay, small, time, uid } from "./lib.js";
import { chip, dial, dots, gauge, icon, slider, tone } from "./ui.js";
import { coachColor, VERDICT } from "./labels.js";
import { games, send } from "./shared.js";
import { ownWords, week } from "./checkin.js";

const AREAS = { first_step: "First step", finishing: "Finishing", defense: "Defense", decisions: "Decisions", energy: "Energy" };

export async function render(ctx) {
  const [home, plan, profile, coaches, brief] = await Promise.all([api(`${ctx.base}/home`), api(`${ctx.base}/plans/latest`), api(`${ctx.base}/profile`), api(`${ctx.base}/coaches`), api(`${ctx.base}/brief`)]);
  ctx.setClock(home.as_of);
  return el("div", { className: "stack" },
    hero(plan, profile),
    el("div", { className: "columns" },
      el("div", { className: "stack" }, next(home, ctx), home.awaiting_debrief.length ? debrief(home.awaiting_debrief[0], ctx) : null, today(home, plan, coaches, ctx), checkin(profile, ctx)),
      el("div", { className: "stack" }, games(profile.games, home.season), block(home), ask())),
    week(brief, api(`${ctx.base}/brief/summary`)));
}
// Overview only. Test results are in Athlete state, goals and journey in Development, achievements in Passport.

function hero(plan, profile) {
  const a = plan.assessment, r = profile.readings, sleep = r.sleep_hours?.value, fatigue = r.fatigue?.value;
  return el("section", { className: "hero", "data-band": a.band },
    gauge(a.band, a.band_label),
    el("div", { className: "hero-text" }, el("h2", {}, plan.summary), el("a", { className: "button", href: "#engine" }, "See today's plan", icon("arrow"))),
    el("div", { className: "dials" },
      dial({ share: (sleep ?? 0) / 8, value: sleep ?? "–", unit: "hours", label: "Sleep", tone: tone("sleep_hours", r.sleep_hours, a.signals), name: "moon" }),
      dial({ share: (fatigue ?? 0) / 10, value: fatigue ?? "–", unit: "of 10", label: "Fatigue", tone: tone("fatigue", r.fatigue, a.signals), name: "bolt" }),
      dial({ share: a.max_load ? plan.load_used / a.max_load : 0, value: plan.load_used, unit: a.max_load ? `of ${a.max_load}` : "no training", label: "Training load", tone: "load", name: "performance" })));
}


function next({ next: n }, ctx) {
  const reply = (a, kind, text) => ctx.act(() => api(`${ctx.base}/feedback`, "POST", { action_id: a.id, kind }), text);
  const item = (a, i) => el("li", { className: a.can_dismiss ? "" : "urgent" }, el("span", { className: "rank" }, a.can_dismiss ? i + 1 : icon("alert")),
    el("div", {}, el("h3", {}, a.title), el("p", {}, a.why_this),
      el("details", {}, el("summary", {}, "Why now"), el("p", {}, a.why_now), list(a.evidence), small(`Confidence: ${a.confidence.toLowerCase()}`)),
      el("div", { className: "buttons" },
        href(a.link) && a.link !== "#home" ? el("a", { className: "button", href: href(a.link) }, "Open") : null,
        a.can_dismiss ? [
          button("Later", () => reply(a, "snooze", "Hidden until tomorrow."), { quiet: true, focus: `later-${a.id}`, "aria-label": `Later: ${a.title}` }),
          button("Not useful", () => reply(a, "not_useful", "Hidden unless something changes."), { quiet: true, focus: `no-${a.id}`, "aria-label": `Not useful: ${a.title}` }),
        ] : small("Stays until the reason is resolved"))));
  return section("What to do next",
    n.actions.length ? el("ol", { className: "next" }, n.actions.map(item)) : el("p", { className: "done" }, icon("check"), "Nothing needs you right now."),
    n.held_back.map((h) => el("p", { className: "held" }, icon("ban"), el("span", {}, el("b", {}, `Not today: ${h.title}. `), h.reason))));
}

function today({ tasks, done_earlier: earlier }, plan, coaches, ctx) {
  const row = (a) => el("label", { className: "task", vars: { "--c": coachColor(coaches, a.coach_id) } },
    el("input", { type: "checkbox", checked: tasks[a.id] === "done", "data-focus": `task-${a.id}`,
      onchange: (e) => { const status = e.target.checked ? "done" : "open";
        ctx.act(() => api(`${ctx.base}/tasks`, "POST", { action_id: a.id, status, plan_version: plan.version }), status === "done" ? "Done. Nice work." : "Marked as open."); } }),
    icon(a.coach_id), el("strong", {}, a.title), el("span", { className: "when" }, a.start ? time(a.start) : "All day"));
  const total = plan.actions.length + earlier.length, done = plan.actions.filter((a) => tasks[a.id] === "done").length + earlier.length;
  const finished = (a) => el("label", { className: "task" },
    el("input", { type: "checkbox", checked: true, "data-focus": `task-${a.action_id}`,
      onchange: () => ctx.act(() => api(`${ctx.base}/tasks`, "POST", { action_id: a.action_id, status: "open" }), "Marked as open.") }),
    icon("check"), el("strong", {}, a.title), el("span", { className: "when" }, "Done"));
  return section("Today", total ? [el("div", { className: "progress", vars: { "--v": `${(done / total) * 100}%` } }, el("i"), el("span", {}, `${done} of ${total} done`)), el("div", { className: "tasks" }, earlier.map(finished), plan.actions.map(row))]
    : el("p", {}, "Nothing is scheduled."));
}

function checkin(profile, ctx) {
  const was = (name) => profile.readings[name]?.value ?? "";
  const form = el("form", {},
    slider("Sleep", "sleep", { min: 0, max: 12, step: 0.5, value: was("sleep_hours"), unit: " h", start: 8 }),
    slider("Fatigue", "fatigue", { min: 1, max: 10, value: was("fatigue"), unit: "/10", start: 5 }),
    el("label", { className: "switch" }, el("span", {}, "Something hurts"), el("input", { name: "pain", type: "checkbox", role: "switch", checked: was("pain_report") === "reported" })),
    el("button", { type: "submit", "data-focus": "checkin" }, "Save check-in"));
  form.onsubmit = (event) => {
    event.preventDefault();
    const f = form.elements;
    if ([f.sleep, f.fatigue].some((x) => x.dataset.empty === "true")) { ctx.announce("Set sleep and fatigue first."); return; }
    send(ctx, [{ event_id: uid("checkin"), source: "daily_checkin", observed_at: profile.as_of,
      payload: { sleep_hours: Number(f.sleep.value), fatigue_1_to_10: Number(f.fatigue.value), pain: f.pain.checked ? "reported" : "none" } }]);
  };
  const pain = profile.readings.pain_report;
  return section("Check-in", ownWords(profile, ctx), el("p", { className: "or" }, "or set it yourself"), form, small(pain?.value === "reported" ? `Pain was reported on ${shortDay(pain.observed_at)}. Training stays off until you switch this off. Have an athletic trainer or doctor look at it first.`
    : "Reporting pain takes training off your plan until you say it has gone. Tell an athletic trainer or parent too."));
}

function block({ block: b }) {
  const set = b?.response.set_aside.at(-1);
  return section("Training block",
    b ? [el("h3", {}, b.spec.title), dots(b.adherence.done, b.adherence.total, b.adherence.planned),
      el("p", {}, chip(...lookup(VERDICT, b.response.verdict))),
      set ? el("p", { className: "note" }, `${set.value} ${set.unit} on ${shortDay(set.observed_at)} doesn't count against you.${set.reasons[0] ? ` ${sentence(set.reasons[0].toLowerCase())}.` : ""}`) : null]
      : el("p", {}, "No block is open."),
    el("a", { className: "more", href: "#development" }, "Open development", icon("arrow")));
}

const ask = () => el("a", { className: "ask-card", href: "#copilot" }, icon("chat"), el("span", {}, el("strong", {}, "Ask Copilot"), "Answers from your own record"), icon("arrow"));

function debrief(game, ctx) {
  const areas = () => Object.entries(AREAS).map(([value, text]) => el("option", { value }, text));
  const form = el("form", {},
    slider("How hard was it?", "effort", { min: 1, max: 10, value: "", unit: "/10", start: 6 }),
    slider("Fatigue now", "fatigue", { min: 1, max: 10, value: "", unit: "/10", start: 6 }),
    el("label", {}, "What went well? ", el("select", { name: "well" }, areas())),
    el("label", {}, "What to work on? ", el("select", { name: "work" }, areas())),
    el("label", { className: "switch" }, el("span", {}, "Something hurts"), el("input", { name: "pain", type: "checkbox", role: "switch" })),
    el("button", { type: "submit", "data-focus": "debrief" }, "Save debrief"));
  form.onsubmit = (event) => {
    event.preventDefault();
    const f = form.elements;
    if ([f.effort, f.fatigue].some((x) => x.dataset.empty === "true")) { ctx.announce("Set effort and fatigue first."); return; }
    const body = { game, effort: Number(f.effort.value), fatigue: Number(f.fatigue.value), pain: f.pain.checked, went_well: f.well.value, work_on: f.work.value };
    ctx.act(() => api(`${ctx.base}/debrief`, "POST", body), "Debrief saved. Your plan was updated.");
  };
  return section(`How was the game? ${day(game)}, ${time(game)}`, form);
}
