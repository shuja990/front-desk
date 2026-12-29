// The two pages an owner uses every day: the appointment book and the chats.
import { ago, api, busy, choose, confirmThen, dialog, field, form, h, toast } from "./ui.js";

const PIXELS = 1.35;   // height of one minute
const minutes = (clock) => Number(clock.slice(0, 2)) * 60 + Number(clock.slice(3));
const shift = (day, by) => {
  const date = new Date(`${day}T12:00:00Z`);
  date.setUTCDate(date.getUTCDate() + by);
  return date.toISOString().slice(0, 10);
};
const long = (day) => new Date(`${day}T12:00:00Z`).toLocaleDateString(undefined,
  { weekday: "long", day: "numeric", month: "long", timeZone: "UTC" });

function setup(me) {
  const steps = [
    [me.profile.about && me.services.length, "Add your details and services", "business"],
    [me.connections.ai, "Connect an AI", "connections"],
    [me.connections.email || me.connections.twilio, "Connect email or texts", "connections"],
  ];
  if (steps.every(([done]) => done)) return null;
  return h("section", { class: "card stack" }, h("h2", {}, "Finish setting up"),
    h("ul", { class: "steps" }, steps.map(([done, text, page]) => h("li", { class: done ? "done" : "" },
      h("span", { class: "mark", "aria-label": done ? "Done" : "To do" }, done ? "✓" : "○"),
      done ? text : h("a", { href: `#${page}` }, text)))),
    !me.connections.ai && h("small", {}, "Until then your chat runs in demo mode, which follows simple rules."));
}

/** Give bookings at the same time their own column. */
function lanes(rows) {
  const placed = [];
  let group = [];
  let end = 0;
  const finish = () => { for (const item of group) item.of = Math.max(...group.map((g) => g.lane)) + 1; };
  for (const row of rows) {
    const from = minutes(row.from);
    const to = Math.max(from + 15, row.to < row.from ? 1440 : minutes(row.to));
    if (from >= end) { finish(); group = []; }
    let lane = 0;
    while (group.some((g) => g.lane === lane && g.to > from)) lane += 1;
    const item = { row, from, to, lane, of: 1 };
    group.push(item);
    placed.push(item);
    end = Math.max(end, to);
  }
  finish();
  return placed;
}

function dayView(me, day, rows, open) {
  const weekday = (new Date(`${day}T12:00:00Z`).getUTCDay() + 6) % 7;
  const hours = me.profile.hours[weekday];
  const live = rows.filter((r) => r.status === "booked");
  if (!hours.length && !live.length) return h("div", { class: "empty" }, "Closed all day.");
  const first = Math.floor(Math.min(...(hours.length ? [minutes(hours[0])] : []), ...live.map((r) => minutes(r.from))) / 60);
  const last = Math.min(24, Math.ceil(Math.max(...(hours.length ? [minutes(hours[1])] : []), ...lanes(live).map((l) => l.to)) / 60));
  const box = h("div", { class: "day", style: { height: `${(last - first) * 60 * PIXELS}px` } });
  for (let hour = first; hour < last; hour += 1) {
    box.append(h("div", { class: "hour", style: { top: `${(hour - first) * 60 * PIXELS}px` } },
      `${String(hour).padStart(2, "0")}:00`));
  }
  for (const { row, from, to, lane, of } of lanes(live)) {
    box.append(h("button", {
      class: "slot", onclick: () => open(row),
      style: {
        top: `${(from - first * 60) * PIXELS + 1}px`, height: `${(to - from) * PIXELS - 2}px`,
        left: `calc(66px + (100% - 76px) * ${lane / of})`, width: `calc((100% - 76px) * ${1 / of} - 4px)`,
      },
    }, h("b", {}, row.customer_name), ` ${row.from} ${row.service_name}`));
  }
  const now = new Date().toLocaleTimeString("en-GB", { timeZone: me.profile.timezone, hour: "2-digit", minute: "2-digit" });
  if (day === me.today && minutes(now) > first * 60 && minutes(now) < last * 60) {
    box.append(h("div", { class: "nowline", style: { top: `${(minutes(now) - first * 60) * PIXELS}px` } }));
  }
  return box;
}

