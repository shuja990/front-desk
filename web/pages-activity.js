// Looking back: customers, what the AI did, and the plan.
import { bars, parts, perDay } from "./charts.js";
import { ago, api, badge, busy, confirmThen, face, h, icon, nothing, tabs, toast } from "./ui.js";
import { trail } from "./pages-daily.js";

/** A long list that starts short. */
const brief = (items, n = 10) => {
  const rest = items.slice(n);
  if (!rest.length) return items;
  const button = h("button", { class: "plain", type: "button", onclick: () => button.replaceWith(...rest) }, `Show ${rest.length} more`);
  return [...items.slice(0, n), button];
};

export async function customers({ me, body, heading, reload }) {
  const list = await api("GET", "/api/customers");
  heading.querySelector("h1").after(h("p", { class: "muted" }, me.profile.remember
    ? "What the AI remembers, so people do not have to repeat themselves" : "Remembering customers is off. Turn it on under My business."));
  if (!list.length) return void body.append(nothing("users", "Nobody here yet", "A few minutes after a chat ends, the AI writes down what is worth remembering."));
  const cards = h("div", { class: "tiles" });
  const draw = (words) => {
    const shown = list.filter((c) => `${c.name} ${c.contact} ${c.notes.join(" ")}`.toLowerCase().includes(words));
    cards.replaceChildren(...shown.map((c) => h("section", { class: "card tile" },
      h("div", { class: "row nowrap" }, face(c.name || c.contact), h("div", { class: "grow" }, h("h2", { class: "line" }, c.name || "No name"), h("div", { class: "line" }, h("small", {}, c.contact || "No contact details")))),
      c.notes.length ? h("ul", { class: "remembers" }, c.notes.map((n) => h("li", {}, n))) : h("p", { class: "muted" }, "Nothing to remember yet"),
      h("div", { class: "row between" }, h("small", {}, `${c.bookings === 1 ? "1 booking" : `${c.bookings} bookings`}, seen ${ago(c.seen_at)}`),
        h("button", { class: "plain danger", onclick: () => confirmThen("Forget this customer?", "Their notes are deleted. Their bookings stay.", "Forget customer",
          async () => { await api("DELETE", `/api/customers/${c.id}`); reload(); }) }, "Forget")))));
    if (!shown.length) cards.replaceChildren(h("p", { class: "muted" }, "Nobody matches."));
  };
  heading.append(h("label", { class: "search" }, icon("search"), h("input", { type: "search", placeholder: "Search customers", "aria-label": "Search customers", oninput: (e) => draw(e.target.value.trim().toLowerCase()) })));
  draw("");
  body.append(cards, h("small", {}, "Notes are deleted after a year without a visit. Customers can also ask to be forgotten in the chat."));
}

const OUTCOME = {
  answered: ["Answered", "", "message-square"], booked: ["Booked", "good", "calendar-check"], "handed over": ["Passed to you", "warn", "hand"],
  blocked: ["Blocked", "warn", "shield-check"], emergency: ["Emergency", "bad", "triangle-alert"], problem: ["Problem", "bad", "triangle-alert"],
};
const SENT = { waiting: ["Waiting", ""], sending: ["Sending", ""], sent: ["Sent", "good"], test: ["Not sent, nothing connected", "warn"], failed: ["Failed", "bad"], unsure: ["Not sure it arrived", "warn"] };
const words = (label) => { const text = (label || "not sorted").replaceAll("_", " "); return text[0].toUpperCase() + text.slice(1); };

