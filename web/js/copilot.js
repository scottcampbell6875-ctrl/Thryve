// Copilot chat with structured answers. Questions stay in this tab and are never stored.
import { $, api, button, el, href, list, small, uid } from "./lib.js";
import { icon } from "./ui.js";
import { send } from "./shared.js";

const EXAMPLES = ["Why did my plan change?", "Did my jump get worse?", "What should I do next?", "How much sleep do I need?", "My knee hurts", "Will I make D1?"];
let log = [];
export const forget = () => { log = []; };

export async function render(ctx) {
  const ai = await api(`${ctx.base}/ai`);
  const input = el("input", { id: "question", name: "question", maxLength: 500, required: true, autocomplete: "off", placeholder: "Ask about your plan, progress, food or recovery", "data-focus": "question" });
  const form = el("form", { className: "composer" }, el("label", { htmlFor: "question", className: "visually-hidden" }, "Your question"), input, el("button", { type: "submit", "aria-label": "Ask" }, icon("send")));
  form.onsubmit = (event) => { event.preventDefault(); if (input.value.trim()) question(input.value.trim(), ctx); };
  return el("div", { className: "copilot" },
    el("div", { id: "answers", "aria-live": "polite" }, log.length ? log.map((entry) => answer(entry, ctx)) : welcome()),
    el("div", { className: "dock" },
      el("div", { className: "suggestions", role: "group", "aria-label": "Example questions" }, EXAMPLES.map((q) => button(q, () => question(q, ctx), { quiet: true }))),
      form,
      status(ai),
      el("p", { className: "small" }, "Copilot can't see an emergency and does not contact anyone. If you are hurt or feel unsafe, tell an adult you trust. Call 911 in an emergency. In the US you can call or text 988 at any time.")));
}

const welcome = () => el("div", { className: "welcome" }, icon("chat"), el("h2", {}, "What do you want to know?"), el("p", {}, "Every answer comes from your own record and approved knowledge, with its sources."));

/** Disclosure: whether a language model is involved and what it can see. */
function status({ connected, understanding, wording }) {
  const [on, text] = !connected ? [false, "Claude is not connected. Written rules find the topic, so plain wording works best."]
    : understanding ? [true, "Claude helps understand your wording. The answer still comes from your record and approved knowledge."]
    : [false, `Claude doesn't read your questions${wording ? ". It only rewords finished answers" : ""}. You can change this in `];
  return el("p", { className: "ai-state", "data-on": String(on) }, el("span", {}, text, connected && !understanding ? el("a", { href: "#family" }, "Family and privacy") : null));
}

export function after() { if (log.length) $("answers").lastElementChild.scrollIntoView({ block: "nearest" }); }

let asking = false; // one question at a time, so Enter plus a suggestion click can't send two
async function question(text, ctx) {
  if (asking) return;
  asking = true;
  ctx.showError("");
  const form = document.querySelector(".composer");
  form?.setAttribute("aria-busy", "true");
  try {
    const reply = await api(`${ctx.base}/copilot`, "POST", { question: text });
    log = [...log, { text, reply }].slice(-10);
    $("answers")?.replaceChildren(...log.map((entry) => answer(entry, ctx)));
    const input = $("question");
    if (input) { input.value = ""; input.focus({ preventScroll: true }); }
    $("answers")?.lastElementChild.scrollIntoView({ block: "start", behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth" });
  } catch (error) { ctx.showError(error.message); } finally { asking = false; form?.removeAttribute("aria-busy"); }
}

function answer({ text, reply: r }, ctx) {
  const stopped = r.status === "escalated";
  const part = (title, items) => items.length ? el("div", { className: "part" }, el("h3", {}, title), list(items)) : null;
  return el("div", { className: "turn" }, el("p", { className: "asked" }, text),
    el("article", { className: "answer", "data-status": r.status }, el("p", { className: "kicker" }, icon(stopped ? "alert" : "chat"), r.coach), el("h2", {}, r.headline),
      part("From your record", r.facts), part("What the rules conclude", r.inferences), part(stopped ? "Do this" : "Consider", r.suggestions),
      r.topic === "pain" ? button("Record pain in my check-in", () => pain(ctx), { focus: "pain" }) : null,
      r.sources.length || r.link ? el("div", { className: "sources" }, r.sources.map((s) => el("span", {}, icon(s.kind === "record" ? "card" : "review"), s.version ? `${s.title} (${s.version})` : s.title)),
        href(r.link) ? el("a", { className: "more", href: href(r.link) }, "Open the details", icon("arrow")) : null) : null,
      r.understood_by === "claude" ? small("Claude worked out what you meant. If this isn't it, try other words.") : null,
      r.wording === "claude" ? small("Opening line worded by Claude, then checked against the answer.") : null));
}

/** Records pain as a check-in. `send` reports the result and any plan change. */
async function pain(ctx) {
  let as_of;
  try { ({ as_of } = await api(`${ctx.base}/profile`)); } catch (error) { ctx.showError(error.message); return; }
  await send(ctx, [{ event_id: uid("pain"), source: "daily_checkin", observed_at: as_of, payload: { pain: "reported" } }]);
}
