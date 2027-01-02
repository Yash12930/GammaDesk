// Prices, P&L and states painted onto the page without redrawing it.
import { api, Feed } from "../api.js";
import { px, signed, cls, el, sided } from "../fmt.js";
import { toForm, signedQty, sideQty, pickRow, orderProduct, ACTIVE, LEG_STATUS, LEGS_PNL, entryText, untriggered } from "./text.js";

/** @param {Ui} ui @returns {LivePart} */
export function livePart(ui) {
  const { A, $, isAlerts } = ui;

  // What a held leg of an Enter algo does at Start / entry, from your positions right now (null until they load).
  // The leg is the position you want after entry: what you hold is adopted, the difference is ordered.
  /** @param {FormLeg} l */
  function heldPlan(l) {
    if (!A.posQty) return null;
    const held = A.posQty.get(Number(l.token)) || 0;
    const want = (l.side === "SELL" ? -1 : 1) * Number(l.lots) * (l.lot_size || 1);
    // every leg's order is sent at entry exactly as typed; what you already hold is adopted alongside
    if (!held) return { held, want, order: want, adopt: 0, after: want };
    return { held, want, order: want, adopt: held, after: held + want };
  }

  function patchLive() {
    const a = ui.current();
    if (!a || !A.form || A.form.id !== a.id) { ui.followAtm(null); return; }
    const stEl = $("detail").querySelector('[data-live="state"]');
    if (stEl && stEl.textContent !== ui.stateText(a)) {
      // state changed under us (fill, exit, stop): rebuild so buttons match, unless the user is mid-edit
      if (!A.dirty) { A.form = toForm(a); ui.renderDetail(); return; }
      stEl.textContent = ui.stateText(a); stEl.className = `st ${a.state}`;
    }
    ui.followAtm(a);
    const live = $("live");
    if (live) paintLive(live, a);
    for (const key of /** @type {RuleKey[]} */ (["rules", "entry_rules"])) {
      const t = $("detail").querySelector(`.rstat[data-trigger="${key}"]`);
      if (t) t.textContent = ui.triggerStateText(a, key);
      (a[key] || []).forEach((r, n) => { const s = $("detail").querySelector(`.rstat[data-rule="${key}:${n}"]`); if (s) s.textContent = ui.ruleStateText(r, a); });
    }
    const legs = $("legs");
    if (legs) for (const [i, fl] of A.form.legs.entries()) {
      const l = ui.serverLeg(fl, a), tr = legs.querySelector(`tr[data-i="${i}"]`);
      if (!l || !tr || l.status === "pending") continue;  // not started: paintDraftLegs shows live prices
      tr.querySelector('[data-c="entry"]').textContent = l.entry_price != null ? px(l.entry_price) : "-";
      tr.querySelector('[data-c="ltp"]').textContent = px(l.status === "closed" ? l.exit_price : l.ltp);
      const p = tr.querySelector('[data-c="pnl"]');
      p.textContent = l.pnl != null ? signed(l.pnl) : "-";
      p.className = `num ${cls(l.pnl)}`;
      const s = tr.querySelector('[data-c="status"]');
      let [label, why, tone] = legStatus(l.status);
      if (l.held && a.mode === "enter" && a.state === "waiting" && l.status === "open") {
        label = l.adjust ? `held ${signedQty(l.qty)} · ${sideQty(l.adjust)} at entry` : "held · waiting";
        why = l.adjust ? `${sideQty(l.adjust)} at entry → ${signedQty(l.qty + l.adjust)}` : "Held; no order";
      }
      if (l.adjusting) { label = "ordering"; why = `${sideQty(l.adjust)} sent`; }
      if (l.adjusted && l.status === "open") { label = `open · now ${signedQty(l.qty)}`; why = `${signedQty(l.qty)} @ ${px(l.entry_price)}`; }
      if (s.textContent !== label) s.replaceChildren(...sided(label));
      s.title = why + (l.note ? `\n${l.note}` : "");
      s.className = `l lst ${tone}`;
    }
    const log = $("log");
    if (log) log.replaceChildren(...(a.log.length ? a.log.map((e) => el("div", { class: `e ${e.level}` }, el("span", { class: "muted" }, e.time), el("span", {}, ...sided(e.msg))))
      : [el("div", { class: "muted" }, "Nothing yet")]));
  }

  // Legs that aren't running yet (just added, unsaved, or a saved draft) still show live numbers:
  // LTP from the browser's own price feed; for held legs also the entry (your position's average
  // price) and P&L. Other legs get theirs when they fill (an algo) / when you press Start (an alert).
  // force: read them now (Start's confirmation), not a copy up to 15 s old. Returns whether this read worked.
  async function loadPositionAverages(force = false) {
    if (!force && A.posAt && Date.now() - A.posAt < 15000) return A.posOk;
    A.posAt = Date.now();
    const seq = A.posSeq = (A.posSeq || 0) + 1;
    let ok = false;
    try {
      const pos = await api("/api/positions");
      ok = true;
      if (seq < (A.posDone || 0)) return ok;  // a later read already landed: never paint an older one over it
      A.posDone = seq;
      A.posRows = new Map();
      for (const p of pos.filter((p) => p.qty && p.token)) A.posRows.set(Number(p.token), [...(A.posRows.get(Number(p.token)) || []), p]);
      const picked = [...A.posRows].map(([t, rows]) => /** @type {[number, Position]} */ ([t, pickRow(rows, orderProduct(rows[0].exchange, A.form?.product || "NRML"))]));
      A.posAvg = new Map(picked.map(([t, p]) => [t, Number(p.avg_price)]));
      A.posQty = new Map(picked.map(([t, p]) => [t, Number(p.qty)]));
      A.posRow = new Map(picked);
    } catch { A.posAvg = A.posAvg || new Map(); }
    if (seq === A.posSeq) A.posOk = ok;
    paintDraftLegs();
    return ok;
  }

  function paintDraftLegs() {
    const f = A.form, box = $("legs");
    if (!f) return;
    const a = ui.current();
    // boxes that can't go out as typed: Save and Start refuse them
    const problems = ACTIVE.includes(a?.state) ? [] : ui.formProblems(f);
    const blocked = [];
    for (const [i, l] of (box ? f.legs : []).entries()) {
      const sv = ui.serverLeg(l, a);
      if (sv && sv.status !== "pending") continue;  // running: the server's numbers win (patchLive)
      const tr = box.querySelector(`tr[data-i="${i}"]`);
      if (!tr) continue;
      const ltp = Feed.get(l.token)?.ltp;
      const fromPosition = l.held;
      const entry = fromPosition && A.posAvg ? A.posAvg.get(Number(l.token)) : undefined;
      const qty = (l.side === "SELL" ? -1 : 1) * Number(l.lots) * (l.lot_size || 1);
      const plan = l.held ? heldPlan(l) : null;
      const pnlQty = plan ? plan.adopt : qty;  // an Enter held leg: P&L of what you hold now, not of the target
      // a held leg: Kite's P&L column for the contract, moved on with the live price
      const row = fromPosition && A.posRow ? A.posRow.get(Number(l.token)) : undefined;
      const pnl = row && row.pnl != null ? Number(row.pnl) + (ltp != null && row.ltp ? (ltp - row.ltp) * row.qty * (row.multiplier || 1) : 0)
        : entry != null && ltp != null && pnlQty ? (ltp - entry) * pnlQty * (l.multiplier || 1) : null;
      tr.querySelector('[data-c="entry"]').textContent = entry != null ? px(entry) : "-";
      tr.querySelector('[data-c="entry"]').title = entry != null ? "Your position's average price" : `Set at ${isAlerts ? "Start" : "entry"}`;
      tr.querySelector('[data-c="ltp"]').textContent = ltp != null ? px(ltp) : "-";
      const p = tr.querySelector('[data-c="pnl"]');
      p.textContent = pnl != null ? signed(pnl) : "-";
      p.className = `num ${cls(pnl)}`;
      const bad = ui.legProblem(l, f.mode);
      const [label, why, tone] = bad ? ["correct it", bad, "down"] : draftStatus(l);
      const st = tr.querySelector('[data-c="status"]');
      if (st.textContent !== label) st.replaceChildren(...sided(label));
      st.title = why; st.className = `l lst ${tone}`;
      if (tone === "down" && !bad) blocked.push(`${l.symbol}: ${why}`);
    }
    if (!ACTIVE.includes(a?.state)) {
      const anyRules = f.entry_rules.length || f.rules.length;
      const ruleSends = [...f.entry_rules, ...f.rules].some((r) => r.then === "orders" || r.then === "basket");
      const legSends = f.legs.some((l) => !l.held || heldPlan(l)?.order);
      const known = !f.legs.some((l) => l.held) || A.posQty;  // held legs: wait for the positions
      if (isAlerts) {
        if (!f.rules.length) blocked.push("No rules: add one");
        else if (!f.legs.length && [...f.rules, f.exit_trigger].some((r) => r && LEGS_PNL.test(r.when))) blocked.push("The algo's P&L, target and stops need legs. For your positions without legs: PNL()");
      }
      else if (!f.legs.length) { if (anyRules && !ruleSends) blocked.push("No legs: add legs, or a rule that sends orders or executes a basket"); }
      else if (known && !legSends && !anyRules) blocked.push("Nothing to do: no orders to send and no rules");
      if (!isAlerts && f.exit_trigger && !f.rules.length) blocked.push("The exit trigger has no exit rules: add one, or remove the trigger");
    }
    // say it in plain sight, not just on hover: these legs stop the algo from starting
    const warn = $("block");
    if (warn) {
      const list = (head, items) => (items.length ? [el("div", {}, el("b", {}, head), ...items.flatMap((b, i) => [i ? el("br") : "", b]))] : []);
      warn.hidden = !blocked.length && !problems.length;
      warn.replaceChildren(...list("Correct before Save / Start: ", problems), ...list("Can't start yet: ", blocked));
    }
  }

  function legStatus(status) {
    if (isAlerts && status === "open") return ["followed", "Its P&L counts in the target and stops", "up"];
    if (isAlerts && status === "closed") return ["ended", "Followed until the alert ended", "muted"];
    return LEG_STATUS[status] || [status || "-", "", ""];
  }

  // Before the start: what will happen to this leg when you press Start.
  /** @param {FormLeg} l */
  function draftStatus(l) {
    if (!l.held) return isAlerts ? ["from Start", "P&L counts from its price at Start", "muted"] : ["new", l.atm ? `${l.atm.op ? "The option at that LTP" : "ATM"} is worked out again at entry, then ordered` : "Ordered when the entry condition is met", "muted"];
    if (!A.posQty) return ["checking…", "Looking up your positions", "muted"];
    const held = A.posQty.get(Number(l.token)) || 0;
    if (isAlerts) return held ? [`held ${signedQty(held)}`, "Kite's P&L for this contract", "up"] : ["not held", "P&L counts from its price at Start", "warn"];
    // a held leg: its order is sent at entry as typed, on top of what you hold
    const p = heldPlan(l);
    if (!held) return [`not held · ${sideQty(p.order)} at entry`, `Not held. ${sideQty(p.order)} at entry`, "warn"];
    return [`held ${signedQty(held)} · ${sideQty(p.order)} at entry`, `Holding ${signedQty(held)}. ${sideQty(p.order)} at entry → ${p.after ? signedQty(p.after) : "flat"}`, "warn"];
  }

  /** @param {Algo} a */
  function paintLive(box, a) {
    const stat = (k, v, c = "", big = false) => el("div", {}, el("div", { class: "k" }, k), el("div", { class: `v ${big ? "big" : ""} ${c}` }, v));
    const listText = (rules, join) => !rules.length ? "none" : rules.length === 1 ? "1 rule" : `${join === "and" ? "ALL" : "ANY"} of ${rules.length}`;
    const kids = [
      ...(isAlerts && !a.legs.length ? [] : [a.state === "waiting" && !a.legs.some((l) => l.status === "open") ? stat("Combined P&L", "not entered", "muted", true)
        : a.state === "waiting" ? stat("Held P&L (waiting)", signed(a.pnl), cls(a.pnl), true)
        : stat(a.state === "done" && !isAlerts ? "Realised P&L" : "Combined P&L", signed(a.pnl), cls(a.pnl), true),
      stat("Peak", a.peak != null ? signed(a.peak) : "-"),
      // 0: it was never in loss
      stat("Max loss", a.low == null ? "-" : a.low < 0 ? signed(a.low) : "0", a.low < 0 ? "down" : "")]),
      isAlerts ? null : stat("Entry", listText(a.entry_rules || [], a.entry_join), "muted"),
      stat(isAlerts ? "Rules" : "Exit", listText(a.rules || [], a.exit_join), "muted"),
    ].filter(Boolean);
    // the first, highest and lowest value of what a rule trails: an instrument (EXCHANGE:SYMBOL) or a formula
    for (const [k, m] of Object.entries(a.marks || {})) {
      const now = m.token == null ? m.now : Feed.get(m.token)?.ltp;
      kids.push(el("div", { class: "reason mark" }, `${m.token == null ? k : k.split(":").pop()}: from ${px(m.start)} · top ${px(m.high)} · bottom ${px(m.low)}`
        + (now != null && a.state !== "done" ? ` · now ${px(now)}, ${px(Math.max(0, m.high - now))} below the top, ${px(Math.max(0, now - m.low))} above the bottom` : "")));
    }
    const notes = [];
    if (a.state === "waiting") notes.push(entryText(a));
    if (["entering", "running"].includes(a.state) && untriggered(a, "rules")) notes.push(isAlerts ? "Waits for its trigger" : "Exit rules wait for the exit trigger");
    if (a.exit_reason && ["exiting", "done", "stopped"].includes(a.state)) notes.push(isAlerts ? `Ended: ${a.exit_reason}` : `Exit reason: ${a.exit_reason}`);
    if (notes.length) kids.push(el("div", { class: "reason" }, notes.join(" · ")));
    box.replaceChildren(...kids);
  }

  return { patchLive, loadPositionAverages, paintDraftLegs };
}
