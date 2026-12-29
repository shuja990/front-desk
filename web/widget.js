// The chat button for a business's own website. The owner pastes one line to add it.
(() => {
  const script = document.currentScript;
  const desk = script.dataset.desk;
  const origin = new URL(script.src).origin;
  const button = document.createElement("button");
  const frame = document.createElement("iframe");
  const PICTURE = {
    chat: '<path d="M21 12a8 8 0 0 1-8 8H4l2-3.2A8 8 0 1 1 21 12z"/>',
    close: '<path d="M6 6l12 12M18 6L6 18"/>',
  };
  const draw = (open) => {
    button.innerHTML = `<svg viewBox="0 0 24 24" width="24" height="24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${open ? PICTURE.close : PICTURE.chat}</svg><span>${open ? "Close chat" : "Chat with us"}</span>`;
  };
  button.type = "button";
  Object.assign(button.style, {
    position: "fixed", right: "20px", bottom: "20px", zIndex: 2147483000, padding: "0 22px 0 18px", height: "56px", border: 0,
    display: "flex", alignItems: "center", gap: "10px", borderRadius: "99px", background: script.dataset.color || "#0b5157", color: "#fff",
    font: "600 16px system-ui, sans-serif", cursor: "pointer", boxShadow: "0 8px 28px rgb(6 40 44 / 0.32)",
  });
  frame.title = "Chat";
  frame.allow = "microphone; autoplay";
  Object.assign(frame.style, {
    position: "fixed", right: "20px", bottom: "90px", zIndex: 2147483000, border: 0,
    width: "min(410px, calc(100vw - 40px))", height: "min(660px, calc(100vh - 116px))",
    borderRadius: "22px", background: "#fff", display: "none", boxShadow: "0 18px 56px rgb(6 40 44 / 0.34)",
  });
  button.addEventListener("click", () => {
    if (!frame.src) frame.src = `${origin}/c/${desk}`;
    const open = frame.style.display === "none";
    frame.style.display = open ? "block" : "none";
    draw(open);
    if (!open) frame.contentWindow?.postMessage("frontdesk:closed", origin);   // ends a call, so the microphone goes off
  });
  draw(false);
  document.body.append(frame, button);
})();
