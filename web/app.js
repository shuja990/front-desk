// The owner's dashboard: decides which page to show.
import { api, h, toast } from "./ui.js";
import { activity, customers, plan } from "./pages-activity.js";
import { chats, today } from "./pages-daily.js";
import { business, connections, data, skills } from "./pages-setup.js";

const PAGES = [
  ["today", "Today", today], ["chats", "Chats", chats], ["customers", "Customers", customers],
  ["business", "My business", business], ["skills", "Skills", skills], ["data", "Data", data],
  ["connections", "Connections", connections], ["activity", "Activity", activity], ["plan", "Plan", plan],
];

const page = document.getElementById("page");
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
  document.getElementById("nav").replaceChildren(...PAGES.map(([id, name]) =>
    h("a", { href: `#${id}`, "aria-current": current === id ? "page" : null }, name,
      id === "chats" && me.waiting > 0 && h("b", { "aria-label": `${me.waiting} waiting` }, String(me.waiting)))));
  document.querySelector("#nav [aria-current]").scrollIntoView({ block: "nearest", inline: "center" });
}

async function show() {
  const mine = ++visit;
  stop?.();
  stop = null;
  const [id, detail] = location.hash.slice(1).split("/");
  const [name, title, render] = PAGES.find((p) => p[0] === id) ?? PAGES[0];
  try {
    const me = await refreshMe();
    if (mine !== visit) return;
    menu(me, name);
    document.getElementById("try").href = `/c/${me.slug}`;
    document.title = `${title} | ${me.name}`;
    const body = h("div", { class: "stack" });
    const heading = h("header", {}, h("h1", {}, title));
    page.replaceChildren(heading, body);
    const ending = await render({ me, body, heading, detail, reload: show, menu: async () => menu(await refreshMe(), name) });
    if (mine === visit) stop = ending ?? null;
    else ending?.();
  } catch (error) {
    if (mine === visit) page.replaceChildren(h("div", { class: "empty" }, error.message));
  }
}

document.getElementById("logout").addEventListener("click", async () => {
  await api("POST", "/api/logout").catch(() => {});
  location.href = "/#login";
});
window.addEventListener("hashchange", show);
await show();
if (new URLSearchParams(location.search).has("openrouter")) {
  history.replaceState(null, "", `/app${location.hash}`);
  toast("OpenRouter did not connect. Try again, or paste a key.");
}
