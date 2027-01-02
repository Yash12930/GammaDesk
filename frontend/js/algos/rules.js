// Entry and exit rules: when <formula> is TRUE, then <what you choose>.
import { api } from "../api.js";
import { getBaskets } from "../baskets.js";
import { el, isLotQty, instLabel, sideSelect } from "../fmt.js";
import { typing } from "../typing.js";
import { ACTIVE, seg, newRule, needTrig, legText, triggerKey } from "./text.js";

/** @param {Ui} ui @returns {RulesPart} */
export function rulesPart(ui) {
  const { isAlerts, noun } = ui;

  // One rule list as a section: key "entry_rules" (an Enter algo's entry) or "rules" (exit). Joined by OR: each rule
  // acts when it is TRUE; by AND: they act together when every one is TRUE.
  /** @param {Form} f */
  function secRules(f, key) {
    const a = ui.current();
    const editable = !ACTIVE.includes(a?.state);
    const entry = key === "entry_rules";
    const act = isAlerts ? "alert" : entry ? "enter" : "exit", label = isAlerts ? "Rule" : entry ? "Entry rule" : "Exit rule";
    const join = entry ? "entry_join" : "exit_join";
    const rules = f[key];
    const live = a && a.id === f.id ? a[key] || [] : [];
    // legs a rule's order can be on; before entry an ATM leg has no contract of its own yet
    const legInsts = f.legs.map((l, n) => ({ l, n })).filter(({ l }) => l.token && !(entry && l.atm));
    const onLeg = ({ l, n }) => ({ leg: l.atm ? n : null, token: l.token, symbol: l.symbol, exchange: l.exchange, lot_size: l.lot_size, tick_size: l.tick_size });
    const cards = rules.map((r, n) => {
      const thenSel = el("select", { onchange: (e) => {
        r.then = e.target.value;
        if (r.then === "basket" && !r.basket) r.basket = getBaskets()[0]?.id || "";
        if (r.then === "orders" && !r.actions.length && legInsts[0]) r.actions.push({ ...onLeg(legInsts[0]), side: "BUY", qty: legInsts[0].l.lot_size });
        ui.touch(); ui.renderDetail();
      } },
        el("option", { value: act, selected: r.then === act }, isAlerts ? "notify" : entry ? "enter: place the legs' orders" : "exit: square off every leg"),
        el("option", { value: "orders", selected: r.then === "orders" }, isAlerts ? "notify, naming these orders (not sent)" : "send these orders"),
        el("option", { value: "basket", selected: r.then === "basket" }, isAlerts ? "notify, naming a basket (not executed)" : "execute a basket"));
      const body = [];
      if (r.then === "basket") {
        const bks = getBaskets();
        const gone = !bks.some((b) => b.id === r.basket);  // deleted since: never switch to another one silently
        body.push(bks.length
          ? el("select", { class: "bk-sel", onchange: (e) => { r.basket = e.target.value; ui.touch(); ui.renderDetail(); } },
            gone ? el("option", { value: "", selected: true }, r.basket ? "its basket was deleted: pick one" : "pick a basket") : null,
            ...bks.map((b) => el("option", { value: b.id, selected: b.id === r.basket }, `${b.name} (${b.items.length} order(s))`)))
          : el("div", { class: "help" }, "No baskets yet: make one in the Baskets tab."));
      }
      if (isAlerts || r.then === "orders" || r.then === "basket") {
        if (r.then === "orders") body.push(...r.actions.map((x, k) => actionRow(r, x, k, legInsts, onLeg)));
        body.push(el("div", { class: "rc-opts" },
          r.then === "orders" ? el("button", { class: "btn small", onclick: () => { const i = legInsts[0]; r.actions.push(i ? { ...onLeg(i), side: "BUY", qty: i.l.lot_size } : { token: 0, side: "BUY", qty: 0 }); ui.touch(); ui.renderDetail(); } }, "+ Add order") : null,
          el("span", { class: "spacer" }),
          el("label", { title: "Re-arms after the condition goes FALSE" }, isAlerts ? "notify up to " : "fire up to ", ui.numIn(r, "times", { min: "1", max: "100", step: "1", class: "w60" }), " time(s)"),
          el("label", { title: isAlerts ? "Ends the alert, other rules included" : "Stops the algo after its orders are sent" },
            el("input", { type: "checkbox", checked: !!r.stop, onchange: (e) => { r.stop = e.target.checked; ui.touch(); } }), ` then stop the ${noun}`)));
      }
      const lr = live[n];
      return el("div", { class: "rule-card" },
        el("div", { class: "rc-head" }, el("b", {}, `${label} ${n + 1}`),
          ui.textIn(r, "name", { placeholder: "name (optional)", class: "rc-name" }),
          el("span", { class: "rstat", "data-rule": `${key}:${n}` }, lr ? ruleStateText(lr, a) : ""), el("span", { class: "spacer" }),
          el("button", { class: "act", title: "Delete this rule", onclick: () => { rules.splice(n, 1); ui.touch(); ui.renderDetail(); } }, "×")),
        el("div", { class: "rc-lbl" }, "When this is TRUE"),
        ui.exprBox(r, "when", f.legs),
        el("div", { class: "rc-lbl" }, "Then"),
        thenSel, ...body);
    });
    const tk = triggerKey(key), trig = f[tk];
    const trigger = trig ? el("div", { class: "rule-card" },
      el("div", { class: "rc-head" }, el("b", {}, isAlerts ? "Trigger" : entry ? "Entry trigger" : "Exit trigger"),
        el("span", { class: "rstat", "data-trigger": key }, a && a.id === f.id ? triggerStateText(a, key) : ""), el("span", { class: "spacer" }),
        el("button", { class: "act", title: "Remove the trigger", onclick: () => { f[tk] = null; ui.touch(); ui.renderDetail(); } }, "×")),
      el("div", { class: "help" }, isAlerts ? "The rules are checked only once this has been TRUE, from Start."
        : entry ? `${rules.length ? "The entry rules are checked only once this has been TRUE" : "Enters once this is TRUE"}, from Start.`
          : "The exit rules, stop losses too, are checked only once this has been TRUE, from entry."),
      ui.exprBox(trig, "when", f.legs)) : null;
    const help = entry
      ? "Checked until entry. TRUE: enter (the legs' orders), send orders, or execute a basket. None: enters at Start."
      : isAlerts
        ? "TRUE: notifies. No order is ever sent."
        : "Checked after entry. TRUE: square off every leg, send orders, or execute a basket. None: done once the orders fill.";
    return el("div", { class: "ad-sec" },
      el("h3", {}, isAlerts ? "Rules" : entry ? "Entry rules" : "Exit rules"),
      el("div", { class: "help" }, help),
      rules.length > 1 ? el("div", { class: "rule-join" }, el("span", { class: "muted" }, isAlerts ? "Notify when" : "Act when"),
        seg([["or", "ANY is TRUE (OR)"], ["and", "ALL are TRUE (AND)"]], f[join], (v) => { f[join] = v; ui.touch(); ui.renderDetail(); }, !editable)) : null,
      el("fieldset", { class: "plain", disabled: !editable }, trigger, ...cards,
        el("button", { class: "btn small", style: "margin-top:8px", onclick: () => { rules.push(newRule(act)); ui.touch(); ui.renderDetail(); } }, `+ Add ${label.toLowerCase()}`),
        trig ? null : el("button", { class: "btn small", style: "margin:8px 0 0 8px", title: "A condition the rules wait for before they are checked", onclick: () => { f[tk] = { when: "" }; ui.touch(); ui.renderDetail(); } }, `+ Add ${isAlerts ? "" : entry ? "entry " : "exit "}trigger`)));
  }

  // one order of a custom rule: instrument (a leg, or any other), BUY / SELL / close, quantity in units
  /** @param {FormRule} r @param {RuleOrder} x @param {number} k */
  function actionRow(r, x, k, legInsts, onLeg) {
    const hint = el("span", { class: "muted", style: "font-size:11px" });
    // as typed: a quantity off a lot multiple stays red and blocks Save / Start
    const qty = el("input", { type: "number", class: "qty-in", min: "1", value: x.qty || "", placeholder: "qty", oninput: (e) => { x.qty = e.target.value; check(); ui.touch(); } });
    const check = () => {
      const lot = x.lot_size || 1;
      const ok = x.side === "CLOSE" || isLotQty(x.qty, lot);
      qty.hidden = x.side === "CLOSE";
      qty.classList.toggle("bad", !ok && !!x.qty);
      hint.textContent = x.side === "CLOSE" ? "all held at that moment" : !x.qty ? "" : ok ? (lot > 1 ? `= ${Number(x.qty) / lot} lot(s)` : "") : `multiple of ${lot}`;
    };
    const isOn = ({ l, n }) => (l.atm ? x.leg === n : x.leg == null && Number(l.token) === Number(x.token));
    const mine = legInsts.find(isOn), others = x.token && !mine ? [x] : [];
    const search = el("div", { class: "xp-search", hidden: true });
    const inst = el("select", { onchange: (e) => {
      if (e.target.value === "other") { search.hidden = false; search.querySelector("input").focus(); return; }
      if (e.target.value === "same") return;
      const i = onLeg(legInsts.find(({ n }) => String(n) === e.target.value));
      Object.assign(x, i);
      if (i.leg != null) { x.price = 0; x.trigger_price = 0; if (needTrig(x.order_type)) x.order_type = "MARKET"; }
      if (!x.qty) { x.qty = i.lot_size; qty.value = x.qty; }  // a typed quantity is kept (red if not a lot multiple)
      check(); ui.touch(); ui.renderDetail();
    } },
      ...legInsts.map((i) => el("option", { value: i.n, selected: i === mine }, `Leg ${i.n + 1} · ${legText(i.l)}`)),
      ...others.map((o) => el("option", { value: "same", selected: true }, o.symbol)),
      el("option", { value: "other", selected: !x.token }, "other instrument…"));
    // search any tradable instrument
    const q = el("input", { type: "text", class: "in", placeholder: "Search: NIFTY 26000 CE, RELIANCE…", style: "width:260px" });
    const res = el("div", { class: "xp-results hidden" });
    typing(q, async (text) => (await api(`/api/search?q=${encodeURIComponent(text)}&limit=30&options=true`)).filter((i) => i.tradable), (hits) => {
      res.replaceChildren(...(hits.length ? hits.map((i) => el("div", { class: "xp-hit", onclick: () => {
        Object.assign(x, { leg: null, token: i.token, symbol: i.symbol, exchange: i.exchange, lot_size: i.lot_size, tick_size: i.tick_size }); if (!x.qty) x.qty = i.lot_size; ui.touch(); ui.renderDetail();
      } }, el("span", {}, instLabel(i)), el("span", { class: "muted" }, `${i.exchange} · ${i.symbol}`))) : [el("div", { class: "muted", style: "padding:6px 10px" }, "No match")]));
      res.classList.remove("hidden");
    }, () => res.classList.add("hidden"));
    search.append(q, res);
    if (!x.token) search.hidden = false;
    const row = el("div", { class: "act-row" }, inst, search,
      sideSelect(x.side, (s) => { x.side = s; check(); ui.touch(); }, [["CLOSE", "close position"]]),
      ui.typeCell(x), qty, hint,
      el("button", { class: "act", title: "Remove this order", onclick: () => { r.actions.splice(k, 1); ui.touch(); ui.renderDetail(); } }, "×"));
    check();
    return row;
  }

  /** @param {AlgoRule} r @param {Algo} a */
  function ruleStateText(r, a) {
    if (!ACTIVE.includes(a.state) && !r.fired) return "";
    const now = r.error ? `⚠ ${r.error}` : r.now === true ? "TRUE now" : r.now === false ? "FALSE now" : "";
    if (!isAlerts && r.then !== "orders" && r.then !== "basket") return ACTIVE.includes(a.state) ? now : "";
    const left = r.fired >= r.times ? "done" : ACTIVE.includes(a.state) ? (r.armed ? "armed" : "waits for FALSE to re-arm") : "";
    return [`${isAlerts ? "notified" : "fired"} ${r.fired}/${r.times}`, left, now].filter(Boolean).join(" · ");
  }

  /** @param {Algo} a @param {RuleKey} key */
  function triggerStateText(a, key) {
    const t = a[triggerKey(key)];
    if (!t?.when || a.state === "draft") return "";
    if (t.met) return "has been TRUE";
    return !ACTIVE.includes(a.state) ? "" : t.error ? `⚠ ${t.error}` : t.now === false ? "FALSE now · rules not checked yet" : "";
  }

  return { secRules, ruleStateText, triggerStateText };
}
