// Training on the Daily plan: how the coaches agreed, today's sessions, and the guided session window.
import { api, el, section, small, time } from "./lib.js";
import { chip, icon } from "./ui.js";
import { BAND_TONE, coachColor, tagName } from "./labels.js";
import { openSession } from "./session.js";

const SESSION_STATUS = { not_started: ["Not started", ""], in_progress: ["In progress", "modified", "clock"], done: ["Done", "ready", "check"], stopped: ["Stopped", "protect", "ban"] };
const SKIP = "Does not apply to current conditions";

/** Coach panel and today's sessions for the Daily plan. */
export async function trainingSections(ctx, plan, coaches) {
  const mine = ctx.person.role === "athlete";
  const physical = plan.actions.filter((a) => a.activity === "physical");
  const [views, home] = mine ? await Promise.all([Promise.all(physical.map((a) => api(`${ctx.base}/sessions/${encodeURIComponent(a.id)}`).catch(() => null))),
    api(`${ctx.base}/home`).catch(() => null)]) : [[], null];
  const color = (id) => coachColor(coaches, id);
  return [teamwork(plan, color), sessions(plan, physical, views, mine, ctx, color, home?.done_earlier ?? [])];
}

/** C. Coach collaboration: readiness check, each coach's initial request and outcome, final decision. */
function teamwork(plan, color) {
  const a = plan.assessment;
  const shown = a.signals.filter((s) => !s.private && s.severity !== "context");
  const serious = shown.filter((s) => s.severity === "high");
  const readiness = el("li", { className: "coach-card", vars: { "--t": `var(--${BAND_TONE[a.band] ?? "accent"})` } },
    el("p", { className: "who" }, el("span", {}, icon("pulse"), "Readiness check")),
    el("h3", {}, a.band_label),
    shown.length ? el("p", { className: "small" }, (serious.length ? serious : shown).slice(0, 3).map((s) => s.evidence).join(". ") + ".")
      : el("p", { className: "small" }, "No readiness flags. Normal training fits today."),
    a.blocked_tags.length ? el("p", { className: "small" }, `Off today: ${a.blocked_tags.map((t) => tagName(t).toLowerCase()).join(", ")}.`) : null);

  const byCoach = new Map();
  for (const d of plan.decisions) (byCoach.get(d.coach_id) ?? byCoach.set(d.coach_id, []).get(d.coach_id)).push(d);
  const wish = (d) => {
    const before = d.rejected.find((r) => !r.reasons.every((x) => x === SKIP));
    if (!d.chosen_title) return el("li", {}, el("strong", {}, "Nothing more today"), small(`${d.title}: nothing more is needed today.`));
    if (!before) return el("li", {}, el("strong", {}, d.chosen_title), small(`${d.title}: kept as proposed.`));
    const why = before.reasons.find((x) => x !== SKIP) ?? "";
    return el("li", {}, el("s", {}, before.title), " → ", el("strong", {}, d.chosen_title ?? "Nothing today"), small(`${d.title}. ${why.replace(/\.$/, "")}.`));
  };
  const cards = [...byCoach.entries()].map(([id, ds]) => el("li", { className: "coach-card", vars: { "--c": color(id) } },
    el("p", { className: "who" }, el("span", {}, icon(id), ds[0].coach_name)),
    el("ul", { className: "wanted" }, ds.map(wish))));

  const final = el("li", { className: "coach-card", vars: { "--t": `var(--${BAND_TONE[a.band] ?? "accent"})` } },
    el("p", { className: "who" }, el("span", {}, icon("layers"), "Intelligence engine: final decision")),
    el("h3", {}, plan.summary),
    el("p", { className: "small" }, a.max_load ? `One plan for all coaches: ${plan.load_used} of ${a.max_load} training units, effort up to ${a.max_rpe}/10.` : "No training today. Recovery, food and rest only."),
    el("p", { className: "small" }, "Safety limits come first. No coach can go over them."));

  return section("How your coaches worked together", small("Each coach proposes. Your readiness sets shared limits, and the engine fits every proposal inside them."),
    el("ol", { className: "coordination" }, readiness, cards, final));
}

/** B. Today's sessions. Only the athlete can start one. */
function sessions(plan, physical, views, mine, ctx, color, finished) {
  const done = finished.map((f) => el("li", { className: "session-card done" },
    el("div", { className: "session-head" }, el("span", { className: "when" }, "Earlier today"), chip("Done", "ready", "check")),
    el("h3", {}, f.title), el("p", { className: "small" }, "Recorded. Your plan was checked again afterwards.")));
  if (!physical.length && !done.length) return section("Today's sessions", el("p", {}, "No training session today. Rest and recovery are the plan."));
  const card = (a, i) => {
    const v = views[i], [label, tone, name] = SESSION_STATUS[v?.status] ?? SESSION_STATUS.not_started;
    const open = v?.status === "in_progress" ? "Continue" : v?.status === "done" || v?.status === "stopped" ? "View" : "Start session";
    return el("li", { className: "session-card", vars: { "--c": color(a.coach_id) } },
      el("div", { className: "session-head" }, el("span", { className: "when" }, a.start ? time(a.start) : "Any time"), chip(label, tone, name)),
      el("p", { className: "kicker" }, icon(a.coach_id), a.coach_name),
      el("h3", {}, a.title),
      el("p", { className: "small" }, a.detail),
      el("p", { className: "small" }, `${v ? `${v.minutes} min · ` : ""}effort up to ${a.rpe}/10${a.prescription?.length ? ` · ${a.prescription.length} exercises` : ""}`),
      mine ? el("button", { type: "button", className: v?.status === "done" || v?.status === "stopped" ? "secondary" : "", "data-focus": `open-${a.id}`,
        onclick: () => openSession(ctx, a.id) }, open, icon("arrow")) : null);
  };
  return section("Today's sessions",
    mine ? small("Open a session to see each exercise and how to do it. You can do it as written, switch to the approved easier version, or skip it.")
      : small("Only the athlete can start and record a session."),
    el("ol", { className: "session-cards" }, physical.map(card), done));
}

