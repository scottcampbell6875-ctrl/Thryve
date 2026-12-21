// Guided session: one exercise at a time with instructions, allowed changes, difficulty and discomfort
// reports, post-session feedback, then the reassessed plan.
import { api, button, el, small } from "./lib.js";
import { chip, icon, slider } from "./ui.js";

// The only allowed changes to a step. Each is recorded with a reason.
const SKIP_REASONS = [["too_tired", "Too tired"], ["no_time", "Not enough time"], ["no_equipment", "Equipment missing"]];
const DID = { done: ["Done", "ready", "check"], easier: ["Easier version", "modified", "trend"], skipped: ["Skipped", "", "clock"] };
const REASON = { too_hard: "too hard", too_tired: "too tired", no_time: "no time", no_equipment: "no equipment" };

export async function openSession(ctx, actionId) {
  const dialog = el("dialog", { className: "session", "aria-labelledby": "session-title" });
  const close = () => { dialog.close(); dialog.remove(); };
  dialog.addEventListener("cancel", (e) => { e.preventDefault(); close(); });
  document.body.append(dialog);
  dialog.showModal();
  dialog.replaceChildren(small("Loading the session…"));
  let view;
  try {
    view = await api(`${ctx.base}/sessions/${encodeURIComponent(actionId)}`);
  } catch (error) {
    dialog.replaceChildren(el("p", {}, error.message), button("Close", close, { quiet: true }));
    return;
  }
  const ids = () => ({ action_id: view.action_id, plan_version: view.plan_version });
  const marked = () => view.steps.filter((s) => view.progress[s.name]).length;
  const firstOpen = () => Math.max(0, view.steps.findIndex((s) => !view.progress[s.name]));
  let at = firstOpen();

  const head = () => el("header", {},
    el("div", {}, el("p", { className: "kicker" }, view.coach_name), el("h2", { id: "session-title" }, view.title),
      el("p", { className: "small" }, `${view.minutes} min · effort up to ${view.planned_rpe}/10 · ${view.steps.length} exercise${view.steps.length > 1 ? "s" : ""}`)),
    el("button", { type: "button", className: "ghost close", "aria-label": "Close. Your progress is saved.", onclick: close }, "×"));
  // Errors show inside the dialog (ctx.showError targets it) so the athlete keeps their place.
  const show = (...body) => {
    dialog.replaceChildren(head(), el("p", { className: "dialog-error", role: "alert", "data-error": "", hidden: true }), el("div", { className: "body" }, ...body));
    dialog.querySelector("[data-focus]")?.focus();
  };
  // One request at a time so a double click on Done can't mark two exercises.
  let sending = false;
  const once = async (work) => {
    if (sending) return;
    sending = true;
    dialog.setAttribute("aria-busy", "true");
    try { await work(); } catch (error) { ctx.showError(error.message); } finally { sending = false; dialog.removeAttribute("aria-busy"); }
  };
  const hurtButton = () => button("Something hurts", hurt, { className: "danger", focus: "session-hurt" });

  const mark = (step, choice, reason = null) => once(async () => {
    view = await api(`${ctx.base}/sessions/step`, "POST", { ...ids(), step: step.name, choice, reason });
    const next = view.steps.findIndex((s, i) => i > at && !view.progress[s.name]);
    if (next >= 0) { at = next; exercise(); } else if (marked() === view.steps.length) feedback(); else { at = firstOpen(); exercise(); }
  });

  // Before: session overview.
  function overview() {
    const done = view.status === "done";
    show(done ? el("p", {}, chip("Already done today", "ready", "check")) : small("Read through the exercises, then start when you are warmed up. You do them one at a time."),
      el("ol", { className: "steps" }, view.steps.map((s, i) => el("li", {}, el("span", { className: "num" }, i + 1),
        el("div", {}, el("h3", {}, s.name), el("p", { className: "dose" }, s.dose),
          el("details", {}, el("summary", {}, "How to do it"), el("p", {}, s.how),
            s.easier ? el("p", { className: "small" }, el("b", {}, "Approved easier version: "), `${s.easier.name}, ${s.easier.dose}`) : null))))),
      el("div", { className: "buttons" }, done ? button("Close", close, { quiet: true }) : [
        button("Start session", () => once(async () => { view = await api(`${ctx.base}/sessions/start`, "POST", ids()); at = 0; exercise(); }), { focus: "session-start" }),
        button("Not now", close, { quiet: true })]));
  }

  // During: one exercise with its instructions and allowed controls.
  function exercise() {
    const s = view.steps[at], did = view.progress[s.name];
    const track = el("ol", { className: "step-track", "aria-label": "Exercises" }, view.steps.map((x, i) => {
      const p = view.progress[x.name];
      return el("li", {}, el("button", { type: "button", className: "ghost", "data-state": i === at ? "now" : p ? p.choice : "open",
        "aria-current": i === at ? "step" : undefined, "aria-label": `${i + 1}. ${x.name}${p ? `, ${(DID[p.choice]?.[0] ?? p.choice).toLowerCase()}` : ""}`,
        onclick: () => { at = i; exercise(); } }, p && i !== at ? icon(p.choice === "skipped" ? "clock" : "check") : i + 1));
    }));
    const skipping = el("div", { className: "skip-reasons", hidden: true }, el("p", { className: "small" }, "Why are you skipping it?"),
      el("div", { className: "buttons" }, SKIP_REASONS.map(([r, text]) => button(text, () => mark(s, "skipped", r), { quiet: true, focus: `skip-${r}` }))));
    show(el("div", { className: "session-progress" }, view.steps.length > 1 ? track : null,
        el("p", { className: "small" }, `Exercise ${at + 1} of ${view.steps.length} · ${marked()} marked`)),
      el("article", { className: "exercise" },
        el("h3", {}, s.name), el("p", { className: "dose" }, s.dose),
        el("div", { className: "how" }, el("p", { className: "kicker" }, "How to do it"), el("p", {}, s.how)),
        s.easier ? el("div", { className: "easier" }, el("p", { className: "kicker" }, "Approved easier version"), el("p", {}, `${s.easier.name}, ${s.easier.dose}`)) : null,
        did ? el("p", {}, chip(`${DID[did.choice]?.[0] ?? did.choice}${did.reason ? ` · ${REASON[did.reason] ?? did.reason}` : ""}`, DID[did.choice]?.[1] ?? "", DID[did.choice]?.[2]), " You can change it.") : null),
      el("div", { className: "buttons exercise-actions" },
        button("Done", () => mark(s, "done"), { focus: "step-done" }),
        s.easier ? button("Too hard: use the easier version", () => mark(s, "easier", "too_hard"), { quiet: true, focus: "step-hard" })
          : button("Too hard: skip it", () => mark(s, "skipped", "too_hard"), { quiet: true, focus: "step-hard" }),
        button("Skip", () => { skipping.hidden = false; skipping.querySelector("button")?.focus(); }, { quiet: true, focus: "step-skip" })),
      skipping,
      small("These are the only changes allowed. Too hard is passed on to your coaches, so the next plan takes it into account."),
      el("div", { className: "buttons session-foot" },
        marked() ? button(marked() === view.steps.length ? "Finish session" : "Finish early", feedback, { quiet: true, focus: "session-finish" }) : null,
        hurtButton()));
  }

  // After the last exercise: feedback.
  function feedback() {
    const open = view.steps.length - marked();
    const form = el("form", {},
      el("ul", { className: "step-summary" }, view.steps.map((s) => {
        const p = view.progress[s.name], [text, tone, name] = DID[p?.choice] ?? DID.skipped;
        return el("li", {}, el("span", {}, s.name), chip(p ? `${text}${p.reason ? ` · ${REASON[p.reason] ?? p.reason}` : ""}` : "Not marked: counts as skipped", tone, name));
      })),
      open ? el("p", { className: "note" }, icon("alert"), `${open} exercise${open > 1 ? "s were" : " was"} not marked and will count as skipped. Only work you did counts.`) : null,
      el("h3", {}, "How did it go?"),
      slider("How hard was it overall?", "rpe", { min: 1, max: 10, value: view.planned_rpe || 5, unit: "/10", start: view.planned_rpe || 5 }),
      el("fieldset", { className: "feeling" }, el("legend", {}, "Compared with the plan"),
        [["easy", "Easier than planned"], ["right", "About right"], ["hard", "Harder than planned"]].map(([value, text]) =>
          el("label", {}, el("input", { type: "radio", name: "feeling", value, checked: value === "right" }), el("span", {}, text)))),
      el("label", {}, "Anything your coach should know? (optional)", el("textarea", { name: "note", rows: 2, maxLength: 300 })),
      small("Saving makes your plan again from what you really did."),
      el("div", { className: "buttons" }, el("button", { type: "submit", "data-focus": "session-save" }, "Save and reassess my plan"),
        open ? button("Back to the exercises", () => { at = firstOpen(); exercise(); }, { quiet: true }) : null));
    form.onsubmit = async (event) => {
      event.preventDefault();
      const f = form.elements;
      let result;
      await ctx.act(async () => {
        result = await api(`${ctx.base}/sessions/finish`, "POST", { ...ids(), rpe: Number(f.rpe.value), feeling: f.feeling.value, note: f.note.value });
      }, "Session saved. Your plan was reassessed.");
      if (result) reassessed(result, "Session saved");
    };
    show(form);
    form.querySelector("[data-focus=session-save]")?.focus();
  }

  function hurt() {
    const note = el("textarea", { rows: 2, maxLength: 300, placeholder: "Where does it hurt? (optional)" });
    show(el("h3", {}, icon("alert"), "Stop and report discomfort"),
      el("p", {}, "Stop now. Training comes off your plan until the pain has gone. Tell an athletic trainer or a parent as well."),
      note,
      el("div", { className: "buttons" },
        button("Stop the session", async () => {
          let result;
          await ctx.act(async () => { result = await api(`${ctx.base}/sessions/discomfort`, "POST", { ...ids(), note: note.value }); },
            "Session stopped. Training is off your plan for now.");
          if (result) reassessed(result, "Session stopped");
        }, { className: "danger", focus: "hurt-confirm" }),
        button("Back to the session", () => (view.status === "in_progress" ? exercise() : overview()), { quiet: true })));
  }

  // Reassessed plan: what changed and why.
  function reassessed(r, title) {
    const same = r.readiness_before === r.readiness_after;
    show(el("div", { className: "reassessed" },
        el("p", { className: "kicker" }, icon("check"), title),
        el("h3", {}, "Your plan was reassessed"),
        el("dl", { className: "profile-facts" },
          el("div", {}, el("dt", {}, "Readiness"), el("dd", {}, same ? r.readiness_after : `${r.readiness_before} → ${r.readiness_after}`)),
          el("div", {}, el("dt", {}, "Plan version"), el("dd", {}, `${r.before_version} → ${r.after_version}`)),
          title === "Session saved" ? el("div", {}, el("dt", {}, "Exercises"), el("dd", {}, `${r.completed} done, ${r.eased} easier, ${r.skipped} skipped`)) : null,
          title === "Session saved" ? el("div", {}, el("dt", {}, "Training load counted"), el("dd", {}, `${r.load}`)) : null),
        el("p", {}, r.summary),
        r.changes.length ? el("div", {}, el("p", { className: "kicker" }, "What changed"),
          el("ul", { className: "reasons" }, r.changes.slice(0, 6).map((c) => el("li", {}, c))),
          r.changes.length > 6 ? small(`And ${r.changes.length - 6} more in the daily plan.`) : null)
          : small("Nothing else in today's plan had to change.")),
      el("div", { className: "buttons" },
        button("See my updated plan", () => { close(); if (location.hash !== "#engine") location.hash = "engine"; }, { focus: "see-plan" }),
        button("Close", close, { quiet: true })));
  }

  view.status === "in_progress" ? exercise() : overview();
}
