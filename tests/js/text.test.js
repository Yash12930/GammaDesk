import "./page.js";
import test from "node:test";
import assert from "node:assert/strict";
import * as T from "../../frontend/js/algos/text.js";
import { Feed } from "../../frontend/js/api.js";

const eq = assert.equal;
const atm = (x = {}) => ({ name: "NIFTY", kind: "CE", steps: 0, expiry: "", ...x });
const leg = (x = {}) => ({ token: 1, symbol: "X", side: "BUY", lots: 1, lot_size: 1, status: "pending", ...x });
const algo = (x = {}) => ({ mode: "enter", state: "draft", legs: [], rules: [], entry_rules: [], ...x });
const rule = {};

test("order types as text", () => {
  eq(T.typeText({}), "MKT"); eq(T.typeText({ order_type: "LIMIT", price: 120.5 }), "LMT 120.50"); eq(T.typeText({ order_type: "LIMIT", price: 0 }), "LMT at LTP");
  eq(T.typeText({ order_type: "SL", price: 120.5, trigger_price: 118 }), "SL 120.50 trg 118.00"); eq(T.typeText({ order_type: "SL-M", trigger_price: 118 }), "SL-M trg 118.00");
  eq(T.typeCounts([{ order_type: "MARKET" }, { order_type: "LIMIT", price: 5 }, { order_type: "MARKET" }]), "2 MKT, 1 LMT"); eq(T.typeCounts([]), "");
});

test("a formula once a leg is removed", () => {
  const was = "LTP(LEG(1))+LEGGAIN( 3 )>1 AND LEGSTOPLOSS(2, 10) AND legtrailstop(3, 5, 1) AND ATM(NIFTY, 2)>3";
  eq(T.withoutLeg(was, 1), "LTP(LEG(1))+LEGGAIN(2)>1 AND LEGSTOPLOSS(0, 10) AND legtrailstop(2, 5, 1) AND ATM(NIFTY, 2)>3");
  for (const f of ["ALGOPNL()>1", "stoploss(5)", "TRAILSTOP(5)"]) assert.ok(T.LEGS_PNL.test(f), f);
  for (const f of ["LEGSTOPLOSS(1, 5)", "PNL()>1", "FALLFROMTOP(NIFTY, 5)"]) assert.ok(!T.LEGS_PNL.test(f), f);
});

test("ATM and LTP legs as text", () => {
  eq(T.atmText(atm()), "NIFTY ATM CE"); eq(T.atmText(atm({ steps: 2 })), "NIFTY ATM+2 CE"); eq(T.atmText(atm({ steps: -3, kind: "PE" })), "NIFTY ATM-3 PE");
  eq(T.atmText(atm({ op: ">=", price: 100 })), "NIFTY CE LTP >= 100");
  assert.notEqual(T.atmKey(atm()), T.atmKey(atm({ op: ">=", price: 100 }))); assert.notEqual(T.atmKey(atm({ op: ">=", price: 100 })), T.atmKey(atm({ op: "<=", price: 100 })));
  eq(T.legText({ atm: atm(), symbol: "S" }), "NIFTY ATM CE"); eq(T.legText({ atm: null, symbol: "S" }), "S");
});

test("a leg as it is sent: as typed, nothing rounded", () => {
  assert.deepEqual(T.legBody(leg({ lots: "2.5", price: "100.03", order_type: "LIMIT", srv: 3, qtyBad: null })),
    { token: 1, side: "BUY", lots: 2.5, held: false, order_type: "LIMIT", price: 100.03, trigger_price: 0, atm: null });
  const b = T.legBody(leg({ atm: atm(), order_type: "LIMIT", price: 55, trigger_price: 4 }));
  eq(b.price, 0); eq(b.trigger_price, 0); assert.deepEqual(b.atm, atm());
  assert(Number.isNaN(T.legBody(leg({ lots: "abc" })).lots));
});

