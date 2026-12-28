import { answers, asked, sockets } from "./page.js";
import test from "node:test";
import assert from "node:assert/strict";
import { api, query, Feed, ltpLimit, emit, on } from "../../frontend/js/api.js";

const eq = assert.equal;
const later = () => new Promise((r) => setTimeout(r, 0));

test("what the server says is wrong reaches the page", async () => {
  answers["/a"] = { x: 1 }; assert.deepEqual(await api("/a"), { x: 1 });
  answers["/a"] = [400, { detail: "not enough lots" }]; await assert.rejects(api("/a"), /^Error: not enough lots$/);
  answers["/a"] = [422, { detail: [{ msg: "bad" }] }]; await assert.rejects(api("/a"), /"msg":"bad"/);
  answers["/a"] = [500, undefined]; await assert.rejects(api("/a"), /status 500/);
  answers["/a"] = [200, undefined]; eq(await api("/a"), null);
  answers["/a"] = new Error("failed to fetch"); await assert.rejects(api("/a"), /failed to fetch/);
});

test("a body goes as JSON, once", async () => {
  answers["/a"] = {};
  await api("/a", { method: "POST", body: { n: 1 } }); eq(asked.at(-1)[2], '{"n":1}');
  await api("/a", { method: "POST", body: "{}" }); eq(asked.at(-1)[2], "{}");
  eq(String(query({ a: 1, b: "x y&z", c: true, d: "" })), "a=1&b=x+y%26z&c=true&d=");
});

test("the live feed subscribes once, and again when it reconnects", (t) => {
  t.mock.timers.enable({ apis: ["setTimeout"] });
  const events = [], ws = sockets[0], off = Feed.onEvent((e) => events.push(e));
  eq(ws.url, "ws://127.0.0.1:8765/ws");
  Feed.subscribe([1, 2, null, undefined]); eq(ws.sent.length, 0);  // not open yet
  ws.open(); assert.deepEqual(ws.sent, [{ op: "subscribe", tokens: [1, 2] }]);
  Feed.subscribe([2, 3]); assert.deepEqual(ws.sent.at(-1), { op: "subscribe", tokens: [3] }); Feed.subscribe([1, 2, 3]); eq(ws.sent.length, 2);
  ws.close(); eq(Feed.connected, false); eq(sockets.length, 1); t.mock.timers.tick(1500); eq(sockets.length, 2);
  sockets[1].open(); assert.deepEqual(sockets[1].sent, [{ op: "subscribe", tokens: [1, 2, 3] }]);
  assert.deepEqual(events.map((e) => e.connected), [true, false, true]);
  off(); sockets[1].push({ type: "algos" }); eq(events.length, 3);
});

test("prices, from the feed and from an answer", () => {
  const got = [], off = Feed.onTicks((b) => got.push(b.map((x) => x.token)));
  sockets.at(-1).push({ type: "ticks", data: [{ token: 5, ltp: 10 }] }); eq(Feed.get(5).ltp, 10);
  Feed.seed({ 6: { token: 6, ltp: 1 }, 7: null }); Feed.seed(null); Feed.seed({}); assert.deepEqual(got, [[5], [6]]);
  off(); Feed.seed({ 6: { token: 6, ltp: 2 } }); eq(got.length, 2); eq(Feed.get(6).ltp, 2);
});

test("a new order's limit price", async () => {
  const i = { token: 50, tick_size: 0.05 }, late = [];
  answers["/api/quotes"] = { 50: { token: 50, ltp: 99.98 } };
  eq(ltpLimit(i, "BUY", (p) => late.push(p)), 0); await later(); assert.deepEqual(late, [99.95]);       // fetched
  eq(ltpLimit(i, "SELL", () => assert.fail()), 100); eq(ltpLimit(i, "BUY", () => assert.fail()), 99.95);  // streaming now
  Feed.ticks.set(51, { token: 51, ltp: 500 });  // an old price, not streaming: not used at once
  answers["/api/quotes"] = { 51: { token: 51, ltp: 400 } }; eq(ltpLimit({ token: 51, tick_size: 0.05 }, "BUY", (p) => late.push(p)), 0); await later(); eq(late.at(-1), 400);
  answers["/api/quotes"] = new Error("down"); eq(ltpLimit({ token: 52 }, "BUY", (p) => late.push(p)), 0); await later(); eq(late.at(-1), 0);  // none: the box stays empty
  Feed.tokens.add(53); Feed.ticks.set(53, { token: 53, ltp: 0 }); eq(ltpLimit({ token: 53 }, "BUY", (p) => late.push(p)), 0);
});

test("events between the page's parts", () => { const got = []; on("x", (d) => got.push(d)); emit("x", { a: 1 }); emit("y", 2); assert.deepEqual(got, [{ a: 1 }]); });
