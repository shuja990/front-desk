// The owner's dashboard: decides which page to show.
import { api, busy, face, h, icon, toast } from "./ui.js";
import { activity, customers, plan } from "./pages-activity.js";
import { chats, today } from "./pages-daily.js";
import { business, connections, data, skills } from "./pages-setup.js";
import { share } from "./pages-share.js";

// Each page: address, name, icon, what draws it. On a phone, the ones marked "extra" sit behind More.
const GROUPS = [
  ["Every day", [["today", "Today", "calendar-days", today], ["chats", "Chats", "messages-square", chats],
    ["customers", "Customers", "users", customers]]],
  ["Teach your AI", [["business", "My business", "store", business, "extra"], ["skills", "Skills", "graduation-cap", skills, "extra"],
    ["data", "Data", "database", data, "extra"]]],
  ["Open the doors", [["share", "Share", "globe", share, "extra"], ["connections", "Connections", "plug", connections, "extra"]]],
  ["Look back", [["activity", "Activity", "activity", activity], ["plan", "Plan", "gem", plan, "extra"]]],
];
const PAGES = GROUPS.flatMap(([, pages]) => pages);

const page = document.getElementById("page");
const nav = document.getElementById("nav");
let stop = null;    // what to stop when leaving a page, such as a timer
let visit = 0;

async function refreshMe() {
  try {
    return await api("GET", "/api/me");
  } catch (error) {
    if (error.status === 401) location.href = "/#login";
    throw error;
  }
}

function menu(me, current) {
  const extra = PAGES.find((p) => p[0] === current)[4];
  nav.replaceChildren(...GROUPS.flatMap(([title, pages]) => [h("h2", {}, title), ...pages.map(([id, name, picture, , more]) =>
    h("a", { href: `#${id}`, class: more, "aria-current": current === id ? "page" : null, onclick: () => nav.classList.remove("open") },
      icon(picture), h("span", {}, name),
      id === "chats" && me.waiting > 0 && h("b", { "aria-label": `${me.waiting} waiting` }, String(me.waiting))))]),
  h("button", { class: `more ${extra ? "on" : ""}`, type: "button", onclick: () => nav.classList.toggle("open") }, icon("layers"), h("span", {}, "More")));
  document.getElementById("foot").replaceChildren(
    h("a", { class: "button bell", href: `/c/${me.slug}`, target: "_blank", rel: "noopener" }, icon("message-square"), "Try your chat"),
    h("div", { class: "row nowrap who-am-i" }, face(me.name), h("div", { class: "grow" }, h("div", { class: "line" }, h("strong", {}, me.name)), h("div", { class: "line" }, h("small", {}, me.email))),
      h("button", { class: "plain square", type: "button", "aria-label": "Log out", title: "Log out", onclick: logOut }, icon("log-out"))));
}

const confirmNote = (me) => h("div", { class: "note" }, icon("mail"), h("p", { class: "grow" }, `Please confirm your email. We sent a link to ${me.email}. Until then you cannot connect email or a phone number.`),
  h("button", { type: "button", onclick: (event) => busy(event.currentTarget, async () => { await api("POST", "/api/confirm/send"); toast("Sent. Check your email."); }) }, "Send it again"));

async function show() {
  const mine = ++visit;
  stop?.();
  stop = null;
  const [id, detail] = location.hash.slice(1).split("/");
  const [name, title, , render] = PAGES.find((p) => p[0] === id) ?? PAGES[0];
  try {
    const me = await refreshMe();
    if (mine !== visit) return;
    menu(me, name);
    document.title = `${title} | ${me.name}`;
    const body = h("div", { class: "stack" });
    const heading = h("header", {}, h("div", { class: "stack tight" }, h("h1", {}, title)));
    page.className = `page on-${name}`;
    page.replaceChildren(heading, ...(me.must_confirm ? [confirmNote(me)] : []), body);
    const ending = await render({ me, body, heading, detail, reload: show, menu: async () => { const fresh = await refreshMe(); if (mine === visit) menu(fresh, name); return fresh; } });
    if (mine === visit) stop = ending ?? null;
    else ending?.();
  } catch (error) {
    if (mine === visit) page.replaceChildren(h("div", { class: "card empty" }, error.message, h("button", { onclick: show }, icon("rotate-ccw"), "Try again")));
  }
}

async function logOut() {
  await api("POST", "/api/logout").catch(() => {});
  location.href = "/#login";
}
window.addEventListener("hashchange", () => {
  for (const box of document.querySelectorAll("dialog")) box.close();
  scrollTo(0, 0);
  show();
});
await show();
if (new URLSearchParams(location.search).has("openrouter")) {
  history.replaceState(null, "", `/app${location.hash}`);
  toast("OpenRouter did not connect. Try again, or paste a key.");
}