test("two rows for one contract", () => {
  const a = leg(), b = leg(), h = leg({ held: true }), m = leg({ atm: atm() }), m2 = leg({ atm: atm() }), up = leg({ atm: atm({ steps: 1 }), token: 2 }), by = leg({ atm: atm({ op: ">=", price: 5 }) });
  eq(T.twice({ legs: [a, b] }, b), a); eq(T.twice({ legs: [a] }, a), undefined);
  assert(!T.twice({ legs: [a, h] }, h)); assert(!T.twice({ legs: [h, a] }, a));       // held and new
  assert(!T.twice({ legs: [a, m] }, m));                                              // a strike and ATM: told apart at entry
  eq(T.twice({ legs: [m, m2] }, m2), m); assert(!T.twice({ legs: [m, up] }, up)); assert(!T.twice({ legs: [m, by] }, by));
  eq(T.twice({ legs: [up, { ...up, atm: atm({ steps: 1, expiry: "2026-12-29" }) }] }, up).atm.expiry, "2026-12-29");  // nearest, and that expiry by date
});

test("what Square off can do", () => {
  const F = T.forceOptions;
  assert.deepEqual(F(null), []); assert.deepEqual(F(algo({ state: "waiting", entry_rules: [rule], rules: [rule] })), ["entry", "exit"]);
  assert.deepEqual(F(algo({ state: "running", entry_rules: [rule], rules: [rule] })), ["exit"]); assert.deepEqual(F(algo({ mode: "watch", state: "running", rules: [rule] })), []);
  for (const s of ["draft", "entering", "exiting", "stopped", "done"]) assert.deepEqual(F(algo({ state: s, entry_rules: [rule], rules: [rule] })), [], s);
  const held = [leg({ status: "open" })], left = [leg({ status: "left" })];
  assert(!T.canSquare(null)); assert(!T.canSquare(algo())); assert(T.canSquare(algo({ state: "entering" }))); assert(T.canSquare(algo({ state: "stopped", legs: held })));
  assert(T.canSquare(algo({ state: "done", legs: left }))); assert(!T.canSquare(algo({ state: "exiting", legs: held }))); assert(!T.canSquare(algo({ mode: "watch", state: "running", legs: held })));
  assert(T.canSquare(algo({ state: "waiting", entry_rules: [rule] })));
});

test("Start resumes only what had entered", () => {
  const open = (x) => algo({ state: "stopped", legs: [leg({ status: "open", ...x })] });
  assert(T.resumable(open({ entry_order: ["a"] }))); assert(T.resumable(open({ entry_order: "a" }))); assert(T.resumable(open({ adjust_order: ["a"] })));
  assert(!T.resumable(open({}))); assert(!T.resumable(open({ entry_order: [] }))); assert(!T.resumable({ ...open({ entry_order: ["a"] }), state: "done" }));
  assert(!T.resumable({ ...open({ entry_order: ["a"] }), mode: "watch" })); assert(!T.resumable(algo({ state: "stopped", legs: [leg({ status: "closed", entry_order: ["a"] })] }))); assert(!T.resumable(null));
});

test("when legs, type and product can change", () => {
  assert(T.legsEditable(null)); for (const s of ["draft", "done", "stopped"]) assert(T.legsEditable(algo({ state: s, legs: [leg({ status: "left" })] })), s);
  for (const s of T.ACTIVE) { assert(!T.legsEditable(algo({ state: s })), s); assert(T.typeLocked(algo({ state: s })), s); }
  assert(!T.legsEditable(algo({ state: "stopped", legs: [leg({ status: "open" })] })));
  for (const s of ["open", "entering", "exiting"]) assert(T.typeLocked(algo({ state: "stopped", legs: [leg({ status: s })] })), s);
  assert(!T.typeLocked(null)); assert(!T.typeLocked(algo({ state: "done", legs: [leg({ status: "closed" })] })));
});

test("which of a contract's positions a held leg is", () => {
  const n = { product: "NRML", qty: -10 }, m = { product: "MIS", qty: 50 }, c = { product: "co", qty: 5 };
  eq(T.pickRow([m, n], "NRML"), n); eq(T.pickRow([n, m], "CNC"), m); eq(T.pickRow([c], "CO"), c); eq(T.pickRow([{ product: null, qty: -9 }, c], "X").qty, -9);
});

test("how it enters", () => {
  eq(T.entryText(algo()), "Enters at Start"); eq(T.entryText(algo({ entry_rules: [rule] })), "Waits for its entry rule");
  eq(T.entryText(algo({ entry_rules: [rule, rule], entry_join: "and" })), "Waits for all of 2 entry rules"); eq(T.entryText(algo({ entry_rules: [rule, rule] })), "Waits for any of 2 entry rules");
  const trig = (met) => ({ entry_rules: [rule], entry_trigger: { when: "1=1", met } });
  eq(T.entryText(algo(trig(false))), "Waits for its entry trigger"); eq(T.entryText(algo(trig(true))), "Waits for its entry rule");
  eq(T.entryText(algo({ mode: "watch", entry_rules: [rule] })), "Enters at Start"); eq(T.entryText({ mode: "enter" }), "Enters at Start");
});

