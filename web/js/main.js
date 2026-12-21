import { $, ApiError, api, day, el, sentence, small, time } from "./lib.js";
import * as copilot from "./copilot.js";
import * as development from "./development.js";
import * as engine from "./engine.js";
import * as home from "./home.js";
import * as onboarding from "./onboarding.js";
import * as profile from "./profile.js";
import * as review from "./review.js";
import * as athleteState from "./state.js";
import { forgetTabs, icon } from "./ui.js";

const VIEWS = {
  home: { icon: "home", title: "Home", view: home },
  engine: { icon: "plan", title: "Daily plan", short: "Plan", view: engine },
  state: { icon: "pulse", title: "Athlete state", short: "State", view: athleteState },
  development: { icon: "trend", title: "Development", short: "Develop", view: development },
  copilot: { icon: "chat", title: "Copilot", view: copilot },
  profile: { icon: "user", title: "Profile", view: profile },
  review: { icon: "review", title: "Review", view: review },
};
const ORDER = {
  athlete: ["home", "engine", "state", "development", "copilot", "profile"],
  guardian: ["profile", "engine", "development"],
  reviewer: ["review"],
};
// Old links for removed pages point to the page that now contains them.
const MOVED = { family: "profile", passport: "profile", train: "engine", progress: "state", campus: "development" };
const DEMO_BAR = ["home", "engine", "state"]; // scenario bar only where its effect shows

const state = { person: null, scenario: null, scenarios: [], turn: 0, onboarded: false, demo: true, creating: false, dirty: false };

const context = {
  get person() { return state.person; },
  get athleteId() { return state.person.athletes[0]; },
  get base() { return `/api/athletes/${state.person.athletes[0]}`; },
  get demo() { return state.demo; }, // made-up people the scenarios are written for
  act, announce, showError,
  erased: (receipt) => { state.person = null; state.receipt = receipt; copilot.forget(); },
  // A hash change already redraws, so only redraw here if the hash is unchanged.
  onboarded: (to = "home") => { state.onboarded = true; if (location.hash !== `#${to}`) location.hash = `#${to}`; else draw({ moveFocus: true }); },
  setClock: (iso) => { $("clock").textContent = `${day(iso)}, ${time(iso)}`; },
};

let toast;
function announce(text) {
  const box = $("announce");
  box.textContent = text;
  box.dataset.show = "true";
  clearTimeout(toast);
  toast = setTimeout(() => { box.dataset.show = "false"; }, 4000);
}
/** Shows an error in the open dialog if there is one, otherwise above the page. */
function showError(text) {
  const box = document.querySelector("dialog[open] [data-error]") ?? $("error");
  if (box !== $("error")) { $("error").textContent = ""; $("error").hidden = true; }
  box.textContent = text;
  box.hidden = !text;
}

/** Redraw that reports failures instead of leaving an unhandled rejection. All event handlers go through this. */
const draw = (options) => render(options).catch((error) => { delete document.body.dataset.busy; showError(error.message); });

/** Runs a change, redraws, and keeps keyboard focus. Doesn't throw; failures are shown. */
async function act(change, message) {
  const key = document.activeElement?.dataset?.focus;
  const controls = [...document.querySelectorAll("button, input, select")].filter((c) => !c.disabled);
  controls.forEach((c) => (c.disabled = true));
  document.body.dataset.busy = "true";
  showError("");
  let failure = null;
  try {
    const result = await change();
    if (message) announce(typeof message === "function" ? message(result) : message);
  } catch (error) {
    failure = error;
  } finally {
    controls.forEach((c) => (c.disabled = false));
  }
  try { await render({ keepError: true }); } catch (error) { failure ??= error; } finally { delete document.body.dataset.busy; }
  if (failure) showError(failure.message);
  if (key) document.querySelector(`[data-focus="${CSS.escape(key)}"]`)?.focus({ preventScroll: true });
}

