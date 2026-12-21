// First-run setup: profile, goals, data sources, baseline, then the first plan.
// The dashboard opens only once the engine has made a plan from this.
import { api, busy, el, lookup, sentence, shortDay, small, uid } from "./lib.js";
import { chip, icon } from "./ui.js";
import { DECIDED, SOURCE_KIND, VERDICT } from "./labels.js";
import { feet, profileForm } from "./profile.js";

const MAX_GOALS = 5;
const STEPS = ["Your profile", "Your goals", "Your data", "Your baseline", "Your plan"];
const AREAS = [["speed", "Speed", "trend"], ["vertical_jump", "Vertical jump", "performance"], ["agility", "Agility", "swap"], ["skills", "Sport-specific skills", "star"]];
// Devices offered in setup, grouped by kind. Each device belongs to one athlete.
const GROUPS = [
  ["Wearables", "pulse", [["pressure_wearable", "Pressure insoles", "Ground contact, loading asymmetry", "sim-insole-01"],
    ["skill_tracking", "Shot tracker", "Shooting accuracy and volume", "sim-shot-tracker-01"]]],
  ["Camera assessments", "camera", [["camera_biomechanics", "Camera analysis", "First-step acceleration, landing mechanics", "sim-camera-01"]]],
  ["Competition schedule", "calendar", [["schedule", "Team calendar", "Games and travel, shared by your team", null],
    ["training_plan", "Team planning system", "Team practices and their load", "sim-team-planner-01"]]],
  ["In the app", "edit", [["daily_checkin", "Daily check-in", "Sleep, fatigue, soreness, mood", null], ["nutrition_log", "Food log", "Meals and fluids", null]]],
];