test("a price through the market is flagged", () => {
  Feed.ticks.set(1, { token: 1, ltp: 100 });
  const v = (side, price, x = {}) => T.vsLtp(leg({ order_type: "LIMIT", price, ...x }), side);
  eq(v("BUY", 100), " (LTP 100.00)"); assert.match(v("BUY", 111), /through the market/); assert.doesNotMatch(v("BUY", 110), /⚠/); assert.match(v("SELL", 89), /⚠/); assert.doesNotMatch(v("SELL", 111), /⚠/);
  assert.doesNotMatch(v("BUY", 500, { order_type: "SL" }), /⚠/); eq(v("BUY", 500, { order_type: "MARKET" }), ""); eq(v("BUY", 500, { atm: atm() }), ""); eq(v("BUY", 500, { leg: 0 }), ""); eq(v("BUY", 5, { token: 99 }), " (no LTP yet)");
});

test("a rule order's boxes", () => {
  const x = { token: 1, side: "BUY", qty: 65, lot_size: 65 }, P = T.actionProblem;
  eq(P(x), ""); eq(P({ ...x, token: 0 }), "pick the instrument"); assert.match(P({ ...x, qty: 66 }), /multiple of the lot size \(65\)/); assert.match(P({ ...x, qty: "" }), /positive multiple/);
  eq(P({ ...x, side: "CLOSE", qty: 0 }), ""); eq(P({ ...x, order_type: "LIMIT", price: 0 }), "price required"); eq(P({ ...x, order_type: "LIMIT", price: 0, leg: 0 }), "");
  eq(P({ ...x, order_type: "LIMIT", price: 100.5, tick_size: 1 }), "price must be a multiple of 1");
  eq(T.actionText({ side: "CLOSE", symbol: "A" }), "close A"); eq(T.actionText({ side: "BUY", qty: 1300, symbol: "A", order_type: "SL-M", trigger_price: 5 }), "BUY 1,300 A SL-M trg 5.00");
  eq(T.actionText({ side: "SELL", qty: 65, symbol: "A", leg: 1 }), "SELL 65 leg 2 (now A)");
});

test("what an instrument is called in a formula", () => {
  eq(T.instRef({ kind: "IDX", name: "NIFTY", symbol: "NIFTY 50" }), "NIFTY"); eq(T.instRef({ kind: "EQ", exchange: "NSE", symbol: "TCS" }), "TCS"); eq(T.instRef({ kind: "EQ", exchange: "BSE", symbol: "TCS" }), "BSE:TCS");
  eq(T.instRef({ kind: "CE", exchange: "NFO", symbol: "N26000CE" }), "NFO:N26000CE"); eq(T.instRef({ kind: "EQ", exchange: "NSE", symbol: 'A(B)' }), '"A(B)"'); eq(T.instRef({ kind: "EQ", exchange: "NSE", symbol: "M&M" }), "M&M");
  eq(T.intervalText(1, "m"), "1 minute"); eq(T.intervalText("5", "m"), "5 minutes"); eq(T.intervalText(1, "D"), "1 day"); eq(T.intervalText(2, "mo"), "2 months");
});

test("an algo opened for editing leaves the saved one alone", () => {
  const a = algo({ id: "1", name: "n", product: "NRML", legs: [leg({ atm: atm(), lot_size: 65 })], rules: [{ name: "", when: "1", then: "orders", times: 1, stop: false, basket: "", actions: [{ token: 1, qty: 1 }] }] });
  const f = T.toForm(a);
  f.legs[0].atm.steps = 5; f.rules[0].actions[0].qty = 9; f.legs[0].lots = 7;
  eq(a.legs[0].atm.steps, 0); eq(a.rules[0].actions[0].qty, 1); eq(a.legs[0].lots, 1);
  eq(f.description, ""); eq(f.entry_join, "or"); eq(f.legs[0].srv, 0); eq(f.legs[0].multiplier, 1); assert.deepEqual(T.toForm({ ...a, rules: undefined, entry_rules: undefined }).rules, []);
});