export async function activity({ me, body, heading }) {
  heading.querySelector("h1").after(h("p", { class: "muted" }, "How the AI is doing, and why it said what it said"));
  const load = async (days) => {
    const { totals: t, runs, outbox, quality, days: daily, labels, outcomes } = await api("GET", `/api/activity?days=${days}`);
    const number = (value, text) => h("div", { class: "card" }, h("b", {}, value), h("small", {}, text));
    const short = (n) => n >= 10000 ? `${Math.round(n / 1000).toLocaleString()}K` : n.toLocaleString();
    const read = {};
    const counted = runs.filter((r) => r.context.length);
    for (const r of counted) for (const c of r.context) read[c.name] = (read[c.name] ?? 0) + c.tokens;
    const reading = Object.entries(read).map(([name, n]) => [name, Math.round(n / counted.length)]);
    body.replaceChildren(...[
      h("div", { class: "numbers" }, number(short(t.replies), t.replies === 1 ? "reply" : "replies"), number(short(t.booked), "led to a booking"), number(short(t.handed), "passed to you"),
        number(`${(t.ms / 1000).toFixed(1)} s`, "average reply time"), number(short(t.input + t.output), "tokens used"), number(`${t.input ? Math.round((t.cached / t.input) * 100) : 0}%`, "of input reused from cache")),
      h("section", { class: "card stack" }, h("h2", {}, "Replies each day"), t.replies ? perDay(daily, "replies") : h("p", { class: "muted" }, "No replies in this time.")),
      t.replies > 0 && h("div", { class: "pair" },
        h("section", { class: "card stack" }, h("h2", {}, "What people ask about"), bars(Object.entries(labels).slice(0, 7).map(([label, n]) => [words(label), n]))),
        h("section", { class: "card stack" }, h("h2", {}, "How replies ended"), parts(Object.entries(OUTCOME).map(([id, [name]]) => [name, outcomes[id] ?? 0])))),
      h("div", { class: "pair" },
        counted.length > 0 && h("section", { class: "card stack" }, h("div", {}, h("h2", {}, "What the AI reads before a reply"), h("p", { class: "muted" }, `Average tokens in the last ${counted.length} replies. Fewer is cheaper and faster.`)), bars(reading)),
        quality && h("section", { class: "card stack" }, h("div", { class: "row between nowrap" }, h("div", {}, h("h2", {}, "Test customers"),
          h("p", { class: "muted" }, `${words(quality.model)}, ${ago(quality.at)}. Made up customers at a made up clinic.`)), h("b", { class: "price" }, `${quality.passed}/${quality.total}`)),
        h("div", { class: "rows" }, Object.entries(quality.groups).map(([name, g]) => [h("span", {}, name), h("div", { class: "meter" }, h("i", { style: { width: `${(g.passed / g.total) * 100}%` } })), h("b", {}, `${g.passed} of ${g.total}`)])))),
      h("section", { class: "card runs" }, h("div", { class: "stack tight", style: { marginBottom: "16px" } }, h("h2", {}, "Every reply, step by step"),
        h("p", { class: "muted" }, me.langfuse ? "Also recorded in Langfuse." : "Open one to see each step and what the AI was given to read.")),
      runs.length ? brief(runs.map((r) => { const [name, tone, picture] = OUTCOME[r.outcome] ?? [r.outcome, "", "bot"]; return h("details", {}, h("summary", {}, badge(picture),
        h("div", { class: "grow" }, h("div", {}, h("b", {}, words(r.label))), h("small", {}, `${ago(r.created_at)}, ${(r.ms / 1000).toFixed(1)} s, ${r.model}`)), h("span", { class: `tag ${tone}` }, name), icon("chevron-down")),
      h("div", {}, trail(r), h("p", { style: { marginTop: "14px" } }, h("a", { href: `#chats/${r.conversation_id}` }, "Open the chat")))); })) : h("p", { class: "muted" }, "Nothing yet.")),
      h("section", { class: "card stack" }, h("h2", {}, me.links.sms ? "Emails and texts" : "Emails"), outbox.length ? h("div", { class: "scroll" }, h("table", {},
        h("thead", {}, h("tr", {}, ["To", "Message", "Status"].map((x) => h("th", {}, x)))),
        h("tbody", {}, outbox.slice(0, 12).map((m) => {
          const later = m.status === "waiting" && m.send_at > Date.now() / 1000 + 60;
          const [text, tone] = later ? [`Goes out ${new Date(m.send_at * 1000).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" })}`, ""] : SENT[m.status];
          return h("tr", {}, h("td", {}, m.recipient), h("td", {}, m.subject), h("td", {}, h("span", { class: `tag ${tone}` }, text), m.error && [h("br"), h("small", {}, m.error)]));
        })))) : h("p", { class: "muted" }, "Nothing yet.")),
    ].filter(Boolean));
  };
  heading.append(tabs("Time", [[7, "7 days"], [30, "30 days"], [90, "90 days"]], 30, (n) => load(n).catch((e) => toast(e.message))));
  await load(30);
}

export async function plan({ me, body }) {
  const { current, payments, plans, used } = me.plan;
  if (!payments) {
    return void body.append(h("section", { class: "card big-tile" }, badge("gem"), h("div", {}, h("h2", {}, "No limits on this copy"),
      h("p", { class: "muted" }, "No payments are set up here, so everything is open. The README explains how to charge your own customers with Stripe.")),
    h("div", {}, h("b", { class: "price" }, used.toLocaleString()), h("br"), h("small", {}, "replies this month"))));
  }
  const limit = plans[current].replies;
  body.append(h("section", { class: "card stack" }, h("div", { class: "row between" }, h("h2", {}, "Replies this month"), h("span", {}, `${used.toLocaleString()} of ${limit.toLocaleString()}`)),
    h("div", { class: "meter" }, h("i", { style: { width: `${Math.min(100, (used / limit) * 100)}%` } }))),
  h("div", { class: "tiles" }, Object.entries(plans).map(([id, p]) => h("section", { class: "card tile" },
    h("div", { class: "row between" }, h("h2", {}, p.name), id === current && h("span", { class: "tag good" }, icon("check"), "Your plan")),
    h("p", {}, h("b", { class: "price" }, p.price), " a month"), h("p", { class: "muted" }, `${p.replies.toLocaleString()} AI replies a month`),
    id !== current && id !== "free" && h("button", {
      class: "main", onclick: (event) => busy(event.currentTarget, async () => { location.href = (await api("POST", `/api/plan/${id}`)).url; }),
    }, current === "free" ? `Choose ${p.name}` : "Change plan")))));
  if (current !== "free") body.append(h("p", { class: "muted" }, "To cancel, choose Change plan. It opens your Stripe page."));
}
