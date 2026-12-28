import test from "node:test";
import assert from "node:assert/strict";
import { price, greeks, cdf, probBetween, yearsTo, expiryTime } from "../../frontend/js/bs.js";

const near = (a, b, e = 1e-4) => assert(Math.abs(a - b) < e, `${a} is not ${b}`);

test("put-call parity, and what is left at expiry", () => {
  for (const K of [80, 100, 125]) near(price(100, K, 0.5, 0.06, 0.2, true) - price(100, K, 0.5, 0.06, 0.2, false), 100 - K * Math.exp(-0.03));
  assert.equal(price(110, 100, 0, 0.06, 0.2, true), 10); assert.equal(price(110, 100, 0, 0.06, 0.2, false), 0); assert.equal(price(90, 100, 1, 0.06, 0, false), 10);
  assert.deepEqual(greeks(110, 100, 0, 0.06, 0.2, true), { delta: 1, gamma: 0, theta: 0, vega: 0 }); assert.equal(greeks(90, 100, 0, 0, 0.2, false).delta, -1); assert.equal(greeks(100, 100, 0, 0, 0.2, true).delta, 0);
});

test("the Greeks are the price's slopes", () => {
  for (const call of [true, false]) {
    const f = (S, T, s) => price(S, 100, T, 0.06, s, call), g = greeks(103, 100, 0.1, 0.06, 0.2, call), h = 0.05;
    near(g.delta, (f(103 + h, 0.1, 0.2) - f(103 - h, 0.1, 0.2)) / (2 * h), 1e-3); near(g.vega, f(103, 0.1, 0.205) - f(103, 0.1, 0.195), 1e-3); near(g.theta, f(103, 0.1 - 1 / 365, 0.2) - f(103, 0.1, 0.2), 2e-3);
  }
});

test("chances", () => {
  near(cdf(0), 0.5, 1e-6); near(cdf(1.96), 0.975, 1e-4); near(cdf(-1.96), 0.025, 1e-4); near(cdf(9), 1); near(cdf(-9), 0);
  near(probBetween(100, 0, Infinity, 0.1, 0.05, 0.2), 1); near(probBetween(100, 0, 100, 0.1, 0.05, 0.2) + probBetween(100, 100, Infinity, 0.1, 0.05, 0.2), 1);
  assert.equal(probBetween(100, 90, 110, 0, 0, 0.2), 1); assert.equal(probBetween(100, 101, 110, 0, 0, 0.2), 0); assert.equal(probBetween(100, 110, 90, 0.1, 0.05, 0.2), 0);
});

test("the time to expiry", () => {
  assert.equal(new Date(expiryTime("2026-12-29")).toISOString(), "2026-12-29T10:00:00.000Z"); assert.equal(expiryTime("2026-12-29", "23:30") - expiryTime("2026-12-29"), 8 * 3600e3);
  near(yearsTo("2026-12-29", expiryTime("2026-12-29") - 365 * 86400e3), 1, 1e-12); assert.equal(yearsTo("2026-12-29", expiryTime("2026-12-29") + 1), 0);
});
