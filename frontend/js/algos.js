// Algos: legs plus entry / exit rules (custom formulas, joined by AND or OR); the server monitors and acts on them.
// Alerts: the same rules and formulas in their own tab, but a TRUE rule only notifies (the server's "watch" mode, which
// never sends an order). Both tabs are a makePanel(): one editor and one list each, with ids al-* / at-*.
//   algos/panel.js: a tab, put together from its parts: list, form, actions, detail, legs, instrument, formula-box, rules, live.
//   A part is a function of the tab's shared state ui and gives its functions back; ui.name() is another part's.
import { notify, drawSound } from "./algos/notify.js";
import { makePanel } from "./algos/panel.js";
import { initPhone } from "./algos/phone.js";
import { api, Feed } from "./api.js";
import { loadBaskets } from "./baskets.js";
import { setSoundOn, soundOn, play } from "./sound.js";

let algos = null, alerts = null;

export async function initAlgos() {
  let desk = null;
  try { desk = (await api("/api/status")).desk; } catch { /* events then aren't filtered */ }
  algos = makePanel(false); alerts = makePanel(true);
  Feed.onEvent((ev) => {
    if (ev.desk && desk && ev.desk !== desk) return;  // the other desk's (paper vs live)
    if (ev.type === "algos") { algos.update(ev.algos, ev.seq); alerts.update(ev.algos, ev.seq); }
    else if (ev.type === "algo_log") notify(ev);
  });
  document.querySelectorAll(".snd-btn").forEach((b) => b.addEventListener("click", () => { setSoundOn(!soundOn()); drawSound(); if (soundOn()) play("condition", true); }));
  drawSound();
  initPhone();
  await loadBaskets();  // for rules that execute a basket
  await Promise.all([algos.init(), alerts.init()]);
}

// From the sidebar (watchlist, positions, orders): add an instrument as a leg of the algo being edited. An index can't
// be traded: it goes to the alert being edited.
export const addToAlgo = (inst, leg = {}) => (inst.tradable ? algos : alerts)?.add(inst, leg);
