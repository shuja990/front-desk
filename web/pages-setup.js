// Setting up: business details, skills, data and connections.
import { api, badge, busy, choose, confirmThen, copy, dialog, face, field, form, h, icon, toast } from "./ui.js";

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
  return { list, button: h("button", { type: "button", onclick: () => add(blank).querySelector("input").focus() }, icon("plus"), addText) };
}
const read = (row, names) => Object.fromEntries(names.map((n) => [n, row.querySelector(`[data-name=${n}]`).value]));
const cell = (name, label, value, props = {}) =>
  h(props.rows ? "textarea" : "input", { "data-name": name, "aria-label": label, placeholder: label, value: String(value ?? ""), ...props });
const removeButton = (remove, what) => h("button", { type: "button", class: "plain square", onclick: remove, "aria-label": `Remove ${what}`, title: "Remove" }, icon("trash-2"));

export async function business({ me, body, heading, reload }) {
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
    const times = h("div", { class: "row" });
    const sync = () => times.replaceChildren(...(open.checked ? [from, "to", to] : [h("span", { class: "muted" }, "Closed")]));
    open.addEventListener("change", sync);
    sync();
    return { value: () => open.checked ? [from.value, to.value] : [], row: h("div", {}, h("label", { class: "check" }, open, name), times) };
  });

  // A small copy of the customer's chat that follows what you type.
  const colors = h("fieldset", { class: "colors" }, h("legend", {}, "Colour of your chat"), Object.entries(me.colors).map(([id, tone]) =>
    h("label", { title: id, style: { "--tone": tone } }, h("input", { type: "radio", name: "color", value: id, checked: id === p.color, "aria-label": id }), icon("check"))));
  const mini = h("div", { class: "mini", "aria-hidden": "true" });
  const sketch = () => {
    const now = Object.fromEntries(new FormData(settings));
    const faq = faqs.list.firstElementChild && read(faqs.list.firstElementChild, ["q", "a"]);
    mini.style.setProperty("--brand", me.colors[now.color]);
    mini.replaceChildren(h("header", {}, face(now.name), h("div", { class: "grow" }, h("b", {}, now.name || "Your business"), h("small", {}, "AI assistant"))),
      h("div", {}, h("div", { class: "say" }, now.greeting || `Hello, this is the assistant for ${now.name}. I can answer questions and book you in.`),
        faq?.q && faq.a && [h("div", { class: "say me" }, faq.q), h("div", { class: "say" }, faq.a)]));
  };
  const part = (id, picture, title, hint, ...content) => h("section", { class: "card stack", id: `part-${id}` },
    h("div", { class: "row nowrap" }, badge(picture), h("div", {}, h("h2", {}, title), h("small", {}, hint))), content);
  const PARTS = [["about", "About"], ["look", "Look and voice"], ["services", "Services"], ["hours", "Opening hours"], ["faqs", "Questions"], ["safety", "Emergencies and memory"]];

  const settings = form({ id: "settings", oninput: () => sketch() }, [
    part("about", "store", "About", "The basics, used in almost every answer",
      h("div", { class: "fields" }, field("Business name", { name: "name", value: me.name, required: true }),
        field("Kind of business", { name: "type", value: p.type, placeholder: "Hair salon" })),
      field("Describe it for the AI", { name: "about", rows: 3, value: p.about }, "Anything a new receptionist would need to know"),
      h("div", { class: "fields" }, field("Address", { name: "address", value: p.address }), field("Phone", { name: "phone", value: p.phone }))),
    part("look", "smile", "Look and voice", "How your assistant looks and sounds to customers", colors,
      h("div", { class: "fields" }, field("First message", { name: "greeting", value: p.greeting, placeholder: "Hello, how can I help?" }),
        field("Tone", { name: "tone", value: p.tone }))),
    part("services", "sparkles", "Services", "What can be booked. The AI only offers what is on this list",
      h("div", { class: "line-item heads", "aria-hidden": "true" }, ["Name", "Minutes", "Price", "Description", ""].map((t) => h("small", {}, t))), services.list, h("div", { class: "row" }, services.button)),
    part("hours", "clock", "Opening hours", "Bookings are only offered inside these times", h("div", { class: "hours" }, hours.map((x) => x.row)),
      h("div", { class: "fields" },
        choose("Time zone", "timezone", Intl.supportedValuesOf("timeZone").concat(p.timezone).filter((z, i, all) => all.indexOf(z) === i).map((z) => [z, z.replaceAll("_", " ")]), p.timezone),
        field("Customers at the same time", { name: "capacity", type: "number", min: "1", max: "100", value: String(p.capacity) }, "For example, how many staff or chairs"))),
    part("faqs", "message-square", "Questions people ask", "The AI picks out the ones that fit each message", faqs.list, h("div", { class: "row" }, faqs.button)),
    part("safety", "shield-check", "Emergencies and memory", "What must always go right",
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
  });
  settings.lastElementChild.classList.add("savebar");
  sketch();
  heading.querySelector("h1").after(h("p", { class: "muted" }, "What a new receptionist would need to know on the first day"));
  body.append(h("nav", { class: "jump", "aria-label": "On this page" }, PARTS.map(([id, text]) =>
    h("a", { href: "#business", onclick: (e) => { e.preventDefault(); document.getElementById(`part-${id}`).scrollIntoView({ behavior: "smooth" }); } }, text))),
  h("div", { class: "with-side" }, settings, h("div", { class: "preview" }, h("small", {}, "What customers see"), mini)));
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
  const PICTURE = { "Handle a complaint": "hand", "Move or cancel a booking": "rotate-ccw", "Help choose a service": "sparkles", "Running late or missed it": "clock" };
  heading.querySelector("h1").after(h("p", { class: "muted" }, "Short guides for tricky moments. The AI sees the titles, and opens a guide only when it fits"));
  heading.append(h("button", { class: "main", onclick: () => edit() }, icon("plus"), "New skill"));
  body.append(h("div", { class: "tiles" }, list.map((s) => h("section", { class: "card tile" },
    h("div", { class: "row between" }, badge(PICTURE[s.name] ?? "graduation-cap"), h("span", { class: `tag ${s.id ? "good" : "quiet"}` }, s.id ? "Yours" : "Built in")),
    h("h2", {}, s.name), h("p", { class: "muted" }, s.when), h("details", {}, h("summary", { class: "muted" }, "Show steps"), h("p", { class: "steps-text" }, s.steps)),
    h("div", { class: "row" }, h("button", { onclick: () => edit(s) }, icon("pencil"), "Edit"),
      s.id && h("button", { class: "plain danger", onclick: () => confirmThen("Remove this skill?", "If it replaced a built in one, the built in one comes back.", "Remove skill",
        async () => { await api("DELETE", `/api/skills/${s.id}`); reload(); }) }, "Remove"))))));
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
  const button = h("button", { type: "button", onclick: () => input.click() }, icon("upload"), text);
  return h("span", {}, button, input);
};

