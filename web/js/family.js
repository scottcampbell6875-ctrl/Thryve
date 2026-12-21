// Family and privacy: safety items, schedule, consent, access log, export, deletion.
import { api, button, el, section, sentence, shortDay, small, when } from "./lib.js";
import { chip, icon } from "./ui.js";
import { DEVICE } from "./labels.js";
import { feed, games, reviews } from "./shared.js";
import { week } from "./checkin.js";

const ACTION = {
  "plan.read": "Viewed the daily plan", "plan.refresh": "Updated the plan as time passed", "plan.write": "Added readings or tasks", "development.read": "Viewed development", "development.write": "Changed development",
  "passport.read": "Viewed the Passport", "passport.write": "Changed an achievement", "goals.write": "Changed a goal", "home.read": "Opened Home", "copilot.use": "Asked Copilot",
  "coaches.write": "Switched a coach on or off", "family.read": "Opened this page", "consent.write": "Changed consent", "data.export": "Downloaded the data", "data.erase": "Deletion request",
  "ai.wording": "Sent finished text to a language model", "ai.understanding": "Sent typed words to a language model", "brief.read": "Viewed the weekly brief", "state.read": "Viewed the athlete state", "devices.read": "Viewed connected devices", "devices.write": "Changed a connected device",
  "notifications.read": "Viewed recent updates", "events.read": "Viewed the event log", "profile.read": "Viewed readings", "coaches.read": "Viewed the coaches",
};
const SHOWN = 5;

export async function render(ctx) {
  const f = await api(`${ctx.base}/family`);
  const role = ctx.person.role;
  const on = (purpose) => f.consents.some((c) => c.purpose === purpose && c.active);
  const brief = role === "guardian" && on("coaching") && on("guardian_sharing") ? await api(`${ctx.base}/brief`) : null;
  const updates = role === "guardian" ? await api(`${ctx.base}/notifications`) : [];
  return el("div", { className: "stack" },
    el("p", { className: "intro" }, icon("shield"), el("span", {}, role === "guardian" ? "You always see the schedule, safety items and consent. Everything else depends on what the athlete shares. Private wellbeing details are never shown."
        : "You decide what is used and who sees it. Your guardian always sees the schedule, safety items and consent.")),
    f.reviews.length ? reviews(f.reviews) : null,
    brief ? week(brief, null, "This week") : null,
    updates.length ? section("Recent updates", small("Schedule, safety and consent only."), feed(updates, 6)) : null,
    section("Consent", small("A change works immediately. Some choices need both of you until the athlete is 18."),
      f.consents.map((c) => consent(c, role, ctx))),
    // Athletes see the schedule on Home and achievements in Passport. Guardians have neither page.
    role === "guardian" ? el("div", { className: "columns even" },
      games(f.games, f.season),
      section("Shared achievements", f.achievements.length ? el("ul", { className: "medals" }, f.achievements.map((a) => el("li", {}, icon("trophy"), el("div", {}, el("strong", {}, a.title), small(a.detail))))) : el("p", {}, "Nothing is shared yet."))) : null,
    section("Who looked at what", log(f)),
    data(f, role, ctx));
}

function consent(c, role, ctx) {
  const given = c.given_by.includes(role), asked = c.needed_from.includes(role);
  const waiting = c.needed_from.filter((r) => !c.given_by.includes(r));
  const status = c.active ? "On" : `Off. Needs agreement from the ${waiting.join(" and the ")}`;
  return el("div", { className: "consent" },
    el("div", {}, el("h3", {}, c.title), el("p", {}, c.detail), c.active && asked ? null : el("p", { className: "state", "data-on": String(c.active) }, icon(c.active ? "check" : "lock"), status)),
    asked ? el("input", { type: "checkbox", role: "switch", checked: given, "data-focus": `consent-${c.purpose}`, "aria-label": `I agree to ${c.title}`,
      onchange: () => ctx.act(() => api(`${ctx.base}/consents`, "PUT", { purpose: c.purpose, granted: !given }), `${c.title}: ${given ? "withdrawn" : "agreed"}.`) }) : small("The athlete decides"));
}

