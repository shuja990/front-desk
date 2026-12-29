import { api, choose, field, form, h } from "./ui.js";

const box = document.getElementById("box");
const swap = document.getElementById("switch");
const enter = async (path, data) => { await api("POST", path, data); location.href = "/app"; };

const email = () => field("Email", { name: "email", type: "email", required: true, autocomplete: "email" });

function signUp() {
  swap.textContent = "Log in";
  swap.onclick = logIn;
  box.replaceChildren(h("div", { class: "stack" }, h("h2", {}, "Set up your desk"), form({}, [
    field("Business name", { name: "name", required: true, maxlength: "80", autocomplete: "organization" }),
    choose("Start with", "template", [
      ["dental", "Dental clinic example"], ["salon", "Hair salon example"], ["garage", "Garage example"],
      ["tutor", "Tutor example"], ["blank", "Nothing, I'll add my own"]], "dental"),
    email(),
    field("Password", { name: "password", type: "password", required: true, minlength: "8", autocomplete: "new-password" },
      "At least 8 characters"),
  ], "Create my desk", (data) => enter("/api/signup", {
    ...data, timezone: Intl.DateTimeFormat().resolvedOptions().timeZone,
  }))));
}

function logIn() {
  swap.textContent = "Create a desk";
  swap.onclick = signUp;
  box.replaceChildren(h("div", { class: "stack" }, h("h2", {}, "Log in"), form({}, [
    email(),
    field("Password", { name: "password", type: "password", required: true, autocomplete: "current-password" }),
  ], "Log in", (data) => enter("/api/login", data))));
}

(location.hash === "#login" ? logIn : signUp)();
