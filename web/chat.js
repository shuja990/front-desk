import { builtIn, canBuiltIn, canNatural, natural } from "./talk.js";
import { api, face, h, icon, toast } from "./ui.js";

const slug = location.pathname.split("/")[2];
const base = `/api/public/${slug}`;
const $ = (id) => document.getElementById(id);

// Private browsing or a strict browser can block storage. The chat still works without it.
const store = {
  get: (key) => { try { return localStorage.getItem(`${key}:${slug}`); } catch { return null; } },
  set: (key, value) => { try { localStorage.setItem(`${key}:${slug}`, value); } catch { /* fine */ } },
  drop: (key) => { try { localStorage.removeItem(`${key}:${slug}`); } catch { /* fine */ } },
};

let chatId = store.get("chat");
let seen = 0;
let waiting = false;
let pending = [];   // messages shown on screen before the server has them
let last = 0;       // when the newest message on screen was sent
const tickets = new Map();   // the cards for bookings made in this chat
const down = () => { $("scrolls").scrollTop = $("scrolls").scrollHeight; };

function bubble(message) {
  const mine = message.sender === "customer";
  return [message.sender === "human" && h("span", { class: "who" }, "A member of the team"),
    h("div", { class: `say ${mine ? "me" : message.sender === "human" ? "person" : ""}` }, message.text)];
}

function add(message) {
  if (message.created_at) {
    if (last && message.created_at - last > 3600) {
      $("talk").append(h("div", { class: "when" }, new Date(message.created_at * 1000).toLocaleString(undefined, { weekday: "long", hour: "2-digit", minute: "2-digit" })));
    }
    last = message.created_at;
  }
  $("talk").append(...bubble(message).filter(Boolean));
  down();
}

/** Show each booking as a card, and keep it right when the booking moves or is cancelled. */
function book(bookings) {
  for (const [ref, card] of tickets) {
    if (!bookings.some((b) => b.ref === ref)) { card.remove(); tickets.delete(ref); }
  }
  for (const b of bookings) {
    if (tickets.get(b.ref)?.dataset.when === b.when) continue;
    tickets.get(b.ref)?.remove();
    const card = h("div", { class: "ticket", "data-when": b.when }, h("header", {}, icon("calendar-check"), "You are booked"),
      h("div", {}, h("b", {}, b.service), h("span", {}, b.when)),
      h("footer", {}, h("small", {}, `Reference ${b.ref}`), h("a", { href: `${base}/chat/${chatId}/${b.ref}.ics` }, "Add to calendar")));
    tickets.set(b.ref, card);
    const message = [...$("talk").querySelectorAll(".say:not(.me)")].findLast((el) => el.textContent.includes(b.ref));
    if (message) message.after(card);
    else $("talk").append(card);
    down();
  }
}

/** Fetch anything new. Returns the messages that came from the business. */
async function read() {
  if (!chatId) return [];
  const data = await api("GET", `${base}/chat/${chatId}?after=${seen}`);
  const fresh = data.messages.filter((m) => m.id > seen);
  for (const message of fresh) {
    seen = message.id;
    const shown = message.sender === "customer" ? pending.indexOf(message.text) : -1;
    if (shown >= 0) pending.splice(shown, 1);
    else if (message.sender !== "system") add(message);
  }
  book(data.bookings);
  return fresh.filter((m) => m.sender === "ai" || m.sender === "human");
}

async function begin() {
  if (!chatId) {
    chatId = (await api("POST", `${base}/start`, { visitor: visitor() })).id;
    store.set("chat", chatId);
  }
}

async function send(text, spoken = false) {
  if (waiting) return [];
  waiting = true;
  $("ideas").replaceChildren();
  document.querySelector(".starts")?.remove();
  pending.push(text);
  add({ sender: "customer", text });
  const dots = h("div", { class: "say typing", "aria-label": "Writing a reply" }, h("i"), h("i"), h("i"));
  $("talk").append(dots);
  down();
  try {
    await begin();
    await api("POST", `${base}/chat/${chatId}`, { text, spoken });
    dots.remove();
    return await read();
  } catch (error) {
    dots.remove();
    toast(error.message);
    return null;
  } finally {
    waiting = false;
  }
}

/** A random name for this browser, so the business can remember a returning customer. */
function visitor() {
  let id = store.get("visitor");
  if (!id) {
    id = [...crypto.getRandomValues(new Uint8Array(24))].map((b) => b.toString(16).padStart(2, "0")).join("");
    store.set("visitor", id);
  }
  return id;
}

