// Passport: ID card and facts with how far each can be trusted. Stadium: achievements with evidence.
import { api, button, day, el, lookup, section, sentence, shortDay, small, withUnit } from "./lib.js";
import { icon } from "./ui.js";

const LEVEL = {
  self_entered: ["Self-entered", "Typed in by the athlete.", "home"],
  imported: ["Imported", "Came from another system.", "arrow"],
  device_generated: ["Device-generated", "Estimated by a sensor or camera.", "plan"],
  test_admin_verified: ["Checked by test admin", "A test administrator recorded it.", "check"],
  system_derived: ["Calculated by Thryve", "Worked out from other facts.", "trend"],
  externally_verified: ["Externally verified", "Confirmed by an outside organization. Nothing here has this yet.", "shield"],
};
const badge = (v) => { const [label, , name] = lookup(LEVEL, v, [sentence(v), "", "more"]); return el("span", { className: "badge", "data-level": v }, icon(name), label); };
const ID = ["Age", "Sport", "Height", "Weight"];

export async function render(ctx) {
  const p = await api(`${ctx.base}/passport`);
  const mine = ctx.person.role === "athlete";
  const id = p.facts.filter((f) => ID.includes(f.label)), rest = p.facts.filter((f) => !ID.includes(f.label));
  const tests = rest.filter((f) => f.verification === "test_admin_verified"), others = rest.filter((f) => f.verification !== "test_admin_verified");
  const tile = (f) => el("li", {}, el("span", {}, f.label), el("strong", {}, sentence(withUnit(f.value, f.unit))), badge(f.verification),
    small(f.observed_at ? `${sentence(f.source)}, ${shortDay(f.observed_at)}` : sentence(f.source)),
    f.private ? el("em", {}, icon("lock"), "Private to you") : null, f.disputed ? el("em", {}, icon("flag"), "Flagged as wrong") : null);
  return el("div", { className: "stack" },
    el("section", { className: "id-card" }, el("div", { className: "id-mark", "aria-hidden": "true" }, icon("player_development")),
      el("div", {}, el("p", { className: "kicker" }, "Athlete Passport"), el("h2", {}, p.name), el("dl", {}, id.map((f) => el("div", {}, el("dt", {}, f.label), el("dd", {}, withUnit(f.value, f.unit)))))),
      el("details", {}, el("summary", {}, "What the trust labels mean"), el("dl", { className: "levels" }, Object.keys(LEVEL).map((v) => [el("dt", {}, badge(v)), el("dd", {}, LEVEL[v][1])])))),
    tests.length ? section("Verified results", el("ul", { className: "facts big" }, tests.map(tile))) : null,
    section("Stadium", p.achievements.length ? el("ul", { className: "trophies" }, p.achievements.map((a) => achievement(a, mine, ctx))) : el("p", {}, "Nothing to show yet."),
      small(mine ? "Achievements come from evidence. They stay private until you share them." : "Achievements the athlete chose to share.")),
    // Same readings as Athlete state, so they're collapsed here.
    others.length ? el("details", { className: "panel-fold" }, el("summary", {}, `Everything else on record (${others.length})`), el("ul", { className: "facts" }, others.map(tile))) : null);
}

function achievement(a, mine, ctx) {
  const save = (body, text) => ctx.act(() => api(`${ctx.base}/achievements`, "POST", { id: a.id, ...body }), text);
  const status = { under_review: "Under review, because a result behind it was flagged", withdrawn: "Hidden by you" }[a.status];
  const shared = a.visibility === "family";
  return el("li", { "data-status": a.status }, el("span", { className: "medal" }, icon("trophy")), el("h3", {}, a.title), el("p", {}, a.detail),
    small(`${a.evidence} Issued by ${a.issuer}, ${day(a.awarded_at)}.`.replace(/([^.]) Issued/, "$1. Issued")), badge(a.verification), status ? el("p", { className: "note" }, `${status}.`) : null,
    mine ? el("div", { className: "buttons" },
      a.status === "valid" ? button(shared ? "Stop sharing" : "Share with family", () => save({ visibility: shared ? "private" : "family" }, shared ? "Private again." : "Shared with family."),
        { quiet: true, focus: `share-${a.id}`, "aria-label": `${shared ? "Stop sharing" : "Share"} ${a.title}: ${a.detail}` }) : null,
      button(a.status === "withdrawn" ? "Show again" : "Hide", () => save({ withdrawn: a.status !== "withdrawn" }, "Saved."),
        { quiet: true, focus: `hide-${a.id}`, "aria-label": `${a.status === "withdrawn" ? "Show" : "Hide"} ${a.title}: ${a.detail}` })) : null);
}
