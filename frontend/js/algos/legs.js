// The legs table, a leg's order type, and legs from positions or baskets.
import { Feed, api } from "../api.js";
import { addToBasket, getBaskets, saveBasketEdits, basketDirty } from "../baskets.js";
import { el, isWhole, isLotQty, int, toast, pxProblem, toTick, cls, signed, sideCls, sideSelect } from "../fmt.js";
import { underlyings } from "./data.js";
import { legsEditable, atmText, typeText, withoutLeg, atmKey, ORDER_TYPES, needPrice, needTrig, typeCounts, orderProduct } from "./text.js";

/** @param {Ui} ui @returns {LegsPart} */
export function legsPart(ui) {
  const { A, P, isAlerts } = ui;

  /** @param {Form} f @param {Algo} a */
  function secLegs(f, a) {
    const editable = legsEditable(a);
    const typed = !isAlerts;  // an alert sends no orders: no order type
    const cols = ["Instrument", "Side", ...(typed ? ["Type"] : []), "Lots", "Qty", "Entry", "LTP", "P&L", "Status", ""];
    const head = el("tr", {}, ...cols.map((h) => el("th", { class: ["Instrument", "Side", "Type", "Status"].includes(h) ? "l" : ["Lots", "Qty"].includes(h) ? "c" : "",
      title: h === "Type" ? "Entry order type. Exits are at market." : "" }, h)));
    const rows = f.legs.map((l, i) => {
      const lot = l.lot_size || 1;
      const own = editable && !(isAlerts && l.held);  // an alert's held leg follows whatever is held: nothing to type
      const side = own
        ? sideSelect(l.side, (s) => { l.side = s; ui.touch(); ui.paintDraftLegs(); })
        : el("span", { class: `side-${l.side}` }, l.side);
      // lots and total quantity are both editable and kept in step: type 100 with a lot of 20 and lots becomes 5.
      // Kept as typed: a bad box (lots 2.5, qty off a lot multiple) turns red and blocks Save / Start; never rounded.
      let lotsIn = null, qtyIn = null;
      if (own) {
        lotsIn = el("input", { type: "number", min: "1", step: "1", value: l.lots, class: isWhole(l.lots) ? "" : "bad", oninput: (e) => {
          l.lots = e.target.value; l.qtyBad = null;
          const ok = isWhole(l.lots);
          lotsIn.classList.toggle("bad", !ok); qtyIn.classList.remove("bad");
          qtyIn.value = ok ? Number(l.lots) * lot : "";
          ui.touch(); } });
        qtyIn = el("input", { type: "number", class: `qty-in ${l.qtyBad != null ? "bad" : ""}`, min: String(lot), step: String(lot),
          value: l.qtyBad != null ? l.qtyBad : isWhole(l.lots) ? Number(l.lots) * lot : "",
          title: lot > 1 ? `Multiple of ${lot}` : "", oninput: (e) => {
            const ok = isLotQty(e.target.value, lot);
            qtyIn.classList.toggle("bad", !ok);
            qtyIn.title = ok ? `${Number(e.target.value) / lot} lot(s)` : `Must be a multiple of the lot size (${lot})`;
            if (ok) { l.lots = Number(e.target.value) / lot; l.qtyBad = null; lotsIn.value = l.lots; lotsIn.classList.remove("bad"); }
            else l.qtyBad = e.target.value;
            ui.touch();
          } });
      }
      const row = el("tr", { dataset: { i } },
        el("td", { class: "l" }, el("div", { class: "lg-what" }, el("span", { class: "muted" }, String(i + 1)),
          editable && !l.held ? ui.whatCell(f, l) : el("div", {}, el("span", { class: "lg-sym" }, l.symbol), l.atm ? el("div", { class: "muted lg-atm" }, atmText(l.atm)) : null))),
        el("td", { class: "l" }, side),
        typed ? el("td", { class: "l" }, editable ? typeCell(l) : el("span", { class: "muted" }, typeText(l))) : null,
        el("td", { class: "c" }, own ? lotsIn : String(l.lots)),
        el("td", { class: "num q c" }, own ? qtyIn : int(Number(l.lots) * lot)),
        el("td", { class: "num", "data-c": "entry" }, "-"),
        el("td", { class: "num", "data-c": "ltp" }, "-"),
        el("td", { class: "num", "data-c": "pnl" }, "-"),
        el("td", { class: "l lst", "data-c": "status" }, "-"),
        el("td", {}, editable ? el("button", { class: "act", title: "Remove", onclick: () => removeLeg(f, i) }, "×") : null));
      return row;
    });
    const tools = editable ? el("div", { style: "display:flex; gap:8px; margin-top:10px" },
      el("button", { class: "btn small", onclick: () => ui.guarded(() => addLeg(f)) }, "+ Add leg"),
      el("button", { class: "btn small", onclick: () => openPicker("positions") }, "+ From my positions"),
      el("button", { class: "btn small", onclick: () => openPicker("basket") }, "+ From basket"),
      el("span", { class: "spacer" }),
      f.legs.length ? el("button", { class: "btn small", title: "Every leg as written, as orders in a basket", onclick: () => ui.guarded(() => legsToBasket(f)) }, "Save to basket") : null) : null;
    const sec = el("div", { class: "ad-sec" },
      el("h3", {}, isAlerts ? "Legs (optional)" : "Legs", el("span", { class: "muted", style: "text-transform:none; letter-spacing:0; font-weight:400" }, f.legs.length ? `${f.legs.length} leg(s)` : "")),
      f.legs.length ? el("table", { class: "grid legs2 lg", id: `${P}-legs` }, el("thead", {}, head), el("tbody", {}, ...rows))
        : el("div", { class: "help" }, isAlerts ? "For the target and stops: the P&L of positions you hold, or of any instruments from their price at Start." : "No legs: optional when a rule sends orders or executes a basket."),
      el("div", { class: "block-warn", id: `${P}-block`, hidden: true }),  // why Start would be refused (paintDraftLegs)
      tools);
    if (A.picker && editable) sec.append(A.picker === "positions" ? positionsPicker(f) : basketPicker(f));
    return sec;
  }

  // take a leg out; rules that name legs by number keep naming the same ones
  /** @param {Form} f */
  function removeLeg(f, i) {
    f.legs.splice(i, 1);
    for (const t of [f.entry_trigger, f.exit_trigger]) if (t) t.when = withoutLeg(t.when, i);
    for (const r of [...f.rules, ...f.entry_rules]) {
      r.when = withoutLeg(r.when, i);
      for (const x of r.actions) {
        if (x.leg === i) Object.assign(x, { leg: null, token: 0, symbol: "" });
        else if (x.leg > i) x.leg -= 1;
      }
    }
    ui.touch(); ui.renderDetail();
  }

  // a new row: the last leg's name and expiry (else the first underlying), at the first ATM strike not taken yet
  /** @param {Form} f */
  async function addLeg(f) {
    const last = [...f.legs].reverse().find((l) => !l.held && l.name && ["CE", "PE"].includes(l.kind));
    let name = last?.name;
    try { name ||= (await underlyings())[0]; } catch (e) { toast(e.message, "err"); return; }
    if (!name) { toast("No options listed", "err"); return; }
    const expiry = last ? (last.atm ? last.atm.expiry : last.expiry) : "";
    const taken = new Set(f.legs.filter((l) => l.atm).map((l) => atmKey(l.atm)));
    let atm = null;
    for (let s = 0; !atm; s++) atm = /** @type {Atm[]} */ ([{ name, kind: "CE", steps: s, expiry }, { name, kind: "PE", steps: -s || 0, expiry }]).find((x) => !taken.has(atmKey(x)));
    /** @type {FormLeg} */
    const l = { token: 0, symbol: "", side: "BUY", lots: 1, lot_size: 1, held: false, order_type: "MARKET", price: 0, trigger_price: 0 };
    f.legs.push(l);
    await ui.setAtm(f, l, atm);
  }

  // a leg's entry order type, and its price / trigger when the type needs them
  /** @param {FormLeg | RuleOrder & { atm?: null }} l */
  function typeCell(l) {
    l.order_type ||= "MARKET";
    const floats = l.atm || l.leg != null;  // an ATM leg's order: at the LTP when it goes out
    const tick = l.tick_size || 0.05;
    const bad = (key) => !!pxProblem(l[key], tick);
    const num = (key, title) => el("input", { type: "number", class: `px-in ${l[key] && bad(key) ? "bad" : ""}`, min: "0", step: String(tick),
      placeholder: title === "Trigger price" ? "trg" : "price", title: `${title} (tick ${tick})`,
      value: l[key] || "", oninput: (e) => { l[key] = e.target.value === "" ? 0 : Number(e.target.value); e.target.classList.toggle("bad", bad(key)); ui.touch(); } });
    return el("span", { class: "otype" },
      el("select", { onchange: (e) => {
        l.order_type = e.target.value;
        const leg = A.form.legs.find((x) => x === l);  // not a rule's order
        if (l.order_type === "LIMIT" && leg && !leg.atm && leg.token && !Number(leg.price)) ui.atLtp(A.form, leg, { token: Number(leg.token), tick_size: leg.tick_size });
        ui.touch(); ui.renderDetail();
      } },
        ...(floats ? ["MARKET", "LIMIT"] : ORDER_TYPES).map((t) => el("option", { selected: t === l.order_type }, t))),
      floats ? (l.order_type === "LIMIT" ? el("span", { class: "muted", title: "At the contract's LTP when the order is sent" }, "at LTP") : null)
        : needPrice(l.order_type) ? num("price", "Limit price") : null,
      !floats && needTrig(l.order_type) ? num("trigger_price", "Trigger price") : null);
  }

  // every leg as written (side, lots, order type), held or not, as orders in a basket
  /** @param {Form} f */
  async function legsToBasket(f) {
    const bad = f.legs.map((l, i) => ({ l, i, p: ui.legProblem(l, f.mode) })).filter((x) => x.p);
    if (bad.length) { toast(`Not added: ${bad.map(({ l, i, p }) => `Leg ${i + 1} ${l.symbol}: ${p}`).join("; ")}`, "err"); return; }
    // a basket holds contracts: an ATM leg goes in as the one it is on now, its LIMIT at the LTP
    const price = (l) => (l.atm && l.order_type === "LIMIT" ? toTick(Feed.get(Number(l.token))?.ltp || 0, l.tick_size, l.side) : Number(l.price) || 0);
    const none = f.legs.find((l) => l.atm && l.order_type === "LIMIT" && !price(l));
    if (none && f.mode === "enter") { toast(`Not added: no price for ${none.symbol} yet`, "err"); return; }
    const items = f.legs.map((l) => ({ token: Number(l.token), side: l.side, qty: Number(l.lots) * (l.lot_size || 1), product: orderProduct(l.exchange, f.product),
      order_type: f.mode === "enter" ? l.order_type || "MARKET" : "MARKET", price: price(l), trigger_price: Number(l.trigger_price) || 0 }));
    await addToBasket(items, `${items.length} leg(s)`);
  }

  function openPicker(kind) {
    A.picker = A.picker === kind ? null : kind;
    ui.renderDetail();
  }

  // a basket's orders as legs (side, quantity and order type; in the algo's product)
  /** @param {Form} f */
  function basketPicker(f) {
    const bks = getBaskets();
    const add = async (b) => {
      // edits still unsaved in the Baskets tab are saved first, so the legs match what that tab shows
      if (!(await saveBasketEdits(b.id))) return;
      b = getBaskets().find((x) => x.id === b.id) || b;
      let n = 0;
      for (const it of b.items) {
        const i = it.instrument;
        if (!i) continue;
        const lot = i.lot_size || 1;
        if (it.qty % lot) { toast(`${i.symbol}: ${it.qty} isn't a whole number of lots; skipped`, "err"); continue; }
        f.legs.push({ token: i.token, symbol: i.symbol, side: it.side, lots: it.qty / lot, lot_size: lot, kind: i.kind, exchange: i.exchange, name: i.name, expiry: i.expiry, strike: i.strike, multiplier: i.multiplier || 1,
          tick_size: i.tick_size || null, order_type: it.order_type || "MARKET", price: it.price || 0, trigger_price: it.trigger_price || 0 });
        n++;
      }
      A.picker = null; ui.touch(); ui.renderDetail();
      toast(`Added ${n} leg(s) from basket "${b.name}"`, n ? "ok" : "err");
    };
    return el("div", { class: "picker" },
      el("div", { class: "ph" }, el("b", {}, "Add a basket's orders as legs"), el("span", { class: "spacer" }),
        el("button", { class: "btn small", onclick: () => openPicker(null) }, "Close")),
      el("div", { class: "pl" }, ...(bks.length ? bks.map((b) => el("div", { class: "pr", style: "grid-template-columns:1fr auto auto" },
        el("span", {}, b.name, basketDirty(b.id) ? el("span", { class: "muted", title: "Saved when you add it" }, " · unsaved edits") : null),
        el("span", { class: "muted" }, `${b.items.length} order(s)` + (b.items.length ? ` · ${typeCounts(b.items)}` : "")),
        el("button", { class: "btn small", disabled: !b.items.length, onclick: () => ui.guarded(() => add(b)) }, "Add"))) : [el("div", { class: "empty" }, "No baskets yet: make one in the Baskets tab.")])));
  }

  /** @param {Form} f */
  function positionsPicker(f) {
    const list = el("div", { class: "pl" }, el("div", { class: "empty" }, "Loading positions…"));
    const box = el("div", { class: "picker" },
      el("div", { class: "ph" }, el("b", {}, "Your open positions"), el("span", { class: "spacer" }),
        el("button", { class: "btn small primary", onclick: () => ui.guarded(addChecked) }, "Add selected"),
        el("button", { class: "btn small", onclick: () => openPicker(null) }, "Close")), list);
    let rows = [];
    api("/api/positions").then((pos) => {
      rows = pos.filter((p) => p.qty && p.token && !f.legs.some((l) => l.token === Number(p.token) && (l.held)));
      if (!rows.length) { list.replaceChildren(el("div", { class: "empty" }, "No open positions to add.")); return; }
      list.replaceChildren(...rows.map((p, i) => el("label", { class: "pr" },
        el("input", { type: "checkbox", dataset: { i } }), el("span", {}, p.symbol),
        el("span", { class: `num ${sideCls(p.qty)}` }, `${p.qty > 0 ? "+" : ""}${int(p.qty)}`),
        el("span", { class: `num ${cls(p.pnl)}` }, signed(p.pnl)))));
    }).catch((e) => list.replaceChildren(el("div", { class: "empty" }, e.message)));

    async function addChecked() {
      const picked = [...list.querySelectorAll("input:checked")].map((c) => rows[Number(c.dataset.i)]);
      if (!picked.length) { toast("Tick the positions to add", "err"); return; }
      // already a held leg (added since the list was drawn, or another product's row of it): one held leg per contract
      const isLeg = (p) => f.legs.some((l) => l.held && Number(l.token) === Number(p.token));
      const skipped = [];
      for (const p of picked) {
        if (isLeg(p)) { skipped.push(p.symbol); continue; }
        let inst;
        try { inst = await api(`/api/instrument/${p.token}`); } catch (e) { toast(`${p.symbol}: ${e.message}`, "err"); continue; }
        if (isLeg(p)) { skipped.push(p.symbol); continue; }  // checked again after the wait
        (A.posAvg ||= new Map()).set(Number(p.token), Number(p.avg_price));
        (A.posQty ||= new Map()).set(Number(p.token), Number(p.qty));
        ui.pushLeg(f, { token: inst.token, symbol: inst.symbol, side: p.qty > 0 ? "BUY" : "SELL",
          lots: Math.max(1, Math.round(Math.abs(p.qty) / inst.lot_size)), lot_size: inst.lot_size, kind: inst.kind, exchange: inst.exchange,
          name: inst.name, expiry: inst.expiry, strike: inst.strike, multiplier: inst.multiplier || 1, tick_size: inst.tick_size || null, held: true });
      }
      if (skipped.length) toast(`Already a leg: ${[...new Set(skipped)].join(", ")}`, "err");
      A.picker = null; ui.touch(); ui.renderDetail();
    }
    return box;
  }

  return { secLegs, typeCell };
}
