// Shared helpers. Text is always set via textContent so server data never becomes markup.
export const $ = (id) => document.getElementById(id);

export function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props)) {
    if (value === undefined || value === null) continue;
    if (key === "vars") for (const [name, v] of Object.entries(value)) node.style.setProperty(name, v);
    else if (key in node) node[key] = value;
    else node.setAttribute(key, value);
  }
  node.append(...children.flat(Infinity).filter((c) => c !== null && c !== undefined && c !== false));
  return node;
}

export function svg(tag, attrs = {}, ...children) {
  const node = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [key, value] of Object.entries(attrs)) node.setAttribute(key, value);
  node.append(...children.flat().filter((c) => c !== null && c !== undefined));
  return node;
}

export const list = (items, cls = "reasons") => el("ul", { className: cls }, items.map((t) => el("li", {}, t)));
export const small = (...text) => el("p", { className: "small" }, ...text);
export const plain = (text) => String(text).replaceAll("_", " ");
export const sentence = (text) => { const t = plain(text ?? ""); return t ? t[0].toUpperCase() + t.slice(1) : ""; };

/** Label lookup with a readable fallback for values this page doesn't know yet. */
export const lookup = (map, key, fallback = [sentence(key), ""]) => map[key] ?? fallback;

/** Only in-app links (`#page`) are allowed; anything else from the server is dropped. */
export const href = (link) => (typeof link === "string" && /^#[a-z-]*$/.test(link) ? link : null);

export const uid = (prefix) => `${prefix}-${crypto.randomUUID()}`;

/** Disables the control while `work` runs so a double click can't send twice. */
export async function busy(control, work) {
  if (control?.disabled) return undefined;
  if (control) { control.disabled = true; control.setAttribute("aria-busy", "true"); }
  try { return await work(); } finally { if (control) { control.disabled = false; control.removeAttribute("aria-busy"); } }
}

export function section(title, ...children) {
  const id = `s-${title.toLowerCase().replace(/[^a-z]+/g, "-")}`;
  return el("section", { "aria-labelledby": id }, el("h2", { id }, title), ...children);
}

export function button(label, onclick, { quiet = false, focus, ...rest } = {}) {
  return el("button", { type: "button", className: quiet ? "secondary" : "", onclick, "data-focus": focus ?? label, ...rest }, label);
}

export class ApiError extends Error {
  constructor(status, message) { super(message); this.status = status; }
}

export async function api(path, method = "GET", body) {
  let response;
  try {
    response = await fetch(path, {
      method, headers: body ? { "Content-Type": "application/json" } : {}, body: body && JSON.stringify(body),
    });
  } catch {
    throw new ApiError(0, "The server did not answer. Check that it is running, then try again.");
  }
  if (response.status === 204) return null;
  const data = await response.json().catch(() => null);
  if (!response.ok) {
    // Validation errors: name the field and the reason.
    const fields = Array.isArray(data?.detail) ? data.detail.map((d) => `${sentence(String(d.loc?.at(-1) || "field"))}: ${String(d.msg).replace(/^Value error, /, "")}`) : [];
    const detail = typeof data?.detail === "string" ? data.detail : fields.length ? fields.join(". ") : `The server answered ${response.status}.`;
    throw new ApiError(response.status, detail);
  }
  return data;
}

// Times use the athlete's offset, not the viewer's.
export function time(iso) {
  const [h, m] = iso.slice(11, 16).split(":").map(Number);
  return `${h % 12 || 12}:${String(m).padStart(2, "0")} ${h < 12 ? "AM" : "PM"}`;
}
export const day = (iso, options = { weekday: "short", month: "short", day: "numeric" }) =>
  new Date(iso.slice(0, 10) + "T12:00:00Z").toLocaleDateString("en-US", { ...options, timeZone: "UTC" });
export const shortDay = (iso) => day(iso, { month: "short", day: "numeric" });
/** "Mar 4, 7:30 PM" in the athlete's time. */
export const when = (iso) => (iso ? `${shortDay(iso)}, ${time(iso)}` : "–");

export function withUnit(value, unit = "") {
  if (value === null || value === undefined) return "–";
  const text = Array.isArray(value) ? value.join(", ") : plain(value);
  return unit.startsWith("/") || unit === "%" ? text + unit : unit ? `${text} ${unit}` : text;
}
export const signed = (value) => (value > 0 ? "+" : "") + String(value).replace("-", "−");
