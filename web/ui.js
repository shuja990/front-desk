// Small helpers shared by every page.

/** Build an element: h("p", {class: "muted"}, "Hello"). Text is always added as text, never as
 *  HTML, so nothing a customer types can run as code on the owner's screen. */
export function h(tag, props = {}, ...children) {
  const el = document.createElement(tag);
  for (const [name, value] of Object.entries(props ?? {})) {
    if (value === undefined || value === null || value === false) continue;
    if (name.startsWith("on")) el.addEventListener(name.slice(2), value);
    else if (name === "class") el.className = value;
    else if (name === "style") {
      for (const [key, v] of Object.entries(value)) key.startsWith("--") ? el.style.setProperty(key, v) : el.style[key] = v;
    }
    else if (name in el && typeof value !== "string") el[name] = value;
    else if (name === "value") el.value = value;
    else el.setAttribute(name, value === true ? "" : value);
  }
  el.append(...children.flat(Infinity).filter((c) => c !== null && c !== undefined && c !== false));
  return el;
}

/** An icon from icons.svg. It is decoration, so screen readers skip it. */
export function icon(name, size) {
  const make = (tag) => document.createElementNS("http://www.w3.org/2000/svg", tag);
  const svg = make("svg");
  const use = make("use");
  svg.setAttribute("class", "icon");
  svg.setAttribute("aria-hidden", "true");
  if (size) Object.assign(svg.style, { width: `${size}px`, height: `${size}px` });
  use.setAttribute("href", `/static/icons.svg#${name}`);
  svg.append(use);
  return svg;
}

export const badge = (name, tone = "") => h("span", { class: `badge ${tone}` }, icon(name, 22));

/** A round picture with someone's initials. The same name always gets the same colour. */
export function face(name, size = "") {
  const words = (name || "").trim().split(/\s+/).filter((w) => /^\p{L}/u.test(w));
  const letters = words.length ? [...words[0]][0] + (words.length > 1 ? [...words.at(-1)][0] : "") : "";
  const tone = [...(name || "")].reduce((sum, c) => sum + c.codePointAt(0), 0) % 5;
  return h("span", { class: `face t${tone} ${size}`, "aria-hidden": "true" }, letters.toUpperCase() || icon("user"));
}

/** What to show when there is nothing yet: a picture, why, and what to do next. */
export const nothing = (picture, title, text, ...actions) =>
  h("div", { class: "card empty" }, badge(picture), h("h2", {}, title), h("p", {}, text), actions);

/** Buttons where exactly one is chosen. */
export function tabs(label, options, value, onpick) {
  const box = h("div", { class: "tabs", role: "group", "aria-label": label });
  box.append(...options.map(([id, text]) => h("button", {
    type: "button", "aria-pressed": String(id === value),
    onclick: (event) => {
      for (const b of box.children) b.setAttribute("aria-pressed", String(b === event.currentTarget));
      onpick(id);
    },
  }, text)));
  return box;
}

export async function api(method, path, body) {
  const options = { method, headers: {} };
  if (body instanceof FormData) options.body = body;
  else if (body !== undefined) {
    options.headers["Content-Type"] = "application/json";
    options.body = JSON.stringify(body);
  }
  let reply;
  try {
    reply = await fetch(path, options);
  } catch {
    throw new Error("No connection. Check your internet and try again.");
  }
  const data = await reply.json().catch(() => null);
  if (!reply.ok) {
    const detail = data?.detail;
    const text = Array.isArray(detail)
      ? detail.map((d) => `${d.loc?.at(-1) ?? "Something"}: ${d.msg.replace("Value error, ", "")}`).join(". ")
      : detail;
    throw Object.assign(new Error(text || "Something went wrong. Try again."), { status: reply.status });
  }
  return data;
}

let timer;
export function toast(text) {
  const el = document.getElementById("toast");
  el.textContent = text;
  if (el.showPopover) {   // puts it above any open dialog
    el.popover = "manual";
    if (el.matches(":popover-open")) el.hidePopover();
    el.showPopover();
  }
  el.classList.add("show");
  clearTimeout(timer);
  timer = setTimeout(() => el.classList.remove("show"), 3500);
}

/** Run something from a button: blocks double clicks and shows any problem. */
export async function busy(button, work) {
  if (button) button.disabled = true;
  try {
    return await work();
  } catch (error) {
    toast(error.message);
  } finally {
    if (button) button.disabled = false;
  }
}

/** A form that shows its own error message. */
export function form(props, fields, buttonText, onsave) {
  const error = h("p", { class: "error", role: "alert", hidden: true });
  const button = h("button", { class: "main" }, buttonText);
  return h("form", {
    class: "stack", ...props,
    onsubmit: async (event) => {
      event.preventDefault();
      error.hidden = true;
      button.disabled = true;
      try {
        await onsave(Object.fromEntries(new FormData(event.target)), event.target);
      } catch (problem) {
        error.textContent = problem.message;
        error.hidden = false;
      } finally {
        button.disabled = false;
      }
    },
  }, fields, error, h("div", { class: "row" }, button));
}

export const field = (label, props = {}, hint) =>
  h("label", {}, label, h(props.rows ? "textarea" : "input", props), hint && h("small", {}, hint));

export const choose = (label, name, options, value, props = {}) =>
  h("label", {}, label, h("select", { name, ...props }, options.map(([id, text]) =>
    h("option", { value: id, selected: id === value }, text))));

export function dialog(title, ...content) {
  const box = h("dialog", { onclose: () => box.remove() },
    h("div", { class: "stack" },
      h("div", { class: "row between nowrap" }, h("h2", {}, title),
        h("button", { class: "plain square", type: "button", "aria-label": "Close", onclick: () => box.close() }, icon("x"))),
      content));
  document.body.append(box);
  box.showModal();
  return box;
}

/** Ask before doing something that cannot be undone. */
export const confirmThen = (title, text, action, work) => {
  const box = dialog(title, h("p", {}, text), h("div", { class: "row" }, h("button", {
    class: "main",
    onclick: (event) => busy(event.currentTarget, async () => { await work(); box.close(); }),
  }, action)));
};

export const copy = (text) => navigator.clipboard.writeText(text)
  .then(() => toast("Copied"), () => toast("Could not copy. Select the text instead."));

export function ago(seconds) {
  const gap = Math.max(0, Date.now() / 1000 - seconds);
  if (gap < 60) return "now";
  if (gap < 3600) return `${Math.floor(gap / 60)} min ago`;
  if (gap < 86400) return `${Math.floor(gap / 3600)} h ago`;
  return new Date(seconds * 1000).toLocaleDateString(undefined, { day: "numeric", month: "short" });
}
