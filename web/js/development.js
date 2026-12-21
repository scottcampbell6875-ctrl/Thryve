// Development: results over time, the open block, gaps and what was learned.
import { api, button, el, list, lookup, section, sentence, shortDay, signed, small, svg } from "./lib.js";
import { chip, dots, icon } from "./ui.js";
import { DECIDED, DECISION, VERDICT } from "./labels.js";
import { prescription } from "./shared.js";
import { progressSection } from "./progress.js";

const KIND = { insufficient_evidence: "Not enough evidence", poor_adherence: "Too few sessions to judge", within_measurement_error: "Within test error",
  apparent_response: "Apparent response", apparent_decline: "Apparent decline" };

export async function render(ctx) {
  const mine = ctx.person.role === "athlete";
  // Goals and journey: athlete only.
  const [v, home] = await Promise.all([api(`${ctx.base}/development`), mine ? api(`${ctx.base}/home`).catch(() => null) : null]);
  ctx.setClock(v.as_of);
  const open = v.blocks.find((b) => b.status !== "closed");
  const owned = home?.goals ?? [];
  return el("div", { className: "stack" },
    season(v.season, mine, ctx),
    (home?.journeys ?? []).map(journey),
    mine ? null : await progressSection(ctx, v), // the guardian has no Athlete state page
    open ? block(open, mine, ctx) : null,
    el("div", { className: "charts" }, v.protocols.map((p) => chart(p, v))),
    el("div", { className: "under-charts" }, el("p", { className: "legend" }, el("span", {}, el("i", { className: "dot" }), "Fair result"), el("span", {}, el("i", { className: "diamond" }), "Set aside, not compared"),
      el("span", {}, el("i", { className: "band" }), "Training block"), el("span", {}, el("i", { className: "dash" }), "Target")), tests(v, mine, ctx)),
    el("div", { className: "columns even" }, gaps(v, mine, ctx, owned), learned(v.learning)),
    mine ? goals(owned, ctx, new Set(v.gaps.map((g) => g.metric))) : null);
}

function season(s, mine, ctx) {
  const modes = { auto: "Follow my schedule", in_season: "In season", preseason: "Preseason", postseason: "Postseason", offseason: "Offseason", unavailable: "Unavailable or modified" };
  return el("div", { className: "season" }, el("p", {}, icon("calendar"), el("b", {}, modes[s.mode] ?? sentence(s.mode)), `${s.reason}.`),
    mine ? el("label", {}, "Season ", el("select", { "data-focus": "season",
      onchange: (e) => { const mode = e.target.value; ctx.act(() => api(`${ctx.base}/season`, "PUT", { mode }), "Season updated."); } },
      Object.entries(modes).map(([value, text]) => el("option", { value, selected: value === (s.set_by === "athlete" ? s.mode : "auto") }, text)))) : null);
}

function block(b, mine, ctx) {
  const r = b.response, a = b.adherence, [verdict, t] = lookup(VERDICT, r.verdict);
  const decide = (decision) => ctx.act(() => api(`${ctx.base}/blocks/decision`, "POST", { block_id: b.id, decision }), "Saved to your learning history.");
  const ready = b.status === "ready_for_review";
  return el("section", { className: "block", "data-tone": t, "aria-label": b.spec.title },
    el("div", {}, el("p", { className: "kicker" }, icon("performance"), ready ? "Ready to review" : "Open training block"), el("h2", {}, b.spec.title), el("p", {}, b.spec.what),
      dots(a.done, a.total, a.planned),
      el("p", { className: "small" }, a.planned ? `${a.done} of ${a.planned} planned sessions recorded${ready ? "" : `, ${a.total} in total`}` : `${a.total} sessions planned, none due yet`, ` · ${shortDay(b.start)} to ${shortDay(b.planned_end)}`),
      a.load_planned ? el("p", { className: "small" }, `Training load: ${a.load_done} of ${a.load_planned} planned units`) : null,
      b.daily_status ? held(b.daily_status) : null,
      b.adjustments?.length ? el("details", { className: "adapted" }, el("summary", {}, icon("swap"), "Adapted for this round"), list(b.adjustments)) : null,
      el("details", {}, el("summary", {}, `Session: ${b.spec.minutes} min, effort ${b.spec.rpe}/10, at most ${b.spec.sessions_per_week} a week`),
        prescription(b.spec.exercises)),
      el("details", {}, el("summary", {}, "When to stop"), list(b.spec.stop_when.map((r) => r.label)), small("Checked automatically on every plan. Any one pauses the session."))),
    el("div", { className: "verdict" }, el("p", { className: "kicker" }, ready ? "Result" : "So far"), el("p", { className: "big" }, verdict),
      el("p", {}, r.statement),
      el("p", { className: "chips" }, chip(KIND[r.kind] ?? sentence(r.kind), ""),
        r.probability_real !== null && r.probability_real !== undefined ? chip(`${Math.round(r.probability_real * 100)}% chance the change is real`, "") : null),
      r.set_aside.map((t) => el("p", { className: "note" }, `${t.value} ${t.unit} on ${shortDay(t.observed_at)} was set aside: ${t.reasons.join("; ").toLowerCase()}.`)),
      el("details", {}, el("summary", {}, "What else was going on"), list(r.confounders), small(`Confidence: ${r.confidence.toLowerCase()}`))),
    b.advice ? el("div", { className: "advice" }, el("p", {}, el("b", {}, "Suggested: "), b.advice.say),
      b.advice.expert_review ? el("p", { className: "note" }, icon("alert"), b.advice.expert_review) : null,
      b.advice.adjustments?.length ? el("details", {}, el("summary", {}, "If you choose to modify: how the next round changes"), list(b.advice.adjustments),
        small("Every change stays inside the block's expert-approved range.")) : null,
      mine ? el("div", { className: "buttons" }, b.advice.options.map((o) =>
        button(DECISION[o] ?? sentence(o), () => decide(o), { quiet: o !== b.advice.decision, focus: `decide-${o}` })))
        : small("The athlete makes this decision."))
      : mine ? el("div", { className: "advice" }, button("Stop this block early", () => decide("retire"), { quiet: true })) : null);
}

