import "./page.js";
import test from "node:test";
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { qr, qrSvg } from "../../frontend/js/qr.js";

// every length, checked once against the qrcode library (the same modules) and read back with ZXing
const text = (n) => Array.from({ length: n }, (_, i) => "ntfy://192.168.1.22:8032/ab-Z_9?=&"[(i * 7 + n) % 34]).join("");

test("the codes checked against another library", () => {
  const all = Array.from({ length: 106 }, (_, i) => qr(text(i + 1)).map((r) => r.join("")).join("")).join();
  assert.equal(createHash("sha256").update(all).digest("hex"), "602cc30be6df28fab1bbe4e410a64e03f27a1d7a3d91c4f17ff5f0e9185231eb");
});

test("its size, and a text too long for it", () => {
  assert.deepEqual([17, 18, 32, 33, 53, 54, 78, 79, 106].map((n) => qr("a".repeat(n)).length), [21, 25, 25, 29, 29, 33, 33, 37, 37]);
  assert.equal(qr("a".repeat(107)), null); assert.equal(qrSvg("a".repeat(107)), "");
  assert.equal(qr("₹".repeat(35)).length, 37); assert.equal(qr("₹".repeat(36)), null);
  assert.match(qrSvg("a"), /viewBox="0 0 29 29"/);
});
