// What an algo or alert did: sounds, messages, desktop notifications.
import { toast, el, sided, notifyFor } from "../fmt.js";
import { play, soundOn } from "../sound.js";

// What an algo or alert did, as the server tagged it: a sound for each kind, and a message.
//   condition: a rule / entry condition was met -> chime, message, desktop notification
//   order / fill: an order was sent / filled   -> beep or ping, short message
//   error: an order failed or was refused       -> buzz, error message, desktop notification
//   phone: the phone could not be rung          -> as error
export function notify(ev) {
  const kind = ev.notify === "phone" ? "error" : ev.notify, msg = ev.entry.msg;
  if (!kind) return;
  play(kind);
  if (kind === "condition") toast([el("b", {}, ev.name), el("div", {}, ...sided(msg))], "alert");
  else toast(`${ev.name}: ${msg}`, kind === "error" ? "err" : "ok");
  if ((kind === "condition" || kind === "error") && (document.hidden || !document.hasFocus()) && "Notification" in window && Notification.permission === "granted") {
    const ms = notifyFor(), n = new Notification(ev.name, { body: msg, requireInteraction: !ms });
    n.onclick = () => { window.focus(); n.close(); };
    if (ms) setTimeout(() => n.close(), ms);
  }
}

export const askNotify = () => { if ("Notification" in window && Notification.permission === "default") return Notification.requestPermission(); return undefined; };

// the Sound button, in both toolbars: one setting
export function drawSound() {
  document.querySelectorAll(".snd-btn").forEach((b) => { b.textContent = soundOn() ? "🔔 Sound on" : "🔕 Sound off"; b.classList.toggle("off", !soundOn()); });
}
