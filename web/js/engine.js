// Daily plan: each coach's input, what changed and how it was decided.
import { api, busy, button, el, list, section, sentence, small, time, uid, when, withUnit } from "./lib.js";
import { chip, dial, gauge, icon, slider, tabs } from "./ui.js";
import { CONFIDENCE_TONE, coachColor, tagName } from "./labels.js";
import { conflictCard, prescription, reviews, send } from "./shared.js";
import { trainingSections } from "./train.js";

export async function render(ctx) {
  const { base, person } = ctx;
  const athlete = person.role === "athlete";
  const [plan, profile, coaches, focus] = await Promise.all([api(`${base}/plans/latest`), api(`${base}/profile`), api(`${base}/coaches`), athlete ? api(`${base}/focus`) : null]);
  ctx.setClock(profile.as_of);
  const training = await trainingSections(ctx, plan, coaches);
  const color = (key) => coachColor(coaches, key);
  return el("div", { className: "stack" },
    hero(plan, athlete),
    plan.assessment.reviews.length ? reviews(plan.assessment.reviews) : null,
    (plan.conflicts ?? []).map(conflictCard),
    track(plan, coaches, color),
    el("div", { className: "columns" },
      el("div", { className: "stack" }, section("Today's plan", timeline(plan, color)), changes(plan, color), known(plan)),
      el("div", { className: "stack" }, drives(plan, focus, ctx), coachList(plan, coaches, athlete, ctx, color))),
    ...training,
    athlete ? live(profile, ctx) : null,
    tabs("detail", [
      ["Decision trace", "review", trace(plan, athlete, ctx)],
      plan.optimization ? ["How the day was chosen", "balance", optimizer(plan.optimization, base, ctx)] : null,
      ["Athlete data", "trend", readings(profile)],
      ["In the coaches' words", "speak", narrative(plan, base)],
    ]));
}

const minus = (x) => (x >= 0.05 ? `−${x.toFixed(1)}` : "0.0");
function optimizer(o, base, ctx) {
  const better = o.objective - o.greedy_objective;
  const out = el("div", { className: "whatif", "aria-live": "polite" });
  const budget = slider("Shared training budget", "whatif", { min: 0, max: Math.max(600, o.budget), step: 20, value: o.budget, unit: " units" });
  const compare = async () => {
    const value = budget.querySelector("input").value;
    try {
      const r = await api(`${base}/optimizer?budget=${value}`);
      out.replaceChildren(
        el("p", {}, el("strong", {}, `Optimizer: ${r.optimal.toFixed(1)}`), ` with ${r.chosen.join(", ") || "nothing"}.`),
        el("p", {}, el("strong", {}, `One need at a time: ${r.greedy.toFixed(1)}`), ` with ${r.greedy_chosen.join(", ") || "nothing"}.`),
        small(r.gain_pct ? `The optimizer finds ${r.gain_pct}% more value at this budget.` : "Both methods reach the same value at this budget."));
    } catch (error) { ctx.showError(error.message); }
  };
  return el("div", { className: "stack" },
    el("div", { className: "chips" },
      chip(o.proven_optimal ? "Proven optimal" : "Best found", o.proven_optimal ? "ready" : "modified", "check"),
      chip(`Total value ${o.objective.toFixed(1)}`, "", "star"),
      chip(better > 0.005 ? `One need at a time: ${o.greedy_objective.toFixed(1)}` : "Same as one need at a time", ""),
      chip(`${o.used} of ${o.budget} units`, "", "performance")),
    small(`Every coach proposes; the ${o.method} chooses the combination with the most total value inside every hard limit. `
      + "Value = benefit + goal alignment − load cost − uncertainty. Safety limits are never traded: an option that breaks one is not a candidate. "
      + `It looked at ${o.nodes} partial combinations${o.rounds > 1 ? ` over ${o.rounds} rounds, because a combination did not fit the timeline` : ""}. Weights are illustrative and live in policies/optimizer.yaml.`),
    o.scope ? small(el("b", {}, "What the proof covers: "), o.scope) : null,
    el("div", { className: "scroll", tabIndex: 0, role: "region", "aria-label": "Value of each candidate" }, el("table", {},
      el("thead", {}, el("tr", {}, ["Need", "Option", "Load", "Benefit", "Goals", "Load cost", "Uncertainty", "Value", "Chosen", "One at a time"].map((h) => el("th", { scope: "col" }, h)))),
      el("tbody", {}, o.options.map((v) => el("tr", { "data-chosen": String(v.chosen) }, el("th", { scope: "row" }, v.need_title), el("td", {}, v.title), el("td", {}, String(v.load)),
        el("td", {}, v.benefit.toFixed(1)), el("td", {}, v.goal.toFixed(1)), el("td", {}, minus(v.load_cost)), el("td", {}, minus(v.uncertainty)),
        el("td", {}, el("strong", {}, v.total.toFixed(1))), el("td", {}, v.chosen ? icon("check") : ""), el("td", {}, v.greedy ? icon("check") : "")))))),
    ctx.person.role === "athlete" ? el("div", { className: "whatif-controls" }, budget, button("Compare at this budget", (e) => busy(e.currentTarget, compare), { quiet: true, focus: "whatif-go" })) : null,
    out);
}


