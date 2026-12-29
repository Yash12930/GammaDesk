// The phone: its ntfy topic, set in a small dialog. The server sends to it (backend/phone.py).
import { api } from "../api.js";
import { el, toast } from "../fmt.js";

let topic = "";
export const phoneTopic = () => topic;

function draw() {
  document.querySelectorAll(".ph-btn").forEach((b) => { b.textContent = topic ? "📱 Phone on" : "📱 Phone off"; b.classList.toggle("off", !topic); });
}

export async function initPhone() {
  document.querySelectorAll(".ph-btn").forEach((b) => b.addEventListener("click", () => setUpPhone()));
  draw();
  try { topic = (await api("/api/phone")).topic; draw(); } catch { /* asked again when the dialog opens */ }
}

// resolves the topic in use when the dialog closes ("" for none)
/** @returns {Promise<string>} */
export async function setUpPhone() {
  let s;
  try { s = await api("/api/phone"); } catch (e) { toast(e.message === "Not Found" ? "Restart the server: it is running older code." : e.message, "err"); return topic; }
  topic = s.topic; draw();
  return new Promise((resolve) => {
    const done = () => { bg.remove(); resolve(topic); };
    const box = el("input", { class: "ph-topic", value: s.topic || s.suggested, maxlength: "120", spellcheck: "false", autocomplete: "off", onkeydown: (e) => { if (e.key === "Enter") save(); if (e.key === "Escape") done(); } });
    const out = el("div", { class: "err" });
    const say = (text, ok = false) => { out.textContent = text; out.style.color = ok ? "var(--up)" : ""; };
    const run = (fn) => async () => {
      for (const b of btns) b.disabled = true;
      say("");
      try { await fn(); } catch (e) { say(e.message); } finally { for (const b of btns) b.disabled = false; }
    };
    const test = run(async () => { await api("/api/phone/test", { method: "POST", body: { topic: box.value } }); say("Sent. Your phone should ring now.", true); });
    const put = (v) => run(async () => { topic = (await api("/api/phone", { method: "PUT", body: { topic: v() } })).topic; draw(); done(); });
    const save = put(() => box.value), off = put(() => "");
    const btns = [el("button", { class: "btn ph-test", onclick: test }, "Send test"), ...(s.topic ? [el("button", { class: "btn", onclick: off }, "Turn off")] : []),
      el("button", { class: "btn", onclick: done }, "Cancel"), el("button", { class: "btn primary", onclick: save }, "Save")];
    const bg = el("div", { class: "modal-bg", onclick: (e) => { if (e.target === bg) done(); } },
      el("div", { class: "modal" },
        el("div", { class: "mh", style: "background:var(--panel-3)" }, el("span", { class: "sym" }, "Ring my phone")),
        el("div", { class: "mb" },
          el("label", {}, "ntfy topic", box),
          el("ol", { class: "help ph-steps" },
            el("li", {}, "In the ntfy app, press + and subscribe to this topic."),
            el("li", {}, "Android: in the app's Settings, turn on “Keep alerting for highest priority”. It then rings until dismissed."),
            el("li", {}, "Send test, then Save."),
            el("li", {}, "Tick “Ring my phone” in each alert or algo that should ring.")),
          el("div", { class: "help" }, `Messages go through ${s.server.replace(/^https?:\/\//, "")}. Anyone who knows the topic can read them.`),
          out),
        el("div", { class: "mf" }, btns[0], el("span", { class: "spacer" }), ...btns.slice(1))));
    document.body.append(bg);
    box.focus(); box.select();
  });
}