function log(f) {
  // Group identical repeated entries.
  const rows = [];
  for (const e of f.access_log) {
    const last = rows.at(-1);
    if (last && last.actor === e.actor && last.action === e.action && last.allowed === e.allowed) last.count += 1;
    else rows.push({ ...e, count: 1 });
  }
  const item = (e) => el("li", { "data-ok": String(e.allowed) }, icon(e.allowed ? "check" : "ban"),
    el("span", {}, el("strong", {}, f.people[e.actor] ?? "Unknown"), (ACTION[e.action] ?? sentence(e.action.replace(".", " "))) + (e.count > 1 ? ` (${e.count} times)` : "") + (e.allowed ? "" : ". Refused")),
    el("time", {}, when(e.at))); // athlete's time zone, same as the rest of the app
  const recent = rows.slice(0, 20);
  return [el("ol", { className: "feed log" }, recent.slice(0, SHOWN).map(item)),
    recent.length > SHOWN ? el("details", {}, el("summary", {}, `${recent.length - SHOWN} earlier`), el("ol", { className: "feed log" }, recent.slice(SHOWN).map(item))) : null];
}

function data(f, role, ctx) {
  const other = { athlete: "guardian", guardian: "athlete" }[role];
  const mineToConfirm = f.erasure_waiting_on === role;
  const erase = () => ctx.act(async () => {
    const r = await api(`${ctx.base}/erasure`, "POST");
    if (r.erased) ctx.erased(r.receipt);
    return r;
  }, (r) => r.message);
  // Delete can't be undone: first click asks, second click deletes.
  const confirm = el("div", { className: "confirm", role: "group", "aria-label": "Confirm deletion", hidden: true },
    el("p", {}, icon("alert"), mineToConfirm ? "This deletes the whole record now, for good." : "This starts deleting the whole record. It cannot be undone."),
    el("div", { className: "buttons" },
      button(mineToConfirm ? "Yes, delete everything" : "Yes, ask to delete", erase, { className: "danger", focus: "erase-yes" }),
      button("Keep my data", () => { confirm.hidden = true; first.hidden = false; first.focus(); }, { quiet: true, focus: "erase-no" })));
  const ask = () => { first.hidden = true; confirm.hidden = false; confirm.querySelector("button").focus(); };
  const first = !f.erasure_waiting_on || mineToConfirm ? button(mineToConfirm ? "Confirm and delete everything" : "Ask to delete everything", ask, { className: "danger", focus: "erase" }) : null;
  return section("Your data",
    role === "athlete" ? el("p", {}, el("a", { className: "button", href: `${ctx.base}/export`, download: "thryve-export.json" }, "Download everything")) : null,
    el("h3", {}, "Delete everything"),
    el("p", {}, f.minor ? "The athlete and a guardian must both ask, so neither can erase the history alone. It cannot be undone." : "It cannot be undone."),
    mineToConfirm ? el("p", { className: "note" }, `The ${other} has asked to delete everything. Confirming deletes it now.`)
      : f.erasure_waiting_on ? el("p", { className: "note" }, `Waiting for the ${other} to confirm.`) : null,
    el("div", { className: "buttons" },
      first,
      f.erasure_waiting_on ? button("Cancel the request", () => ctx.act(() => api(`${ctx.base}/erasure`, "DELETE"), "Request cancelled."), { quiet: true, focus: "cancel" }) : null),
    confirm);
}

export function devices(linked, role, ctx) {
  const mine = role === "athlete";
  const release = (d) => ctx.act(() => api(`${ctx.base}/devices/${d.source}/${encodeURIComponent(d.device_id)}`, "DELETE"), `${DEVICE[d.source] ?? sentence(d.source)} released. Its readings are refused from now on.`);
  return section("Connected devices",
    small("Only devices registered here can send readings for this athlete, and each one belongs to one athlete at a time. Every reading they send is logged with the device."),
    el("ul", { className: "feed devices" }, linked.map((d) => el("li", {},
      el("div", {}, el("strong", {}, DEVICE[d.source] ?? sentence(d.source)), small(`${d.device_id} · since ${shortDay(d.since)}`)),
      chip(d.active ? "Registered" : "Released", d.active ? "ready" : ""),
      mine && d.active ? button("Release", () => release(d), { quiet: true, focus: `release-${d.device_id}` }) : el("span", {})))));
}