const join = (xs) => (xs.length > 1 ? `${xs.slice(0, -1).join(", ")} and ${xs.at(-1)}` : xs[0]);

/** Athletes already see the headline on Home, so start with today's limits. Guardians have no Home, so they get the headline. */
function hero(plan, athlete) {
  const a = plan.assessment;
  const off = a.blocked_tags.map(tagName);
  const limits = !a.max_load ? "No training today." : off.length ? `${sentence(join(off).toLowerCase())} ${off.length > 1 ? "are" : "is"} off today.`
    : a.band === "unconfirmed" ? "Moderate work only until the readings are confirmed." : "No limits today. The full plan is on.";
  return el("section", { className: "hero", "data-band": a.band }, gauge(a.band, a.band_label),
    el("div", { className: "hero-text" }, el("h2", {}, athlete ? limits : plan.summary),
      athlete ? null : !a.max_load ? el("div", { className: "chips" }, chip("No training today", "protect", "ban")) : a.band === "unconfirmed" && !a.blocked_tags.length ? el("div", { className: "chips" }, chip("Moderate work only", "unconfirmed", "alert")) : a.blocked_tags.length ? el("div", { className: "chips", role: "group", "aria-label": "Off today" }, a.blocked_tags.map((t) => chip(`${tagName(t)} off`, "protect", "ban"))) : el("div", { className: "chips" }, chip("No limits today", "ready", "check")),
      small(`${plan.confidence} data confidence. Plan version ${plan.version}.`)),
    el("div", { className: "dials two" },
      dial({ share: a.max_load ? plan.load_used / a.max_load : 0, value: plan.load_used, unit: a.max_load ? `of ${a.max_load}` : "no training", label: "Shared training budget", tone: "load", name: "performance" }),
      dial({ share: a.max_rpe / 10, value: a.max_rpe, unit: "of 10", label: "Effort cap", tone: "load", name: "bolt" })));
}

/** Goals in today's order, with the reason for each point. */
function drives(plan, focus, ctx) {
  const save = (goals, text) => ctx.act(() => api(`${ctx.base}/focus`, "PUT", { goals }), text);
  const item = (p, i) => {
    const place = focus ? focus.chosen.indexOf(p.goal) : -1;
    return el("li", {}, el("span", { className: "rank" }, i + 1),
      el("div", {}, el("h3", {}, p.goal), el("p", {}, p.trained ? `Today: ${p.today}` : p.today),
        p.factors.length ? el("details", {}, el("summary", {}, "Why this place"), el("ul", { className: "points-list" }, p.factors.map((f) => el("li", {}, el("b", {}, f.points > 0 ? `+${f.points}` : f.points), f.reason)))) : null),
      el("span", { className: "points", "aria-label": `${p.score} points` }, p.score),
      focus ? el("div", { className: "buttons" },
        place > 0 ? button("Make first", () => save([p.goal, ...focus.chosen.filter((g) => g !== p.goal)], `${p.goal} is now your first goal.`), { quiet: true, focus: `first-${p.goal}`, "aria-label": `Make ${p.goal} my first goal` }) : null,
        focus.chosen.length > 1 ? button("Remove", () => save(focus.chosen.filter((g) => g !== p.goal), `${p.goal} was removed.`), { quiet: true, focus: `drop-${p.goal}`, "aria-label": `Remove ${p.goal}` }) : null) : null);
  };
  return section("What drives this plan", small("Your goals decide what gets training time first. They never change a safety limit."),
    el("ol", { className: "goals-today" }, plan.priorities.map(item)),
    focus && focus.chosen.length < 5 && focus.available.length ? el("details", {}, el("summary", {}, "Add a goal"), el("div", { className: "add-goals" }, focus.available.map((g) =>
      button(g, () => save([...focus.chosen, g], `${g} was added.`), { quiet: true, focus: `add-${g}` })))) : null);
}

