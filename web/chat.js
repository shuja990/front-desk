import { api, h, toast } from "./ui.js";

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

function bubble(message) {
  const mine = message.sender === "customer";
  return [message.sender === "human" && h("span", { class: "who" }, "A member of the team"),
    h("div", { class: `say ${mine ? "me" : message.sender === "human" ? "person" : ""}` }, message.text)];
}

function add(message) {
  $("talk").append(...bubble(message).filter(Boolean));
  $("talk").scrollTop = $("talk").scrollHeight;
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
  return fresh.filter((m) => m.sender === "ai" || m.sender === "human");
}

async function send(text) {
  if (waiting) return [];
  waiting = true;
  $("ideas").replaceChildren();
  pending.push(text);
  add({ sender: "customer", text });
  const dots = h("div", { class: "say typing", "aria-label": "Writing a reply" }, h("i"), h("i"), h("i"));
  $("talk").append(dots);
  $("talk").scrollTop = $("talk").scrollHeight;
  try {
    if (!chatId) {
      chatId = (await api("POST", `${base}/start`, { visitor: visitor() })).id;
      store.set("chat", chatId);
    }
    await api("POST", `${base}/chat/${chatId}`, { text });
    dots.remove();
    return await read();
  } catch (error) {
    dots.remove();
    toast(error.message);
    return [];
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

// Talking instead of typing. The browser turns speech into text, the same AI answers, and the
// browser reads the answer out loud.
const Recognition = window.SpeechRecognition || window.webkitSpeechRecognition;
let onCall = false;
let ear;

function listen() {
  if (!onCall) return;
  $("oncall").classList.add("listening");
  $("callstate").textContent = "Listening. Go ahead.";
  ear = new Recognition();
  ear.lang = navigator.language;
  let heard = "";
  ear.onresult = (event) => { heard = event.results[0][0].transcript; };
  ear.onerror = (event) => {
    if (event.error === "not-allowed" || event.error === "service-not-allowed") {
      toast("Allow the microphone to talk, or type instead.");
      hangUp();
    } else if (event.error === "network" || event.error === "audio-capture") {
      toast("Your browser could not listen. You can type instead.");
      hangUp();
    }
  };
  ear.onend = async () => {
    $("oncall").classList.remove("listening");
    if (!onCall) return;
    if (!heard) return void setTimeout(listen, 300);
    $("callstate").textContent = "Thinking";
    const replies = await send(heard);
    if (replies.length) speak(replies.map((r) => r.text).join(" "));
    else listen();
  };
  ear.start();
}

function speak(text) {
  if (!onCall) return;
  $("callstate").textContent = "Speaking";
  const voice = new SpeechSynthesisUtterance(text);
  voice.lang = navigator.language;
  voice.onend = voice.onerror = listen;
  speechSynthesis.speak(voice);
}

function hangUp() {
  onCall = false;
  ear?.abort();
  speechSynthesis.cancel();
  $("oncall").hidden = true;
  $("form").hidden = false;
}

$("call").addEventListener("click", () => {
  if (onCall) return;
  onCall = true;
  $("oncall").hidden = false;
  $("form").hidden = true;
  speak($("talk").querySelector(".say:not(.me)")?.textContent ?? "Hello, how can I help?");
});
$("hangup").addEventListener("click", hangUp);

const info = await api("GET", base).catch((error) => { toast(error.message); return null; });
if (info) {
  document.title = `Chat with ${info.name}`;
  $("name").textContent = info.name;
  $("type").textContent = info.demo ? "Demo assistant (simple rules, no AI connected)" : "AI assistant";
  add({ sender: "ai", text: info.greeting });
  await read().catch(() => { chatId = null; store.drop("chat"); });   // an old chat that no longer exists
  if (!seen) {
    $("ideas").replaceChildren(...[...info.services.map((s) => `Book: ${s}`), "What are your hours?"].map((text) =>
      h("button", { type: "button", onclick: () => send(text) }, text)));
  }
  $("call").hidden = !(Recognition && window.speechSynthesis);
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
  setInterval(() => { if (!waiting && chatId && !document.hidden) read().catch(() => {}); }, 4000);
}
