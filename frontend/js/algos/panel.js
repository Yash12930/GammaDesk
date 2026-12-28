// One tab: Algos, or Alerts (isAlerts). ui is what its parts share: the state A, $(id) for its elements, its words, and
// every part's functions.
import { Feed, api } from "../api.js";
import { toast } from "../fmt.js";
import { listPart } from "./list.js";
import { formPart } from "./form.js";
import { actionsPart } from "./actions.js";
import { detailPart } from "./detail.js";
import { legsPart } from "./legs.js";
import { instrumentPart } from "./instrument.js";
import { formulaBoxPart } from "./formula-box.js";
import { rulesPart } from "./rules.js";
import { livePart } from "./live.js";

/** @param {boolean} isAlerts */
export function makePanel(isAlerts) {
  /** @type {PanelState} */
  const A = { list: [], seq: 0, sel: null, form: null, dirty: false, picker: null, busy: false };
  const P = isAlerts ? "at" : "al";
  const $ = (id) => document.getElementById(`${P}-${id}`);
  const MODE = isAlerts ? "watch" : "enter", noun = isAlerts ? "alert" : "algo", Noun = isAlerts ? "Alert" : "Algo", tab = isAlerts ? "Alerts" : "Algos";
  const ui = /** @type {Ui} */ ({ A, $, P, isAlerts, MODE, noun, Noun, tab });
  Object.assign(ui, listPart(ui), formPart(ui), actionsPart(ui), detailPart(ui), legsPart(ui), instrumentPart(ui), formulaBoxPart(ui), rulesPart(ui), livePart(ui));

  async function init() {
    $("new").addEventListener("click", ui.newAlgo);
    Feed.onTicks((batch) => {
      if (A.form && batch.some((t) => A.form.legs.some((l) => Number(l.token) === t.token))) ui.paintDraftLegs();
    });
    // the list: a column on the left (side) or a row of tabs above the editor (top); remembered
    const layout = $("layout");
    const setLayout = (l) => {
      localStorage.setItem(`${P}-layout`, l);
      $("list").parentElement.classList.toggle("top", l === "top");
      layout.querySelectorAll("button").forEach((b) => b.classList.toggle("on", b.dataset.l === l));
    };
    layout.addEventListener("click", (e) => { if (e.target.dataset.l) setLayout(e.target.dataset.l); });
    setLayout(localStorage.getItem(`${P}-layout`) === "top" ? "top" : "side");
    try { A.list = ui.mine(await api("/api/algos")); } catch (e) { toast(`${tab}: ${e.message}`, "err"); }
    ui.renderList();
    if (A.list.length) ui.select(A.list[0].id); else ui.renderEmpty();
  }

  // a pushed list may have been made just before the last answer here (a save, Start, delete...): the next one has it
  const update = (list, seq) => {
    if (seq < A.seq) return;
    A.list = ui.mine(list);
    ui.renderList(); ui.patchLive();
  };

  return { init, update, add: ui.add };
}
