import "./page.js";
import test, { beforeEach } from "node:test";
import assert from "node:assert/strict";
import { typing } from "../../frontend/js/typing.js";

const tick = () => new Promise((r) => setImmediate(r));
let box, asks, seen, list, timers;
// ask() answers when told to: asks[n].yes(hits) / .no(error)
beforeEach((t) => {
  t.mock.timers.enable({ apis: ["setTimeout"] }); timers = t.mock.timers;
  box = document.createElement("input"); box.value = ""; asks = []; seen = [];
  list = typing(box, (text) => new Promise((yes, no) => asks.push({ text, yes, no })), (h) => seen.push(h), () => seen.push("clear"), (e) => seen.push(e.message));
});
const type = (v) => { box.value = v; box.on.input.forEach((f) => f()); };

test("asked once the typing pauses", async () => {
  type("N"); timers.tick(149); type(" NI "); timers.tick(149); assert.equal(asks.length, 0); timers.tick(1); assert.deepEqual(asks.map((a) => a.text), ["NI"]);
  asks[0].yes(["NIFTY"]); await tick(); assert.deepEqual(seen, [["NIFTY"]]);
});

test("an answer for an earlier text is dropped, whenever it comes", async () => {
  type("CE"); timers.tick(150); type("PE"); asks[0].yes("old"); await tick(); assert.deepEqual(seen, []);  // before the new one is asked
  timers.tick(150); asks[1].yes("new"); await tick(); assert.deepEqual(seen, ["new"]);
  type("A"); timers.tick(150); type("B"); timers.tick(150); asks[3].yes("b"); await tick(); asks[2].yes("a"); await tick(); assert.deepEqual(seen, ["new", "b"]);
  type("C"); timers.tick(150); type("D"); timers.tick(150); asks[4].no(new Error("late")); await tick(); assert.deepEqual(seen, ["new", "b"]);
});

test("Enter waits for the list of what is typed", async () => {
  type("CE"); timers.tick(150); asks[0].yes("ce"); await tick(); assert.equal(await list.ready(), true); assert.equal(asks.length, 1);
  type("PE"); const enter = list.ready(); assert.equal(asks[1].text, "PE"); asks[1].yes("pe"); assert.equal(await enter, true); assert.deepEqual(seen, ["ce", "pe"]);
  timers.tick(1000); assert.equal(asks.length, 2);  // not asked again
});

test("Enter takes nothing when more is typed, it is closed, fails or is empty", async () => {
  type("A"); let e = list.ready(); type("AB"); asks[0].yes("a"); assert.equal(await e, false);
  e = list.ready(); list.stop(); asks[1].yes("ab"); assert.equal(await e, false);
  type("C"); e = list.ready(); asks[2].no(new Error("down")); assert.equal(await e, false); assert.deepEqual(seen, ["down"]);
  type("  "); assert.equal(await list.ready(), false); assert.deepEqual(seen, ["down", "clear"]); assert.equal(asks.length, 3);
});

test("Enter twice takes one", async () => {
  type("A"); const both = [list.ready(), list.ready()]; asks.forEach((a) => a.yes("a")); assert.deepEqual(await Promise.all(both), [false, true]); assert.deepEqual(seen, ["a"]);
});

test("closed: nothing opens it again until something is typed", async () => {
  type("A"); list.stop(); timers.tick(500); assert.equal(asks.length, 0);
  type("A"); timers.tick(150); list.stop(); asks[0].yes("a"); await tick(); assert.deepEqual(seen, []); assert.equal(await list.ready(), true);
  type("B"); timers.tick(150); asks[1].yes("b"); await tick(); assert.deepEqual(seen, ["b"]);
});
