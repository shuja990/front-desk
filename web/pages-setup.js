// Setting up: business details, skills, data and connections.
import { api, busy, choose, confirmThen, copy, dialog, field, form, h, toast } from "./ui.js";

const DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];

/** A list where rows can be added and removed. */
function rows(items, draw, blank, addText) {
  const list = h("div", { class: "stack" });
  const add = (item) => {
    const row = draw(item, () => row.remove());
    list.append(row);
    return row;
  };
  items.forEach(add);
  return { list, button: h("button", { type: "button", onclick: () => add(blank).querySelector("input").focus() }, addText) };
}
const read = (row, names) => Object.fromEntries(names.map((n) => [n, row.querySelector(`[data-name=${n}]`).value]));
const cell = (name, label, value, props = {}) =>
  h(props.rows ? "textarea" : "input", { "data-name": name, "aria-label": label, placeholder: label, value: String(value ?? ""), ...props });
const removeButton = (remove, what) => h("button", { type: "button", class: "plain danger", onclick: remove, "aria-label": `Remove ${what}` }, "Remove");

export async function business({ me, body, reload }) {
  const p = me.profile;
  const services = rows(me.services, (s, remove) => h("div", { class: "line-item" },
    cell("name", "Service name", s.name, { required: true }), cell("minutes", "Minutes", s.minutes, { type: "number", min: "5", max: "720", required: true }),
    cell("price", "Price", s.price), cell("description", "Short description", s.description), removeButton(remove, "service")),
  { minutes: 30 }, "Add a service");
  const faqs = rows(p.faqs, (f, remove) => h("div", { class: "stack tight" },
    h("div", { class: "row" }, h("div", { style: { flex: "1" } }, cell("q", "Question", f.q, { required: true })), removeButton(remove, "question")),
    cell("a", "Answer", f.a, { rows: 2, required: true })), {}, "Add a question");
  const hours = DAYS.map((name, i) => {
    const span = p.hours[i];
    const open = h("input", { type: "checkbox", checked: span.length > 0, "aria-label": `Open on ${name}` });
    const from = h("input", { type: "time", value: span[0] ?? "09:00", "aria-label": `${name} opens` });
    const to = h("input", { type: "time", value: span[1] ?? "17:00", "aria-label": `${name} closes` });
    const times = h("div", { class: "row" }, from, "to", to);
    const sync = () => { times.style.visibility = open.checked ? "visible" : "hidden"; };
    open.addEventListener("change", sync);
    sync();
    return { value: () => open.checked ? [from.value, to.value] : [], row: [h("label", { class: "check" }, open, name), times] };
  });

  body.append(form({}, [
    h("section", { class: "card stack" }, h("h2", {}, "About"),
      h("div", { class: "fields" }, field("Business name", { name: "name", value: me.name, required: true }),
        field("Kind of business", { name: "type", value: p.type, placeholder: "Hair salon" })),
      field("Describe it for the AI", { name: "about", rows: 3, value: p.about }, "Anything a new receptionist would need to know"),
      h("div", { class: "fields" }, field("Address", { name: "address", value: p.address }), field("Phone", { name: "phone", value: p.phone })),
      h("div", { class: "fields" }, field("First message", { name: "greeting", value: p.greeting, placeholder: "Hello, how can I help?" }),
        field("Tone", { name: "tone", value: p.tone }))),
    h("section", { class: "card stack" }, h("h2", {}, "Services"),
      h("div", { class: "line-item heads", "aria-hidden": "true" }, ["Name", "Minutes", "Price", "Description", ""].map((t) => h("small", {}, t))), services.list, h("div", { class: "row" }, services.button)),
    h("section", { class: "card stack" }, h("h2", {}, "Opening hours"), h("div", { class: "hours" }, hours.map((x) => x.row)),
      h("div", { class: "fields" },
        choose("Time zone", "timezone", Intl.supportedValuesOf("timeZone").concat(p.timezone).filter((z, i, all) => all.indexOf(z) === i).map((z) => [z, z.replaceAll("_", " ")]), p.timezone),
        field("Customers at the same time", { name: "capacity", type: "number", min: "1", max: "100", value: String(p.capacity) }, "For example, how many staff or chairs"))),
    h("section", { class: "card stack" }, h("h2", {}, "Questions people ask"), faqs.list, h("div", { class: "row" }, faqs.button)),
    h("section", { class: "card stack" }, h("h2", {}, "Emergencies and memory"),
      field("Words that mean it is urgent", { name: "emergency_words", value: p.emergency_words }, "Separate with commas. Common ones, like chest pain, are already covered."),
      field("What to say then", { name: "emergency_message", rows: 2, value: p.emergency_message }, "Sent exactly as written, and you are alerted"),
      h("label", { class: "check" }, h("input", { type: "checkbox", name: "remember", checked: p.remember }),
        h("span", {}, "Remember returning customers", h("br"), h("small", {}, "Keeps short notes such as “prefers mornings”. Never health or payment details.")))),
  ], "Save changes", async (data) => {
    await api("PUT", "/api/services", [...services.list.children].map((r) => {
      const s = read(r, ["name", "minutes", "price", "description"]);
      return { ...s, minutes: Number(s.minutes) };
    }));
    const { name, ...rest } = data;
    await api("PUT", "/api/business", { name, profile: { ...rest, capacity: Number(rest.capacity), remember: Boolean(rest.remember),
      hours: hours.map((x) => x.value()), faqs: [...faqs.list.children].map((r) => read(r, ["q", "a"])) } });
    toast("Changes saved");
    reload();
  }));
}

