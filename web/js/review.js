// Internal review page: knowledge versions and an access log with no athlete details.
import { api, button, el, list, section, sentence, small } from "./lib.js";
import { chip, icon } from "./ui.js";

export async function render(ctx) {
  const [articles, audit, ai, report, events, chain] = await Promise.all([api("/api/review/knowledge"), api("/api/review/audit"), api("/api/review/ai"),
    api("/api/review/ai/report"), api("/api/review/events"), api("/api/review/audit/verify")]);
  return el("div", { className: "stack" },
    el("p", { className: "intro" }, icon("shield"), el("span", {}, "Reviewers manage knowledge and watch access. They cannot open an athlete's record.")),
    section("Knowledge", small("The Copilot uses only the newest approved version that is not past its review date."),
      el("ul", { className: "knowledge" }, articles.map((a) => el("li", {}, el("h3", {}, `${a.title}, version ${a.version}`), el("p", {}, chip(sentence(a.status), { approved: "ready", draft: "modified" }[a.status])),
        small(`${a.coach}. ${a.reviewed_by}. Review by ${a.review_due}. Source: ${a.source}.`), list(a.points))))),
    section("Language model", activity(ai)),
    section("AI reliability", aiReport(report)),
    section("Event delivery", delivery(events, ctx)),
    section("Access log", small("Athletes and people appear as codes that change each time the server starts."),
      el("p", {}, chip(chain.intact ? `Hash chain intact: ${chain.entries} entries` : `Chain broken for ${chain.broken.join(", ")}`, chain.intact ? "ready" : "protect", chain.intact ? "check" : "alert"),
        " ", small("Each entry carries the hash of the one before, so an entry changed or removed outside the app shows here.")),
      el("div", { className: "scroll", tabIndex: 0, role: "region", "aria-label": "Access log" }, el("table", {},
        el("thead", {}, el("tr", {}, ["Athlete", "Person", "Role", "Action", "Result"].map((h) => el("th", { scope: "col" }, h)))),
        el("tbody", {}, audit.slice(0, 30).map(({ subject, entry: e }) => el("tr", {}, el("th", { scope: "row" }, subject), el("td", {}, e.actor), el("td", {}, sentence(e.role)),
          el("td", {}, e.action), el("td", {}, e.allowed ? "Allowed" : `Refused. ${e.detail}`))))))));
}

function aiReport(r) {
  return [el("div", { className: "chips" }, chip(`${r.calls_24h} calls in 24 h`, ""), chip(`$${r.spent_24h_usd.toFixed(2)} of $${r.limits.usd_per_day.toFixed(2)} a day`, ""),
      chip(r.guard_failures.length ? `${r.guard_failures.length} guard misses` : `Guards pass ${r.guard_cases} adversarial cases`, r.guard_failures.length ? "protect" : "ready", r.guard_failures.length ? "alert" : "check")),
    small("Measured from the call trace, which holds no content, and from the offline adversarial evaluation. Each prompt is identified by a fingerprint of its instructions and output contract."),
    el("div", { className: "scroll", tabIndex: 0, role: "region", "aria-label": "Reliability per prompt" }, el("table", {},
      el("thead", {}, el("tr", {}, ["Task", "Prompt", "Calls", "Used", "p50", "p95", "Cost"].map((h) => el("th", { scope: "col" }, h)))),
      el("tbody", {}, r.tasks.map((t) => el("tr", {}, el("th", { scope: "row" }, TASK[t.task] ?? sentence(t.task)), el("td", {}, el("code", {}, t.prompt ? `v${t.version} · ${t.prompt}` : "–")),
        el("td", {}, String(t.calls)), el("td", {}, t.calls ? `${Math.round(t.used_share * 100)}%` : "–"), el("td", {}, t.calls ? `${t.p50_ms} ms` : "–"),
        el("td", {}, t.calls ? `${t.p95_ms} ms` : "–"), el("td", {}, `$${t.cost_usd.toFixed(4)}`))))))];
}

function delivery(e, ctx) {
  return [el("div", { className: "chips" }, chip(`${e.delivered} delivered`, "ready", "check"), chip(`${e.pending} waiting`, e.pending ? "modified" : ""),
      chip(`${e.dead} failed for good`, e.dead ? "protect" : "", e.dead ? "alert" : null), chip(`${e.skipped} skipped`, ""), chip(e.running ? "Dispatcher running" : "Dispatcher stopped", e.running ? "ready" : "protect")),
    small(`Domain events leave through a transactional outbox to: ${e.handlers.join(", ")}. Delivery is idempotent and in order per athlete; failures retry with backoff, then wait here. A failed event keeps its place until it is retried or explicitly skipped, so nothing overtakes it.`),
    e.dead_letters.length ? el("ul", { className: "feed" }, e.dead_letters.map((d) => el("li", {},
      el("span", {}, `#${d.seq} ${d.type}: ${d.error} after ${d.attempts} attempts. Later events of this athlete wait behind it.`),
      el("div", { className: "buttons" }, button("Skip this event", () => ctx.act(() => api(`/api/review/events/${d.seq}/skip`, "POST"),
        (r) => `Event ${r.skipped} skipped; ${r.delivered} waiting events delivered.`), { quiet: true, focus: `skip-${d.seq}` }))))) : null,
    el("div", { className: "buttons" },
      button("Retry failed events", () => ctx.act(() => api("/api/review/events/retry", "POST"), (r) => `${r.revived} put back, ${r.delivered} delivered.`), { quiet: true }),
      button("Rebuild notifications from history", () => ctx.act(() => api("/api/review/events/rebuild", "POST"), (r) => `Replayed ${r.replayed} events.`), { quiet: true }))];
}

const TASK = { plan_wording: "Word the plan", answer_wording: "Word an answer", weekly_brief: "Write the weekly brief", understand_question: "Understand a question", read_checkin: "Read a check-in" };
const OUTCOME = { used: ["Used", "ready"], rejected: ["Failed a check", "modified"], failed: ["No answer", "protect"], not_sent: ["Not sent", ""] };

function activity({ connected, tasks, calls }) {
  return [el("p", {}, chip(connected ? "Connected" : "Not connected", connected ? "ready" : "")),
    small("Every call records its prompt version, model and result. The text is never stored."),
    el("ul", { className: "chips" }, Object.entries(tasks).map(([id, version]) => el("li", {}, el("span", { className: "badge" }, `${TASK[id] ?? sentence(id)}, v${version}`)))),
    calls.length ? el("div", { className: "scroll", tabIndex: 0, role: "region", "aria-label": "Language model calls" }, el("table", {},
      el("thead", {}, el("tr", {}, ["Task", "Version", "Model", "Result", "Time", "Tokens in", "Tokens out"].map((h) => el("th", { scope: "col" }, h)))),
      el("tbody", {}, calls.slice(0, 20).map((c) => el("tr", {}, el("th", { scope: "row" }, TASK[c.task] ?? c.task), el("td", {}, `v${c.version}`), el("td", {}, c.model || "–"),
        el("td", {}, chip(...(OUTCOME[c.outcome] ?? [c.outcome, ""])), c.reason ? ` ${sentence(c.reason)}` : ""), el("td", {}, `${c.ms} ms`), el("td", {}, c.tokens_in), el("td", {}, c.tokens_out))))))
      : small("No calls yet.")];
}
