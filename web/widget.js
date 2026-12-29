// The chat button for a business's own website. The owner pastes one line to add it.
(() => {
  const script = document.currentScript;
  const desk = script.dataset.desk;
  const origin = new URL(script.src).origin;
  const button = document.createElement("button");
  const frame = document.createElement("iframe");
  button.type = "button";
  button.textContent = "Chat with us";
  Object.assign(button.style, {
    position: "fixed", right: "20px", bottom: "20px", zIndex: 2147483000, padding: "14px 20px", border: 0,
    borderRadius: "99px", background: "#2645c9", color: "#fff", font: "600 16px system-ui, sans-serif",
    cursor: "pointer", boxShadow: "0 6px 24px rgb(12 17 34 / 0.25)",
  });
  frame.title = "Chat";
  frame.allow = "microphone";
  Object.assign(frame.style, {
    position: "fixed", right: "20px", bottom: "84px", zIndex: 2147483000, border: "1px solid #d9dfeb",
    width: "min(400px, calc(100vw - 40px))", height: "min(620px, calc(100vh - 120px))",
    borderRadius: "16px", background: "#fff", display: "none", boxShadow: "0 12px 40px rgb(12 17 34 / 0.25)",
  });
  button.addEventListener("click", () => {
    if (!frame.src) frame.src = `${origin}/c/${desk}`;
    const open = frame.style.display === "none";
    frame.style.display = open ? "block" : "none";
    button.textContent = open ? "Close chat" : "Chat with us";
  });
  document.body.append(frame, button);
})();
