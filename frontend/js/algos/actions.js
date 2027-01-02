// Start, Stop, Square off, Delete.
import { api } from "../api.js";
import { getBaskets, marginFor, marginShort, TOGETHER } from "../baskets.js";
import { px, int, expiryLabel, toast, pick } from "../fmt.js";
import { getOrderMode } from "../orders.js";
import { askNotify } from "./notify.js";
import { basketName, actionText, vsLtp, resumable, signedQty, pickRow, orderProduct, atmText, typeText, toForm, forceOptions, untriggered } from "./text.js";

/** @param {Ui} ui @returns {ActionsPart} */
export function actionsPart(ui) {
  const { A, isAlerts } = ui;

  const where = () => {
    const mode = getOrderMode();
    return mode === "live" ? "REAL orders through Kite" : mode === "paper" ? "paper (simulated) orders" : "orders (live orders are locked, so they will be refused)";
  };

  // Every rule of a list, with what it does and whether it is TRUE now (it then fires as soon as it starts).
  // fired: also how often an orders / basket rule has fired (a resume keeps the counts).
  async function ruleLines(label, rules, fired = null) {
    const out = [];
    for (const [n, r] of rules.entries()) {
      let now = "";
      try { const t = await api("/api/expr/test", { method: "POST", body: ui.testBody(r.when) }); now = t.ok && t.value === true ? "  ⚠ TRUE NOW" : ""; } catch { /* the server checks it too */ }
      const does = r.then === "enter" ? "enter" : r.then === "exit" ? "exit"
        : r.then === "basket" ? `execute basket "${basketName(r.basket)}"` : r.actions.map((x) => actionText(x) + vsLtp(x, x.side)).join(", ");
      // a basket that will really be executed: its margin, as Kite works it out now
      let margin = "";
      const bk = r.then === "basket" ? getBaskets().find((b) => b.id === r.basket) : null;
      if (bk?.items.length) {
        const m = await marginFor(bk.items.filter((it) => it.instrument));
        margin = m.error ? "" : `, margin ₹${px(m.final)}` + (marginShort(m) ? ` ⚠ short by ₹${px(marginShort(m))}` : "");
      }
      const sends = r.then === "orders" || r.then === "basket";
      const times = sends && fired ? ` (fired ${fired[n]?.fired || 0} of ${r.times})` : sends && r.times > 1 ? ` (up to ${r.times} times)` : "";
      out.push(`${label} ${n + 1}: ${r.when} → ${does}${margin}${times}${now}`);
    }
    return out;
  }

  // a list's trigger, and whether it is TRUE now
  async function triggerLine(label, t) {
    if (!t) return [];
    let now = "";
    try { const r = await api("/api/expr/test", { method: "POST", body: ui.testBody(t.when) }); now = r.ok && r.value === true ? "  ⚠ TRUE NOW" : ""; } catch { /* the server checks it too */ }
    return [`${label} trigger: ${t.when}${now}`];
  }

  // Start: saves unsaved edits first, then confirms exactly what the server will do with the saved algo, then starts it.
  // The editor is locked from the first click to the end (guarded); an edit that still got in stops the start.
  async function startAlgo() {
    if (!ui.checkForm("Not started")) return;
    if (isAlerts) await askNotify();
    if ((A.dirty || !A.form.id) && !(await ui.save(true))) return;
    const f = A.form, a = ui.current(), id = f.id;
    const snap = JSON.stringify(ui.payload());
    const joinText = (rules, j, what) => rules.length > 1 ? (j === "and" ? `ALL ${what} rules are` : `ANY ${what} rule is`) : `the ${what} rule is`;
    let text = "";
    if (isAlerts) { /* nothing is ever sent: no confirmation */
    } else if (resumable(a)) {
      // the server's resume: the open legs as they are, no entry orders, rule fired counts kept
      const open = a.legs.filter((l) => l.status === "open").map((l) => `${signedQty(l.qty)} ${l.symbol}${l.product ? ` ${l.product}` : ""}`);
      const waits = untriggered(a, "rules");
      const rules = [...(waits ? await triggerLine("Exit", f.exit_trigger) : []), ...await ruleLines("Exit rule", f.rules, a.rules)];
      const exit = !f.rules.length ? `No exit rules: it finishes at once and leaves the legs open`
        : `Exit rules are checked again (${f.rules.length > 1 ? `${f.exit_join === "and" ? "ALL" : "ANY"} of ${f.rules.length}` : "1 rule"})${waits ? ", once the exit trigger has been TRUE" : ""}`;
      text = `Resume "${f.name}"?\n\nMonitoring resumes for its open legs:\n  ${open.join("\n  ")}\n\n`
        + `No entry orders are sent. ${exit}.`
        + (rules.length ? `\n\n${rules.join("\n")}` : "")
        + `\n\nRefused if a rule that exits is TRUE now. Using ${where()}.`;
    } else {
      // every leg's order exactly as typed (all are sent at entry, held or not); held legs: what you hold, read now
      const posOk = f.legs.some((l) => l.held) ? await ui.loadPositionAverages(true) : true;
      /** @param {FormLeg} l */
      const prod = (l) => orderProduct(l.exchange, f.product);
      /** @param {FormLeg} l */
      const heldProd = (l) => { const rs = A.posRows?.get(Number(l.token)); return rs?.length ? String(pickRow(rs, prod(l)).product || prod(l)).toUpperCase() : prod(l); };
      // above the exchange freeze quantity an order goes out as several orders
      /** @param {FormLeg} l */
      const sliced = (l, q) => (l.max_qty && q > l.max_qty ? `, as ${Math.ceil(q / l.max_qty)} orders of up to ${int(l.max_qty)}` : "");
      /** @param {FormLeg} l */
      const legLine = (l) => {
        const q = Number(l.lots) * (l.lot_size || 1), what = l.atm ? `${atmText(l.atm)}${l.atm.expiry ? ` ${expiryLabel(l.atm.expiry)}` : ""} (now ${l.symbol})` : l.symbol;
        const base = `${l.side} ${int(q)} ${what} ${typeText(l)}`, ltp = vsLtp(l, l.side);
        if (!l.held) return `${base} ${prod(l)}${ltp} (new trade${sliced(l, q)})`;
        if (!posOk) return `${base}${ltp} (held leg: positions unavailable${sliced(l, q)})`;
        const held = A.posQty?.get(Number(l.token)) || 0;
        if (!held) return `${base} ${prod(l)}${ltp} (not held: new trade${sliced(l, q)})`;
        const after = held + (l.side === "SELL" ? -q : q);
        return `${base} ${heldProd(l)}${ltp} (you hold ${signedQty(held)} → ${after ? signedQty(after) : "flat"}${sliced(l, q)})`;
      };
      const orders = [...f.legs].sort((x, y) => Number(x.side !== "BUY") - Number(y.side !== "BUY")).map(legLine);  // sent buys first
      const rules = [...await triggerLine("Entry", f.entry_trigger), ...await ruleLines("Entry rule", f.entry_rules),
        ...await triggerLine("Exit", f.exit_trigger), ...await ruleLines("Exit rule", f.rules)];
      const lines = [
        `Entry: ${f.entry_rules.length ? `when ${joinText(f.entry_rules, f.entry_join, "entry")} TRUE${f.entry_trigger ? ", once the entry trigger has been TRUE" : ""}` : f.entry_trigger ? "when the entry trigger is TRUE" : "now, at Start"}`,
        f.legs.length ? `Legs' orders at entry, buys first:\n  ${orders.join("\n  ")}${orders.length > 1 ? `\n${TOGETHER} The algo then stops.` : ""}` : "No legs",
        `Exit: ${f.rules.length ? `when ${joinText(f.rules, f.exit_join, "exit")} TRUE${f.exit_trigger ? ", once the exit trigger has been TRUE" : ""}` : "none; done once the orders fill, positions left as they are"}`,
      ];
      text = `Start "${f.name}"?\n\n${lines.join("\n")}${rules.length ? `\n\n${rules.join("\n")}` : ""}\n\nUsing ${where()}.`;
    }
    if (text && !confirm(text)) return;
    // what was confirmed must be what the server has saved: an edit or another algo picked meanwhile stops it here
    if (A.sel !== id || A.dirty || JSON.stringify(ui.payload()) !== snap) { toast("Changed while confirming: not started. Press Start again.", "err"); return; }
    if (!isAlerts) askNotify();
    try {
      const r = await api(`/api/algos/${id}/start`, { method: "POST" });
      ui.upsert(r); A.form = toForm(r); A.dirty = false;
      ui.renderList(); ui.renderDetail();
    } catch (e) { toast(e.message, "err"); await ui.reloadAlgos(); }
  }

  async function action(kind) {
    const a = ui.current();
    if (kind === "delete") {
      if (!confirm(`Delete "${a.name}"?`)) return;
      try { A.seq = (await api(`/api/algos/${a.id}`, { method: "DELETE" })).seq; } catch (e) { toast(e.message, "err"); return; }
      A.list = A.list.filter((x) => x.id !== a.id); A.dirty = false;
      A.list.length ? ui.select(A.list[0].id) : (A.sel = null, A.form = null, ui.renderList(), ui.renderEmpty());
      return;
    }
    try {
      const r = await api(`/api/algos/${a.id}/${kind}`, { method: "POST" });
      ui.upsert(r); A.form = toForm(r); A.dirty = false;
      ui.renderList(); ui.renderDetail();
    } catch (e) { toast(e.message, "err"); await ui.reloadAlgos(); }
  }

  // one algo: set its entry or exit rules TRUE (asks which when both can be); with no rules being checked,
  // cancel its unfilled orders and exit its open legs at market
  /** @param {Algo} a */
  async function squareOff(a) {
    a = A.list.find((x) => x.id === a.id) || a;  // as the server last sent it, not as the button was drawn
    const opts = forceOptions(a);
    if (opts.length) {
      const join = (rules, j) => rules.length > 1 ? `${rules.length} rules, ${j === "and" ? "ALL" : "ANY"}` : "1 rule";
      const which = opts.length === 1 ? opts[0] : await pick(`Square off "${a.name}": set which rules TRUE?`, [
        a.entry_rules.length ? { value: "entry", label: "Entry rules", note: join(a.entry_rules, a.entry_join) } : { value: "entry", label: "Entry trigger", note: "enters now" },
        { value: "exit", label: "Exit rules", note: join(a.rules, a.exit_join) }]);
      if (!which) return;
      const rules = which === "entry" ? a.entry_rules : a.rules, what = rules.length ? `${which} rules` : `${which} trigger`;
      const does = rules.map((r, n) => `${which === "entry" ? "Entry" : "Exit"} rule ${n + 1}: ${r.then === "enter" ? "enter" : r.then === "exit" ? "exit (square off every leg)"
        : r.then === "basket" ? `execute basket "${basketName(r.basket)}"` : r.actions.map((x) => actionText(x) + vsLtp(x, x.side)).join(", ")}`);
      if (which === "entry" && !rules.some((r) => r.then === "enter") && a.legs.length) does.push("then enter: place the legs' orders");
      if (!confirm(`Set the ${what} of "${a.name}" TRUE now?\n\n${does.join("\n")}`)) return;
      try {
        const r = await api(`/api/algos/${a.id}/exit`, { method: "POST", body: { which } });
        ui.upsert(r);
        if (A.sel === r.id && !A.dirty) A.form = toForm(r);
        ui.renderList(); if (A.sel === r.id && !A.dirty) ui.renderDetail();
        toast(`"${a.name}": ${what} set TRUE`, "ok");
      } catch (e) { toast(e.message, "err"); await ui.reloadAlgos(); }
      return;
    }
    const open = a.legs.filter((l) => l.status === "open" || l.status === "left");
    const legs = open.map((l) => `${l.qty > 0 ? "SELL" : "BUY"} ${int(Math.abs(l.qty))} ${l.symbol}`).join("\n  ");
    const msg = a.state === "entering"
      ? `Square off "${a.name}"?\n\nIts unfilled entry orders are cancelled, and whatever filled is exited at market.`
      : `Square off "${a.name}" at market now?\n\n  ${legs}` + (a.state === "done" ? "\n\n(Positions it left open when it finished.)" : "");
    if (!confirm(msg)) return;
    try {
      const r = await api(`/api/algos/${a.id}/exit`, { method: "POST" });
      ui.upsert(r);
      if (A.sel === r.id && !A.dirty) A.form = toForm(r);
      ui.renderList(); if (A.sel === r.id && !A.dirty) ui.renderDetail();
      toast(`Squaring off "${a.name}"`, "ok");
    } catch (e) { toast(e.message, "err"); await ui.reloadAlgos(); }
  }

  return { startAlgo, action, squareOff };
}
