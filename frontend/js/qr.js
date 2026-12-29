// A QR code of a short text: byte mode, error correction L, versions 1 to 5 (up to 106 bytes), all of one block.
const DATA = [19, 34, 55, 80, 108], ECC = [7, 10, 15, 20, 26];  // codewords by version

// GF(256), for Reed-Solomon
const EXP = [], LOG = [];
for (let i = 0, x = 1; i < 255; i++) { EXP[i] = x; LOG[x] = i; x = x << 1 ^ (x & 128 ? 0x11d : 0); }
const mul = (a, b) => (a && b ? EXP[(LOG[a] + LOG[b]) % 255] : 0);

/** @param {number[]} data @param {number} n */
function ecc(data, n) {
  let gen = [1];
  for (let i = 0; i < n; i++) gen = [...gen, 0].map((c, k) => c ^ (k ? mul(gen[k - 1], EXP[i]) : 0));
  const rest = [...data, ...Array(n).fill(0)];
  for (let i = 0; i < data.length; i++) {
    const f = rest[i];
    if (f) gen.forEach((g, k) => { rest[i + k] ^= mul(g, f); });
  }
  return rest.slice(data.length);
}

const MASKS = [(r, c) => (r + c) % 2, (r) => r % 2, (r, c) => c % 3, (r, c) => (r + c) % 3, (r, c) => ((r >> 1) + Math.floor(c / 3)) % 2,
  (r, c) => (r * c) % 2 + (r * c) % 3, (r, c) => ((r * c) % 2 + (r * c) % 3) % 2, (r, c) => ((r + c) % 2 + (r * c) % 3) % 2];

// how hard a mask makes it to read, by the standard's four rules
/** @param {number[][]} m */
function penalty(m) {
  const n = m.length, lines = [...m, ...m.map((_, c) => m.map((row) => row[c]))].map((l) => l.join(""));
  let p = 0;
  for (const l of lines) {
    for (const run of l.match(/0{5,}|1{5,}/g) || []) p += run.length - 2;
    for (let i = 0; i + 11 <= n; i++) if (["10111010000", "00001011101"].includes(l.slice(i, i + 11))) p += 40;
  }
  for (let r = 1; r < n; r++) for (let c = 1; c < n; c++) if (m[r][c] === m[r - 1][c] && m[r][c] === m[r][c - 1] && m[r][c] === m[r - 1][c - 1]) p += 3;
  const dark = m.flat().filter(Boolean).length * 100 / (n * n);
  return p + 10 * Math.floor(Math.abs(dark - 50) / 5);
}

// rows of 1 (dark) and 0, or null if the text is too long
/** @param {string} text @returns {number[][] | null} */
export function qr(text) {
  const bytes = [...new TextEncoder().encode(text)], v = DATA.findIndex((d) => bytes.length <= d - 2);
  if (v < 0) return null;
  const bin = (x, len) => x.toString(2).padStart(len, "0");
  let bits = `0100${bin(bytes.length, 8)}${bytes.map((b) => bin(b, 8)).join("")}0000`;
  const data = (bits.match(/.{8}/g) || []).map((b) => parseInt(b, 2));
  for (let i = 0; data.length < DATA[v]; i++) data.push(i % 2 ? 0x11 : 0xec);
  bits = [...data, ...ecc(data, ECC[v])].map((b) => bin(b, 8)).join("");

  const n = 21 + 4 * v;
  /** @type {(number | null)[][]} */
  const base = Array.from({ length: n }, () => Array(n).fill(null));
  const square = (r0, c0, size, dark) => {
    for (let r = 0; r < size; r++) for (let c = 0; c < size; c++) if (base[r0 + r]?.[c0 + c] !== undefined) base[r0 + r][c0 + c] = Number(dark(Math.max(Math.abs(r - (size >> 1)), Math.abs(c - (size >> 1)))));
  };
  for (const [r, c] of [[-1, -1], [-1, n - 8], [n - 8, -1]]) square(r, c, 9, (d) => d !== 2 && d !== 4);  // the corners
  if (v) square(n - 9, n - 9, 5, (d) => d !== 1);
  for (let i = 8; i < n - 8; i++) base[6][i] = base[i][6] = 1 - i % 2;
  // where the mask's number goes, twice
  const at = [[8, 0], [8, 1], [8, 2], [8, 3], [8, 4], [8, 5], [8, 7], [8, 8], [7, 8], [5, 8], [4, 8], [3, 8], [2, 8], [1, 8], [0, 8]];
  const at2 = at.map((_, i) => (i < 7 ? [n - 1 - i, 8] : [8, n - 15 + i]));
  for (const [r, c] of [...at, ...at2]) base[r][c] = 0;
  base[n - 8][8] = 1;

  let best = null, least = Infinity;
  MASKS.forEach((mask, k) => {
    const m = base.map((row) => [...row]);
    let i = 0;
    for (let right = n - 1, up = true; right > 0; right -= 2, up = !up) {  // pairs of columns, up then down
      if (right === 6) right--;
      for (let j = 0; j < n; j++) for (const c of [right, right - 1]) {
        const r = up ? n - 1 - j : j;
        if (base[r][c] === null) m[r][c] = Number(bits[i++] || 0) ^ (mask(r, c) ? 0 : 1);
      }
    }
    let rem = (8 | k) << 10;  // 01 (level L) and the mask, with their own check bits
    for (let b = 14; b >= 10; b--) if (rem >> b & 1) rem ^= 0x537 << (b - 10);
    const f = bin(((8 | k) << 10 | rem) ^ 0x5412, 15);
    [at, at2].forEach((where) => where.forEach(([r, c], b) => { m[r][c] = Number(f[b]); }));
    const p = penalty(/** @type {number[][]} */ (m));
    if (p < least) { least = p; best = m; }
  });
  return best;
}

// as an SVG, dark on white in any theme, with the empty border scanners need
/** @param {string} text */
export function qrSvg(text) {
  const m = qr(text);
  if (!m) return "";
  const size = m.length + 8, d = m.flatMap((row, r) => row.map((on, c) => (on ? `M${c + 4} ${r + 4}h1v1h-1z` : ""))).join("");
  return `<svg viewBox="0 0 ${size} ${size}" shape-rendering="crispEdges"><path fill="#fff" d="M0 0h${size}v${size}H0z"/><path fill="#000" d="${d}"/></svg>`;
}