// "Held back today by the daily plan. A; B; C." becomes one line with the reasons folded away.
function held(text) {
  const [first, ...rest] = text.split(". ");
  return rest.length ? el("details", { className: "held-box" }, el("summary", {}, icon("ban"), `${first}.`), list(rest.join(". ").replace(/\.$/, "").split("; "))) : el("p", { className: "note" }, text);
}

function gaps(v, mine, ctx, owned = []) {
  const open = v.blocks.find((b) => b.status !== "closed");
  const card = (g) => {
    const fair = v.tests.filter((t) => t.metric === g.metric && t.comparable), start = fair[0]?.value;
    const share = g.current !== null && start !== undefined && start !== g.target ? Math.max(0, Math.min(1, (g.current - start) / (g.target - start))) : null;
    const working = open?.spec.metric === g.metric;
    return el("li", {}, el("div", { className: "gap-head" }, el("h3", {}, g.title), el("p", {}, el("strong", {}, g.current ?? "–"), ` → ${g.target} ${g.unit}`)),
      share !== null ? el("div", { className: "bar-track", role: "img", "aria-label": `${Math.round(share * 100)}% of the way from the first fair result to the target`, vars: { "--v": `${share * 100}%` } }, el("i")) : null,
      small(`For ${g.goals.join(", ").toLowerCase()}`),
      working ? el("p", {}, chip(`${open.spec.title} is working on this`, "ready", "performance"))
        : g.suggestion ? el("div", { className: "suggest" }, el("p", {}, el("b", {}, g.suggestion.title), g.suggestion.what),
          g.blockers.length ? el("details", {}, el("summary", {}, icon("lock"), "It can't start yet"), list(g.blockers.map((b) => `${b}.`)))
            : mine ? button("Start this block", () => ctx.act(() => api(`${ctx.base}/blocks`, "POST", { spec_id: g.suggestion.id }), "Block started. Sessions now feed the daily plan."),
              { focus: `start-${g.metric}`, "aria-label": `Start ${g.suggestion.title}` }) : null) : null,
      mine ? owned.filter(({ goal }) => goal.metric === g.metric).map(({ goal }) => targetEditor(goal, ctx)) : null,
      el("details", {}, el("summary", {}, "Evidence"), list([...g.evidence, ...(g.size_in_errors ? [`The gap is ${g.size_in_errors} times the test's own variation`] : []), ...g.unknown]), small(`Confidence: ${g.confidence.toLowerCase()}`)));
  };
  return section("Gaps to work on", v.gaps.length ? el("ol", { className: "gaps" }, v.gaps.map(card)) : el("p", {}, "Every target with a fair test has been reached."),
    v.not_measured.length ? el("p", { className: "note" }, `No test yet for: ${v.not_measured.join(", ").toLowerCase()}. Thryve does not guess.`) : null);
}

function learned(entries) {
  return section("Learning history", entries.length ? el("ol", { className: "learning" }, entries.map((e) => el("li", { "data-tone": lookup(VERDICT, e.response.verdict)[1] },
    small(`${shortDay(e.start)} to ${shortDay(e.decided_at)}`), el("h3", {}, e.title), el("p", {}, chip(...lookup(VERDICT, e.response.verdict)), chip(`${e.done} of ${e.planned} sessions`)),
    el("p", { className: "small" }, e.response.statement), el("p", {}, icon("arrow"), el("b", {}, DECIDED[e.decision] ?? sentence(e.decision)))))) : el("p", {}, "Nothing yet."));
}