export async function data({ body, heading, reload }) {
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

  const intro = (picture, title, text) => h("div", { class: "row nowrap" }, badge(picture), h("div", {}, h("h2", {}, title), h("p", { class: "muted" }, text)));
  const PICTURE = { file: "table", postgres: "database", mcp: "plug" };
  heading.querySelector("h1").after(h("p", { class: "muted" }, "Give the AI your own facts to look things up in"));
  body.append(
    h("section", { class: "card stack" }, intro("file-text", "Documents", "Price lists, policies, guides. The AI searches them before it answers."),
      all.documents.length > 0 && h("div", {}, all.documents.map((d) => h("div", { class: "asset" }, icon("file-text"), h("b", { class: "grow line" }, d.name),
        h("button", { class: "plain danger", onclick: () => confirmThen("Remove this document?", `The AI will stop using ${d.name}.`, "Remove document",
          async () => { await api("DELETE", `/api/documents/${d.id}`); reload(); }) }, "Remove")))),
      h("div", { class: "row" }, upload("Upload a PDF or text file", ".pdf,.txt,.md", "/api/documents", () => { toast("Document added"); reload(); }))),
    h("section", { class: "card stack" }, intro("database", "Tables and tools", "Stock, staff, products or your own systems. You choose exactly what the AI may use, and it can only read tables."),
      all.sources.length > 0 && h("div", {}, all.sources.map((s) => h("div", { class: "asset" }, icon(PICTURE[s.kind]),
        h("div", { class: "grow" }, h("div", { class: "row" }, h("b", {}, s.name), h("span", { class: "tag quiet" }, KIND[s.kind])), h("small", {}, uses(s))),
        h("button", { onclick: (e) => busy(e.currentTarget, () => pick(s.id)) }, "Choose"),
        h("button", { class: "plain square", "aria-label": `Disconnect ${s.name}`, title: "Disconnect", onclick: () => confirmThen("Disconnect this?", `The AI will stop using ${s.name}.`, "Disconnect",
          async () => { await api("DELETE", `/api/sources/${s.id}`); reload(); }) }, icon("trash-2"))))),
      h("div", { class: "row" },
        upload("Upload a CSV or SQLite file", ".csv,.db,.sqlite,.sqlite3", "/api/sources/file", async ({ id }) => { await reload(); await pick(id); }),
        h("button", { onclick: () => connect("postgres", "Connect PostgreSQL", [
          field("Name", { name: "name", required: true, placeholder: "Shop database" }),
          field("Address", { name: "url", type: "password", required: true, placeholder: "postgresql://user:password@host:5432/name" }, "Use a database user that can only read")]) }, icon("database"), "Connect PostgreSQL"),
        h("button", { onclick: () => connect("mcp", "Connect an MCP server", [
          field("Name", { name: "name", required: true, placeholder: "Booking system" }),
          field("Address", { name: "url", type: "url", required: true, placeholder: "https://example.com/mcp" }),
          field("Access token", { name: "token", type: "password" }, "Leave empty if it does not need one")]) }, icon("plug"), "Connect an MCP server"))));
}