export async function render(ctx, status) {
  let profile = status.profile;
  const manual = profile.created_via === "manual";
  let step = manual ? 1 : 0; // manual profiles already entered their details
  const root = el("div", { className: "onboarding" });
  const skip = el("button", { type: "button", className: "ghost link", onclick: (e) => busy(e.currentTarget, () => finish(true)) },
    manual ? "Skip the rest for now" : "Skip setup and use the demo data");

  async function finish(skipped = false, to = "home") {
    try {
      await api(`${ctx.base}/onboarding/complete`, "POST");
      if (skipped) ctx.announce(manual ? "Setup finished early. You can add goals and data later in Profile." : "Setup skipped. You can change everything later in Profile.");
      ctx.onboarded(to);
    } catch (error) { ctx.showError(error.message); }
  }

  // All failures are handled here. Under 18, a 403 after step one means the guardian hasn't agreed yet.
  const fail = (error, n = step) => { if (error.status === 403 && n > 0) waiting(); else ctx.showError(error.message); };
  const run = (control, work) => busy(control, async () => { try { await work(); } catch (error) { fail(error); } });

  const frame = (body, next, nextLabel = "Continue") => {
    root.replaceChildren(
      el("header", {}, el("p", { className: "wordmark" }, "THRYVE"), skip),
      el("ol", { className: "progress-steps", "aria-label": "Setup steps" }, status.steps.map((t, i) =>
        el("li", { "data-state": i < step ? "done" : i === step ? "now" : "later", "aria-current": i === step ? "step" : undefined },
          el("i", {}, i < step ? icon("check") : i + 1), el("span", {}, t)))),
      el("section", { className: "onboard-card" }, ...body,
        el("div", { className: "buttons" },
          step > 0 && next ? el("button", { type: "button", className: "secondary", onclick: () => go(step - 1) }, "Back") : null,
          next ? el("button", { type: "button", "data-focus": "onboard-next", onclick: (e) => run(e.currentTarget, next) }, nextLabel) : null)));
    requestAnimationFrame(() => root.querySelector("h2")?.focus()); // first step renders before the page is attached
  };

  async function go(n) {
    step = n;
    ctx.showError("");
    try { await [about, goals, data, baseline, plan][n](); } catch (error) { fail(error, n); }
  }

  // Under 18, coaching needs guardian consent, so the rest of setup waits for it.
  function waiting() {
    frame([el("h2", { tabIndex: -1 }, "Waiting for your guardian"),
      el("p", {}, "Your profile is saved. Because you are under 18, a parent or guardian has to agree before Thryve can coach you or track your development."),
      el("ol", { className: "reasons" },
        el("li", {}, "Sign out, then your guardian chooses their name on the sign-in page."),
        el("li", {}, "In Family and privacy, they agree to daily coaching and development tracking."),
        el("li", {}, "Sign back in as yourself to choose your goals, connect data and get your first plan.")),
      el("div", { className: "buttons" },
        el("button", { type: "button", "data-focus": "hand-over", onclick: () => document.getElementById("sign-out").click() }, "Sign out so my guardian can agree"),
        el("button", { type: "button", className: "secondary", onclick: () => go(0) }, "Check my details"))], null);
  }

  // 1. Athlete details: age, sport, position, experience.
  async function about() {
    const form = profileForm(profile, () => {}, "Continue");
    form.querySelector(".buttons").remove(); // the frame has its own buttons
    for (const name of ["experience_years", "level"]) form.elements[name].required = true;
    form.elements.level.querySelector("option[value='Not set']").value = "";
    frame([el("h2", { tabIndex: -1 }, `Welcome, ${profile.name.split(" ")[0]}`), el("p", {}, "First, a few details so your coaches can plan for you."),
      el("dl", { className: "profile-facts fixed" }, el("div", {}, el("dt", {}, "Sport"), el("dd", {}, profile.sport)), el("div", {}, el("dt", {}, "Age"), el("dd", {}, String(profile.age))),
        el("p", { className: "small" }, icon("lock"), "From your record. Age decides which choices need a guardian.")),
      form, small("Level and years playing set how hard your first training blocks start.")], async () => {
      if (!form.reportValidity()) return;
      const change = form.changes();
      if (Object.keys(change).length) profile = await api(`${ctx.base}/profile`, "PUT", change);
      await go(1);
    });
  }

  // 2. Goals, grouped by area, in the order picked.
  async function goals() {
    const focus = await api(`${ctx.base}/focus`);
    const chosen = [...focus.chosen];
    const all = [...focus.chosen, ...focus.available];
    const count = el("p", { className: "small goal-count", "aria-live": "polite" });
    const pick = (g) => el("label", { className: "pick-goal", "data-goal": g },
      el("input", { type: "checkbox", checked: chosen.includes(g), onchange: (e) => { e.target.checked ? chosen.push(g) : chosen.splice(chosen.indexOf(g), 1); refresh(); } }),
      el("span", {}, el("b", { "aria-hidden": "true" }), g));
    const groups = el("div", { className: "goal-areas" }, AREAS.map(([area, title, name]) => {
      const mine = all.filter((g) => (focus.areas?.[g] ?? "skills") === area);
      return mine.length ? el("fieldset", { className: "goal-area" }, el("legend", {}, icon(name), title), el("div", { className: "goal-picks" }, mine.map(pick))) : null;
    }));
    function refresh() {
      for (const label of groups.querySelectorAll(".pick-goal")) {
        const at = chosen.indexOf(label.dataset.goal);
        label.querySelector("b").textContent = at >= 0 ? at + 1 : "";
        label.querySelector("input").disabled = at < 0 && chosen.length >= MAX_GOALS;
      }
      count.replaceChildren(el("strong", {}, `${chosen.length} of ${MAX_GOALS}`), chosen.length ? ` chosen. Training time goes to number 1 first: ${chosen[0]}.` : " chosen. Pick at least one.");
    }
    refresh();
    frame([el("h2", { tabIndex: -1 }, "What do you want to improve?"), el("p", {}, "Pick up to five, most important first. Safety limits never change because of a goal."),
      groups, count], async () => {
      if (!chosen.length) { ctx.announce("Pick at least one goal."); return; }
      await api(`${ctx.base}/focus`, "PUT", { goals: chosen.slice(0, MAX_GOALS) });
      await go(2);
    });
  }

  // 3. Data sources: connect or disconnect devices. Other data comes through the app or the team.
  async function data() {
    const [sources, linked] = await Promise.all([api(`${ctx.base}/sources`), api(`${ctx.base}/devices`)]);
    const bySource = Object.fromEntries(sources.map((s) => [s.source, s]));
    const device = (source) => linked.filter((d) => d.source === source).at(-1);
    const own = (id) => (manual && id ? `${id.replace(/-01$/, "")}-${ctx.athleteId.split("-").at(-1)}` : id); // a device belongs to one athlete
    const toggle = (control, source, fallback) => busy(control, async () => {
      const d = device(source);
      try {
        if (d?.active) await api(`${ctx.base}/devices/${source}/${encodeURIComponent(d.device_id)}`, "DELETE");
        else await api(`${ctx.base}/devices`, "POST", { source, device_id: d?.device_id ?? own(fallback) });
        ctx.announce(d?.active ? "Disconnected. Its readings are refused from now on." : "Connected. Its readings now reach your plan.");
        await data();
        root.querySelector(`[data-focus="connect-${source}"]`)?.focus();
      } catch (error) { ctx.showError(error.message); }
    });
    const item = ([source, title, what, fallback]) => {
      const s = bySource[source], d = device(source), isDevice = Boolean(fallback);
      fallback = own(fallback);
      const on = isDevice ? Boolean(d?.active) : Boolean(s);
      return el("li", { "data-on": String(on) },
        el("div", {}, el("strong", {}, title), small(`${what}${s ? ` · ${lookup(SOURCE_KIND, s.kind)[0]}` : ""}${isDevice && (d?.device_id ?? fallback) ? ` · ${d?.device_id ?? fallback}` : ""}`)),
        isDevice ? el("button", { type: "button", className: on ? "secondary" : "", "data-focus": `connect-${source}`, "aria-pressed": String(on),
          onclick: (e) => toggle(e.currentTarget, source, fallback) }, on ? [icon("check"), "Connected"] : "Connect")
          : chip(on ? "Included" : "Not used yet", on ? "ready" : "", on ? "check" : undefined));
    };
    const connected = GROUPS.flatMap(([, , items]) => items).filter(([source, , , fallback]) => (fallback ? device(source)?.active : bySource[source])).length;
    frame([el("h2", { tabIndex: -1 }, "Connect your data"), el("p", {}, "More sources mean a more confident plan. Each device is linked to you only, and you can disconnect it here or later in Profile."),
      el("div", { className: "connect-groups" }, GROUPS.map(([title, name, items]) => el("section", { className: "connect-group" },
        el("h3", {}, icon(name), title), el("ul", { className: "source-list" }, items.map(item))))),
      small(`${connected} sources connected. Missing data lowers the plan's confidence; it never makes the plan less safe. `,
        manual ? "In this demo, devices connected to a new profile are simulated and send no readings yet." : "In this demo every source is simulated.")], () => go(3));
  }

  // 4. Baseline: current measurements and training history.
  async function baseline() {
    let v;
    try { v = await api(`${ctx.base}/development`); } catch (error) {
      if (error.status !== 403) throw error;
      frame([el("h2", { tabIndex: -1 }, "Where you are starting from"),
        el("p", { className: "note" }, icon("lock"), "Your guardian has to agree to development tracking before tests can be recorded. You can add them later.")], () => go(4));
      return;
    }
    const rows = v.protocols.map((p) => {
      const all = v.tests.filter((t) => t.metric === p.metric), fair = all.filter((t) => t.comparable), last = fair.at(-1) ?? all.at(-1);
      const said = !last ? ["Not tested yet", "Your first fair test sets the baseline"]
        : last.comparable ? [`${last.value} ${p.unit}`, `${fair.length} fair result${fair.length > 1 ? "s" : ""}, latest ${shortDay(last.observed_at)}`]
          : [`${last.value} ${p.unit}`, "Self-entered: a starting point until a fair test"];
      return el("li", {}, el("div", {}, el("strong", {}, p.title), small(`${p.better === "lower" ? "Lower" : "Higher"} is better · protocol ${p.version} · normal variation ±${p.error} ${p.unit}`)),
        el("span", {}, el("b", {}, said[0]), small(said[1])));
    });
    const history = v.learning.map((l) => el("li", {},
      el("div", {}, el("strong", {}, l.title), small(`${shortDay(l.start)} · ${l.done} of ${l.planned} sessions done`)),
      el("span", {}, chip(...lookup(VERDICT, l.response.verdict)), small(DECIDED[l.decision] ?? sentence(l.decision)))));
    const entry = manual ? baselineForm(v.protocols) : null;
    frame([el("h2", { tabIndex: -1 }, "Where you are starting from"), el("p", {}, "Progress is only judged against fair tests taken the same way, when you were rested enough. This is your baseline."),
      el("h3", { className: "list-title" }, "Current measurements"), el("ul", { className: "baseline-list" }, rows),
      entry,
      el("h3", { className: "list-title" }, "Training history"),
      history.length ? el("ul", { className: "baseline-list" }, history) : small("No earlier training blocks. Your history starts today.")], () => go(4));
  }

  // Manual profiles have no tests yet, so let the athlete enter recent results.
  function baselineForm(protocols) {
    const TEST = { vertical_jump_in: ["vertical_jump", "inches", 5, 60, 0.5], sprint_10yd_s: ["sprint_10yd", "seconds", 1, 4, 0.01], shuttle_5_10_5_s: ["shuttle_5_10_5", "seconds", 3, 9, 0.01] };
    const form = el("form", { className: "baseline-form" },
      el("p", { className: "small" }, "Know your recent results? Enter them as a starting point. They are marked self-entered, so a fair test under the protocol still sets your official baseline."),
      el("div", { className: "fields" }, protocols.filter((p) => TEST[p.metric]).map((p) => {
        const [, , min, max, step] = TEST[p.metric];
        return el("label", {}, `${p.title} (${p.unit})`, el("input", { name: p.metric, type: "number", min, max, step, inputMode: "decimal", placeholder: "Optional" }));
      })),
      el("div", { className: "buttons" }, el("button", { type: "submit", className: "secondary", "data-focus": "save-baseline" }, "Save my results")));
    form.onsubmit = (event) => { event.preventDefault(); run(form.querySelector("[type=submit]"), save); };
    async function save() {
      if (!form.reportValidity()) return;
      const at = status.clock ?? new Date().toISOString();
      const events = Object.entries(TEST).filter(([metric]) => form.elements[metric]?.value).map(([metric, [test, field]]) => ({
        event_id: uid(`setup-${metric}`), source: "performance_test", observed_at: at, payload: { test, [field]: Number(form.elements[metric].value) } }));
      if (!events.length) { ctx.announce("Enter at least one result, or continue without."); return; }
      const saved = await api(`${ctx.base}/observations`, "POST", { events });
      const refused = saved.events.filter((e) => e.status === "rejected");
      if (refused.length) throw new Error(`Not recorded: ${refused.map((e) => e.reason).join("; ")}.`);
      ctx.announce(`${events.length} result${events.length > 1 ? "s" : ""} saved as self-entered.`);
      await baseline();
    }
    return form;
  }

  // 5. Activate the engine and show the result.
  async function plan() {
    frame([el("h2", { tabIndex: -1 }, "Ready for your first plan"),
      el("p", {}, "Thryve checks your readiness, asks each coach for a proposal and fits them into one safe plan for today. It changes by itself when new data or a schedule change comes in."),
      el("ul", { className: "reasons" }, el("li", {}, "Readiness and safety limits come first."), el("li", {}, "Your goals set the order of everything else."), el("li", {}, "You can see why every item is there."))],
    activate, "Make my plan");
  }

  async function activate() {
    const stages = [["Checking your readiness"], ["Asking your coaches for proposals"], ["Fitting everything inside your safety limits"], ["Your plan is ready"]];
    const list = el("ol", { className: "activation" }, stages.map(([t]) => el("li", { "data-state": "later" }, el("i", {}, icon("check")), el("span", {}, t), small(""))));
    frame([el("h2", { tabIndex: -1 }, "Making your plan"), list], null);
    let p;
    try {
      await api(`${ctx.base}/onboarding/complete`, "POST");
      p = await api(`${ctx.base}/plans/latest`);
    } catch (error) { if (error.status === 403) waiting(); else { await go(4); ctx.showError(error.message); } return; }
    const physical = p.actions.filter((a) => a.activity === "physical");
    const notes = [`Readiness: ${p.assessment.band_label}. Data confidence: ${p.assessment.data_confidence.toLowerCase()}.`,
      `${new Set(p.decisions.map((d) => d.coach_id)).size} coaches proposed ${p.decisions.length} items.`,
      `Training load up to ${p.assessment.max_load}, effort up to ${p.assessment.max_rpe}/10.`,
      `${p.actions.length} items today, ${physical.length} of them training.`];
    const items = [...list.children];
    for (let i = 0; i < items.length; i++) {
      items[i].dataset.state = "now";
      await new Promise((r) => setTimeout(r, matchMedia("(prefers-reduced-motion: reduce)").matches ? 0 : 450));
      items[i].dataset.state = "done";
      items[i].querySelector(".small").textContent = notes[i];
    }
    root.querySelector(".onboard-card").append(el("p", {}, p.summary),
      el("div", { className: "buttons" }, el("button", { type: "button", "data-focus": "open-plan", onclick: () => ctx.onboarded("engine") }, "Open my daily plan"),
        el("button", { type: "button", className: "secondary", onclick: () => ctx.onboarded("home") }, "Go to Home")));
    root.querySelector("[data-focus=open-plan]").focus();
  }

  go(step);
  return root;
}