function tests(v, mine, ctx) {
  const flagged = (t) => t.reasons.some((r) => r.startsWith("You said"));
  const row = (t) => el("tr", {}, el("th", { scope: "row" }, t.title), el("td", {}, shortDay(t.observed_at)), el("td", {}, `${t.value} ${t.unit}`),
    el("td", { className: "wrap-cell" }, t.comparable ? "Fair" : `Set aside: ${t.reasons.join("; ").toLowerCase()}`), el("td", {}, t.verified_by ?? "Not verified"),
    mine ? el("td", {}, button(flagged(t) ? "Remove flag" : "This looks wrong",
      () => ctx.act(() => api(`${ctx.base}/disputes`, "POST", { event_id: t.event_id, metric: t.metric, open: !flagged(t) }), flagged(t) ? "Flag removed." : "Flagged. The reading is kept but not compared."),
      { quiet: true, focus: `flag-${t.event_id}-${t.metric}`, "aria-label": `${flagged(t) ? "Remove flag from" : "Flag"} ${t.title}, ${shortDay(t.observed_at)}` })) : null);
  return el("details", {}, el("summary", {}, "All results"),
    el("div", { className: "scroll", tabIndex: 0, role: "region", "aria-label": "All test results" }, el("table", {},
      el("thead", {}, el("tr", {}, ["Test", "Date", "Result", "Comparison", "Checked by", ...(mine ? ["Flag"] : [])].map((h) => el("th", { scope: "col" }, h)))),
      el("tbody", {}, [...v.tests].reverse().map(row)))),
    small("Flagging a result keeps it on record. Today's safety limits still use it."));
}

// One chart per test so different units never share an axis.
function chart(p, v) {
  const points = v.tests.filter((t) => t.metric === p.metric).map((t) => ({ ...t, at: Date.parse(t.observed_at) }));
  const target = v.targets[p.metric];
  const W = 290, H = 180, L = 40, R = 14, T = 16, B = 26;
  const now = Date.parse(v.as_of), first = v.tests.length ? Math.min(...v.tests.map((t) => Date.parse(t.observed_at))) : now - 86400000; // still gives an axis when there are no tests yet
  const x = (at) => L + ((at - first) / Math.max(1, now - first)) * (W - L - R);
  const values = [...points.map((t) => t.value), ...(target !== undefined ? [target] : [])];
  if (!values.length) { // a new profile: nothing to draw yet
    return el("figure", { className: "no-results" }, el("figcaption", {}, el("span", {}, p.title), el("strong", {}, "–", el("small", {}, ` ${p.unit}`))),
      small("No results yet. Your first fair test starts this chart."));
  }
  const low = Math.min(...values), high = Math.max(...values), pad = (high - low || p.error) * 0.18;
  const y = (value) => T + ((high + pad - value) / (high - low + 2 * pad || 1)) * (H - T - B);
  const digits = p.unit === "s" ? 2 : 0;
  const fair = points.filter((t) => t.comparable);
  const tip = el("p", { className: "tip", hidden: true });
  const show = (t) => () => { tip.textContent = `${shortDay(t.observed_at)}: ${t.value} ${t.unit}. ${t.comparable ? "Fair result." : `Set aside: ${t.reasons.join("; ").toLowerCase()}.`}`; tip.hidden = false; };
  const hide = () => { tip.hidden = true; };

  const ticks = [low, (low + high) / 2, high].filter((t, i, all) => all.findIndex((o) => o.toFixed(digits) === t.toFixed(digits)) === i);
  const blocks = v.blocks.filter((b) => b.spec.metric === p.metric);
  const mark = (t) => {
    const cx = x(t.at), cy = y(t.value);
    const shape = t.comparable ? svg("circle", { cx, cy, r: 5, class: "fair" })
      : svg("path", { d: `M${cx} ${cy - 7}L${cx + 7} ${cy}L${cx} ${cy + 7}L${cx - 7} ${cy}Z`, class: "aside" });
    const g = svg("g", { tabindex: 0, role: "img", "aria-label": `${shortDay(t.observed_at)}, ${t.value} ${t.unit}, ${t.comparable ? "fair result" : "set aside"}` },
      svg("circle", { cx, cy, r: 16, class: "hit" }), shape);
    for (const on of ["pointerenter", "focus"]) g.addEventListener(on, show(t));
    for (const off of ["pointerleave", "blur"]) g.addEventListener(off, hide);
    return g;
  };
  const last = fair.at(-1), start = fair[0];
  // The line runs toward the target: first label goes behind it, last one ahead.
  const label = (t, anchor, below) => svg("text", { x: x(t.at), y: y(t.value) + (below ? 21 : -11), "text-anchor": anchor, class: "value" }, p.unit === "s" ? t.value.toFixed(2) : String(t.value));
  const change = fair.length > 1 ? Number((last.value - start.value).toFixed(2)) : null;
  const good = change !== null && (p.better === "higher" ? change > 0 : change < 0);
  return el("figure", {},
    el("figcaption", {}, el("span", {}, p.title), el("strong", {}, last ? (p.unit === "s" ? last.value.toFixed(2) : last.value) : "–", el("small", {}, ` ${p.unit}`)),
      change !== null ? chip(`${signed(change)} ${p.unit}`, good && Math.abs(change) > p.error ? "ready" : "") : null),
    svg("svg", { viewBox: `0 0 ${W} ${H}`, role: "group", "aria-label": `${p.title} results over time` },
      blocks.map((b) => svg("rect", { x: x(Date.parse(b.start)), y: T, width: Math.max(2, x(Math.min(now, Date.parse(b.planned_end))) - x(Date.parse(b.start))), height: H - T - B, class: "block-band" })),
      ticks.map((t) => [svg("line", { x1: L, x2: W - R, y1: y(t), y2: y(t), class: "grid" }), svg("text", { x: L - 8, y: y(t) + 4, "text-anchor": "end" }, t.toFixed(digits))]).flat(),
      target !== undefined ? svg("line", { x1: L, x2: W - R, y1: y(target), y2: y(target), class: "target" }) : null,
      svg("text", { x: L, y: H - 8 }, shortDay(new Date(first).toISOString())), svg("text", { x: W - R, y: H - 8, "text-anchor": "end" }, shortDay(v.as_of)),
      fair.length > 1 ? svg("polyline", { points: fair.map((t) => `${x(t.at)},${y(t.value)}`).join(" "), class: "trend" }) : null,
      points.map(mark),
      start && start !== last ? label(start, "start", p.better === "higher") : null, last ? label(last, "end", true) : null),
    tip,
    small(`${p.better === "higher" ? "Higher" : "Lower"} is better. The test can vary by ${p.error} ${p.unit}.${target !== undefined ? ` Target ${target} ${p.unit}.` : ""}`));
}