export async function skills({ body, heading, reload }) {
  const list = await api("GET", "/api/skills");
  const edit = (skill = {}) => {
    const box = dialog(skill.name ? "Edit skill" : "New skill", form({}, [
      field("Title", { name: "name", value: skill.name, required: true, maxlength: "80", readonly: Boolean(skill.name), placeholder: "Insurance questions" }),
      field("When to use it", { name: "when", value: skill.when, required: true, maxlength: "200", placeholder: "The customer asks if we take their insurance" }),
      field("Steps", { name: "steps", rows: 9, value: skill.steps, required: true, maxlength: "2500" }, "Write it as you would for a new member of staff"),
    ], "Save skill", async (data) => { await api("POST", "/api/skills", data); box.close(); toast("Skill saved"); reload(); }));
  };
  heading.append(h("button", { class: "main", onclick: () => edit() }, "New skill"));
  body.append(h("p", { class: "muted" }, "Short guides for tricky situations. The AI sees the titles, and opens a guide only when it fits."),
    ...list.map((s) => h("section", { class: "card stack tight" },
      h("div", { class: "row between" }, h("h2", {}, s.name), h("div", { class: "row" },
        !s.id && h("span", { class: "tag" }, "Built in"),
        h("button", { onclick: () => edit(s) }, "Edit"),
        s.id && h("button", { class: "danger", onclick: () => confirmThen("Remove this skill?", "If it replaced a built in one, the built in one comes back.", "Remove skill",
          async () => { await api("DELETE", `/api/skills/${s.id}`); reload(); }) }, "Remove"))),
      h("p", {}, s.when), h("details", {}, h("summary", { class: "muted" }, "Show steps"), h("p", { style: { whiteSpace: "pre-wrap", marginTop: "8px" } }, s.steps)))));
}

const upload = (text, accept, path, after) => {
  const input = h("input", { type: "file", accept, hidden: true, onchange: () => {
    const [file] = input.files;
    if (!file) return;
    const data = new FormData();
    data.append("file", file);
    busy(button, async () => after(await api("POST", path, data)));
    input.value = "";
  } });
  const button = h("button", { type: "button", onclick: () => input.click() }, text);
  return h("span", {}, button, input);
};