async function render({ keepError = false, moveFocus = false } = {}) {
  const turn = ++state.turn;
  state.dirty = false; // a fresh page has no unsaved input
  if (!keepError) showError("");
  if (!state.person) return state.creating ? renderCreate() : renderSignIn();
  delete document.body.dataset.setup;
  if (state.person.role === "athlete" && !state.onboarded) {
    const status = await api(`${context.base}/onboarding`).catch(() => ({ completed: true }));
    if (turn !== state.turn) return;
    if (!status.completed) return renderOnboarding(status, turn);
    state.onboarded = true;
  }
  const allowed = ORDER[state.person.role];
  const asked = location.hash.slice(1), name = allowed.includes(MOVED[asked] ?? asked) ? MOVED[asked] ?? asked : allowed[0];
  renderShell(name);
  let content, ready = false;
  try {
    content = await VIEWS[name].view.render(context);
    ready = true;
  } catch (error) {
    if (error instanceof ApiError && error.status === 401) { state.person = null; return render(); }
    content = el("section", { className: "empty" }, icon("lock"), el("h2", {}, error.message),
      error.status === 403 && state.person.role !== "reviewer" ? el("a", { className: "button", href: "#family" }, "Open Family and privacy") : null);
  }
  if (turn !== state.turn) return; // a newer render has started
  $("view").replaceChildren(content);
  if (ready) VIEWS[name].view.after?.(context);
  document.title = `${VIEWS[name].title} · Thryve`;
  if (moveFocus) { $("main").focus({ preventScroll: true }); scrollTo(0, 0); }
}

/** Manual profile setup. "Use the demo profile" skips it. */
function renderCreate() {
  $("shell").hidden = $("bar").hidden = $("ask").hidden = true;
  delete document.body.dataset.signedIn;
  document.body.dataset.setup = "true";
  $("view").replaceChildren(onboarding.create(context, {
    created: async (made) => {
      state.person = made.athlete; state.demo = false; state.creating = false; state.onboarded = false;
      announce(made.waiting_for_guardian ? `Profile created. Daily coaching starts when ${made.guardian.name} agrees.` : "Profile created.");
      await render({ moveFocus: true });
    },
    useDemo: () => { state.creating = false; signIn("person-athlete", true); },
    back: () => { state.creating = false; draw(); },
  }));
  document.title = "Create your profile · Thryve";
}

/** New athletes set up profile, goals, data and baseline before seeing the dashboard. */
async function renderOnboarding(status, turn) {
  $("shell").hidden = $("bar").hidden = $("ask").hidden = true;
  delete document.body.dataset.signedIn;
  document.body.dataset.setup = "true"; // keep the sign-in page's single-screen rules off setup
  const page = await onboarding.render(context, status);
  if (turn !== state.turn) return; // a newer render has started
  $("view").replaceChildren(page);
  document.title = "Set up · Thryve";
}

function renderShell(current) {
  const order = ORDER[state.person.role], main = order.length > 5 ? 4 : order.length;
  $("shell").hidden = $("bar").hidden = false;
  document.body.dataset.signedIn = "true";
  $("title").textContent = VIEWS[current].title;
  $("nav").classList.remove("open");
  const more = el("button", { type: "button", id: "more", className: order.indexOf(current) >= main ? "here" : "", "aria-expanded": "false", "aria-controls": "nav",
    onclick: () => more.setAttribute("aria-expanded", String($("nav").classList.toggle("open"))) }, icon("more"), "More");
  $("nav").replaceChildren(...order.map((name, i) =>
    el("a", { href: `#${name}`, className: i >= main ? "extra" : "", "aria-current": name === current ? "page" : undefined, "aria-label": VIEWS[name].title },
      icon(VIEWS[name].icon), el("span", { className: "full" }, VIEWS[name].title), el("span", { className: "brief" }, VIEWS[name].short ?? VIEWS[name].title))),
    el("button", { type: "button", className: "extra leave", onclick: () => $("sign-out").click() }, icon("swap"), "Switch person"), more);
  $("who").replaceChildren(state.person.name, el("small", {}, sentence(state.person.role)));
  $("avatar").textContent = state.person.role[0].toUpperCase();
  const linked = state.person.athletes.length > 0;
  // Scenarios and simulated time are for the demo athlete only, not hand-made profiles.
  $("clock-line").hidden = !linked || !state.demo;
  $("sim").hidden = $("reset").hidden = !linked || !state.demo || !DEMO_BAR.includes(current);
  $("ask").hidden = state.person.role !== "athlete" || current === "copilot"; // no shortcut on the Copilot page itself
  $("scenarios").replaceChildren(...state.scenarios.map((s, i) => el("button", {
    type: "button", "data-focus": `scenario-${s.id}`, "aria-pressed": String(s.id === state.scenario), title: s.description,
    onclick: () => act(async () => { const r = await api(`/api/demo/scenarios/${s.id}`, "POST"); state.scenario = s.id; return r; },
      (r) => (r.plan ? `Plan updated. Readiness: ${r.plan.assessment.band_label}.` : "Scenario applied.")),
  }, el("b", {}, `${i + 1}. `), s.title)));
}