$("form").addEventListener("submit", (event) => {
  event.preventDefault();
  const text = $("text").value.trim();
  if (!text || waiting) return;
  $("text").value = "";
  send(text);
});

// Talking instead of typing. See talk.js.
let call = null;
const SAYS = { starting: "Connecting", listening: "Listening. Go ahead.", thinking: "Thinking", speaking: "Speaking. Tap the bell to cut in." };

const how = (own) => ({
  hello: $("talk").querySelector(".say:not(.me)")?.textContent ?? "Hello, how can I help?",
  hear: async (sound) => {
    const reply = await fetch(`${base}/chat/${chatId}/hear`, { method: "POST", body: sound, headers: { "content-type": sound.type } });
    const data = await reply.json().catch(() => ({}));
    if (!reply.ok) throw new Error(data.detail || "Your voice could not be heard.");
    return data.text;
  },
  send: (words) => send(words, true),
  address: (what) => `${base}/chat/${chatId}/say/${what}`,
  level: (value) => $("oncall").style.setProperty("--level", value.toFixed(2)),
  state: (name, heard) => {
    $("oncall").classList.toggle("listening", name === "listening");
    $("callstate").textContent = own && name === "speaking" ? "Speaking. You can talk over me." : heard ? `“${heard}”` : SAYS[name];
  },
  over: (reason) => {
    hangUp();
    if (reason === "quiet") toast("The call ended because it was quiet.");
    else if (reason.name === "NotAllowedError") toast("Allow the microphone to talk, or type instead.");
    else if (reason.name === "NotFoundError") toast("No microphone was found. You can type instead.");
    else if (own && canBuiltIn) {
      toast("The natural voice is not working, so this is your browser's own voice.");
      ring(false);
    } else toast(`${reason.message || "Talking is not working."} You can type instead.`);
  },
});

async function ring(own) {
  $("oncall").hidden = false;
  $("form").hidden = true;
  const options = how(own);
  call = own ? natural(options) : builtIn(options);
  try {
    if (own) await begin();
    await call.start();
  } catch (error) {
    call?.stop();
    options.over(error);
  }
}

function hangUp() {
  call?.stop();
  call = null;
  $("oncall").hidden = true;
  $("form").hidden = false;
}

$("call").addEventListener("click", () => { if (!call) ring(info.voice && canNatural); });
$("hangup").addEventListener("click", hangUp);
$("bell").addEventListener("click", () => call?.skip());
// The website button tells us when its window is closed, so the microphone does not stay on.
addEventListener("message", (event) => { if (event.source === parent && event.data === "frontdesk:closed") hangUp(); });

const info = await api("GET", base).catch((error) => { toast(error.message); return null; });
if (info) {
  document.title = `Chat with ${info.name}`;
  document.documentElement.style.setProperty("--brand", info.color);
  $("face").append(face(info.name));
  $("name").textContent = info.name;
  $("type").textContent = [info.demo ? "Demo assistant, simple rules only" : "AI assistant", info.open].filter(Boolean).join(". ");
  add({ sender: "ai", text: info.greeting });
  await read().catch(() => { chatId = null; store.drop("chat"); });   // an old chat that no longer exists
  if (!seen) {
    $("talk").append(h("div", { class: "starts" }, info.services.map((s) => h("button", { type: "button", onclick: () => send(`Book: ${s.name}`) },
      h("b", {}, s.name), h("small", {}, [`${s.minutes} min`, s.price].filter(Boolean).join(", ")), icon("calendar-plus")))));
    $("ideas").replaceChildren(...["What are your hours?", "What do you offer?", "I'd like to talk to a person"].map((text) =>
      h("button", { type: "button", onclick: () => send(text) }, text)));
  }
  $("send").disabled = false;   // until now, pressing Enter would have reloaded the page and lost the words
  document.fonts.ready.then(down);
  $("callnote").hidden = !info.demo;
  $("call").hidden = !((info.voice && canNatural) || canBuiltIn);
  $("note").replaceChildren("You are talking to an AI. It can make mistakes. ");
  if (info.remember) {
    $("note").append("It may remember your preferences. ", h("a", {
      href: "#",
      onclick: async (event) => {
        event.preventDefault();
        await api("POST", `${base}/forget`, { visitor: store.get("visitor") ?? "" }).catch(() => {});
        store.drop("visitor");
        store.drop("chat");
        toast("Forgotten");
        setTimeout(() => location.reload(), 900);
      },
    }, "Forget me"));
  }
  setInterval(() => { if (!waiting && chatId && (call || !document.hidden)) read().then((fresh) => { if (fresh.length) call?.tell(fresh); }).catch(() => {}); }, 4000);
}