export async function connections({ me, body, heading, reload }) {
  const c = me.connections;
  let box = null;   // the open window
  const state = (on) => h("span", { class: `tag ${on ? "good" : on === false ? "warn" : "quiet"}` }, on && icon("check"),
    on === "ready" ? "Ready to use" : on ? "Connected" : on === false ? "Not online yet" : "Not connected");
  const tile = (picture, title, on, text, ...content) => h("section", { class: "card tile" },
    h("div", { class: "row between" }, badge(picture), state(on)), h("h2", {}, title), h("p", { class: "muted" }, text),
    h("div", {}, h("button", { onclick: () => { box = dialog(title, content); } }, on === "ready" || on === false ? "Show me how" : on ? "Change" : "Connect")));
  const off = (kind, what) => c[kind] && h("button", { type: "button", class: "danger", onclick: () => confirmThen(`Disconnect ${what}?`, "You can connect it again at any time.", "Disconnect",
    async () => { await api("DELETE", `/api/connections/${kind}`); box?.close(); reload(); }) }, "Disconnect");
  const save = (kind, text) => async (values) => {
    const reply = await api("PUT", `/api/connections/${kind}`, values);
    toast(typeof text === "function" ? text(reply) : text);
    box?.close();
    reload();
  };
  const link = (label, url, hint) => h("div", { class: "stack tight" }, h("h3", {}, label), hint && h("small", {}, hint),
    h("div", { class: "copy" }, h("code", {}, url), h("button", { type: "button", class: "plain square", "aria-label": `Copy: ${label}`, onclick: () => copy(url) }, icon("copy"))));
  const renew = (kind, text) => h("button", { type: "button", onclick: () => confirmThen("Make a new link?", text, "Make a new link",
    async () => { await api("POST", `/api/links/${kind}/new`); box?.close(); reload(); }) }, "Make a new link");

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
    body.append(h("div", { class: "note" }, icon("globe"), h("p", {}, "This copy runs on your own computer, so Claude, Twilio and online calendars cannot reach it yet. "
      + "Those links start working once it is online. The README explains how.")));
  }
  heading.querySelector("h1").after(h("p", { class: "muted" }, "Plug in the services you already use. Keys are stored encrypted and never shown again"));
  const brain = [h("p", { class: "muted" }, "You pay the AI company directly for what you use."),
    form({}, [h("div", { class: "fields" }, provider, key), h("div", { class: "row" }, check,
      h("a", { class: "button", href: "/openrouter/login" }, "Log in with OpenRouter instead")),
    h("div", { class: "fields" }, model, small), names], "Save AI", save("ai", "AI saved")), off("ai", "the AI")];
  body.append(
    h("section", { class: "card big-tile" }, badge("brain", c.ai ? "" : "bell"),
      h("div", {}, h("h2", {}, c.ai ? `${me.providers[c.ai.provider].name} is answering` : "Give your desk a brain"),
        h("p", { class: "muted" }, c.ai ? `${c.ai.model}${c.ai.small_model ? `, with ${c.ai.small_model} for small jobs` : ""}. Key ${c.ai.key}`
          : "Right now it follows simple demo rules. Connect Claude, OpenAI, Google or OpenRouter for real answers.")),
      h("button", { class: c.ai ? "" : "main", onclick: () => { box = dialog("AI", brain); } }, c.ai ? "Change AI" : "Connect an AI")),
    h("div", { class: "tiles" },
      tile("mail", "Email", c.email, "Sends confirmations and reminders from your own address.",
        form({}, [h("div", { class: "fields" },
          field("Mail server", { name: "host", required: true, value: c.email?.host, placeholder: "smtp.gmail.com" }),
          choose("Port", "port", [["587", "587"], ["465", "465"], ["2525", "2525"]], String(c.email?.port ?? 587))),
        h("div", { class: "fields" }, field("User name", { name: "user", required: true, value: c.email?.user, autocomplete: "off" }),
          field("Password", { name: "password", type: "password", required: true, autocomplete: "off" }, "Gmail needs an app password")),
        field("Send from", { name: "sender", type: "email", required: true, value: c.email?.from }),
        h("p", { class: "muted" }, "Using Resend? The server is smtp.resend.com, the user name is resend, and the password is your API key.")], "Save email",
        (v) => save("email", "Email connected")({ ...v, port: Number(v.port) })), off("email", "email")),
      tile("phone", "Phone calls", c.twilio, "The AI answers your phone, books people in and makes reminder calls, through Twilio.",
        c.twilio?.trouble && h("div", { class: "note" }, icon("triangle-alert"), h("p", {}, h("b", {}, "The natural voice did not start on the last call, so a plainer one was used. "),
          `Twilio said: ${c.twilio.trouble}. Usually this means the AI features in step 2 are not switched on.`)),
        h("ol", { class: "steps-list" },
          h("li", {}, "Open an account at ", h("a", { href: "https://www.twilio.com", target: "_blank", rel: "noopener" }, "twilio.com"), " and buy a phone number that can take calls. Twilio charges for the number and for each minute."),
          h("li", {}, "In Twilio, open the Voice settings and accept the “Predictive and Generative AI/ML Features Addendum”. This switches on the natural voice."),
          h("li", {}, "Copy these from the front page of your Twilio account:")),
        form({}, [h("div", { class: "fields" }, field("Account SID", { name: "sid", required: true, value: c.twilio?.sid, placeholder: "AC..." }),
          field("Auth token", { name: "token", type: "password", required: true, autocomplete: "off" }),
          field("Your Twilio number", { name: "number", type: "tel", required: true, value: c.twilio?.number, placeholder: "+15551234567" }),
          field("Pass calls to", { name: "person", type: "tel", value: c.twilio?.person, placeholder: "+15557654321" }, "Optional. Rings when a caller asks for a person, in opening hours only")),
        h("p", { class: "muted" }, local ? "Twilio cannot reach this copy until it is online, so calls will not work yet." : "Saving points this number's calls to your AI, instead of wherever they go now.")],
        "Save phone", save("twilio", (r) => r.linked ? "Connected. Ring your number to try it." : local ? "Saved. Calls work once this is online."
          : "Saved. Now paste the address below into Twilio.")),
        c.twilio && [h("details", {}, h("summary", {}, "Set up the number by hand"), link("Address for calls", me.links.voice, "In Twilio, open your number and paste this under “A call comes in”.")),
          me.links.sms && link("Address for texts", me.links.sms, "Paste this under “A message comes in”."), off("twilio", "the phone")]),
      tile("calendar-days", "Calendar", c.calendar, "Blocks times when you are busy, and shows bookings in Google, Outlook or Apple.",
        form({}, [field("Block times when you are busy", { name: "url", type: "password", required: true, placeholder: c.calendar ? "Saved" : "https://calendar.google.com/calendar/ical/..." },
          "Paste your calendar's private iCal address. It is checked every 10 minutes.")], "Save calendar",
        save("calendar", (r) => `Calendar connected. ${r.busy} busy times found.`)),
        link("See bookings in your calendar", me.links.calendar, "Subscribe to this address. Some calendars only refresh every few hours."),
        h("div", { class: "row" }, renew("calendar", "The old address stops working at once."), off("calendar", "this calendar"))),
      tile("bot", "Use it from Claude", !local && "ready", "This is your own MCP server. Ask Claude things like “Who is booked tomorrow?”",
        h("p", {}, "In Claude, open Settings, then Connectors, and add this address as a custom connector. Other apps that support MCP work too."),
        link("Connector address", me.links.connector, "Keep it private. Anyone with it can see and change your bookings."),
        h("div", { class: "row" }, renew("connector", "The old address stops working at once, so you will need to add the new one in Claude."))),
      h("a", { class: "card tile", href: "#share" }, h("div", { class: "row between" }, badge("globe")),
        h("h2", {}, "Website button and link"), h("p", { class: "muted" }, "How customers reach your assistant."), h("div", {}, h("span", { class: "button" }, "Open Share"))),
      h("a", { class: "card tile", href: "#data" }, h("div", { class: "row between" }, badge("database")),
        h("h2", {}, "Databases and MCP"), h("p", { class: "muted" }, "Files, PostgreSQL and your own tools live on the Data page."), h("div", {}, h("span", { class: "button" }, "Open Data")))));
}