async function renderSignIn() {
  $("shell").hidden = $("bar").hidden = $("ask").hidden = true;
  delete document.body.dataset.signedIn;
  delete document.body.dataset.setup;
  const people = await api("/api/people").catch((error) => { if (error.status !== 404) showError(error.message); return null; });
  const erased = people && !people.some((p) => p.id === "person-athlete");
  if (people) people.sort((a, b) => Number(b.demo) - Number(a.demo)); // demo people first, then local profiles
  if (!people) return $("view").replaceChildren(el("section", { className: "empty" }, icon("lock"), el("h2", {}, "Sign-in is not set up"), el("p", {}, "Demo mode is off, and no identity provider is connected yet.")));
  const about = {
    athlete: ["bolt", "Plan, progress, Copilot and Passport"],
    guardian: ["shield", "Schedule, safety, consent and what is shared"],
    reviewer: ["review", "Knowledge approval and access log"],
  };
  const promise = (name, title, text) => el("li", {}, icon(name), el("span", {}, el("strong", {}, title), text));
  $("view").replaceChildren(el("div", { className: "sign-in" },
    el("div", { className: "pitch" },
      el("p", { className: "wordmark" }, "THRYVE"),
      el("p", { className: "eyebrow" }, "Adaptive athlete intelligence"),
      el("h1", {}, "Train smart today.", el("br"), el("span", {}, "Prove it over time.")),
      el("p", { className: "lede" }, "One safe plan every day from readiness, schedule and goals, and fair re-tests that show whether the work is paying off.")),
    el("section", { className: "picker" }, el("h2", {}, "Who is using Thryve?"), el("p", { className: "sub" }, "Set up your own profile, or explore with a demo profile."),
      el("button", { type: "button", className: "create-profile", "data-focus": "create-profile", onclick: () => { state.creating = true; draw({ moveFocus: true }); } },
        icon("user"), el("span", {}, "Create my profile", el("small", {}, "About 2 minutes: your details, goals, data and baseline")), icon("arrow")),
      erased ? el("p", { className: "note" }, `The demo athlete's data has been erased.${state.receipt ? ` Receipt: ${state.receipt}.` : ""}`) : null,
      el("p", { className: "or" }, el("span", {}, "or use a demo profile")),
      el("div", { className: "people" }, people.filter((p) => p.demo).map((p) => el("button", { type: "button", className: "person", onclick: () => signIn(p.id, true) },
        icon((about[p.role] ?? ["user"])[0]), el("span", {}, p.name, el("small", {}, (about[p.role] ?? ["", sentence(p.role)])[1])), icon("arrow")))),
      returning(people.filter((p) => !p.demo)),
      el("p", { className: "small" }, "Simulated data. No password needed."),
      erased ? el("button", { type: "button", onclick: () => $("reset").click() }, "Restore the demo athlete") : null),
    el("ul", { className: "promises" },
      promise("shield", "Safe by design", "One shared load limit for every coach."),
      promise("trend", "Fair progress", "Re-tests count only when conditions match."),
      promise("lock", "Family in control", "Consent per purpose, with an access log.")),
    el("p", { className: "credit" }, "Photos: Mirko Meister, insung yoon / Unsplash")));
  document.title = "Sign in · Thryve";
}

/** After a reload the session only knows who is signed in. The people list says if they're a demo person. */
async function markDemo() {
  if (!state.person) return;
  const people = await api("/api/people").catch(() => []);
  state.demo = people.find((p) => p.id === state.person.id)?.demo ?? true;
}

/** Local profiles in one compact row so sign-in still fits on one screen. */
function returning(made) {
  if (!made.length) return null;
  const pick = el("select", { "aria-label": "Profile made here" }, made.map((p) => el("option", { value: p.id }, `${p.name}${p.role === "guardian" ? " (guardian)" : ""}`)));
  return el("div", { className: "returning" }, el("span", {}, "Made here"), pick,
    el("button", { type: "button", className: "secondary", "data-focus": "sign-in-made", onclick: () => signIn(pick.value, false) }, "Sign in"));
}

/** Clear what the last person saw before someone else signs in on this device. */
function resetSession() {
  state.person = null;
  state.onboarded = false;
  state.scenario = null;
  state.dirty = false;
  lastClock = null;
  forgetTabs();
  copilot.forget(); // don't show earlier questions or notices to the next person
  document.querySelector("dialog[open]")?.close();
  $("announce").dataset.show = "false";
  $("announce").textContent = "";
}

async function signIn(id, demo = true) {
  try {
    resetSession();
    state.person = await api("/api/session", "POST", { person_id: id });
    state.demo = demo;
    if (location.hash) history.replaceState(null, "", "#");
    await render({ moveFocus: true });
  } catch (error) { showError(error.message); }
}