/** Data confidence, kept apart from how the athlete is doing. */
function known(plan) {
  const a = plan.assessment;
  return section("How sure is this", el("p", {}, chip(`${a.data_confidence} confidence`, CONFIDENCE_TONE[a.data_confidence] ?? ""), ` ${plan.coverage}.`),
    el("ul", { className: "evidence" }, a.evidence.map((e) => { const missing = e.current < e.enough;
      return el("li", { "data-missing": String(missing) }, icon(missing ? "alert" : "check"), el("span", {}, e.label), missing ? small(`${e.importance === "critical" ? "Needed before hard training. " : ""}${e.ask}`) : null); })),
    a.unresolved.length ? el("div", { className: "note" }, el("h3", {}, "Still open"), list(a.unresolved)) : null);
}

// One lane per coach so time conflicts are easy to spot. The list below repeats it in words.
function track(plan, coaches, color) {
  const timed = plan.actions.filter((a) => a.start), games = plan.games.map((g) => Date.parse(g));
  if (!timed.length) return null;
  const hour = 3600000;
  const from = Math.floor(Math.min(...timed.map((a) => Date.parse(a.start)), ...games) / hour) * hour;
  const to = Math.ceil(Math.max(...timed.map((a) => Date.parse(a.end)), ...games.map((g) => g + 1.5 * hour)) / hour) * hour;
  const at = (ms) => `${((ms - from) / (to - from)) * 100}%`;
  const hours = Math.round((to - from) / hour), step = hours > 8 ? 2 : 1;
  const offset = Date.parse(`${timed[0].start.slice(0, 19)}Z`) - Date.parse(timed[0].start);
  const label = (ms) => { const h = new Date(ms + offset).getUTCHours(); return `${h % 12 || 12} ${h < 12 ? "AM" : "PM"}`; };
  const lanes = coaches.filter((c) => timed.some((a) => a.coach_id === c.id));
  return el("section", { className: "track", "aria-hidden": "true" },
    el("div", { className: "lane scale" }, el("span"), el("div", {}, Array.from({ length: Math.floor((hours - 0.5) / step) + 1 }, (_, i) => el("i", { vars: { "--l": at(from + i * step * hour) } }, label(from + i * step * hour))))),
    lanes.map((c, row) => el("div", { className: "lane", vars: { "--c": color(c.id) } }, el("span", {}, icon(c.id), c.name.replace(" Coach", "")),
      el("div", {}, timed.filter((a) => a.coach_id === c.id).map((a) => el("b", { title: `${a.title}, ${time(a.start)} to ${time(a.end)}`, vars: { "--l": at(Date.parse(a.start)), "--w": `${((Date.parse(a.end) - Date.parse(a.start)) / (to - from)) * 100}%` } })),
        games.map((g, i) => el("em", { vars: { "--l": at(g), "--w": `${((1.5 * hour) / (to - from)) * 100}%` } }, row === 0 ? `Game ${i + 1}` : ""))))));
}

function timeline(plan, color) {
  const rows = [...plan.actions.filter((a) => a.start).map((a) => ({ at: Date.parse(a.start), a })), ...plan.games.map((g, i) => ({ at: Date.parse(g), game: g, i }))].sort((x, y) => x.at - y.at);
  const step = (a) => el("li", { vars: { "--c": color(a.coach_id) } }, el("p", { className: "time" }, a.start ? time(a.start) : "All day", a.start ? el("span", {}, `${Math.round((Date.parse(a.end) - Date.parse(a.start)) / 60000)} min`) : null),
    el("i", { className: "node" }, icon(a.coach_id)),
    el("div", {}, el("p", { className: "coach" }, a.coach_name), el("h3", {}, a.title), el("p", { className: "detail" }, a.detail),
      a.prescription?.length ? el("details", { className: "rx" }, el("summary", {}, "Today's block session"), prescription(a.prescription)) : null,
      el("details", {}, el("summary", {}, "Why"), el("p", {}, a.why_this), list(a.why_now))));
  return el("ol", { className: "timeline" },
    rows.map(({ a, game, i }) => game ? el("li", { className: "game" }, el("p", { className: "time" }, time(game)), el("i", { className: "node" }, icon("player_development")), el("h3", {}, `Game ${i + 1}`)) : step(a)),
    plan.actions.filter((a) => !a.start).map(step));
}