// Goals and journey. Only the athlete sees or edits these, and only here.
function journey(j) {
  const now = j.stages.find((s) => s.status === "current");
  const words = { done: "Done", current: "Now", upcoming: "Later" };
  return section(`Your path: ${j.title}`,
    el("ol", { className: "stages" }, j.stages.map((s, i) => el("li", { "data-status": s.status, "aria-current": s.status === "current" ? "step" : undefined },
      el("i", {}, s.status === "done" ? icon("check") : i + 1), el("strong", {}, s.title), el("span", {}, words[s.status])))),
    now ? el("p", {}, el("b", {}, "Now: "), now.do) : null);
}

/** Goals not already on a gap card. Goals tied to a test are edited there, so each target shows once. */
function goals(items, ctx, covered = new Set()) {
  const levels = { north_star: ["Long term", "star"], season: ["This season", "calendar"], development: ["Development", "flag"] };
  const card = ({ goal: g, evidence, suggested_state: s }) => el("li", {}, el("p", { className: "kicker" }, icon(levels[g.level][1]), levels[g.level][0]), el("h3", {}, g.title),
    el("p", { className: "small" }, evidence), g.state !== "active" ? el("p", {}, chip(sentence(g.state), goalTone(g.state))) : null,
    s ? button(`Mark as ${s.replace("_", " ")}`, () => saveGoal(ctx, g, { state: s }, "Goal updated."), { quiet: true, focus: `state-${g.id}` }) : null,
    targetEditor(g, ctx));
  const shown = items.filter(({ goal: g }) => !(g.metric && covered.has(g.metric)));
  return shown.length ? section("Goals", el("ul", { className: "goals" }, shown.map(card))) : null;
}

const goalTone = (s) => ({ achieved: "ready", on_track: "ready", at_risk: "modified", blocked: "protect" })[s] ?? "";
const saveGoal = (ctx, g, change, text) => ctx.act(() => api(`${ctx.base}/goals`, "PUT", { ...g, ...change }), text);

/** Collapsed "Change target" form for a numeric goal. */
function targetEditor(g, ctx) {
  if (g.target === null) return null;
  const target = el("input", { type: "number", step: "any", value: g.target, "aria-label": `Target for ${g.title}`, "data-focus": `target-${g.id}` });
  return el("details", {}, el("summary", {}, "Change target"), el("div", { className: "buttons" }, target,
    button("Save", () => saveGoal(ctx, g, { target: Number(target.value), title: retitle(g, target.value), state: "active" }, "Target changed."), { quiet: true, focus: `change-${g.id}`, "aria-label": `Save target for ${g.title}` })));
}

const retitle = (g, value) => g.title.replace(String(g.target), String(Number(value)));
