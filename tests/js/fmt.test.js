import "./page.js";
import test from "node:test";
import assert from "node:assert/strict";
import * as f from "../../frontend/js/fmt.js";

const eq = assert.equal;

test("prices and numbers, Indian digits, at least 2 decimals", () => {
  eq(f.px(1234567.5), "12,34,567.50"); eq(f.px(0), "0.00"); eq(f.px(-0.05), "-0.05"); eq(f.px(1.005), "1.01");
  for (const v of [null, undefined, NaN]) eq(f.px(v), "-");
  eq(f.int(1234567), "12,34,567"); eq(f.int(0), "0"); eq(f.int(null), "-");
  eq(f.pct(1.234), "+1.23%"); eq(f.pct(0), "+0.00%"); eq(f.pct(-0.5), "-0.50%"); eq(f.pct(null), "-");
  eq(f.signed(12.345), "+12.35"); eq(f.signed(-100000), "-1,00,000.00"); eq(f.signed(0), "+0.00"); eq(f.signed(undefined), "-");
  eq(f.fixed(2), "2.00"); eq(f.fixed("2.345", 1), "2.3"); eq(f.fixed(null), "-");
  eq(f.cls(1), "up"); eq(f.cls(-1), "down"); eq(f.cls(0), ""); eq(f.cls(null), "");
});

test("large numbers, short", () => {
  eq(f.compact(999), "999"); eq(f.compact(1000), "1.00K"); eq(f.compact(1234567), "12.35L"); eq(f.compact(11600000), "1.16Cr");
  eq(f.compact(-250000), "-2.50L"); eq(f.compact(0), "0"); eq(f.compact(null), "-");
  eq(f.money(1234.5), "₹1,234.50"); eq(f.money(-5), "₹-5.00"); eq(f.money(Infinity), "Unlimited"); eq(f.money(-Infinity), "Unlimited"); eq(f.money(null), "-"); eq(f.money(NaN), "-");
});

test("what an instrument is called", () => {
  const o = { name: "NIFTY", expiry: "2026-12-29", strike: 26000, kind: "CE", symbol: "NIFTY26122926000CE", exchange: "NFO" };
  eq(f.instLabel(o), "NIFTY 29 Dec 26 26000 CE"); eq(f.instLabel({ ...o, kind: "FUT" }), "NIFTY 29 Dec 26 FUT");
  eq(f.instLabel({ name: "TCS", symbol: "TCS", kind: "EQ", exchange: "NSE" }), "TCS"); eq(f.instLabel({ name: "TCS", symbol: "TCS", kind: "EQ", exchange: "BSE" }), "TCS (BSE)");
  eq(f.instLabel({ name: "NIFTY", symbol: "NIFTY 50", kind: "IDX" }), "NIFTY 50"); eq(f.instLabel(null), "?");
});

test("lots and quantities are never rounded", () => {
  for (const v of [1, "1", " 25 ", "1e2", 1800]) assert(f.isWhole(v), String(v));
  for (const v of [0, -1, 1.9, "1.9", "", " ", null, undefined, "abc", NaN, Infinity, "1,000"]) assert(!f.isWhole(v), String(v));
  assert(f.isLotQty(65, 65)); assert(f.isLotQty("130", 65)); assert(!f.isLotQty(66, 65)); assert(!f.isLotQty(0, 65)); assert(!f.isLotQty(-65, 65));
  assert(f.isLotQty(3)); assert(f.isLotQty(3, 0)); assert(f.isLotQty(3, null));
});

test("prices on the tick", () => {
  for (const v of ["", "  ", null, undefined, "abc", 0, "0", -5, NaN, Infinity]) eq(f.pxProblem(v, 0.05), "price required", String(v));
  for (const [v, t] of [[100, 0.05], ["100.05", 0.05], [0.05, 0.05], [99999.95, 0.05], [4500, 1], ["10.1", 0.1], [0.0025, 0.0025], [100.05, null], [100.05, undefined], [71234.35, 0.05]]) eq(f.pxProblem(v, t), "", `${v} on ${t}`);
  eq(f.pxProblem(100.03, 0.05), "price must be a multiple of 0.05"); eq(f.pxProblem(100.5, 1, "trigger"), "trigger must be a multiple of 1");
});

test("which prices an order type needs", () => {
  eq(f.orderPxProblem({}, 0.05), ""); eq(f.orderPxProblem({ order_type: "MARKET", price: 1.03 }, 0.05), "");
  eq(f.orderPxProblem({ order_type: "LIMIT", price: "" }, 0.05), "price required"); eq(f.orderPxProblem({ order_type: "LIMIT", price: 5, trigger_price: "x" }, 0.05), "");
  eq(f.orderPxProblem({ order_type: "SL", price: 5 }, 0.05), "trigger required"); eq(f.orderPxProblem({ order_type: "SL", trigger_price: 5 }, 0.05), "price required");
  eq(f.orderPxProblem({ order_type: "SL-M", trigger_price: 5.01 }, 0.05), "trigger must be a multiple of 0.05"); eq(f.orderPxProblem({ order_type: "SL-M", trigger_price: 5, price: "" }, 0.05), "");
});

test("a computed price goes on the tick, never the worse way", () => {
  eq(f.toTick(100.07, 0.05, "BUY"), 100.05); eq(f.toTick(100.07, 0.05, "SELL"), 100.1);
  eq(f.toTick(100.05, 0.05, "BUY"), 100.05); eq(f.toTick(100.05, 0.05, "SELL"), 100.05);
  eq(f.toTick(0.03, 0.05, "BUY"), 0); eq(f.toTick(0.03, 0.05, "SELL"), 0.05); eq(f.toTick(7.5, null, "BUY"), 7.5);
});

test("elements", () => {
  const n = f.el("b", { class: "x", dataset: { i: 0 }, hidden: true, title: null, id: undefined, disabled: false, onclick: () => {} }, "a", null, [1, f.el("i", {}, "c")], undefined);
  eq(n.className, "x"); eq(n.dataset.i, 0); eq(n.attrs.hidden, ""); eq(Object.keys(n.attrs).join(), "hidden"); eq(n.on.click.length, 1); eq(n.textContent, "a1c");
});

test("a message goes after NOTIFY_SECONDS, counted from when the page is seen", (t) => {
  t.mock.timers.enable({ apis: ["setTimeout"] });
  const box = document.getElementById("toasts");
  f.toast("one"); eq(box.children.length, 1);
  t.mock.timers.tick(6999); eq(box.children.length, 1); t.mock.timers.tick(1); eq(box.children.length, 0);
  document.hidden = true;
  f.toast("two"); t.mock.timers.tick(60000); eq(box.children.length, 1);
  document.hidden = false; document.on.visibilitychange.forEach((x) => x()); t.mock.timers.tick(7000); eq(box.children.length, 0);
  for (const bad of [NaN, -1, undefined]) f.setNotifySeconds(bad);
  eq(f.notifyFor(), 7000);
  f.setNotifySeconds(0);  // until clicked
  f.toast("three"); t.mock.timers.tick(1e7); eq(box.children.length, 1);
  box.children[0].on.click[0](); eq(box.children.length, 0);
});
