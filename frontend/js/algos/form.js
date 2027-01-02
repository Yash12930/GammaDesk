// The algo being edited: a new one, legs added from elsewhere, what is wrong with it, saving it.
import { ltpLimit, api } from "../api.js";
import { toast, instLabel, int, isWhole, orderPxProblem } from "../fmt.js";
import { showPanel } from "../layout.js";
import { newRule, legsEditable, twice, legText, actionProblem, ACTIVE, legBody, toForm, triggerKey, LEG_REF } from "./text.js";

/** @param {Ui} ui @returns {FormPart} */
export function formPart(ui) {
  const { A, $, isAlerts, MODE, noun, tab } = ui;

  // New algo 1, 2, 3…: one after the highest number in use
  const newName = () => `New ${noun} ${1 + Math.max(0, ...A.list.map((a) => Number(new RegExp(`^New ${noun} (\\d{1,6})$`, "i").exec(a.name.trim())?.[1] || 0)))}`;

  function newAlgo() {
    if (A.dirty && !confirm("Discard unsaved changes?")) return;
    A.sel = null; A.dirty = true; A.picker = null; A.descOpen = false;
    A.form = { id: null, name: newName(), description: "", phone: false, mode: MODE, product: "NRML", legs: [], rules: isAlerts ? [newRule("alert")] : [], entry_rules: [], entry_join: "or", exit_join: "or", entry_trigger: null, exit_trigger: null };
    ui.renderList();
    ui.renderDetail();
  }

  // Add an instrument as a leg of the algo being edited, or of a new one if the selected one can't take legs now. leg: { side, qty (units; signed for a held position), held, avg_price }
  /** @param {Inst} inst */
  function add(inst, leg = {}) {
    showPanel(isAlerts ? "alerts" : "algos");
    if (A.busy) { toast(`${tab}: wait for the current action to finish`, "err"); return; }
    if (!A.form || !legsEditable(ui.current())) {
      newAlgo();
      if (!A.form || A.form.id) return;  // kept the unsaved changes instead
    }
    const f = A.form;
    const held = !!leg.held;
    if (f.legs.some((l) => !l.atm && Number(l.token) === inst.token && !!l.held === held)) { toast(`${instLabel(inst)} is already a leg`, "err"); return; }
    const lot = inst.lot_size || 1;
    if (held) {
      (A.posAvg ||= new Map()).set(inst.token, Number(leg.avg_price) || 0);
      (A.posQty ||= new Map()).set(inst.token, Number(leg.qty));
    }
    const side = held ? (leg.qty > 0 ? "BUY" : "SELL") : leg.side || "BUY";
    const lots = Math.max(1, Math.round(Math.abs(Number(leg.qty) || lot) / lot));
    pushLeg(f, { token: inst.token, symbol: inst.symbol, side, lots, lot_size: lot, kind: inst.kind, exchange: inst.exchange,
      name: inst.name, expiry: inst.expiry, strike: inst.strike,
      multiplier: inst.multiplier || 1, tick_size: inst.tick_size || null, ...(held ? { held: true } : {}) });
    touch(); ui.renderDetail();
    toast(`Added ${held ? "held " : ""}${side} ${int(lots * lot)} ${instLabel(inst)} to ${noun} "${f.name}"`, "ok");
  }

  // a new leg of the form f: its entry order is MARKET until changed (an alert sends nothing)
  /** @param {Form} f @param {FormLeg} l */
  function pushLeg(f, l) {
    f.legs.push({ ...l, order_type: "MARKET", price: 0, trigger_price: 0 });
  }

  // a leg's price: the LTP, on the tick
  /** @param {Form} f @param {FormLeg} l @param {{ token: number, tick_size?: number | null }} inst */
  function atLtp(f, l, inst) {
    l.price = ltpLimit(inst, l.side, (p) => {
      if (!p || Number(l.price) || l.atm || Number(l.token) !== inst.token || A.form !== f || !f.legs.includes(l)) return;
      l.price = p; touch(); ui.renderDetail();
    });
  }

  const touch = () => { A.dirty = true; const b = $("save"); if (b) b.disabled = false; ui.paintDraftLegs(); };

  // a leg's boxes: lots a whole number, qty a lot multiple, the entry order's price / trigger on the tick (enter only)
  /** @param {FormLeg} l */
  function legProblem(l, mode) {
    if (isAlerts && l.held) return "";  // follows whatever is held
    if (l.qtyBad != null) return `qty must be a positive multiple of the lot size (${l.lot_size || 1})`;
    if (!isWhole(l.lots)) return "lots must be a whole number, 1 or more";
    if (l.err) return l.err;
    if (!l.token) return "pick its instrument";
    return mode === "enter" && !l.atm ? orderPxProblem(l, l.tick_size) : "";
  }

  const noLeg = (when) => [...when.matchAll(LEG_REF)].some((m) => Number(m[2]) === 0);

  // every bad box of the form, naming its leg / rule
  /** @param {Form} f */
  function formProblems(f) {
    const out = [];
    f.legs.forEach((l, i) => {
      const p = legProblem(l, f.mode), same = !p && twice(f, l);
      if (p) out.push(`Leg ${i + 1} ${legText(l)}: ${p}`);
      else if (same && f.legs.indexOf(same) < i) out.push(`Leg ${i + 1} ${legText(l)}: the same as leg ${f.legs.indexOf(same) + 1}`);
    });
    for (const key of /** @type {RuleKey[]} */ (f.mode === "enter" ? ["entry_rules", "rules"] : ["rules"])) {
      const label = key === "entry_rules" ? "Entry rule" : f.mode === "watch" ? "Rule" : "Exit rule";
      const t = f[triggerKey(key)], trig = key === "entry_rules" ? "Entry trigger" : f.mode === "watch" ? "Trigger" : "Exit trigger";
      if (t && !t.when.trim()) out.push(`${trig}: write its condition`);
      if (t && noLeg(t.when)) out.push(`${trig}: leg 0 in the formula is a leg that was removed`);
      f[key].forEach((r, n) => {
        if (!isWhole(r.times) || Number(r.times) > 100) out.push(`${label} ${n + 1}: fire 1 to 100 times`);
        if (noLeg(r.when)) out.push(`${label} ${n + 1}: leg 0 in the formula is a leg that was removed`);
        if (r.then === "orders") r.actions.forEach((x) => { const p = actionProblem(x); if (p) out.push(`${label} ${n + 1} ${x.symbol || "order"}: ${p}`); });
      });
    }
    return out;
  }

  // true when the form can be sent; else says what to correct
  function checkForm(what) {
    const bad = formProblems(A.form);
    if (!bad.length) return true;
    toast(`${what}: correct ${bad.length > 1 ? "these" : "this"} first. ${bad.join("; ")}`, "err");
    ui.paintDraftLegs();
    return false;
  }

  // One click at a time: a second click (Save, Start, Square off, Add...) while the first is still going, awaits and
  // dialogs included, does nothing. The editor and the list are locked meanwhile, so what is confirmed is what is sent.
  async function guarded(fn) {
    if (A.busy) return;
    A.busy = true; paintBusy();
    try { return await fn(); } finally { A.busy = false; paintBusy(); }
  }

  function paintBusy() {
    for (const id of ["detail", "list"]) { const n = $(id); if (n) n.inert = A.busy; }
    const nb = $("new");
    if (nb) nb.disabled = A.busy;
  }

  function payload() {
    const f = A.form;
    const body = { name: f.name, description: f.description, phone: f.phone, mode: f.mode, product: f.product };
    if (!ACTIVE.includes(ui.current()?.state)) {
      const out = (r, then) => ({ name: r.name, when: r.when, then, times: Number(r.times), stop: !!r.stop, basket: then === "basket" ? r.basket : "",
        actions: then === "orders" ? r.actions.map((x) => ({ token: Number(x.token), leg: x.leg ?? null, side: x.side, qty: x.side === "CLOSE" ? 0 : Number(x.qty),
          order_type: x.order_type || "MARKET", price: Number(x.price) || 0, trigger_price: Number(x.trigger_price) || 0 })) : [] });
      body.rules = f.rules.map((r) => out(r, r.then));
      body.entry_rules = f.mode === "enter" ? f.entry_rules.map((r) => out(r, r.then)) : [];
      body.entry_join = f.entry_join; body.exit_join = f.exit_join;
      body.entry_trigger = { when: f.entry_trigger?.when || "" }; body.exit_trigger = { when: f.exit_trigger?.when || "" };
    }
    if (legsEditable(ui.current())) body.legs = f.legs.map(legBody);
    return body;
  }

  async function save(quiet = false) {
    if (!checkForm("Not saved")) return false;
    try {
      const body = payload();
      const a = A.form.id
        ? await api(`/api/algos/${A.form.id}`, { method: "PUT", body })
        : await api("/api/algos", { method: "POST", body });
      // the order types as the server kept them: a server still running older code drops them
      const lost = (body.legs || []).flatMap((l, i) => ((a.legs[i]?.order_type || "MARKET") !== l.order_type ? [a.legs[i]?.symbol || `leg ${i + 1}`] : []));
      if ((body.legs || []).some((l, i) => l.atm && l.atm.op !== a.legs[i]?.atm?.op || l.atm && !a.legs[i]?.atm)) toast("Saved, but the server didn't keep ATM / LTP. Restart the server: it is running older code.", "err");
      if (body.description.trim() && !a.description) toast("Saved, but the server didn't keep the description. Restart the server: it is running older code.", "err");
      if ((body.entry_trigger?.when && !a.entry_trigger?.when) || (body.exit_trigger?.when && !a.exit_trigger?.when)) toast("Saved, but the server didn't keep the trigger. Restart the server: it is running older code.", "err");
      if (body.phone && !a.phone) toast("Saved, but the server didn't keep Ring my phone. Restart the server: it is running older code.", "err");
      if (lost.length) toast(`Saved, but the server didn't keep the order type of ${lost.join(", ")}. Restart the server: it is running older code.`, "err");
      ui.upsert(a);
      A.sel = a.id; A.form = toForm(a); A.dirty = false;
      ui.renderList(); ui.renderDetail();
      if (!quiet) toast("Saved", "ok");
      return true;
    } catch (e) { toast(e.message, "err"); return false; }
  }

  // a formula test in the algo being edited: ALGOPNL() of this algo, or (not started) from these legs
  const testBody = (expr) => {
    const f = A.form;
    return f ? { expr, algo: f.id || null, mode: f.mode, legs: f.legs.map((l) => ({ token: Number(l.token), held: !!l.held })) } : { expr };
  };

  return { newAlgo, add, pushLeg, atLtp, touch, legProblem, formProblems, checkForm, guarded, payload, save, testBody };
}
