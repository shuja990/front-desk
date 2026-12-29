import { api, badge, dialog, face, field, form, h, icon } from "./ui.js";

// Made up examples, one for each kind of business you can start from.
const SHOPS = {
  salon: {
    name: "Willow Hair", kind: "hair salon", color: "#7a2459", day: "Saturday", service: "Haircut", who: "Leah Moss",
    chat: ["Any space Saturday morning?", "Yes, a haircut is free at 09:15 or 10:30. Which suits you?", "10:30 please. I'm Leah Moss"],
    book: [["09:00", "Sofia Marin", "Blow dry"], ["10:30"], ["11:30", "Grace Okoye", "Colour"], ["13:30"]],
  },
  dental: {
    name: "Bright Dental", kind: "dentist", color: "#1d3a8a", day: "Monday", service: "Check-up", who: "Sam Carter",
    chat: ["Do you see children? My son is six", "Yes, from age three. A check-up is $60. Monday at 15:30 is free.", "Perfect, book it for Sam Carter"],
    book: [["13:30", "Omar Aziz", "Filling"], ["14:30"], ["15:30"], ["16:00", "Priya Nair", "Cleaning"]],
  },
  garage: {
    name: "Hill Street Garage", kind: "garage", color: "#a8401f", day: "Thursday", service: "Brake check", who: "Dan Webb",
    chat: ["My brakes are squeaking. Can someone look?", "Yes, a brake check is $25 and takes 30 minutes. Thursday at 08:30?", "Great. Dan Webb"],
    book: [["08:30"], ["09:00", "Ines Costa", "Full service"], ["11:00", "Ali Khan", "Tyre change"], ["12:00"]],
  },
  tutor: {
    name: "Clear Maths", kind: "tutor", color: "#25603a", day: "Wednesday", service: "Trial lesson", who: "Mia Chen",
    chat: ["Is the first lesson really free?", "Yes, the 30 minute trial costs nothing. Wednesday at 17:00 is open.", "Yes please, for Mia Chen"],
    book: [["16:00", "Noah Price", "Maths lesson"], ["17:00"], ["17:30", "Ella Brandt", "English lesson"], ["18:30"]],
  },
};
const $ = (id) => document.getElementById(id);
let chosen = "salon";

function open(id) {
  chosen = id;
  const s = SHOPS[id];
  const at = s.chat[1].match(/10:30|15:30|08:30|17:00/)[0];
  for (const b of $("street").children) b.setAttribute("aria-pressed", String(b.dataset.shop === id));
  $("story").textContent = `Tuesday night at the ${s.kind}`;
  $("told").textContent = `${s.name} has been closed for hours. ${s.who.split(" ")[0]}'s booking is made anyway, and it is waiting in the book in the morning.`;
  $("phone").style.setProperty("--brand", s.color);
  $("book").style.setProperty("--brand", s.color);
  const lines = [...s.chat.map((text, i) => h("div", { class: `say ${i % 2 ? "" : "me"}` }, text)),
    h("div", { class: "ticket" }, h("header", {}, icon("calendar-check"), "Booked"), h("div", {}, h("b", {}, s.service), h("span", {}, `${s.day} at ${at}`)))];
  lines.forEach((el, i) => { el.style.animationDelay = `${i * 0.18}s`; });
  $("phone").replaceChildren(h("header", {}, face(s.name), h("div", {}, h("b", {}, s.name), h("small", {}, "Closed now. The assistant is here."))), h("div", {}, lines));
  $("book").replaceChildren(h("header", {}, h("h3", {}, `${s.name}, ${s.day}`), h("small", {}, "Your appointment book")),
    h("ol", {}, s.book.map(([time, who, what]) => h("li", {}, time, time === at
      ? h("div", { class: "new", style: { animationDelay: "0.8s" } }, h("span", {}, h("b", {}, s.who), ` ${s.service}`), h("small", {}, "Booked at 22:47"))
      : who ? h("div", {}, h("span", {}, h("b", {}, who), ` ${what}`)) : null))));
}
$("street").addEventListener("click", (event) => {
  const shop = event.target.closest("[data-shop]");
  if (shop) open(shop.dataset.shop);
});
open("salon");

$("cases").append(...[
  ["message-square", "asks a question", "It answers from your own prices, hours and files, in a few seconds."],
  ["calendar-check", "wants to book", "It checks what is really free, books it and sends a confirmation. No slot is given twice."],
  ["phone", "would rather talk", "The same assistant can speak in the browser, or pick up your phone number."],
  ["hand", "is upset or stuck", "It stops, tells you, and passes the chat over with everything said so far."],
  ["triangle-alert", "has an emergency", "They get the exact words you wrote for this moment, and you are alerted."],
  ["smile", "comes back", "It remembers small things such as “prefers mornings”. They can ask it to forget."],
].map(([picture, title, text]) => h("div", {}, badge(picture), h("dt", {}, `…${title}`), h("dd", {}, text))));
const ticks = (rows) => rows.map(([picture, text]) => h("li", {}, icon(picture, 22), text));
$("feeds").append(...ticks([["file-text", "Price lists, policies and guides"], ["table", "Spreadsheets and databases"],
  ["calendar-days", "Google, Outlook or Apple calendars"], ["plug", "Your own systems, through MCP"]]));
