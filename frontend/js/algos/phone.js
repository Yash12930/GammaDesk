// The phone: linked to this computer once, by scanning a code in this dialog. The server rings it (backend/phone.py).
import { api, Feed } from "../api.js";
import { el, toast } from "../fmt.js";
import { qrSvg } from "../qr.js";

let state = { on: false, connected: null }, redraw = null, news = 0;
export const phoneOn = () => state.on;

function draw() {
  const away = state.on && state.connected === false;
  document.querySelectorAll(".ph-btn").forEach((b) => { b.textContent = !state.on ? "📱 Phone off" : away ? "📱 Phone not connected" : "📱 Phone on"; b.classList.toggle("off", !state.on); b.classList.toggle("away", away); });
}

// what the server says now, unless an event told something newer meanwhile
const read = async () => { const n = news; try { const s = await api("/api/phone"); if (n === news) { state = s; draw(); } } catch { /* an older server: off */ } };

export async function initPhone() {
  document.querySelectorAll(".ph-btn").forEach((b) => b.addEventListener("click", () => setUpPhone()));
  Feed.onEvent((ev) => {
    if (ev.type === "phone") { news++; state = { on: ev.on, connected: ev.connected }; draw(); redraw?.(); }
    else if (ev.type === "feed" && ev.connected) (redraw || read)();  // it may have changed meanwhile
  });
  draw();
  await read();
}

// resolves, when the dialog closes, whether the phone is on
/** @returns {Promise<boolean>} */
export async function setUpPhone() {
  let s;
  try { s = await api("/api/phone"); } catch (e) { toast(e.message === "Not Found" ? "Restart the server: it is running older code." : e.message, "err"); return false; }
  return new Promise((resolve) => {
    const body = el("div", { class: "mb" }), foot = el("div", { class: "mf" }), out = el("div", { class: "err" });
    const done = () => { redraw = null; document.removeEventListener("keydown", esc); bg.remove(); resolve(state.on); };
    const esc = (e) => { if (e.key === "Escape") done(); };
    const say = (text, ok = false) => { out.textContent = text; out.style.color = ok ? "var(--up)" : ""; };
    const run = (fn) => async () => {
      foot.inert = true; say("");
      try { await fn(); } catch (e) { say(e.message); } finally { foot.inert = false; }
    };
    const turn = (on, renew = false) => run(async () => { s = await api("/api/phone", { method: "PUT", body: { on, new: renew } }); state = s; draw(); show(); });
    const test = run(async () => { say("Sending…", true); await api("/api/phone/test", { method: "POST" }); say("Sent. Your phone should ring now.", true); });
    const btn = (text, fn, cls = "") => el("button", { class: `btn ${cls}`, onclick: fn }, text);
    const help = (...x) => el("div", { class: "help" }, ...x);

    function show() {
      const where = s.server.replace(/^https?:\/\//, "");
      if (!s.on) {
        body.replaceChildren(help(s.own ? "Your phone connects to this computer over the Wi-Fi, with the ntfy app (Android). Nothing goes through the internet."
          : `Messages go through ${where} to the ntfy app.`), out);
        foot.replaceChildren(el("span", { class: "spacer" }), btn("Cancel", done), btn("Turn on", turn(true), "primary"));
        return;
      }
      const code = el("div", { class: "ph-qr" });
      code.innerHTML = s.link ? qrSvg(s.link) : "";
      const status = s.problem ? el("div", { class: "ph-state bad" }, s.problem)
        : s.connected === null ? null : el("div", { class: `ph-state ${s.connected ? "ok" : ""}` }, s.connected ? "● Phone connected" : s.seen ? "○ Phone not connected. Open ntfy on it; allow it to run in the background (battery: unrestricted)." : "○ Waiting for your phone…");
      body.replaceChildren(...[
        code, status,
        el("ol", { class: "help ph-steps" },
          el("li", {}, `Install ntfy on the phone${s.own ? ", and join the same Wi-Fi as this computer" : ""}.`),
          el("li", {}, "Scan the code with the camera and open the link."),
          el("li", {}, "In ntfy: Settings → Keep alerting for highest priority: on. It then rings at alarm volume until dismissed."),
          el("li", {}, "Tick “Ring my phone” in each alert or algo that should ring.")),
        help("Without the camera: in ntfy press +, topic ", el("b", { class: "ph-topic" }, s.topic), ", Use another server ", el("b", {}, s.server || "-"), "."),
        out].filter(Boolean));
      foot.replaceChildren(btn("Send test", test, "primary"), el("span", { class: "spacer" }), btn("New code", turn(true, true)), btn("Turn off", turn(false)), btn("Close", done));
    }

    const bg = el("div", { class: "modal-bg", onclick: (e) => { if (e.target === bg) done(); } },
      el("div", { class: "modal" }, el("div", { class: "mh", style: "background:var(--panel-3)" }, el("span", { class: "sym" }, "Ring my phone")), body, foot));
    redraw = async () => { const n = news; try { const got = await api("/api/phone"); if (n !== news) return; state = s = got; draw(); if (bg.isConnected) show(); } catch { /* the next event */ } };
    document.addEventListener("keydown", esc);
    show();
    document.body.append(bg);
  });
}
