// Fills in the sample website, then adds the real button exactly the way a business would.
const slug = location.pathname.split("/")[2];
const info = await (await fetch(`/api/public/${slug}`)).json();
const put = (id, text) => { document.getElementById(id).textContent = text; };
document.title = `${info.name}, sample website`;
put("name", info.name);
put("title", `Welcome to ${info.name}`);
put("about", info.type ? `Your local ${info.type.toLowerCase()}.` : "");
document.getElementById("services").append(...info.services.map((s) => {
  const line = document.createElement("li");
  const name = document.createElement("span"), price = document.createElement("span");
  name.textContent = s.name;
  price.textContent = s.price;
  line.append(name, price);
  return line;
}));
const script = document.createElement("script");
script.src = "/widget.js";
script.dataset.desk = slug;
script.dataset.color = info.color;
document.body.append(script);