$("reset").onclick = async () => {
  try {
    await api("/api/demo/reset", "POST");
    showPlay(false);
    resetSession(); // reset restarts athlete setup
    state.receipt = null;
    state.person = await api("/api/session").catch(() => null);
    await markDemo();
    announce("The demo was reset.");
    await render();
  } catch (error) { showError(error.message); }
};
$("later").onclick = () => act(() => api("/api/demo/clock", "POST", { hours: 6 }),
  (r) => (r.plan_changed ? "Six hours later. The plan was updated." : "Six hours later. The plan still stands."));

// Play: the server's scheduler advances time. We only watch and redraw when the plan or hour changes.
let watching;
function showPlay(on) {
  $("play").setAttribute("aria-pressed", String(on));
  $("play").replaceChildren(icon(on ? "pause" : "play"), on ? "Pause" : "Play");
  clearInterval(watching);
  if (on) watching = setInterval(watch, 2000);
}
let lastClock = null;
async function watch() {
  const status = await api("/api/demo/play").catch(() => ({ playing: false }));
  // Don't redraw while the person is busy: typing, dragging a slider, in a dialog, or waiting on a request.
  const busy = document.activeElement?.matches("input, textarea, select") || state.dirty || document.body.dataset.busy || document.querySelector("dialog[open]");
  if (status.clock && status.clock !== lastClock) {
    lastClock = status.clock;
    context.setClock(status.clock);
    if (!busy) {
      const key = document.activeElement?.dataset?.focus;
      await draw({ keepError: true });
      if (key) document.querySelector(`[data-focus="${CSS.escape(key)}"]`)?.focus({ preventScroll: true });
    }
  }
  if (!status.playing) showPlay(false);
}
// Unsaved input blocks the Play redraw until something else redraws the page.
$("view").addEventListener("input", (event) => { if (event.target.closest("form")) state.dirty = true; });
$("play").onclick = async () => {
  const on = $("play").getAttribute("aria-pressed") !== "true";
  try {
    await api("/api/demo/play", "POST", { on });
    showPlay(on);
    announce(on ? "Time is running. One hour passes every two seconds." : "Time is paused.");
  } catch (error) { showError(error.message); }
};
$("sign-out").onclick = async () => {
  // Simulated time is shared server-wide, so stop it when whoever started it leaves.
  if ($("play").getAttribute("aria-pressed") === "true") await api("/api/demo/play", "POST", { on: false }).catch(() => null);
  showPlay(false);
  await api("/api/session", "DELETE").catch(() => null);
  resetSession();
  draw();
};
$("sign-out").append(icon("swap"));

/** Copilot opens on top of any page so the athlete can ask without leaving it. */
async function openCopilot() {
  if (document.querySelector("dialog.copilot-panel")) return;
  const dialog = el("dialog", { className: "copilot-panel", "aria-label": "Copilot" });
  const close = () => dialog.close();
  // However the panel closes (button, Escape, link), remove it and its listeners.
  dialog.addEventListener("close", () => { dialog.remove(); removeEventListener("hashchange", close); });
  addEventListener("hashchange", close);
  document.body.append(dialog);
  dialog.showModal();
  const head = el("header", {}, el("h2", {}, icon("chat"), "Copilot"), el("button", { type: "button", className: "ghost close", "aria-label": "Close Copilot", onclick: close }, "×"));
  const error = el("p", { className: "dialog-error", role: "alert", "data-error": "", hidden: true });
  dialog.replaceChildren(head, small("Loading…"));
  try {
    dialog.replaceChildren(head, error, await copilot.render(context));
    copilot.after?.(context);
    $("question")?.focus();
  } catch (error) { dialog.replaceChildren(head, el("p", {}, error.message)); }
}
const ask = el("button", { type: "button", id: "ask", className: "ask-fab", hidden: true, onclick: openCopilot }, icon("chat"), el("span", {}, "Ask Copilot"));
document.body.append(ask);
$("reset").prepend(icon("reset"));
$("skip").onclick = (event) => { event.preventDefault(); $("main").focus(); };
addEventListener("hashchange", () => draw({ moveFocus: true }));

state.scenarios = await api("/api/demo/scenarios").catch(() => []);
state.person = await api("/api/session").catch(() => null);
await markDemo();
// Play runs server-side, so sync the button with the server after a reload.
showPlay(Boolean((await api("/api/demo/play").catch(() => null))?.playing));
draw();
