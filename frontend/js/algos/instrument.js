// A leg's instrument, chosen in its row: name, CE / PE, ATM / LTP or a strike, steps, expiry.
import { Feed, api, query } from "../api.js";
import { toast, instLabel, el, expiryLabel } from "../fmt.js";
import { typing } from "../typing.js";
import { contracts, underlyings } from "./data.js";
import { atmKey, needTrig, contractText, ACTIVE, KINDS, PRICE_OPS } from "./text.js";

/** @param {Ui} ui @returns {InstrumentPart} */
export function instrumentPart(ui) {
  const { A, $, isAlerts } = ui;

  // where a leg is as saved on the server, if it is still that leg
  /** @param {FormLeg} l @param {Algo} a */
  function serverLeg(l, a) {
    const s = a && A.form?.id === a.id && l.srv != null ? a.legs[l.srv] : null;
    if (!s || !!s.held !== !!l.held || !s.atm !== !l.atm) return null;
    return (l.atm ? atmKey(s.atm) === atmKey(l.atm) : Number(s.token) === Number(l.token)) ? s : null;
  }

  // the leg (and the rule orders on it) is on this contract now
  /** @param {Form} f @param {FormLeg} l @param {Inst & { max_qty?: number, atm_strike?: number } | AlgoLeg} i */
  function putContract(f, l, i) {
    Object.assign(l, { token: i.token, symbol: i.symbol, name: i.name, kind: i.kind, exchange: i.exchange, expiry: i.expiry, strike: i.strike,
      lot_size: i.lot_size || 1, multiplier: i.multiplier || 1, tick_size: i.tick_size || null, max_qty: i.max_qty || null, atm_strike: i.atm_strike ?? null });
    l.qtyBad = null;
    const n = f.legs.indexOf(l);
    for (const r of [...f.rules, ...f.entry_rules]) for (const x of r.actions) if (x.leg === n) Object.assign(x, { token: i.token, symbol: i.symbol, exchange: i.exchange, lot_size: l.lot_size, tick_size: l.tick_size });
    Feed.subscribe([Number(l.token)]);
  }

  /** @param {Form} f @param {FormLeg} l @param {Inst} i */
  function setExact(f, l, i) {
    if (f.legs.some((x) => x !== l && !x.held && !x.atm && Number(x.token) === i.token)) { toast(`${instLabel(i)} is already a leg`, "err"); ui.renderDetail(); return; }
    l.atm = null; l.err = ""; delete l.srv;
    putContract(f, l, i);
    const n = f.legs.indexOf(l);
    for (const r of [...f.rules, ...f.entry_rules]) for (const x of r.actions) if (x.leg === n) x.leg = null;
    l.price = 0; l.trigger_price = 0;
    if (l.order_type === "LIMIT") ui.atLtp(f, l, i);
    ui.touch(); ui.renderDetail();
  }

  // ATM: the server says which contract that is now (and works it out again at entry)
  /** @param {Form} f @param {FormLeg} l @param {Atm} atm */
  function setAtm(f, l, atm) {
    const was = l.token, n = f.legs.indexOf(l);
    if (!l.atm && was) for (const r of f.rules) for (const x of r.actions) if (x.leg == null && Number(x.token) === Number(was)) x.leg = n;
    Object.assign(l, { atm, name: atm.name, kind: atm.kind }); delete l.srv;
    for (const x of [l, ...f.rules.flatMap((r) => r.actions.filter((y) => y.leg === n))]) {
      if (needTrig(x.order_type)) x.order_type = "MARKET";
      x.price = 0; x.trigger_price = 0;
    }
    ui.touch(); ui.renderDetail();
    return refreshAtm(f, l, true);
  }

  /** @param {Form} f @param {FormLeg} l */
  async function refreshAtm(f, l, redraw = false) {
    const key = atmKey(l.atm), q = query(l.atm);
    let i = null, err = "";
    try { i = await api(`/api/atm?${q}`); } catch (e) { err = e.message; }
    if (!l.atm || atmKey(l.atm) !== key || A.form !== f || !f.legs.includes(l)) return;
    const lot = l.lot_size;
    l.err = err;
    if (i) putContract(f, l, i);
    if (redraw || lot !== l.lot_size) ui.renderDetail();
    else { paintContract(f, l); ui.paintDraftLegs(); }
  }

  /** @param {Form} f @param {FormLeg} l */
  function paintContract(f, l) {
    const s = $("legs")?.querySelector(`tr[data-i="${f.legs.indexOf(l)}"] .lg-sym`);
    if (s) s.textContent = contractText(l);
  }

  // ATM legs follow the underlying: the server sends a saved one's contract; an edited one is asked for
  /** @param {Algo} a */
  function followAtm(a) {
    const f = A.form;
    if (!f?.legs.some((l) => l.atm)) return;
    const ask = !ACTIVE.includes(a?.state) && $("detail").offsetParent && Date.now() - (A.atmAt || 0) > 3000;
    if (ask) A.atmAt = Date.now();
    for (const l of f.legs.filter((x) => x.atm)) {
      const s = serverLeg(l, a);
      if (!s) { if (ask) refreshAtm(f, l); continue; }
      if (Number(s.token) === Number(l.token)) continue;
      putContract(f, l, s);
      paintContract(f, l);
    }
  }

  // instrument · CE / PE / FUT / Stock · ATM or a strike · steps; below: the expiry, and the contract it comes to
  /** @param {Form} f @param {FormLeg} l */
  function whatCell(f, l) {
    const box = el("div", { class: "lg-pick" }, nameIn(f, l)), more = el("div", { class: "lg-pick lg-more" });
    const opt = l.kind === "CE" || l.kind === "PE";
    const kind = l.atm ? l.atm.kind : l.kind, expiry = l.atm ? l.atm.expiry : l.expiry;
    const sel = (cls, title, list, value, onpick) => el("select", { class: cls, title, onchange: (e) => onpick(e.target.value) },
      ...list.map(([v, text]) => el("option", { value: v, selected: String(v) === String(value) }, text)));
    const failed = (e) => toast(e.message, "err");
    const exact = async (token) => setExact(f, l, await api(`/api/instrument/${token}`));
    // the strike's contract in that expiry, or the closest one listed there
    const strikeAt = async (exp, strike, k) => {
      const rows = ((await contracts(l.name, exp)).strikes || []).filter((r) => r[k === "CE" ? 1 : 2]);
      if (!rows.length) throw new Error(`no ${l.name} ${k} for ${expiryLabel(exp)}`);
      const r = rows.reduce((m, x) => (Math.abs(x[0] - strike) < Math.abs(m[0] - strike) ? x : m));
      await exact(r[k === "CE" ? 1 : 2]);
    };
    const draw = async () => {
      const c = await contracts(l.name);
      const kinds = [...(c.expiries.length ? ["CE", "PE"] : []), ...(c.futures.length ? ["FUT"] : []), ...(c.spot && (isAlerts || c.spot.tradable) ? [c.spot.kind] : [])];
      if (kind && !kinds.includes(kind)) kinds.push(kind);
      const onKind = (k) => {
        if (k === "FUT") setExact(f, l, c.futures[0]);
        else if (k === "EQ" || k === "IDX") setExact(f, l, c.spot);
        else if (l.atm) setAtm(f, l, { ...l.atm, kind: k });
        else if (opt) strikeAt(l.expiry, l.strike, k).catch(failed);
        else setAtm(f, l, { name: l.name, kind: k, steps: 0, expiry: "" });
      };
      const out = [sel("", "CE / PE, future or stock", kinds.map((k) => [k, KINDS[k]]), kind, onKind)];
      if (kind === "FUT") {
        out.push(sel("", "Expiry", c.futures.map((i) => [i.token, expiryLabel(i.expiry)]), l.token,
          (t) => setExact(f, l, c.futures.find((i) => String(i.token) === t))));
      } else if (kind === "CE" || kind === "PE") {
        const exps = c.expiries.map((d) => [d, expiryLabel(d)]);
        if (expiry && !c.expiries.includes(expiry)) exps.unshift([expiry, `${expiryLabel(expiry)} (over)`]);
        if (l.atm) exps.unshift(["", "Nearest"]);
        more.prepend(sel("", l.atm ? "Expiry; Nearest: the nearest one at entry" : "Expiry", exps, expiry,
          (v) => (l.atm ? setAtm(f, l, { ...l.atm, expiry: v }) : strikeAt(v, l.strike, kind).catch(failed))));
        const on = l.expiry || expiry || c.expiries[0];
        const rows = on ? ((await contracts(l.name, on)).strikes || []).filter((r) => r[kind === "CE" ? 1 : 2]) : [];
        const strikes = rows.map((r) => [r[0], String(r[0])]);
        if (!l.atm && !strikes.some(([k]) => k === l.strike)) strikes.unshift([l.strike, String(l.strike)]);
        // ATM is listed at its place among the strikes, so the list opens there
        const at = l.atm ? strikes.findIndex(([k]) => k >= l.atm_strike) : 0;
        strikes.splice(Math.max(at, 0), 0, ["ATM", "ATM"], ["LTP", "LTP"]);
        out.push(sel("", "ATM: follows the price until entry. LTP: the option at that price at entry. A strike: that contract", strikes,
          l.atm ? (l.atm.op ? "LTP" : "ATM") : l.strike, (v) => {
          const base = { name: l.name, kind, steps: 0, expiry: (l.atm ? l.atm.expiry : l.expiry) || "" };
          if (v === "ATM") { setAtm(f, l, base); return; }
          if (v === "LTP") { setAtm(f, l, { ...base, op: ">=", price: Feed.get(Number(l.token))?.ltp || 0 }); return; }
          const r = rows.find((x) => String(x[0]) === v);
          if (r) exact(r[kind === "CE" ? 1 : 2]).catch(failed);
        }));
        if (l.atm?.op) {
          out.push(sel("lg-op", "At or above / at or below the price; the closest option is picked", [...new Set([...PRICE_OPS, l.atm.op])].map((o) => [o, o]), l.atm.op, (v) => setAtm(f, l, { ...l.atm, op: v })));
          out.push(el("input", { type: "number", class: `lg-px ${l.atm.price > 0 ? "" : "bad"}`, min: "0", step: "0.05", placeholder: "LTP", title: "Option's LTP at entry", value: l.atm.price || "",
            // not redrawn while typed: the row keeps the cursor, and a click on Save lands
            oninput: (e) => { l.atm = { ...l.atm, price: Number(e.target.value) || 0 }; l.err = l.atm.price > 0 ? "" : "enter its LTP"; e.target.classList.toggle("bad", !!l.err); ui.touch(); },
            onchange: () => { if (l.atm?.price > 0) refreshAtm(f, l); } }));
        } else if (l.atm) {
          const steps = [];
          for (let s = Math.max(20, l.atm.steps); s >= Math.min(-20, l.atm.steps); s--)
            steps.push([s, s ? `${s > 0 ? "+" : ""}${s} ${(s > 0) === (kind === "CE") ? "OTM" : "ITM"}` : "0 steps"]);
          out.push(sel("", "Strikes above (+) or below (-) ATM", steps, l.atm.steps, (v) => setAtm(f, l, { ...l.atm, steps: Number(v) })));
        }
      }
      box.append(...out);
    };
    if (l.name) draw().catch((e) => box.append(el("span", { class: "down", style: "font-size:11px" }, e.message)));
    more.append(el("span", { class: "lg-sym muted" }, contractText(l)));
    return el("div", {}, box, more);
  }

  // the instrument box: type a name, or a whole contract (NIFTY 26000 CE, 5 JAN, a trading symbol), and pick it
  /** @param {Form} f @param {FormLeg} l */
  function nameIn(f, l) {
    const shown = l.name || l.symbol || "";
    const input = el("input", { type: "text", class: "lg-name", value: shown, placeholder: "Instrument", title: "Name, or a whole contract: name, strike, CE / PE, expiry", spellcheck: "false" });
    const list = el("div", { class: "xp-results hidden" });
    let hits = [], at = 0;
    const close = () => { search.stop(); hits = []; list.classList.add("hidden"); };
    const take = (h) => {
      close();
      if (h.inst) setExact(f, l, h.inst);
      else setAtm(f, l, { steps: 0, ...l.atm, name: h.name, kind: l.kind === "PE" ? "PE" : "CE", expiry: "" });
    };
    const mark = () => [...list.children].forEach((n, k) => { n.classList.toggle("on", k === at); if (k === at) n.scrollIntoView({ block: "nearest" }); });
    const ask = async (text) => {
      const q = text.toUpperCase(), [names, res] = await Promise.all([underlyings(), api(`/api/search?q=${encodeURIComponent(q)}&limit=60&options=true`)]);
      const one = !/\s/.test(q);
      const opts = one ? names.filter((n) => n.includes(q)).sort((x, y) => Number(y === q) - Number(x === q) || Number(y.startsWith(q)) - Number(x.startsWith(q))) : [];
      // a bare name: its options are picked in the row, so only what isn't an option is listed beside it
      return [...opts.map((name) => ({ name, text: name, note: "options" })),
        ...res.filter((i) => (isAlerts || i.tradable) && !(one && opts.includes(i.name) && (i.kind === "CE" || i.kind === "PE")))
          .map((i) => ({ inst: i, text: instLabel(i), note: `${KINDS[i.kind]} · ${i.exchange}` }))].slice(0, 60);
    };
    const show = (found) => {
      hits = found; at = 0;
      list.replaceChildren(...(hits.length ? hits.map((h) => el("div", { class: "xp-hit", onmousedown: (e) => { e.preventDefault(); take(h); } },
        el("span", {}, h.text), el("span", { class: "muted" }, h.note))) : [el("div", { class: "muted", style: "padding:6px 10px" }, "No match")]));
      mark();
      list.classList.remove("hidden");
    };
    const search = typing(input, ask, show, close);
    input.addEventListener("focus", () => input.select());
    input.addEventListener("blur", () => { close(); input.value = shown; });
    input.addEventListener("keydown", async (e) => {
      if (e.key === "Escape") { input.blur(); return; }
      if (e.key === "Enter") { e.preventDefault(); if (await search.ready() && hits.length) take(hits[at]); return; }
      if (list.classList.contains("hidden") || !hits.length) return;
      if (e.key === "ArrowDown" || e.key === "ArrowUp") { e.preventDefault(); at = (at + (e.key === "ArrowDown" ? 1 : hits.length - 1)) % hits.length; mark(); }
    });
    return el("div", { class: "lg-namebox" }, input, list);
  }

  return { serverLeg, setAtm, followAtm, whatCell };
}