export async function data({ body, reload }) {
  const all = await api("GET", "/api/data");
  const KIND = { file: "Uploaded table", postgres: "PostgreSQL", mcp: "MCP server" };

  async function pick(id) {
    const s = await api("GET", `/api/sources/${id}`);
    const boxes = [];
    const tick = (group, value, text, hint) => {
      const input = h("input", { type: "checkbox", checked: (s.allowed[group] ?? []).includes(value) });
      boxes.push({ group, value, input });
      return h("label", { class: "check" }, input, h("span", {}, text, hint && [h("br"), h("small", {}, hint)]));
    };
    const groups = s.kind === "mcp" ? [h("div", { class: "stack" }, s.tools.map((t) => tick("tools", t.name, t.name, t.description)))]
      : Object.entries(s.tables).map(([table, columns]) => h("div", { class: "stack tight" }, h("h3", {}, table), columns.map((c) => tick(table, c, c))));
    const box = dialog(`What may the AI use from ${s.name}?`,
      h("p", { class: "muted" }, s.kind === "mcp" ? "Customers can trigger these tools by chatting. Tick only the ones that are safe for anyone to use."
        : "Customers may see anything you tick, so leave out private columns."),
      form({}, groups.length ? groups : [h("p", {}, "Nothing found here.")], "Save choice", async () => {
        const allowed = {};
        for (const b of boxes) if (b.input.checked) (allowed[b.group] ??= []).push(b.value);
        await api("PUT", `/api/sources/${id}`, allowed);
        box.close();
        toast("Choice saved");
        reload();
      }));
  }
  const connect = (kind, title, fields) => {
    const box = dialog(title, form({}, fields, "Connect", async (values) => {
      const { id } = await api("POST", "/api/sources", { kind, ...values });
      box.close();
      await reload();
      await pick(id);
    }));
  };
  const uses = (s) => {
    const names = s.kind === "mcp" ? s.allowed.tools ?? [] : Object.keys(s.allowed);
    return names.length ? `AI may use: ${names.join(", ")}` : "Nothing is shared with the AI yet";
  };

  body.append(
    h("section", { class: "card stack" },
      h("div", {}, h("h2", {}, "Documents"), h("p", { class: "muted" }, "Price lists, policies, guides. The AI searches them before it answers.")),
      all.documents.map((d) => h("div", { class: "row between" }, h("span", {}, d.name),
        h("button", { class: "danger", onclick: () => confirmThen("Remove this document?", `The AI will stop using ${d.name}.`, "Remove document",
          async () => { await api("DELETE", `/api/documents/${d.id}`); reload(); }) }, "Remove"))),
      h("div", { class: "row" }, upload("Upload a PDF or text file", ".pdf,.txt,.md", "/api/documents", () => { toast("Document added"); reload(); }))),
    h("section", { class: "card stack" },
      h("div", {}, h("h2", {}, "Tables and tools"), h("p", { class: "muted" }, "Stock, staff, products or your own systems. You choose exactly what the AI may use, and it can only read tables.")),
      all.sources.map((s) => h("div", { class: "row between" },
        h("div", {}, h("b", {}, s.name), " ", h("span", { class: "tag" }, KIND[s.kind]), h("br"), h("small", {}, uses(s))),
        h("div", { class: "row" }, h("button", { onclick: (e) => busy(e.currentTarget, () => pick(s.id)) }, "Choose"),
          h("button", { class: "danger", onclick: () => confirmThen("Disconnect this?", `The AI will stop using ${s.name}.`, "Disconnect",
            async () => { await api("DELETE", `/api/sources/${s.id}`); reload(); }) }, "Disconnect")))),
      h("div", { class: "row" },
        upload("Upload a CSV or SQLite file", ".csv,.db,.sqlite,.sqlite3", "/api/sources/file", async ({ id }) => { await reload(); await pick(id); }),
        h("button", { onclick: () => connect("postgres", "Connect PostgreSQL", [
          field("Name", { name: "name", required: true, placeholder: "Shop database" }),
          field("Address", { name: "url", type: "password", required: true, placeholder: "postgresql://user:password@host:5432/name" }, "Use a database user that can only read")]) }, "Connect PostgreSQL"),
        h("button", { onclick: () => connect("mcp", "Connect an MCP server", [
          field("Name", { name: "name", required: true, placeholder: "Booking system" }),
          field("Address", { name: "url", type: "url", required: true, placeholder: "https://example.com/mcp" }),
          field("Access token", { name: "token", type: "password" }, "Leave empty if it does not need one")]) }, "Connect an MCP server"))));
}