function changes(plan, color) {
  const words = { added: "Added", removed: "Removed", replaced: "Replaced", moved: "Moved" };
  const order = ["replaced", "removed", "added", "moved"];
  const items = [...plan.changes].sort((a, b) => order.indexOf(a.kind) - order.indexOf(b.kind)).map((c) => el("li", { vars: { "--c": color(c.coach_name) } },
    el("p", { className: "coach" }, `${c.coach_name.replace(" Coach", "")} · ${words[c.kind] ?? sentence(c.kind)}`),
    c.before && c.kind !== "moved" ? el("s", {}, c.before) : null, c.after ? el("strong", {}, c.after) : null,
    c.because.length ? el("details", {}, el("summary", {}, `${c.because.length} reason${c.because.length > 1 ? "s" : ""}`), list(c.because)) : null));
  const shown = 6;
  return section("What changed and why", items.length ? el("ul", { className: "changes" }, items.slice(0, shown)) : small("Nothing to compare yet. Run a demo scenario."),
    items.length > shown ? el("details", {}, el("summary", {}, `${items.length - shown} more`), el("ul", { className: "changes" }, items.slice(shown))) : null);
}

function coachList(plan, coaches, athlete, ctx, color) {
  return section("Active coaches", el("div", { className: "coaches" }, coaches.map((c) => el("label", { className: "switch", vars: { "--c": color(c.id) } }, icon(c.id), el("span", {}, c.name),
    el("input", { type: "checkbox", role: "switch", checked: c.enabled, disabled: !athlete, "data-focus": `coach-${c.id}`,
      onchange: (e) => { const enabled = e.target.checked; ctx.act(() => api(`${ctx.base}/coaches/${c.id}`, "PATCH", { enabled }), `${c.name} is ${enabled ? "on" : "off"}.`); } })))),
  plan.unassigned.map((t) => el("p", { className: "note" }, `Not covered: ${t}`)));
}

function live(profile, ctx) {
  const value = (name) => profile.readings[name]?.value ?? "";
  const hours = value("hours_to_next_game");
  const form = el("form", {},
    slider("Sleep", "sleep_hours", { min: 0, max: 12, step: 0.5, value: value("sleep_hours"), unit: " h", start: 8 }),
    slider("Fatigue", "fatigue_1_to_10", { min: 1, max: 10, value: value("fatigue"), unit: "/10", start: 5 }),
    slider("Loading asymmetry", "left_right_asymmetry_pct", { min: 0, max: 30, value: value("loading_asymmetry_pct"), unit: "%", start: 5 }),
    slider("Next game in", "next_game", { min: 1, max: 168, value: hours === "" ? "" : Math.min(168, Math.max(1, Math.round(hours))), unit: " h", start: 48 }),
    el("button", { type: "submit", "data-focus": "send" }, "Update the plan"));
  form.onsubmit = (event) => {
    event.preventDefault();
    const f = form.elements, events = [], checkin = {};
    const changed = (name) => f[name].dataset.empty === "false" && f[name].value !== f[name].dataset.was;
    const add = (source, payload) => events.push({ event_id: uid("live"), source, observed_at: profile.as_of, payload });
    for (const name of ["sleep_hours", "fatigue_1_to_10"]) if (changed(name)) checkin[name] = Number(f[name].value);
    if (Object.keys(checkin).length) add("daily_checkin", checkin);
    if (changed("left_right_asymmetry_pct")) add("pressure_wearable", { left_right_asymmetry_pct: Number(f.left_right_asymmetry_pct.value), signal_quality: 1, calibrated: true });
    if (changed("next_game")) add("schedule", { games_in_hours: [Number(f.next_game.value)], games: profile.games.slice(1) }); // move the next game, keep the later ones
    if (!events.length) { ctx.announce("Move a slider first."); return; }
    send(ctx, events);
  };
  const box = section("Try your own values", form);
  box.classList.add("live");
  return box;
}

