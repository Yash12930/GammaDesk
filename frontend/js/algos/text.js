// What an algo, a leg or a rule is called and allowed, from its data alone.
import { Feed } from "../api.js";
import { getBaskets } from "../baskets.js";
import { px, int, isLotQty, orderPxProblem, el } from "../fmt.js";

export const ACTIVE = ["waiting", "entering", "running", "exiting"];
export const ORDER_TYPES = ["MARKET", "LIMIT", "SL", "SL-M"];
export const needPrice = (t) => t === "LIMIT" || t === "SL", needTrig = (t) => t === "SL" || t === "SL-M";

// a leg's entry order type as short text: MKT, LMT 120.50, SL 120.50 trg 118, SL-M trg 118
/** @param {{ order_type?: string, price?: number, trigger_price?: number }} l */
export const typeText = (l) => !l.order_type || l.order_type === "MARKET" ? "MKT" : l.order_type === "LIMIT" ? (Number(l.price) ? `LMT ${px(l.price)}` : "LMT at LTP")
  : l.order_type === "SL" ? `SL ${px(l.price)} trg ${px(l.trigger_price)}` : `SL-M trg ${px(l.trigger_price)}`;

// a leg as the server wants it: as typed (checkForm refuses a bad box first; nothing is rounded)
/** @param {FormLeg} l */
export const legBody = (l) => ({ token: l.token, side: l.side, lots: Number(l.lots), held: !!l.held, order_type: l.order_type || "MARKET",
  price: l.atm ? 0 : Number(l.price) || 0, trigger_price: l.atm ? 0 : Number(l.trigger_price) || 0, atm: l.atm || null });

export const PRICE_OPS = [">=", "<="];

// an ATM leg: { name, kind, steps, expiry ("" nearest) }; its contract follows the underlying until entry
// an LTP leg: op and price too; the option whose LTP is closest to the price on that side of it, until entry
/** @param {Atm} x */
export const atmKey = (x) => `${x.name}|${x.kind}|${x.steps}|${x.expiry}|${x.op ? `${x.op}${x.price}` : ""}`;
/** @param {Atm} x */
export const atmText = (x) => x.op ? `${x.name} ${x.kind} LTP ${x.op} ${x.price}` : `${x.name} ATM${x.steps ? `${x.steps > 0 ? "+" : ""}${x.steps}` : ""} ${x.kind}`;
/** @param {FormLeg} l */
export const legText = (l) => (l.atm ? atmText(l.atm) : l.symbol);
// a leg by its number: LEG(1), and the functions of a leg, LEGSTOPLOSS(1, ...)
export const LEG_REF = /\b(LEG|LEGGAIN|LEGTAKEPROFIT|LEGSTOPLOSS|LEGTRAILSTOP)\(\s*(\d+)\s*(?=[,)])/gi;
// a formula once leg i (from 0) is removed: the later ones move up, its own is leg 0
/** @param {string} when @param {number} i */
export const withoutLeg = (when, i) => when.replace(LEG_REF, (m, f, n) => (Number(n) === i + 1 ? `${f}(0` : Number(n) > i + 1 ? `${f}(${Number(n) - 1}` : m));
// formulas that go by the P&L of the algo's legs
export const LEGS_PNL = /\b(ALGO(PNL|PEAK)|TAKEPROFIT|STOPLOSS|TRAILSTOP|LOCKPROFIT)\b/i;

// a list's trigger: its rules aren't checked until it has been TRUE
/** @param {RuleKey} key @returns {"entry_trigger" | "exit_trigger"} */
export const triggerKey = (key) => (key === "entry_rules" ? "entry_trigger" : "exit_trigger");
/** @param {Algo} a @param {RuleKey} key */
export const untriggered = (a, key) => { const t = a[triggerKey(key)]; return !!t?.when && !t.met; };

// Square off sets the entry / exit rules TRUE while an Enter algo checks them (as the server's force_options)
/** @param {Algo} a */
export const forceOptions = (a) => {
  if (!a || a.mode !== "enter" || !["waiting", "running"].includes(a.state)) return [];
  return [...(a.state === "waiting" && (a.entry_rules?.length || a.entry_trigger?.when) ? ["entry"] : []), ...(a.rules?.length ? ["exit"] : [])];
};

// ... otherwise it exits at market: entering, or holding open legs (or left some open when it finished)
/** @param {Algo} a */
export const canSquare = (a) => a && a.mode === "enter" && a.state !== "exiting" && (forceOptions(a).length > 0
  || a.state === "entering" || a.legs.some((l) => l.status === "open" || l.status === "left"));

export const sentAny = (ref) => (Array.isArray(ref) ? ref.length > 0 : !!ref);

// Start on a stopped algo with open legs that had entered resumes it (as the server's start): no entry orders
/** @param {Algo} a */
export const resumable = (a) => !!a && a.state === "stopped" && a.legs.some((l) => l.status === "open")
  && a.mode === "enter" && a.legs.some((l) => sentAny(l.entry_order) || sentAny(l.adjust_order));