export async function today({ me, body, heading }) {
  let day = me.today;
  const book = h("div", { class: "stack" });
  const picker = h("input", { type: "date", "aria-label": "Day", value: day, onchange: () => picker.value && go(picker.value) });
  const title = heading.querySelector("h1");
  const go = async (next) => {
    day = next;
    picker.value = day;
    title.textContent = day === me.today ? "Today" : long(day);
    const rows = await api("GET", `/api/bookings?date=${day}`);
    const count = rows.filter((r) => r.status === "booked").length;
    book.replaceChildren(
      h("p", { class: "muted" }, `${day === me.today ? `${long(day)}. ` : ""}${count === 1 ? "1 booking" : `${count} bookings`}`),
      dayView(me, day, rows, details));
  };
  const step = (by) => (event) => busy(event.currentTarget, () => go(shift(day, by)));

  function details(row) {
    const box = dialog(row.customer_name,
      h("p", {}, `${row.service_name}, ${long(day)}, ${row.from} to ${row.to}`),
      h("p", { class: "muted" }, [row.email, row.phone].filter(Boolean).join(", "), h("br"), `Reference ${row.ref}`),
      row.conversation_id && h("a", { href: `#chats/${row.conversation_id}`, onclick: () => box.close() }, "Open the chat"),
      form({}, [h("div", { class: "fields" },
        field("New day", { name: "date", type: "date", value: day, required: true }),
        field("New time", { name: "time", type: "time", value: row.from, required: true }))],
      "Move booking", async (data) => {
        await api("POST", `/api/bookings/${row.ref}/move`, data);
        box.close();
        toast("Booking moved. The customer will be told.");
        await go(data.date);
      }),
      h("div", { class: "row" },
        me.connections.twilio && row.phone && h("button", {
          disabled: !row.may_call, title: row.may_call ? null : "This customer has not agreed to be called",
          onclick: (event) => busy(event.currentTarget, async () => {
            await api("POST", `/api/bookings/${row.ref}/call`);
            toast("Calling now");
          }),
        }, "Call with a reminder"),
        h("button", {
          class: "danger", onclick: () => confirmThen("Cancel this booking?",
            `${row.customer_name} will be told that ${row.service_name} at ${row.from} is cancelled.`, "Cancel booking",
            async () => { await api("POST", `/api/bookings/${row.ref}/cancel`); box.close(); toast("Booking cancelled"); await go(day); }),
        }, "Cancel booking")));
  }

  function add() {
    if (!me.services.length) return toast("Add a service first, under My business.");
    const service = choose("Service", "service", me.services.map((s) => [s.name, `${s.name}, ${s.minutes} min`]), me.services[0].name);
    const date = field("Day", { name: "date", type: "date", value: day, required: true });
    const time = h("select", { name: "time", required: true });
    const load = async () => {
      const slots = await api("GET", `/api/times?${new URLSearchParams({
        service: service.querySelector("select").value, date: date.querySelector("input").value })}`).catch(() => []);
      time.replaceChildren(...(slots.length ? slots.map((s) => h("option", { value: s }, s))
        : [h("option", { value: "" }, "Nothing free")]));
    };
    service.addEventListener("change", load);
    date.addEventListener("change", load);
    const box = dialog("Add a booking", form({}, [
      h("div", { class: "fields" }, service, date, h("label", {}, "Time", time)),
      field("Customer name", { name: "name", required: true }),
      h("div", { class: "fields" }, field("Email", { name: "email", type: "email" }), field("Phone", { name: "phone", type: "tel" })),
      h("label", { class: "check" }, h("input", { type: "checkbox", name: "may_call" }), "They agreed to a reminder call"),
    ], "Add booking", async (data) => {
      await api("POST", "/api/bookings", { ...data, may_call: Boolean(data.may_call) });
      box.close();
      toast("Booking added");
      await go(data.date);
    }));
    load();
  }

  heading.append(h("div", { class: "row" },
    h("button", { onclick: step(-1), "aria-label": "Day before" }, "←"), h("div", {}, picker),
    h("button", { onclick: step(1), "aria-label": "Day after" }, "→"),
    h("button", { class: "main", onclick: add }, "Add booking")));
  if (me.waiting) {
    body.append(h("a", { class: "card", href: "#chats" }, me.waiting === 1 ? "1 chat needs a person" : `${me.waiting} chats need a person`));
  }
  body.append(...[setup(me), book].filter(Boolean));
  await go(day);
  const timer = setInterval(() => { if (!document.querySelector("dialog")) go(day).catch(() => {}); }, 20000);
  return () => clearInterval(timer);
}

