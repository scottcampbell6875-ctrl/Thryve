// My progress: each goal in plain words (baseline, latest fair re-test, change, meaning, next milestone).
import { api, el, section, shortDay, small } from "./lib.js";
import { chip, icon } from "./ui.js";

const AREA = { vertical_jump_in: "Explosiveness", sprint_10yd_s: "Speed", shuttle_5_10_5_s: "Agility" };
const fmt = (p, v) => (p.unit === "s" ? v.toFixed(2) : String(Number(v.toFixed(1))));
const unit = (p) => (p.unit === "in" ? "″" : ` ${p.unit}`);
const spelled = (p) => (p.unit === "in" ? " in" : ` ${p.unit}`); // inside a sentence

/** One section, one card per test. */
export async function progressSection(ctx, v) {
  v ??= await api(`${ctx.base}/development`);
  const open = v.blocks.find((b) => b.status !== "closed");
  return section("My progress",
    small("Your goals, how far you have come and what is next. Only fair tests count: the same test, taken the same way, when you were rested enough."),
    el("div", { className: "progress-cards" }, v.protocols.map((p) => card(p, v, open))),
    small("Illustrative demo data. A real coach sets the targets and checks every test."));
}

function card(p, v, open) {
  const all = v.tests.filter((t) => t.metric === p.metric);
  const fair = all.filter((t) => t.comparable);
  const target = v.targets[p.metric];
  const area = AREA[p.metric] ?? p.title;
  const head = [el("p", { className: "kicker" }, icon("flag"), `${area} development`), el("h3", {}, p.title)];
  if (!fair.length) {
    return el("div", { className: "progress-card" }, ...head, el("p", {}, "No fair test yet. Your first one sets the baseline."),
      milestone(target !== undefined ? `Take a first fair ${p.title.toLowerCase()} test.` : "Take a first fair test."));
  }
  const base = fair[0], last = fair.at(-1), retested = fair.length > 1;
  const diff = last.value - base.value, better = p.better === "higher" ? diff > 0 : diff < 0;
  const clear = Math.abs(diff) > p.error;
  const pct = (Math.abs(diff) / base.value) * 100;
  const [word, tone] = !retested ? ["Baseline set", ""] : !clear ? ["About the same", "modified"] : better ? ["Improved", "ready"] : ["Dropped", "protect"];
  const top = Math.max(base.value, last.value, target ?? 0) * 1.05;
  const bar = (label, t, now) => el("div", { className: `pbar${now ? " now" : ""}`, vars: { "--v": `${(t.value / top) * 100}%` } },
    el("span", {}, `${label} · ${shortDay(t.observed_at)}`), el("b", {}, `${fmt(p, t.value)}${unit(p)}`), el("i"));
  const aside = all.filter((t) => !t.comparable && Date.parse(t.observed_at) > Date.parse(base.observed_at)).at(-1);
  const meaning = !retested ? `This is your starting point. A re-test after training will show the change.`
    : !clear ? `The change is smaller than the test's normal variation (${p.error}${spelled(p)}), so it could be an ordinary day-to-day difference.`
      : better ? "Your latest fair re-test is better than your baseline by more than the test's normal variation. One comparison does not prove that the training caused it."
        : "Your latest fair re-test is below your baseline. One result is not a trend; check sleep and fatigue before the next test.";
  const reached = target !== undefined && (p.better === "higher" ? last.value >= target : last.value <= target);
  const block = open?.spec.metric === p.metric ? open : null;
  const next = target === undefined ? "Set a target for this test in Development."
    : reached ? `Target of ${fmt(p, target)}${unit(p)} reached. Set a new one in Development.`
      : `Reach ${fmt(p, target)}${unit(p)}: ${fmt(p, Math.abs(target - last.value))}${spelled(p)} to go.${block ? ` Re-test when ${block.spec.title} ends, ${shortDay(block.planned_end)}.` : ""}`;
  return el("div", { className: "progress-card", vars: tone ? { "--t": `var(--${tone})` } : {} }, ...head,
    el("p", { className: "chips" }, chip(word, tone), retested ? chip(`${!clear ? "±" : better ? "+" : "−"}${pct.toFixed(1)}%`, tone) : null),
    el("div", { className: "pbars" }, bar("Baseline", base, false), retested ? bar(fair.length > 2 ? "Latest fair re-test" : "Fair re-test", last, true) : null,
      target !== undefined ? el("p", { className: "small" }, `Goal ${fmt(p, target)}${unit(p)} · ${p.better === "higher" ? "higher" : "lower"} is better`) : null),
    el("p", {}, meaning),
    aside ? el("p", { className: "small" }, `${fmt(p, aside.value)}${unit(p)} on ${shortDay(aside.observed_at)} was set aside and doesn't count against you: ${aside.reasons[0].toLowerCase().replace(/\.$/, "")}.`) : null,
    milestone(next));
}

const milestone = (text) => el("p", { className: "milestone" }, icon("arrow"), el("span", {}, el("b", {}, "Next milestone: "), text));