/** Manual profile creation, the first setup step when not using the demo profile. */
export function create(ctx, { created, useDemo, back }) {
  const POSITIONS = ["Point guard", "Shooting guard", "Small forward", "Power forward", "Center"];
  const LEVELS = ["Middle school", "High school JV", "High school varsity", "Club or AAU", "College"];
  const field = (label, input, hint) => el("label", {}, label, input, hint ?? null);
  const options = (list, first) => [el("option", { value: "" }, first), ...list.map((o) => el("option", { value: o }, o))];
  const height = el("span", { className: "small" });
  const guardianHint = el("span", { className: "small" }, "Needed if you are under 18. They agree before coaching starts.");
  const form = el("form", { className: "create-form" },
    el("fieldset", {}, el("legend", {}, "About you"),
      el("div", { className: "grid" },
        field("First name", el("input", { name: "first_name", type: "text", required: true, maxLength: 40, autocomplete: "given-name", pattern: "[A-Za-zÀ-ÿ' .\\-]+" })),
        field("Last name", el("input", { name: "last_name", type: "text", maxLength: 40, autocomplete: "family-name", pattern: "[A-Za-zÀ-ÿ' .\\-]*" })),
        field("Date of birth", el("input", { name: "birth_date", type: "date", required: true, autocomplete: "bday" }), el("span", { className: "small" }, "Sets which choices need a guardian. It cannot be changed later.")))),
    el("fieldset", {}, el("legend", {}, "Your sport"),
      el("div", { className: "grid" },
        field("Sport", el("select", { name: "sport", required: true }, el("option", { value: "Basketball" }, "Basketball"),
          ...["Soccer", "Football", "Track"].map((s) => el("option", { disabled: true }, `${s} (coming later)`)))),
        field("Position", el("select", { name: "position", required: true }, options(POSITIONS, "Choose"))),
        field("Level", el("select", { name: "level", required: true }, options(LEVELS, "Choose"))),
        field("Years playing", el("input", { name: "experience_years", type: "number", min: 0, max: 25, required: true, inputMode: "numeric" })),
        field("Height (inches)", el("input", { name: "height_in", type: "number", min: 48, max: 96, required: true, inputMode: "numeric",
          oninput: (e) => { height.textContent = e.target.value >= 48 && e.target.value <= 96 ? feet(Number(e.target.value)) : ""; } }), height),
        field("Weight (lb)", el("input", { name: "weight_lb", type: "number", min: 60, max: 400, required: true, inputMode: "numeric" })))),
    el("fieldset", {}, el("legend", {}, "Family and consent"),
      el("div", { className: "grid" }, field("Parent or guardian's name", el("input", { name: "guardian_name", type: "text", maxLength: 80, autocomplete: "off" }), guardianHint)),
      el("label", { className: "agree" }, el("input", { type: "checkbox", name: "agree_coaching", required: true }),
        el("span", {}, "I agree that Thryve uses what I enter and connect to plan my training and track my development. I can switch this off at any time in Family and privacy."))),
    el("div", { className: "buttons" },
      el("button", { type: "button", className: "secondary", onclick: back }, "Back"),
      el("button", { type: "submit", "data-focus": "create-submit" }, "Create my profile")));
  form.onsubmit = (event) => { event.preventDefault(); busy(form.querySelector("[type=submit]"), submit); }; // one profile per click
  async function submit() {
    const f = form.elements;
    const body = { first_name: f.first_name.value.trim(), last_name: f.last_name.value.trim(), birth_date: f.birth_date.value, sport: f.sport.value,
      position: f.position.value, level: f.level.value, experience_years: Number(f.experience_years.value), height_in: Number(f.height_in.value),
      weight_lb: Number(f.weight_lb.value), timezone: Intl.DateTimeFormat().resolvedOptions().timeZone || null,
      guardian_name: f.guardian_name.value.trim() || null, agree_coaching: f.agree_coaching.checked };
    try {
      ctx.showError("");
      created(await api("/api/profiles", "POST", body));
    } catch (error) { ctx.showError(error.message); if (/guardian/i.test(error.message)) f.guardian_name.focus(); }
  }
  return el("div", { className: "onboarding" },
    el("header", {}, el("p", { className: "wordmark" }, "THRYVE"),
      el("button", { type: "button", className: "ghost link", onclick: useDemo }, "Skip this and use the demo profile")),
    el("ol", { className: "progress-steps", "aria-label": "Setup steps" }, STEPS.map((t, i) =>
      el("li", { "data-state": i === 0 ? "now" : "later", "aria-current": i === 0 ? "step" : undefined }, el("i", {}, i + 1), el("span", {}, t)))),
    el("section", { className: "onboard-card" }, el("h2", { tabIndex: -1 }, "Create your profile"),
      el("p", {}, "Tell us who you are, so your coaches can plan for you. Everything stays on this computer in this demo."),
      form,
      el("div", { className: "demo-instead" }, icon("bolt"),
        el("p", {}, el("strong", {}, "Just looking around? "), "The demo profile has a full season of simulated data and every scenario."),
        el("button", { type: "button", className: "secondary", "data-focus": "use-demo", onclick: useDemo }, "Use the demo profile"))));
}
