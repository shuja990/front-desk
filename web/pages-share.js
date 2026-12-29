// How customers reach the assistant: a button on a website, a link, a QR code, or the phone.
import { api, badge, copy, h, icon } from "./ui.js";

const copyBox = (label, text) => h("div", { class: "copy" }, h("code", {}, text),
  h("button", { type: "button", class: "plain square", "aria-label": `Copy: ${label}`, onclick: () => copy(text) }, icon("copy")));
const card = (picture, title, text, ...content) => h("section", { class: "card stack" },
  h("div", { class: "row nowrap" }, badge(picture), h("div", {}, h("h2", {}, title), h("p", { class: "muted" }, text))), content);
const open = (href, picture, text, props = {}) => h("a", { class: "button", href, target: "_blank", rel: "noopener", ...props }, icon(picture), text);

const WHERE = [
  ["WordPress", "Add it to your site's footer. A free “header and footer code” plugin does this without touching the theme."],
  ["Wix, Squarespace", "Look in the settings for “custom code” or “code injection”, and choose the end of the body."],
  ["Shopify", "Edit your theme's code, open theme.liquid, and paste it just above </body>."],
  ["Someone else looks after it", "Send them the line above. It takes them a minute."],
];

export async function share({ me, body, heading }) {
  const local = /^https?:\/\/(localhost|127\.)/.test(me.links.chat);
  const phone = me.connections.twilio;
  const here = (path) => new URL(path, location.href).href;
  heading.querySelector("h1").after(h("p", { class: "muted" }, "Four ways for customers to reach your assistant. Every one leads to the same AI and the same calendar"));
  if (local) {
    body.append(h("div", { class: "note" }, icon("globe"), h("p", {}, "This copy runs on your own computer, so only you can open these for now. They work for customers once it is online.")));
  }
  const button = card("store", "A button on your website", "Customers press it and chat or talk, without leaving your site.",
    h("p", {}, "Paste this line just before ", h("code", {}, "</body>"), " on your website:"), copyBox("website button", me.embed),
      h("div", { class: "row" }, open(here(`/try/${me.slug}`), "external-link", "See it on a sample website")),
      h("details", {}, h("summary", {}, "Where do I paste it?"), h("dl", { class: "where" }, WHERE.map(([name, text]) => [h("dt", {}, name), h("dd", {}, text)]))));
  const link = card("globe", "A link and a QR code", "No website needed. Put the link on Instagram, Google Maps or WhatsApp, and the code on your counter or window.",
      copyBox("chat link", me.links.chat),
      h("div", { class: "row" }, h("img", { class: "qr", src: here(`/c/${me.slug}/qr.svg`), alt: "QR code that opens your chat", width: "132", height: "132" }),
        h("div", { class: "stack tight" }, open(here(`/c/${me.slug}`), "external-link", "Open your chat"),
          open(here(`/c/${me.slug}/qr.svg`), "arrow-right", "Download the QR code", { download: `${me.slug}-qr.svg` }))));
  const voice = card("mic", "Talking in the browser", "Built into the button and the link. Customers press “Talk” and speak. No phone company needed.",
      me.voice ? h("p", {}, h("span", { class: "tag good" }, icon("check"), "Natural voice"), " It uses your OpenRouter key and costs about 2 cents a minute on top of the AI.")
        : h("p", {}, h("span", { class: "tag quiet" }, "Plain voice"), " Customers hear their browser's own voice. Connect an AI through OpenRouter to get a natural one."));
  const number = card("phone", "Your phone number", "The AI picks up, answers questions, books people in, and passes the call to a person when asked.",
      phone ? [h("p", {}, "Customers can ring ", h("a", { href: `tel:${phone.number}` }, h("b", {}, phone.number)), "."),
        h("p", { class: "muted" }, "Want to keep your own number? Ask your phone company to forward calls to this one. Many shops only forward the calls that nobody picks up.")]
        : h("p", { class: "muted" }, "This needs a phone number from a company called Twilio, which charges by the minute."),
      h("div", { class: "row" }, h("a", { class: "button", href: "#connections" }, icon("plug"), phone ? "Change phone settings" : "Connect a phone number")));
  body.append(h("div", { class: "pair" }, h("div", { class: "stack" }, button, voice), h("div", { class: "stack" }, link, number)));
}
