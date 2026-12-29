// Looking back: customers, what the AI did, and the plan.
import { ago, api, busy, confirmThen, h } from "./ui.js";
import { trail } from "./pages-daily.js";

export async function customers({ me, body, reload }) {
  const list = await api("GET", "/api/customers");
  body.append(h("p", { class: "muted" }, me.profile.remember
    ? "Notes the AI keeps about returning customers. They are written a few minutes after a chat ends, and deleted after a year without a visit."
    : "Remembering customers is off. You can turn it on under My business."));
  if (!list.length) return void body.append(h("div", { class: "empty" }, "Nobody here yet."));
  body.append(h("div", { class: "card scroll" }, h("table", {},
    h("thead", {}, h("tr", {}, ["Customer", "Notes", "Bookings", "Last seen", ""].map((t) => h("th", {}, t)))),
    h("tbody", {}, list.map((c) => h("tr", {}, h("td", {}, h("b", {}, c.name || "No name"), c.contact && [h("br"), h("small", {}, c.contact)]),
      h("td", {}, c.notes.length ? c.notes.map((n) => h("div", {}, n)) : h("small", {}, "None")), h("td", {}, String(c.bookings)), h("td", {}, ago(c.seen_at)),
      h("td", {}, h("button", { class: "danger", onclick: () => confirmThen("Forget this customer?", "Their notes are deleted. Their bookings stay.", "Forget customer",
        async () => { await api("DELETE", `/api/customers/${c.id}`); reload(); }) }, "Forget"))))))));
}

const OUTCOME = { answered: "", booked: "good", "handed over": "warn", emergency: "bad", blocked: "warn", problem: "bad" };
const SENT = { waiting: ["Waiting", ""], sending: ["Sending", ""], sent: ["Sent", "good"], test: ["Not sent, nothing connected", "warn"], failed: ["Failed", "bad"], unsure: ["Not sure it arrived", "warn"] };

export async function activity({ me, body }) {
  const { totals: t, runs, outbox, quality } = await api("GET", "/api/activity");
  const number = (value, text) => h("div", {}, h("b", {}, value), h("small", {}, text));
  const short = (n) => n >= 10000 ? `${Math.round(n / 1000).toLocaleString()}k` : n.toLocaleString();
  body.append(...[
    h("section", { class: "card stack" }, h("h2", {}, "Last 30 days"), h("div", { class: "numbers" },
      number(short(t.replies), "replies"), number(short(t.booked), "led to a booking"), number(short(t.handed), "passed to you"),
      number(short(t.problems), "problems"), number(`${(t.ms / 1000).toFixed(1)} s`, "average reply time"),
      number(short(t.input + t.output), "tokens used"), number(`${t.input ? Math.round((t.cached / t.input) * 100) : 0}%`, "of input was cached"))),
    quality && h("section", { class: "card stack" }, h("div", {}, h("h2", {}, `Test score: ${quality.passed} of ${quality.total}`),
      h("p", { class: "muted" }, `${quality.model}, ${ago(quality.at)}. Run on a made-up clinic, not on your own data.`)),
    h("div", { class: "scroll" }, h("table", {}, h("tbody", {}, Object.entries(quality.groups).map(([name, g]) =>
      h("tr", {}, h("td", {}, name), h("td", {}, `${g.passed} of ${g.total}`))))))),
    h("section", { class: "card runs" }, h("div", { class: "stack tight" }, h("h2", {}, "What the AI did"),
      h("p", { class: "muted" }, me.langfuse ? "Also recorded in Langfuse." : "Open a reply to see each step and what the AI was given to read.")),
    runs.length ? runs.map((r) => h("details", {}, h("summary", {}, h("span", { class: `tag ${OUTCOME[r.outcome] ?? ""}` }, r.outcome),
      h("span", {}, (r.label || "unsorted").replaceAll("_", " ")), h("small", {}, `${ago(r.created_at)}, ${(r.ms / 1000).toFixed(1)} s, ${r.model}`)),
    trail(r), h("p", { style: { marginTop: "12px" } }, h("a", { href: `#chats/${r.conversation_id}` }, "Open the chat")))) : h("p", { class: "muted" }, "Nothing yet.")),
    h("section", { class: "card stack" }, h("h2", {}, "Emails and texts"), outbox.length ? h("div", { class: "scroll" }, h("table", {},
      h("thead", {}, h("tr", {}, ["To", "Message", "Status"].map((x) => h("th", {}, x)))),
      h("tbody", {}, outbox.map((m) => {
        const later = m.status === "waiting" && m.send_at > Date.now() / 1000 + 60;
        const [text, tone] = later ? [`Goes out ${new Date(m.send_at * 1000).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" })}`, ""] : SENT[m.status];
        return h("tr", {}, h("td", {}, m.recipient), h("td", {}, m.subject), h("td", {}, h("span", { class: `tag ${tone}` }, text), m.error && [h("br"), h("small", {}, m.error)]));
      })))) : h("p", { class: "muted" }, "Nothing yet.")),
  ].filter(Boolean));
}

export async function plan({ me, body }) {
  const { current, payments, plans, used } = me.plan;
  if (!payments) {
    return void body.append(h("section", { class: "card stack" }, h("h2", {}, "No limits"),
      h("p", {}, `This copy has no payments set up, so everything is unlimited. You have used ${used.toLocaleString()} replies this month.`)));
  }
  body.append(h("p", {}, `${used.toLocaleString()} of ${plans[current].replies.toLocaleString()} replies used this month.`),
    h("div", { class: "plans" }, Object.entries(plans).map(([id, p]) => h("section", { class: "card stack" },
      h("h2", {}, p.name), h("p", {}, h("b", {}, p.price), " a month"), h("p", { class: "muted" }, `${p.replies.toLocaleString()} AI replies`),
      id === current ? h("span", {}, h("span", { class: "tag good" }, "Your plan")) : id !== "free" && h("button", {
        class: "main", onclick: (event) => busy(event.currentTarget, async () => { location.href = (await api("POST", `/api/plan/${id}`)).url; }),
      }, current === "free" ? `Choose ${p.name}` : "Change plan")))));
  if (current !== "free") body.append(h("p", { class: "muted" }, "To cancel, choose Change plan. It opens your Stripe page."));
}
