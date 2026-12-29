// Small charts made of plain HTML. Every value can be read without a mouse as well.
import { h } from "./ui.js";

const tip = h("div", { id: "tip", hidden: true });
document.body.append(tip);
/** Show a value while a mark is pointed at or focused. */
function explain(el, value, text) {
  const show = () => {
    tip.replaceChildren(h("b", {}, value), h("span", {}, text));
    tip.hidden = false;
    const mark = el.getBoundingClientRect();
    const left = mark.left + mark.width / 2 - tip.offsetWidth / 2;
    Object.assign(tip.style, { left: `${Math.max(8, Math.min(innerWidth - tip.offsetWidth - 8, left))}px`, top: `${Math.max(8, mark.top - tip.offsetHeight - 8)}px` });
  };
  const hide = () => { tip.hidden = true; };
  el.addEventListener("pointerenter", show);
  el.addEventListener("focus", show);
  el.addEventListener("pointerleave", hide);
  el.addEventListener("blur", hide);
  el.setAttribute("aria-label", `${text}: ${value}`);
  return el;
}

/** A round number at or above the largest value, so the scale has clean steps. */
const roof = (n) => {
  const ten = 10 ** Math.floor(Math.log10(Math.max(4, n)));
  return [1, 2, 4, 6, 8, 10].map((x) => x * ten).find((x) => x >= Math.max(4, n));
};

/** One column for each day. */
export function perDay(days, unit) {
  const all = Object.entries(days);
  const top = roof(Math.max(...all.map(([, n]) => n)));
  const name = (day, options) => new Date(`${day}T12:00:00Z`).toLocaleDateString(undefined, { timeZone: "UTC", ...options });
  const every = Math.ceil(all.length / 7);
  return h("div", {},
    h("div", { class: "columns" }, [top / 2, top].map((n) => h("div", { class: "rule", style: { bottom: `${(n / top) * 100}%` } }, h("span", {}, n.toLocaleString()))),
      all.map(([day, n], i) => explain(h("button", { type: "button" }, h("i", { style: { height: `${(n / top) * 100}%` } }),
        (all.length - 1 - i) % every === 0 && h("span", {}, name(day, all.length <= 7 ? { weekday: "short" } : { day: "numeric", month: "short" }))),
      `${n.toLocaleString()} ${unit}`, name(day, { weekday: "long", day: "numeric", month: "long" })))),
    h("details", {}, h("summary", { class: "muted" }, "Show as a table"), h("div", { class: "scroll" }, h("table", {},
      h("tbody", {}, all.filter(([, n]) => n).map(([day, n]) => h("tr", {}, h("td", {}, name(day, { day: "numeric", month: "long" })), h("td", {}, n.toLocaleString()))))))));
}

/** Bars side by side, each with its number at the end. */
export function bars(items) {
  const top = Math.max(1, ...items.map(([, n]) => n));
  return h("div", { class: "rows" }, items.map(([name, n]) => [h("span", {}, name),
    h("span", { class: "bar", style: { width: `${(n / top) * 100}%` } }), h("b", {}, n.toLocaleString())]));
}

/** One whole split into parts. Each part keeps its colour, even when another part is missing. */
export function parts(items) {
  const total = items.reduce((sum, [, n]) => sum + n, 0);
  const shown = items.map(([name, n], i) => [name, n, `var(--s${i + 1})`]).filter(([, n]) => n);
  const share = (n) => `${Math.round((n / total) * 100)}%`;
  return h("div", { class: "stack" }, h("div", { class: "parts" }, shown.map(([name, n, tone]) =>
    explain(h("button", { type: "button", style: { flex: `${n} 1 0`, "--tone": tone } }, n / total > 0.12 && share(n)), `${n.toLocaleString()} (${share(n)})`, name))),
  h("ul", { class: "keys" }, shown.map(([name, n, tone]) => h("li", {}, h("i", { style: { "--tone": tone } }), name, n / total <= 0.12 && h("small", {}, share(n))))));
}
