// The list of algos, and which one is open.
import { api } from "../api.js";
import { el, cls, signed } from "../fmt.js";
import { getOrderMode } from "../orders.js";
import { STATE_TEXT, ACTIVE, entryText, canSquare, forceOptions, toForm, untriggered } from "./text.js";

/** @param {Ui} ui @returns {ListPart} */
export function listPart(ui) {
  const { A, $, isAlerts, noun } = ui;

  const mine = (list) => list.filter((a) => (a.mode === "watch") === isAlerts);
  /** @param {Algo} a */
  const stateText = (a) => (a.sending ? "sending orders" : isAlerts && a.state === "running" ? "active" : STATE_TEXT[a.state] || a.state);
  const current = () => A.list.find((a) => a.id === A.sel);

  function renderEmpty() {
    $("detail").replaceChildren(el("div", { class: "empty", style: "padding:60px" },
      `No ${noun}s yet. Click “+ New ${noun}”.`));
  }

  function renderList() {
    const box = $("list");
    const active = A.list.filter((a) => ACTIVE.includes(a.state));
    $("summary").textContent = A.list.length ? `${active.length} active · ${A.list.length} total${isAlerts ? "" : ` · orders: ${getOrderMode().toUpperCase()}`}` : "";
    if (!A.list.length && !A.form) { box.replaceChildren(el("div", { class: "empty" }, `No ${noun}s`)); return; }
    const cards = A.list.map((a) => {
      const open = a.legs.filter((l) => l.status === "open").length;
      const sub = a.state === "waiting" ? entryText(a) : a.state === "done" ? (a.exit_reason || "finished") :
        isAlerts && a.state === "running" && untriggered(a, "rules") ? "Waits for its trigger" :
        isAlerts ? `${a.rules.length} rule(s)${a.rules.some((r) => r.fired) ? ` · notified ${a.rules.reduce((n, r) => n + r.fired, 0)}` : ""}` :
        `Trading ${a.legs.length} leg(s)${open && open !== a.legs.length ? ` · ${open} open` : ""}`;
      const showPnl = !["draft", "waiting"].includes(a.state) && a.legs.length > 0;
      const sq = canSquare(a) ? el("button", { class: "btn small sell sq", title: forceOptions(a).length ? "Set its entry or exit rules TRUE" : "Exit its open legs at market",
        onclick: (e) => { e.stopPropagation(); ui.guarded(() => ui.squareOff(a)); } }, "Square off") : null;
      return el("div", { class: `algo-card ${a.id === A.sel ? "sel" : ""}`, onclick: () => select(a.id) },
        el("div", { class: "row" }, el("span", { class: "nm" }, a.name), el("span", { class: `st ${a.state}` }, stateText(a))),
        el("div", { class: "row" }, el("span", { class: "sub", style: "flex:1" }, sub),
          showPnl ? el("span", { class: `pnl ${cls(a.pnl)}` }, signed(a.pnl)) : null, sq));
    });
    if (A.form && !A.form.id) cards.unshift(el("div", { class: "algo-card sel" }, el("div", { class: "row" }, el("span", { class: "nm" }, A.form.name || `New ${noun}`), el("span", { class: "st" }, "unsaved"))));
    box.replaceChildren(...cards);
  }

  function select(id) {
    if (A.dirty && !confirm("Discard unsaved changes?")) return;
    A.sel = id; A.dirty = false; A.picker = null; A.descOpen = false;
    const a = current();
    A.form = a ? toForm(a) : null;
    renderList();
    if (A.form) ui.renderDetail(); else renderEmpty();
  }

  /** @param {Algo} a */
  function upsert(a) {
    A.seq = a.seq;
    const i = A.list.findIndex((x) => x.id === a.id);
    if (i >= 0) A.list[i] = a; else A.list.push(a);
  }

  // the algos as the server has them now (after a call failed in a way that may have changed one)
  async function reloadAlgos() {
    try { A.list = mine(await api("/api/algos")); } catch { return; }
    if (A.sel && !A.list.some((a) => a.id === A.sel)) { A.sel = null; A.form = null; A.dirty = false; }
    renderList();
    if (A.sel && !A.dirty) { A.form = toForm(current()); ui.renderDetail(); } else if (!A.form) renderEmpty();
  }

  return { mine, stateText, current, renderEmpty, renderList, select, upsert, reloadAlgos };
}
