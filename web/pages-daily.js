// The two pages an owner uses every day: the appointment book and the chats.
import { ago, api, badge, busy, choose, confirmThen, copy, dialog, face, field, form, h, icon, nothing, tabs, toast } from "./ui.js";

const PIXELS = 1.3;   // height of one minute
const minutes = (clock) => Number(clock.slice(0, 2)) * 60 + Number(clock.slice(3));
const clock = (n) => `${String(Math.floor(n / 60)).padStart(2, "0")}:${String(n % 60).padStart(2, "0")}`;
const noon = (day) => new Date(`${day}T12:00:00Z`);
const shift = (day, by) => {
  const date = noon(day);
  date.setUTCDate(date.getUTCDate() + by);
  return date.toISOString().slice(0, 10);
};
const say = (day, options) => noon(day).toLocaleDateString(undefined, { timeZone: "UTC", ...options });
const long = (day) => say(day, { weekday: "long", day: "numeric", month: "long" });
const nowIn = (me) => minutes(new Date().toLocaleTimeString("en-GB", { timeZone: me.profile.timezone, hour: "2-digit", minute: "2-digit" }));
const booked = (rows) => rows.filter((r) => r.status === "booked");
const count = (n, one, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;

/** Each service keeps one colour everywhere. After eight, the rest are grey. */
const paint = (me, name) => {
  const at = me.services.findIndex((s) => s.name === name);
  return `var(--s${at >= 0 && at < 8 ? at + 1 : 0})`;
};

function setup(me) {
  const steps = [
    [me.profile.about && me.services.length, "Your details and services", "business"],
    [me.connections.ai, "Connect an AI", "connections"],
    [me.connections.email || me.connections.twilio, "Connect email or texts", "connections"],
  ];
  const done = steps.filter(([ok]) => ok).length;
  if (done === steps.length) return null;
  return h("section", { class: "card stack" }, h("div", { class: "row between" }, h("h2", {}, "Finish setting up"), h("small", {}, `${done} of ${steps.length}`)),
    h("div", { class: "meter", "aria-hidden": "true" }, h("i", { style: { width: `${(done / steps.length) * 100}%` } })),
    h("ul", { class: "steps" }, steps.map(([ok, text, page]) => h("li", { class: ok ? "done" : "" },
      h("span", { class: "tick", role: "img", "aria-label": ok ? "Done" : "To do" }, ok && icon("check")), ok ? text : h("a", { href: `#${page}` }, text)))),
    !me.connections.ai && h("small", {}, "Until an AI is connected, your chat runs in demo mode, which follows simple rules."));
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

/** The appointment book: one column for a day, seven for a week. */
function calendar(me, days, open, add) {
  const spans = days.flatMap((d) => [...(d.hours.length ? [d.hours.map(minutes)] : []), ...lanes(booked(d.bookings)).map((l) => [l.from, l.to])]);
  if (!spans.length) return nothing("calendar-days", days.length > 1 ? "Closed all week" : "Closed all day", "You can still add a booking yourself.");
  const first = Math.floor(Math.min(...spans.map((s) => s[0])) / 60);
  const last = Math.min(24, Math.ceil(Math.max(...spans.map((s) => s[1])) / 60));
  const y = (minute) => `${(minute - first * 60) * PIXELS}px`;
  const height = `${(last - first) * 60 * PIXELS}px`;
  const week = days.length > 1;
  const column = (d) => {
    const box = h("div", {
      class: `column ${d.hours.length ? "" : "shut"}`, style: { height },
      onclick: (event) => {
        if (event.target !== box) return;
        const at = first * 60 + Math.floor(event.offsetY / PIXELS / 15) * 15;
        add(d.date, clock(at));
      },
    });
    if (d.hours.length) {
      const [from, to] = d.hours.map(minutes);
      if (from > first * 60) box.append(h("i", { class: "closed", style: { top: 0, height: y(from) } }));
      if (to < last * 60) box.append(h("i", { class: "closed", style: { top: y(to), bottom: 0 } }));
    }
    for (const { row, from, to, lane, of } of lanes(booked(d.bookings))) {
      const tall = (to - from) * PIXELS;
      box.append(h("button", {
        class: `slot ${tall < (week ? 46 : 66) ? "short" : ""}`, onclick: () => open(row), title: `${row.from} ${row.customer_name}, ${row.service_name}`,
        style: { "--tone": paint(me, row.service_name), top: `calc(${y(from)} + 1px)`, height: `${tall - 3}px`,
          left: `calc(5px + (100% - 10px) * ${lane / of})`, width: `calc((100% - 10px) * ${1 / of} - 3px)` },
      }, h("b", {}, row.customer_name), h("span", {}, week ? row.from : `${row.from} to ${row.to}`), (!week || tall >= 66) && h("span", {}, row.service_name)));
    }
    const now = nowIn(me);
    if (d.date === me.today && now >= first * 60 && now < last * 60) box.append(h("div", { class: "nowline", style: { top: y(now) } }));
    return box;
  };
  const hours = Array.from({ length: last - first }, (_, i) => h("span", { style: { top: `${i * 60 * PIXELS}px` } }, clock((first + i) * 60)));
  return h("div", { class: "card calendar scroll" }, h("div", { class: week ? "week" : "one", style: { "--hour": `${60 * PIXELS}px` } },
    week && [h("span"), days.map((d) => h("a", { class: d.date === me.today ? "on" : "", href: "#today", onclick: (e) => { e.preventDefault(); open(d.date); } },
      say(d.date, { weekday: "short" }), h("b", {}, String(noon(d.date).getUTCDate())), h("small", {}, d.hours.length || d.bookings.length ? booked(d.bookings).length || "" : "Closed")))],
    h("div", { class: "clock", style: { height } }, hours), days.map(column)));
}

export async function today({ me, body, heading, menu }) {
  let day = me.today;
  let mode = "day";
  const book = h("div", { class: "stack" });
  const aside = h("div", { class: "stack" });
  const picker = h("input", { type: "date", "aria-label": "Day", value: day, onchange: () => picker.value && go(picker.value) });
  const title = heading.querySelector("h1");
  const sub = h("p", { class: "muted" });
  title.after(sub);

  const go = async (next, how = mode) => {
    [day, mode] = [next, how];
    picker.value = day;
    const week = await api("GET", `/api/week?date=${day}`);
    const shown = mode === "week" ? week : week.filter((d) => d.date === day);
    const total = shown.reduce((sum, d) => sum + booked(d.bookings).length, 0);
    title.textContent = mode === "week" ? `${say(week[0].date, { day: "numeric", month: "long" })} to ${say(week[6].date, { day: "numeric", month: "long" })}`
      : day === me.today ? "Today" : long(day);
    sub.textContent = `${mode === "day" && day === me.today ? `${long(day)}, ` : ""}${count(total, "booking")}`;
    book.replaceChildren(calendar(me, shown, (x) => typeof x === "string" ? pickDay(x) : details(x), add));
    const mine = week.find((d) => d.date === me.today) ?? (await api("GET", `/api/week?date=${me.today}`)).find((d) => d.date === me.today);
    aside.replaceChildren(...[nextUp(booked(mine.bookings)), waiting(), setup(me), share()].filter(Boolean));
  };
  const step = (by) => (event) => busy(event.currentTarget, () => go(shift(day, mode === "week" ? by * 7 : by)));
  const switcher = tabs("How much to show", [["day", "Day"], ["week", "Week"]], mode, (id) => go(day, id).catch((e) => toast(e.message)));
  const pickDay = (date) => { day = date; switcher.children[0].click(); };

  function nextUp(rows) {
    const row = rows.find((r) => minutes(r.to) > nowIn(me));
    if (!row) return h("section", { class: "card next" }, h("p", {}, "Next up"), h("h2", {}, rows.length ? "All done for today" : "Nothing booked today"),
      h("p", {}, rows.length ? `${count(rows.length, "booking")} finished.` : "New bookings appear here by themselves."));
    const gap = minutes(row.from) - nowIn(me);
    return h("section", { class: "card next" }, h("p", {}, gap <= 0 ? "Happening now" : gap < 60 ? `Next up, in ${gap} min` : "Next up"),
      h("div", { class: "row between nowrap" }, h("strong", {}, row.from), face(row.customer_name, "big")),
      h("h2", {}, row.customer_name), h("p", {}, `${row.service_name}, until ${row.to}`),
      h("button", { type: "button", onclick: () => details(row) }, "Open booking"));
  }
  const waiting = () => me.waiting > 0 && h("a", { class: "card row nowrap", href: "#chats" }, badge("hand", "bell"),
    h("div", { class: "grow" }, h("h3", {}, me.waiting === 1 ? "1 chat needs you" : `${me.waiting} chats need you`), h("small", {}, "The AI has stopped and is waiting")), icon("chevron-right"));
  const share = () => h("section", { class: "card stack tight" }, h("h3", {}, "Your chat page"), h("small", {}, "Send this link to customers, or put it on your posters."),
    h("div", { class: "copy" }, h("code", {}, me.links.chat.replace(/^https?:\/\//, "")), h("button", { class: "plain square", "aria-label": "Copy the link", onclick: () => copy(me.links.chat) }, icon("copy"))));

  function details(row) {
    const line = (picture, ...what) => h("li", {}, icon(picture), h("span", {}, what));
    const box = dialog("Booking",
      h("div", { class: "row nowrap" }, face(row.customer_name, "big"), h("div", {}, h("h2", {}, row.customer_name), h("small", {}, `Reference ${row.ref}`))),
      h("ul", { class: "lines" }, line("calendar-check", `${long(row.date)}, ${row.from} to ${row.to}`), line("sparkles", row.service_name),
        row.email && line("mail", h("a", { href: `mailto:${row.email}` }, row.email)), row.phone && line("phone", h("a", { href: `tel:${row.phone}` }, row.phone)),
        row.conversation_id && line("message-square", h("a", { href: `#chats/${row.conversation_id}`, onclick: () => box.close() }, "Open the chat"))),
      form({}, [h("div", { class: "fields" },
        field("New day", { name: "date", type: "date", value: row.date, required: true }),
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
        }, icon("phone"), "Call with a reminder"),
        h("button", {
          class: "danger", onclick: () => confirmThen("Cancel this booking?",
            `${row.customer_name} will be told that ${row.service_name} at ${row.from} is cancelled.`, "Cancel booking",
            async () => { await api("POST", `/api/bookings/${row.ref}/cancel`); box.close(); toast("Booking cancelled"); await go(day); }),
        }, icon("trash-2"), "Cancel booking")));
  }

  function add(date = day, wanted = "") {
    if (!me.services.length) return toast("Add a service first, under My business.");
    const service = choose("Service", "service", me.services.map((s) => [s.name, `${s.name}, ${s.minutes} min`]), me.services[0].name);
    const when = field("Day", { name: "date", type: "date", value: date, required: true });
    const time = h("select", { name: "time", required: true });
    const load = async () => {
      const slots = await api("GET", `/api/times?${new URLSearchParams({
        service: service.querySelector("select").value, date: when.querySelector("input").value })}`).catch(() => []);
      const best = slots.find((s) => s >= wanted);
      time.replaceChildren(...(slots.length ? slots.map((s) => h("option", { value: s, selected: s === best }, s))
        : [h("option", { value: "" }, "Nothing free")]));
    };
    service.addEventListener("change", load);
    when.addEventListener("change", load);
    const box = dialog("Add a booking", form({}, [
      h("div", { class: "fields" }, service, when, h("label", {}, "Time", time)),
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

  heading.append(h("div", { class: "row" }, switcher,
    h("div", { class: "row nowrap stepper" }, h("button", { class: "square", onclick: step(-1), "aria-label": "Earlier" }, icon("chevron-left")), picker,
      h("button", { class: "square", onclick: step(1), "aria-label": "Later" }, icon("chevron-right"))),
    h("button", { class: "main", onclick: () => add() }, icon("plus"), "Add booking")));
  body.append(h("div", { class: "with-side" }, book, aside));
  await go(day);
  const timer = setInterval(async () => {
    if (document.hidden || document.querySelector("dialog")) return;
    try {
      Object.assign(me, await menu());
      await go(day);
    } catch { /* the next round tries again */ }
  }, 20000);
  return () => clearInterval(timer);
}

const CHANNEL = { chat: ["Website", "globe"], sms: ["Text message", "message-square"], phone: ["Phone call", "phone"] };
const status = (row) => row.status === "needs_human" ? h("span", { class: "tag warn" }, icon("hand"), "Needs you")
  : row.status === "human" ? h("span", { class: "tag" }, "You") : null;
const nameOf = (row) => row.name || row.contact || "New customer";

export async function chats({ body, heading, detail, menu }) {
  const list = h("div", { class: "list" });
  const thread = h("div", { class: "thread" });
  const about = h("aside", { class: "about" });
  let filter = "all";
  const find = h("input", { type: "search", placeholder: "Search chats", "aria-label": "Search chats", oninput: () => drawList() });
  const box = h("div", { class: `inbox ${detail ? "reading" : ""}` }, h("div", { class: "left" },
    h("div", { class: "tools" }, h("label", { class: "search" }, icon("search"), find),
      tabs("Which chats", [["all", "All"], ["needs", "Needs you"], ["booked", "Booked"]], "all", (id) => { filter = id; drawList(); })), list), thread, about);
  let open = detail ?? null;
  let shape = "";
  let rows = [];
  const show = (id) => { open = id; shape = ""; box.classList.add("reading"); drawList(); refresh().catch((e) => toast(e.message)); };

  function drawList() {
    const words = find.value.trim().toLowerCase();
    const shown = rows.filter((r) => (filter === "all" || (filter === "needs" ? r.status === "needs_human" : r.name))
      && `${nameOf(r)} ${r.contact ?? ""} ${r.last}`.toLowerCase().includes(words));
    list.replaceChildren(...(shown.length ? shown.map((row) => h("button", { "aria-current": row.id === open ? "true" : null, onclick: () => show(row.id) },
      face(row.name || row.contact), h("div", { class: "grow" },
        h("div", { class: "row between nowrap" }, h("b", { class: "line" }, nameOf(row)), h("small", {}, ago(row.updated_at))),
        h("div", { class: "row between nowrap" }, h("div", { class: "line muted" }, row.last), status(row)))))
      : [h("p", { class: "muted none" }, "No chats match.")]));
  }

  async function refresh() {
    rows = await api("GET", "/api/conversations");
    if (!rows.length) {
      body.replaceChildren(nothing("messages-square", "No chats yet", "Press Try your chat to have the first one yourself."));
      return;
    }
    if (!box.isConnected) body.replaceChildren(box);
    open ??= rows[0].id;
    drawList();
    const chat = await api("GET", `/api/conversations/${open}`);
    const now = `${chat.id}:${chat.messages.length}:${chat.status}:${chat.bookings.map((b) => b.status)}`;
    if (now !== shape) { shape = now; draw(chat); }
  }

  function draw(chat) {
    const typed = thread.querySelector("input")?.value ?? "";
    const name = nameOf({ ...chat, name: chat.bookings.at(-1)?.customer_name });
    const [channel, picture] = CHANNEL[chat.channel] ?? [chat.channel, "globe"];
    let last = 0;
    const talk = h("div", { class: "talk" }, chat.summary && h("details", { class: "inside" },
      h("summary", {}, icon("brain"), "Summary the AI keeps of the older messages"), h("p", {}, chat.summary)),
    chat.messages.map((m) => {
      const parts = [];
      if (m.created_at - last > 1800) parts.push(h("div", { class: "when" }, new Date(m.created_at * 1000).toLocaleString(undefined, { weekday: "short", hour: "2-digit", minute: "2-digit" })));
      last = m.created_at;
      parts.push(h("div", { class: `say ${m.sender === "customer" ? "me" : m.sender === "human" ? "person" : ""}` }, m.text));
      const run = chat.runs.find((r) => r.message_id === m.id);
      return parts.concat(run ? h("details", { class: "inside" }, h("summary", {}, icon("sparkles"), "What the AI did"), trail(run)) : []);
    }));
    const change = (to) => (event) => busy(event.currentTarget, async () => {
      await api("POST", `/api/conversations/${chat.id}/status/${to}`);
      await Promise.all([refresh(), menu()]);
    });
    const actions = [chat.status !== "human" && h("button", { class: chat.status === "needs_human" ? "main" : "", onclick: change("human") }, "Take over"),
      chat.status !== "ai" && h("button", { onclick: change("ai") }, chat.status === "human" ? "Hand back to AI" : "Mark as sorted")];
    thread.replaceChildren(
      h("header", { class: "row" },
        h("button", { class: "plain square back", "aria-label": "All chats", onclick: () => box.classList.remove("reading") }, icon("chevron-left")),
        h("div", { class: "grow" }, h("h2", { class: "line" }, name), h("small", { class: "line" }, channel)), h("div", { class: "row nowrap" }, actions)),
      chat.status === "needs_human" ? h("div", { class: "alert" }, icon("hand"), h("span", {}, h("b", {}, "Waiting for you. "), chat.reason)) : h("span", { hidden: true }),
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
      }, h("input", { "aria-label": "Reply", placeholder: "Reply yourself. The AI will then stay quiet.", required: true, value: typed, autocomplete: "off" }),
      h("button", { class: "main square", "aria-label": "Send" }, icon("send"))));
    talk.scrollTop = talk.scrollHeight;
    const contact = [...new Set([chat.contact, ...chat.bookings.flatMap((b) => [b.email, b.phone])].filter(Boolean))];
    about.replaceChildren(h("div", { class: "person" }, face(chat.bookings.at(-1)?.customer_name || chat.contact, "big"), h("h2", {}, name)),
      h("ul", { class: "lines" }, h("li", {}, icon(picture), channel), contact.map((c) => h("li", {}, icon(c.includes("@") ? "mail" : "phone"), h("span", {}, c)))),
      h("h3", {}, "Bookings from this chat"), ...(chat.bookings.length ? chat.bookings.map((b) => h("div", { class: `made ${b.status === "booked" ? "" : "off"}` }, h("b", {}, b.service_name), h("small", {}, b.when), h("small", {}, b.status === "booked" ? `Reference ${b.ref}` : "Cancelled")))
        : [h("p", { class: "muted" }, "None")]),
      h("h3", {}, "What the AI remembers"), chat.notes.length ? h("ul", { class: "remembers" }, chat.notes.map((n) => h("li", {}, n))) : h("p", { class: "muted" }, "Nothing yet. Notes are written a few minutes after a chat ends."));
  }

  heading.querySelector("h1").after(h("p", { class: "muted" }, "Everything customers said, and everything the AI answered"));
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
      h("b", {}, s.name), h("span", {}, s.detail)))),
    total > 0 && h("div", { class: "sizes" },
      h("b", {}, "What it read"), h("span"), h("b", {}, `${total.toLocaleString()} tokens`),
      run.context.map((c) => [h("span", {}, c.name),
        h("span", { class: "bar", style: { width: `${(c.tokens / most) * 100}%` } }), h("span", {}, c.tokens.toLocaleString())])));
}