export const STATE_TEXT = { draft: "draft", waiting: "waiting", entering: "entering", running: "running", exiting: "exiting", stopped: "stopped", done: "done" };
/** @param {Algo} a */
export const legsEditable = (a) => !a || (["draft", "done", "stopped"].includes(a.state) && !a.legs.some((l) => l.status === "open"));

// type and product: fixed while it runs or holds legs (its exits go by them)
/** @param {Algo} a */
export const typeLocked = (a) => !!a && (ACTIVE.includes(a.state) || a.legs.some((l) => ["open", "entering", "exiting"].includes(l.status)));

// the product an order really goes in, as the server sends it: CNC is for stocks, NRML for F&O and MCX
/** @param {string | undefined} exchange @param {string} product @returns {string} */
export const orderProduct = (exchange, product) => product === "MIS" ? "MIS" : exchange === "NSE" || exchange === "BSE" ? "CNC" : "NRML";

// what an algo's orders go in when they aren't MIS, by what it trades: CNC, NRML, or both
/** @param {Form} f */
export function deliveryProducts(f) {
  const xs = [...f.legs, ...[...f.entry_rules, ...f.rules].flatMap((r) => (r.then === "orders" ? r.actions.filter((x) => x.token) : []))];
  const got = new Set(xs.map((x) => orderProduct(x.exchange, "NRML")));
  return got.size ? ["NRML", "CNC"].filter((p) => got.has(p)) : ["NRML"];
}

// of a contract's position rows (one per product): the one in this product, else the largest (as the server adopts)
export const pickRow = (rows, product) => rows.find((p) => String(p.product || "").toUpperCase() === product)
  || rows.reduce((m, p) => (Math.abs(p.qty) > Math.abs(m.qty) ? p : m));

// how the algo enters, from its entry rules
/** @param {Algo} a */
export function entryText(a) {
  const ers = a.mode === "enter" ? a.entry_rules || [] : [];
  if (a.mode === "enter" && untriggered(a, "entry_rules")) return "Waits for its entry trigger";
  if (!ers.length) return "Enters at Start";
  const join = a.entry_join === "and" ? "all" : "any";
  return ers.length === 1 ? "Waits for its entry rule" : `Waits for ${join} of ${ers.length} entry rules`;
}

export const sideQty = (q) => `${q > 0 ? "BUY" : "SELL"} ${int(Math.abs(q))}`;

// a LIMIT / SL leg's price beside the last price, flagged when it is through the market (fills at market now)
/** @param {(FormLeg | RuleOrder) & { atm?: any, leg?: number | null }} l @param {string} side */
export const vsLtp = (l, side) => {
  const ltp = Feed.get(Number(l.token))?.ltp;
  if (!needPrice(l.order_type) || l.atm || l.leg != null) return "";
  if (!ltp) return " (no LTP yet)";
  const through = l.order_type === "LIMIT" && (side === "BUY" ? l.price > ltp * 1.1 : l.price < ltp * 0.9);
  return ` (LTP ${px(ltp)}${through ? ` ⚠ limit is through the market: fills at about ${px(ltp)}` : ""})`;
};

export const signedQty = (q) => `${q > 0 ? "+" : ""}${int(q)}`;
/** @param {FormRule} r */
export const ruleForm = (r) => ({ name: r.name, when: r.when, then: r.then, times: r.times, stop: r.stop, basket: r.basket || "", actions: r.actions.map((x) => ({ ...x })) });

/** @param {Algo} a */
export function toForm(a) {
  return {
    id: a.id, name: a.name, description: a.description || "", phone: !!a.phone, mode: a.mode, product: a.product,
    // srv: its place in the saved algo
    legs: a.legs.map((l, srv) => ({ srv, atm: l.atm ? { ...l.atm } : null, atm_strike: l.atm_strike ?? null, name: l.name, expiry: l.expiry, strike: l.strike, token: l.token, symbol: l.symbol, side: l.side, lots: l.lots, lot_size: l.lot_size, kind: l.kind, exchange: l.exchange, multiplier: l.multiplier || 1, held: !!l.held, max_qty: l.max_qty || null, tick_size: l.tick_size || null,
      order_type: l.order_type || "MARKET", price: l.price || 0, trigger_price: l.trigger_price || 0 })),
    rules: (a.rules || []).map(ruleForm), entry_rules: (a.entry_rules || []).map(ruleForm),
    entry_join: a.entry_join || "or", exit_join: a.exit_join || "or",
    entry_trigger: a.entry_trigger?.when ? { when: a.entry_trigger.when } : null, exit_trigger: a.exit_trigger?.when ? { when: a.exit_trigger.when } : null,
  };
}

/** @param {Then} then @returns {FormRule} */
export const newRule = (then) => ({ name: "", when: "", then, times: 1, stop: false, basket: "", actions: [] });