$("controls").append(...ticks([["messages-square", "Take over any chat with one press"], ["shield-check", "Rules that stop tricks and risky promises"],
  ["activity", "Each step behind every reply, on show"], ["bot", "Your choice of AI: Claude, OpenAI, Google or OpenRouter"]]));

const enter = async (path, data) => { await api("POST", path, data); location.href = "/app"; };
const email = () => field("Email", { name: "email", type: "email", required: true, autocomplete: "email" });
let box = null;
function show(title, ...content) {
  box?.close();
  const mine = box = dialog(title, ...content);
  mine.querySelector("input:not([type=radio])")?.focus();
  mine.addEventListener("close", () => { if (box === mine && location.hash.length > 1) history.replaceState(null, "", "/"); });
}

function signUp() {
  const start = [["salon", "Hair salon", "scissors"], ["dental", "Dentist", "smile"], ["garage", "Garage", "car"], ["tutor", "Tutor", "book-open"], ["blank", "Other", "store"]];
  show("Create your desk", form({ id: "join" }, [
    h("fieldset", { class: "picks" }, h("legend", {}, "Start from an example"), start.map(([id, name, picture]) =>
      h("label", {}, h("input", { type: "radio", name: "template", value: id, checked: id === chosen }), icon(picture, 24), name))),
    field("Business name", { name: "name", required: true, maxlength: "80", autocomplete: "organization" }),
    h("div", { class: "fields" }, email(),
      field("Password", { name: "password", type: "password", required: true, minlength: "8", autocomplete: "new-password" }, "At least 8 characters")),
  ], "Create my desk", (data) => enter("/api/signup", { ...data, timezone: Intl.DateTimeFormat().resolvedOptions().timeZone })),
  h("p", { class: "muted" }, "Already have one? ", h("a", { href: "#login" }, "Log in")));
}

function logIn() {
  show("Log in", form({ id: "enter" }, [email(),
    field("Password", { name: "password", type: "password", required: true, autocomplete: "current-password" }),
  ], "Log in", (data) => enter("/api/login", data)), h("p", { class: "muted" }, h("a", { href: "#forgot" }, "Forgot your password?")),
  h("p", { class: "muted" }, "New here? ", h("a", { href: "#join" }, "Create your desk")));
}
function forgot() {
  show("Forgot your password?", h("p", { class: "muted" }, "Type your email and we send you a link to choose a new one."), form({ id: "forgot" }, [email()], "Send the link", async (data) => {
    const { mail } = await api("POST", "/api/forgot", data);
    show(mail ? "Check your email" : "Look in the server window", h("p", {}, mail
      ? "If that address has an account, a link is on its way. It works for one hour. Look in your spam folder too."
      : "This copy has no mail server yet. On your own computer, the link is printed in the window where the server runs."));
  }));
}

function newPassword(code) {
  show("Choose a new password", form({ id: "reset" }, [
    field("New password", { name: "password", type: "password", required: true, minlength: "8", autocomplete: "new-password" }, "At least 8 characters. All your devices will be logged out."),
  ], "Save and log in", (data) => enter("/api/reset", { ...data, code })), h("p", { class: "muted" }, "Link too old? ", h("a", { href: "#forgot" }, "Send a new one")));
}

/** A button, not automatic: some mail programs open every link by themselves to check it. */
function confirmEmail(code) {
  show("One last step", form({ id: "confirm" }, [h("p", {}, "Press the button to confirm that this email address is yours.")], "Confirm my email",
    (data) => enter("/api/confirm", { ...data, code })));
}

const WINDOWS = { login: logIn, join: signUp, forgot, reset: newPassword, confirm: confirmEmail };
const route = () => {
  const [name, code] = location.hash.slice(1).split("=");
  if (Object.hasOwn(WINDOWS, name)) WINDOWS[name](code);
};
$("login").addEventListener("click", logIn);
for (const b of document.querySelectorAll("[data-join]")) b.addEventListener("click", signUp);
window.addEventListener("hashchange", route);
route();

const plans = await api("GET", "/plans.json").catch(() => ({}));
if (Object.keys(plans).length) {
  $("prices").hidden = false;
  $("plans").append(...Object.values(plans).map((p) => h("div", { class: "card tile" }, h("h3", {}, p.name),
    h("p", {}, h("b", { class: "price" }, p.price), " a month"), h("p", { class: "muted" }, `${p.replies.toLocaleString()} AI replies a month`))));
}