export async function connections({ me, body, reload }) {
  const c = me.connections;
  const section = (title, connected, text, ...content) => h("section", { class: "card stack" },
    h("div", { class: "row between" }, h("h2", {}, title), h("span", { class: `tag ${connected ? "good" : ""}` }, connected === "ready" ? "Ready to use" : connected ? "Connected" : connected === false ? "Not online yet" : "Not connected")),
    h("p", { class: "muted" }, text), content);
  const off = (kind, what) => c[kind] && h("button", { type: "button", class: "danger", onclick: () => confirmThen(`Disconnect ${what}?`, "You can connect it again at any time.", "Disconnect",
    async () => { await api("DELETE", `/api/connections/${kind}`); reload(); }) }, "Disconnect");
  const save = (kind, text) => async (values) => {
    const reply = await api("PUT", `/api/connections/${kind}`, values);
    toast(typeof text === "function" ? text(reply) : text);
    reload();
  };
  const link = (label, url, hint) => h("div", { class: "stack tight" }, h("h3", {}, label), hint && h("small", {}, hint),
    h("div", { class: "row" }, h("code", {}, url), h("button", { type: "button", onclick: () => copy(url) }, "Copy")));
  const renew = (kind, text) => h("button", { type: "button", onclick: () => confirmThen("Make a new link?", text, "Make a new link",
    async () => { await api("POST", `/api/links/${kind}/new`); reload(); }) }, "Make a new link");

  // AI
  const provider = choose("AI company", "provider", Object.entries(me.providers).map(([id, x]) => [id, x.name]), c.ai?.provider ?? "anthropic");
  const pick = provider.querySelector("select");
  const key = field("API key", { name: "key", type: "password", autocomplete: "off" });
  const keyInput = key.querySelector("input");
  const where = h("small");
  key.append(where);
  const names = h("datalist", { id: "models" });
  const model = field("Model", { name: "model", required: true, list: "models", value: c.ai?.model ?? "" }, "The AI that talks to customers");
  const small = field("Model for small jobs", { name: "small_model", list: "models", value: c.ai?.small_model ?? "" }, "Sorting and notes. Empty means the same model. A cheaper one saves money.");
  const sync = (first) => {
    const info = me.providers[pick.value];
    const saved = c.ai?.provider === pick.value;
    where.replaceChildren(h("a", { href: info.keys, target: "_blank", rel: "noopener" }, `Get a ${info.name} key`));
    keyInput.placeholder = saved ? `Saved, ${c.ai.key}` : "Paste your key";
    if (!first || !c.ai) {
      model.querySelector("input").value = saved ? c.ai.model : info.model;
      small.querySelector("input").value = saved ? c.ai.small_model : "";
      names.replaceChildren();
    }
  };
  pick.addEventListener("change", () => sync(false));
  sync(true);
  const check = h("button", { type: "button", onclick: (event) => busy(event.currentTarget, async () => {
    const found = await api("POST", "/api/ai/models", { provider: pick.value, key: keyInput.value });
    names.replaceChildren(...found.map((m) => h("option", { value: m })));
    toast(`The key works. ${found.length} models to choose from.`);
  }) }, "Check key and list models");

  const local = /^https?:\/\/(localhost|127\.)/.test(me.links.chat);
  if (local) {
    body.append(h("p", { class: "card" }, "This copy runs on your own computer, so Claude, Twilio and online calendars cannot reach it yet. "
      + "Those links start working once it is online. The README explains how."));
  }
  body.append(
    section("AI", c.ai, "The brain behind your desk. You pay the AI company directly for what you use.",
      form({}, [h("div", { class: "fields" }, provider, key), h("div", { class: "row" }, check,
        h("a", { class: "button", href: "/openrouter/login" }, "Log in with OpenRouter instead")),
      h("div", { class: "fields" }, model, small), names], "Save AI", save("ai", "AI saved")), off("ai", "the AI")),
    section("Use it from Claude", !local && "ready", "Add this as a custom connector in Claude, then ask things like “Who is booked tomorrow?”",
      link("Connector address", me.links.connector, "Keep it private. Anyone with it can see and change your bookings."),
      h("div", { class: "row" }, renew("connector", "The old address stops working at once, so you will need to add the new one in Claude."))),
    section("Calendar", c.calendar, "Works with Google, Outlook and Apple calendars.",
      link("See bookings in your calendar", me.links.calendar, "Subscribe to this address. Some calendars only refresh every few hours."),
      form({}, [field("Block times when you are busy", { name: "url", type: "password", required: true, placeholder: c.calendar ? "Saved" : "https://calendar.google.com/calendar/ical/..." },
        "Paste your calendar's private iCal address. It is checked every 10 minutes.")], "Save calendar",
      save("calendar", (r) => `Calendar connected. ${r.busy} busy times found.`)),
      h("div", { class: "row" }, renew("calendar", "The old address stops working at once."), off("calendar", "this calendar"))),
    section("Email", c.email, "Sends confirmations and reminders from your own address.",
      form({}, [h("div", { class: "fields" },
        field("Mail server", { name: "host", required: true, value: c.email?.host, placeholder: "smtp.gmail.com" }),
        choose("Port", "port", [["587", "587"], ["465", "465"], ["2525", "2525"]], String(c.email?.port ?? 587))),
      h("div", { class: "fields" }, field("User name", { name: "user", required: true, value: c.email?.user, autocomplete: "off" }),
        field("Password", { name: "password", type: "password", required: true, autocomplete: "off" }, "Gmail needs an app password")),
      field("Send from", { name: "sender", type: "email", required: true, value: c.email?.from })], "Save email",
      (v) => save("email", "Email connected")({ ...v, port: Number(v.port) })), off("email", "email")),
    section("Texts and calls", c.twilio, "Uses a Twilio phone number. Twilio charges for each text and minute.",
      form({}, [h("div", { class: "fields" }, field("Account SID", { name: "sid", required: true, value: c.twilio?.sid, placeholder: "AC..." }),
        field("Auth token", { name: "token", type: "password", required: true, autocomplete: "off" }),
        field("Phone number", { name: "number", required: true, value: c.twilio?.number, placeholder: "+15551234567" }))], "Save Twilio", save("twilio", "Twilio connected")),
      c.twilio && [link("For calls", me.links.voice, "In Twilio, open your number and paste this under “A call comes in”."),
        link("For texts", me.links.sms, "Paste this under “A message comes in”.")], off("twilio", "Twilio")),
    section("Your website", !local && "ready", "Puts a chat button on your site.",
      link("Paste this before </body>", me.embed), link("Or share your chat page", me.links.chat)));
}
