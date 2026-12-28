import test from "node:test";
import assert from "node:assert/strict";
import { calls, callIn, callAt, argTexts } from "../../frontend/js/formula.js";

const names = (t) => calls(t).map((c) => c.name);
const at = (t) => { const i = t.indexOf("|"); return [t.slice(0, i) + t.slice(i + 1), i]; };  // "LTP(|)": the text, where the cursor is

test("the functions in a formula", () => {
  assert.deepEqual(names("AND(LTP(TCS)>1, sma(TCS,5m,20)<2)"), ["AND", "LTP", "SMA"]);
  assert.deepEqual(names(""), []); assert.deepEqual(names("1+2"), []); assert.deepEqual(names("(1+2)*3"), [""]);
  assert.deepEqual(names('LTP("A(B)C")'), ["LTP"]); assert.deepEqual(names('"LTP(TCS)"'), []); assert.deepEqual(names('LTP("open quote'), ["LTP"]);
  assert.deepEqual(names(")))LTP(X)"), ["LTP"]); assert.deepEqual(names("LTP(((("), ["LTP", "", "", ""]);
});

test("their inputs", () => {
  const arg = (t, n = 0) => argTexts(t, calls(t)[n]);
  assert.deepEqual(arg("SMA( TCS , 5m,20 )"), ["TCS", "5m", "20"]); assert.deepEqual(arg("PNL()"), []); assert.deepEqual(arg("PNL( )"), []); assert.deepEqual(arg("SMA(,)"), ["", ""]);
  assert.deepEqual(arg("MAX(LTP(A,B),2)"), ["LTP(A,B)", "2"]); assert.deepEqual(arg('LTP("M, (X)")'), ['"M, (X)"']); assert.deepEqual(arg("SMA(TCS,5m"), ["TCS", "5m"]);
});

test("open and shut brackets", () => {
  const [c] = calls("LTP(TCS"); assert.equal(c.shut, false); assert.equal(c.close, 7);
  const [d] = calls("LTP(TCS) > 5"); assert.equal(d.shut, true); assert.equal(d.close, 7); assert.equal(d.at, 0); assert.equal(d.open, 3);
});

test("the function the cursor is in", () => {
  const inn = (t) => callIn(...at(t))?.name ?? null, on = (t) => callAt(...at(t))?.name ?? null;
  assert.equal(inn("AND(LTP(T|CS)>1)"), "LTP"); assert.equal(inn("AND(LTP(TCS)|>1)"), "AND"); assert.equal(inn("|LTP(TCS)"), null); assert.equal(inn("LTP|(TCS)"), null);
  assert.equal(inn("LTP(TCS|)"), "LTP"); assert.equal(inn("LTP(TCS)|"), null); assert.equal(inn("AND((1+|2)>1)"), "AND"); assert.equal(inn("LTP(|"), "LTP");
  assert.equal(on("L|TP(TCS)"), "LTP"); assert.equal(on("LTP(TCS)|"), "LTP"); assert.equal(on("LTP(TCS) |"), null); assert.equal(on("LTP(A)+|OI(B)"), "OI"); assert.equal(on("1+|1"), null);
});