const CHANNEL = { chat: "Website", sms: "Text", phone: "Call" };
const status = (row) => row.status === "needs_human" ? h("span", { class: "tag warn" }, "Needs you")
  : row.status === "human" ? h("span", { class: "tag" }, "You're answering") : null;

export async function chats({ body, detail, menu }) {
  const list = h("div", { class: "list" });
  const thread = h("div", { class: "thread" });
  const box = h("div", { class: "inbox" }, list, thread);
  let open = detail ?? null;
  let shape = "";

  async function refresh() {
    const rows = await api("GET", "/api/conversations");
    if (!rows.length) {
      body.replaceChildren(h("div", { class: "empty" }, "No chats yet. Press Try your chat to have the first one."));
      return;
    }
    if (!box.isConnected) body.replaceChildren(box);
    open ??= rows[0].id;
    list.replaceChildren(...rows.map((row) => h("button", {
      "aria-current": row.id === open ? "true" : null,
      onclick: () => { open = row.id; shape = ""; refresh().catch((e) => toast(e.message)); },
    }, h("div", { class: "row between" }, h("b", { class: "line" }, row.name || row.contact || "New customer"), status(row)),
    h("div", { class: "line muted" }, row.last),
    h("small", {}, `${CHANNEL[row.channel] ?? row.channel}, ${ago(row.updated_at)}`))));
    const chat = await api("GET", `/api/conversations/${open}`);
    const now = `${chat.id}:${chat.messages.length}:${chat.status}`;
    if (now !== shape) { shape = now; draw(chat); }
  }

  function draw(chat) {
    const typed = thread.querySelector("input")?.value ?? "";
    const talk = h("div", { class: "talk" }, chat.summary && h("details", { class: "inside" },
      h("summary", {}, "Summary the AI keeps of the older messages"), chat.summary),
    chat.messages.map((m) => {
      const parts = [h("div", { class: `say ${m.sender === "customer" ? "me" : m.sender === "human" ? "person" : ""}` }, m.text)];
      const run = chat.runs.find((r) => r.message_id === m.id);
      return parts.concat(run ? h("details", { class: "inside" }, h("summary", {}, "What the AI did"), trail(run)) : []);
    }));
    const change = (to) => (event) => busy(event.currentTarget, async () => {
      await api("POST", `/api/conversations/${chat.id}/status/${to}`);
      await Promise.all([refresh(), menu()]);
    });
    thread.replaceChildren(
      h("header", { class: "row between" },
        h("div", {}, h("b", {}, chat.reason || CHANNEL[chat.channel]), chat.contact && h("small", {}, ` ${chat.contact}`)),
        h("div", { class: "row" },
          chat.status !== "human" && h("button", { onclick: change("human") }, "Take over"),
          chat.status !== "ai" && h("button", { onclick: change("ai") }, chat.status === "human" ? "Hand back to AI" : "Mark as sorted"))),
      talk,
      h("form", {
        onsubmit: (event) => {
          event.preventDefault();
          const input = event.target.querySelector("input");
          busy(event.submitter, async () => {
            await api("POST", `/api/conversations/${chat.id}/reply`, { text: input.value });
            input.value = "";
            await Promise.all([refresh(), menu()]);
          });
        },
      }, h("input", { "aria-label": "Reply", placeholder: "Reply yourself. The AI will then stay quiet.", required: true, value: typed }),
      h("button", { class: "main" }, "Send")));
    talk.scrollTop = talk.scrollHeight;
  }

  await refresh();
  const timer = setInterval(() => { if (!document.hidden) refresh().catch(() => {}); }, 4000);
  return () => clearInterval(timer);
}

/** The steps behind one reply, and how much of each part the AI was given to read. */
export function trail(run) {
  const most = Math.max(1, ...run.context.map((c) => c.tokens));
  const total = run.context.reduce((sum, c) => sum + c.tokens, 0);
  return h("div", {},
    h("ol", { class: "trail" }, run.steps.map((s) => h("li", { class: s.ok ? "" : "bad" },
      h("b", {}, s.name), " ", h("span", {}, s.detail)))),
    total > 0 && h("div", { class: "sizes" },
      h("b", {}, "Context"), h("span"), h("b", {}, `about ${total.toLocaleString()} tokens`),
      run.context.map((c) => [h("span", {}, c.name),
        h("span", { class: "bar", style: { width: `${(c.tokens / most) * 100}%` } }), h("span", {}, c.tokens.toLocaleString())])));
}