function readings(p) {
  const kinds = { measured: "Measured", vendor_derived: "Device estimate", self_reported: "Self-reported", scheduled: "Schedule", system_derived: "Calculated" };
  return [small(`${p.coverage}.`),
    el("div", { className: "scroll", tabIndex: 0, role: "region", "aria-label": "Athlete readings" }, el("table", {},
      el("thead", {}, el("tr", {}, ["Reading", "Now", "Baseline", "Type", "Source", "Recorded"].map((h) => el("th", { scope: "col" }, h)))),
      el("tbody", {}, Object.values(p.readings).filter((r) => r.metric !== "games").map((r) => el("tr", {}, el("th", { scope: "row" }, r.label), el("td", { className: "num" }, withUnit(r.value, r.unit)), el("td", {}, withUnit(r.baseline, r.unit)),
        el("td", {}, kinds[r.kind] ?? sentence(r.kind)), el("td", {}, sentence(r.source)), el("td", {}, when(r.observed_at))))))),
    p.excluded.map((x) => el("p", { className: "held" }, icon("ban"), el("span", {}, `${x.label}. ${x.reason}.`)))];
}

function trace(plan, athlete, ctx) {
  const follow = plan.assessment.follow_ups, checked = plan.validation;
  return [checked ? el("div", {}, el("h3", {}, "Final check"), small("Separate code works out the limits again and checks the finished plan. One problem is enough to withdraw it."),
      el("ul", { className: "checks" }, checked.checks.map((c) => el("li", { "data-ok": String(!c.problems.length) }, icon(c.problems.length ? "alert" : "check"), el("span", {}, c.title, c.problems.length ? list(c.problems) : null))))) : null,
    athlete ? replay(plan, ctx) : null,
    el("h3", {}, "How each choice was made"), small("Goals set the order. Then the first option that fits every shared limit is used."),
    el("div", { className: "trace" }, plan.decisions.map((d) => el("details", {},
      el("summary", {}, el("span", {}, d.title), el("strong", {}, d.chosen_title ?? "Nothing scheduled"), d.rejected.length ? chip(`${d.rejected.length} passed over`, "modified") : chip("First choice", "ready")),
      d.rejected.length ? d.rejected.map((r) => el("div", {}, el("p", {}, el("s", {}, r.title)), list(r.reasons))) : el("p", {}, "The first choice fit every limit."),
      d.notes.length ? list(d.notes) : null))),
    follow.length ? el("div", { className: "note" }, el("h3", {}, "Measure again"), list(follow)) : null, small(`Rules: ${plan.policy_version}`)];
}

function replay(plan, ctx) {
  const out = el("p", { role: "status" }, plan.version > 1 ? "Make any earlier plan again from what was known then." : "Make this plan again from what was known then.");
  const pick = el("select", { "aria-label": "Plan version" }, Array.from({ length: plan.version }, (_, i) => el("option", { value: plan.version - i }, `Version ${plan.version - i}`)));
  const run = button("Replay", () => busy(run, async () => {
    try {
      const r = await api(`${ctx.base}/plans/${pick.value}/replay`);
      const later = r.readings_since ? ` ${r.readings_since} later readings were left out.` : "";
      out.replaceChildren(chip(r.same ? "Identical" : "Different", r.same ? "ready" : "protect", r.same ? "check" : "alert"),
        ` Version ${r.version} from ${when(r.plan.as_of)}: ${r.plan.summary} Made again from ${r.readings_used} readings and rule set ${r.rules}.${later}`);
    } catch (error) { out.textContent = error.message; }
  }), { quiet: true, focus: "replay" });
  return el("div", { className: "replay" }, pick, run, out);
}

function narrative(plan, base) {
  const box = el("div", { className: "voices" }, small("Writing…"));
  api(`${base}/plans/${plan.version}/narrative`).then(({ source, note, narrative: n }) => {
    const origin = source === "claude" ? "Instructions come straight from the plan. Claude wrote the reasons, and a second check confirmed their meaning." : "Written from a template.";
    box.replaceChildren(el("h3", {}, n.headline), ...n.messages.map((m) => el("div", {}, el("strong", {}, m.coach), m.steps.map((x) => el("div", { className: "step" }, el("p", {}, el("b", {}, `${x.when}: ${x.title}. `), x.instruction), el("p", { className: "why" }, x.why))))), small(`${origin} ${note}`));
  }).catch(() => box.replaceChildren(small("This text could not be loaded. The plan is complete without it.")));
  return box;
}