// two rows for one contract (an ATM leg and a strike that meet are only told apart at entry)
/** @param {Form} f @param {FormLeg} l */
export const twice = (f, l) => !l.held && f.legs.find((x) => x !== l && !x.held && !x.atm === !l.atm && (l.atm ? atmKey(x.atm) === atmKey(l.atm) || (!x.atm.op && !l.atm.op && Number(x.token) === Number(l.token)) : Number(x.token) === Number(l.token)));

// a rule order's boxes
/** @param {RuleOrder} x */
export function actionProblem(x) {
  if (!x.token) return "pick the instrument";
  if (x.side !== "CLOSE" && !isLotQty(x.qty, x.lot_size)) return `qty must be a positive multiple of the lot size (${x.lot_size || 1})`;
  return x.leg == null ? orderPxProblem(x, x.tick_size) : "";
}

export function seg(options, value, onpick, disabled = false) {
  return el("div", { class: "seg" }, ...options.map(([v, label]) =>
    el("button", { class: v === value ? "on" : "", disabled, onclick: () => { if (!disabled) onpick(v); } }, label)));
}

export const KINDS = { CE: "CE", PE: "PE", FUT: "FUT", EQ: "Stock", IDX: "Index" };
/** @param {FormLeg} l */
export const contractText = (l) => (l.err ? "-" : `${l.symbol || "-"}${l.kind === "EQ" && l.exchange === "BSE" ? " · BSE" : ""}`);
export const basketName = (id) => getBaskets().find((b) => b.id === id)?.name || "?";

// "2 MKT, 1 LMT": a basket's order types
export const typeCounts = (items) => Object.entries(items.reduce((m, it) => ({ ...m, [it.order_type]: (m[it.order_type] || 0) + 1 }), {}))
  .map(([t, n]) => `${n} ${typeText({ order_type: t }).split(" ")[0]}`).join(", ");

// what an instrument is called inside a formula: indices and NSE stocks by name, everything else exchange-qualified
export function instRef(i) {
  const ref = i.kind === "IDX" ? i.name || i.symbol : i.exchange && !(i.kind === "EQ" && i.exchange === "NSE") ? `${i.exchange}:${i.symbol}` : i.symbol;
  return /[(),"]/.test(ref) ? `"${ref}"` : ref;
}

export const OPERATORS = ["+", "-", "*", "/", ">", "<", ">=", "<=", "=", "(", ")", "AND(", "OR(", ","];

// what the boxes call a function's inputs, and what an empty one means
export const INPUTS = { symbol: ["instrument"], anything: ["instrument or formula"], option_symbol: ["option"], underlying: ["underlying"], expiry_n: ["expiry", "0 = nearest"], n: ["number"],
  "CE|PE": ["CE / PE"], "open|high|low|close|volume": ["value"], back: ["candles back", "0 = current"], steps: ["strikes from ATM", "0"], level: ["depth level", "1 = best"], leg: ["leg number"], "points|percent": ["in", "points"], "rupees|percent": ["in", "₹"], "rupees|points|percent": ["in", "₹"],
  amount: ["amount (₹)"], trail: ["down from the peak"], after_profit: ["only after a profit of", "0 = at once"],
  reach: ["once profit reaches (₹)"], lock: ["exit when back at (₹)", "0 = no loss"], every: ["then for every further (₹)"], raise_by: ["raise that by (₹)"],
  gain: ["gain"], loss: ["loss"],
  up: ["up from the start"], down: ["down from the start"], fall: ["down from the top"], after_rise: ["only after a rise of", "0 = at once"], rise: ["up from the bottom"], after_fall: ["only after a fall of", "0 = at once"], period: ["period (candles)"] };

export const UNITS = [["m", "minutes"], ["h", "hours"], ["D", "days"], ["W", "weeks"], ["mo", "months"]];
export const intervalText = (n, u) => `${n} ${UNITS.find((x) => x[0] === u)[1].slice(0, Number(n) === 1 ? -1 : undefined)}`;
export const TEXT_KINDS = ["inst", "underlying", "interval", "choice", "any"];

/** @param {RuleOrder} x */
export const actionText = (x) => (x.side === "CLOSE" ? "close" : `${x.side} ${int(x.qty || 0)}`)
  + ` ${x.leg != null ? `leg ${x.leg + 1} (now ${x.symbol})` : x.symbol || "?"}`
  + (x.order_type && x.order_type !== "MARKET" ? ` ${typeText(x)}` : "");

// Status of a leg, with what it means (shown on hover) and a colour.
export const LEG_STATUS = {
  pending: ["waiting", "No order yet", "muted"],
  entering: ["entering", "Entry order sent", "warn"],
  open: ["open", "In position; exit rules checked every second", "up"],
  exiting: ["exiting", "Exit order sent", "warn"],
  closed: ["closed", "Exited", "muted"],
  left: ["left open", "Algo done; position left as is", "muted"],
  error: ["error", "Order failed; see the log", "down"],
  unsent: ["not sent", "Order not sent; see the log", "muted"],
};
