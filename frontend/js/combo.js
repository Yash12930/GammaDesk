// Analytics, Strategy chart: a few contracts of one underlying as one price, and each on its own, as candles, a line or
// an area. The server sends the candles (backend/combo.py); live ticks move the last one.
import { api, Feed, query } from "./api.js";
import { px, pct, cls, el, signed, expiryLabel, toast, isWhole } from "./fmt.js";
import { css, onTheme, alpha, getTheme } from "./theme.js";
import { IST, themeOptions, candleColors, hours, trading, barAt, dayOf } from "./chart.js";
import { contracts, underlyings } from "./algos/data.js";

/** @typedef {{ side: "BUY" | "SELL", lots: number, kind: string, expiry: string, strike: number | null, show: boolean, token: number, exchange: string, atm?: number | null }} ComboLeg */
// atm: the leg stays this many strikes above the ATM (negative: below), whatever strike that is; null: a fixed strike

const KEY = "combo";
const REFRESH = 120000;   // ms between reloads while on screen; ticks move the last candle in between
const START_BARS = 200;
const MAX_LEGS = 6;       // as the server's
const ATM_CHECK = 3000;   // ms between looks at where the ATM is
const ATM_STEPS = 10;     // strikes either side that can be picked to follow it
const INTERVALS = ["1m", "5m", "15m", "1h", "1D"];
const STYLES = [["candles", "Candles"], ["line", "Line"], ["area", "Area"]];
const COLORS = { dark: ["#e76624", "#00a888", "#d28e05", "#e24d8b", "#0aac23", "#9887ef"], light: ["#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2"] };
const colorOf = (i) => COLORS[getTheme()][i];

const C = { name: "", /** @type {ComboLeg[]} */ legs: [], all: true, interval: "5m", style: "candles" };  // all: the combined price is shown; remembered
try {
  const s = JSON.parse(localStorage.getItem(KEY)) || {};
  if (typeof s.name === "string") C.name = s.name;
  if (Array.isArray(s.legs)) C.legs = s.legs.filter((l) => l && ["BUY", "SELL"].includes(l.side) && isWhole(l.lots) && typeof l.expiry === "string").slice(0, MAX_LEGS);
  for (const l of C.legs) if (!Number.isInteger(l.atm) || Math.abs(l.atm) > ATM_STEPS || l.kind === "FUT") l.atm = null;
  if (typeof s.all === "boolean") C.all = s.all;
  if (INTERVALS.includes(s.interval)) C.interval = s.interval;
  if (STYLES.some(([k]) => k === s.style)) C.style = s.style;
} catch { /* bad value: as at first */ }
const save = () => localStorage.setItem(KEY, JSON.stringify(C));

let box, page, note, plot, legend, legBox, nameSel, tableBox, chart = null;
let active = false, ready = false, seq = 0, drawSeq = 0, loadedAt = 0;
let D = null;           // {legs, weights, interval, rows: [[time, combined [o, h, l, c] or null, each leg's or null]]}
let index = new Map();  // candle time -> its place
let items = [];         // what is drawn: {col, name, color, series, style}
let hover = null, pendingView = false;

const say = (text) => { if (active) note.textContent = text; };

// ---------------------------------------------------------------- the legs
const legName = (l) => {
  const many = new Set(C.legs.map((x) => x.expiry)).size > 1, on = many || l.kind === "FUT" ? ` ${expiryLabel(l.expiry)}` : "";
  return l.kind === "FUT" ? `FUT${on}` : `${l.strike} ${l.kind}${on}`;
};
// the first leg's side counts as +, the other side as −: a straddle bought or sold is CE + PE, a spread the difference
const weights = (legs) => legs.map((l) => (l.side === legs[0].side ? 1 : -1) * Number(l.lots));
const formula = (legs, w) => legs.map((l, i) => `${i ? (w[i] < 0 ? " − " : " + ") : ""}${Math.abs(w[i]) > 1 ? `${Math.abs(w[i])} × ` : ""}${legName(l)}`).join("");

const side = (kind) => (kind === "CE" ? 1 : 2);  // its place in a row of strikes: [strike, CE token, PE token]
const atmText = (n) => `ATM${n ? ` ${n > 0 ? "+" : "−"}${Math.abs(n)}` : ""}`;
const follows = (l) => l.atm != null;
// the leg on a listed contract: the same strike or the closest one there, or the one that many strikes from the ATM
async function place(l, { kind = l.kind, expiry = l.expiry, strike = l.strike, atm: steps = l.atm ?? null } = {}) {
  const c = await contracts(C.name);
  if (kind === "FUT") {
    const f = c.futures.find((x) => x.expiry === expiry) || c.futures[0];
    if (!f) throw new Error(`no ${C.name} futures`);
    return Object.assign(l, { kind, expiry: f.expiry, strike: null, atm: null, token: f.token, exchange: f.exchange });
  }
  if (!c.expiries.includes(expiry)) expiry = c.expiries.find((d) => d >= expiry) || c.expiries[0];
  if (steps != null || strike == null) return Object.assign(l, await atm(kind, steps ?? 0, expiry));
  const rows = ((await contracts(C.name, expiry)).strikes || []).filter((r) => r[side(kind)]);
  if (!rows.length) throw new Error(`no ${C.name} ${kind} for ${expiryLabel(expiry)}`);
  const r = rows.reduce((m, x) => (Math.abs(x[0] - strike) < Math.abs(m[0] - strike) ? x : m));
  const token = r[side(kind)];
  return Object.assign(l, { kind, expiry, strike: r[0], atm: null, token, exchange: c.futures[0]?.exchange || l.exchange || "NFO" });
}
async function atm(kind, steps, expiry = "") {
  const i = await api(`/api/atm?${query({ name: C.name, kind, steps, expiry })}`);
  return { kind, expiry: i.expiry, strike: i.strike, atm: steps, token: i.token, exchange: i.exchange };
}
/** @returns {Promise<ComboLeg>} */
const atmLeg = async (kind, steps = 0, expiry = "") => /** @type {ComboLeg} */ ({ side: "BUY", lots: 1, show: false, ...(await atm(kind, steps, expiry)) });

// The legs that follow the ATM go to its strike once two looks in a row agree (at the point between two strikes it
// would go back and forth), all of them together. One whose strike isn't listed there stays, and the page says so.
let atmAt = 0, atmSeen = "", following = false, stuck = "";
async function followAtm() {
  if (following || busy || !active || !ready || Date.now() - atmAt < ATM_CHECK || !C.legs.some(follows)) return;
  // not while a box of the legs is in use, up to half a minute: they are drawn again
  if (/** @type {any} */ (document.activeElement)?.matches?.(".cb-leg select, .cb-leg input[type=number]") && Date.now() - atmAt < 30000) return;
  following = true;
  const legs = C.legs.filter(follows), name = C.name, was = JSON.stringify(C);
  try {
    const live = (await contracts(name)).expiries;
    let why = "";
    const now = await Promise.all(legs.map((l) => atm(l.kind, l.atm, live.includes(l.expiry) ? l.expiry : live.find((d) => d >= l.expiry) || "")
      .catch((e) => { why = `${atmText(l.atm)} ${l.kind} stays at ${l.strike}: ${e.message}`; return { token: l.token }; })));
    atmAt = Date.now();
    if (busy || !active || JSON.stringify(C) !== was) return;  // changed by hand meanwhile
    if (why !== stuck && (why || note.textContent === stuck)) say(why);
    stuck = why;
    const at = now.map((x) => x.token).join();
    if (now.some((x, i) => x.token !== legs[i].token) && at === atmSeen) {
      legs.forEach((l, i) => Object.assign(l, now[i]));
      load("follow");
      await drawLegs();
    }
    atmSeen = at;
  } catch { atmAt = Date.now(); /* the server is away */ } finally { following = false; }
}

// the remembered legs that are still listed, else the ATM straddle of the nearest expiry
async function setUp() {
  const names = await underlyings();
  if (!names.includes(C.name)) { C.name = names[0]; C.legs = []; }
  nameSel.replaceChildren(...names.map((n) => el("option", { value: n, selected: n === C.name }, n)));
  const c = await contracts(C.name);
  const listed = C.legs.filter((l) => follows(l) || (l.kind === "FUT" ? c.futures.some((f) => f.expiry === l.expiry) : c.expiries.includes(l.expiry)));
  C.legs = await Promise.all(listed.map((l) => place(l).catch(async (e) => {
    if (!follows(l) || l.strike == null) throw e;
    const { atm: steps } = l;  // no price to tell the ATM by: on its last strike until there is one
    return Object.assign(await place(l, { atm: null }), { atm: steps });
  })));
  if (!C.legs.length) C.legs = await Promise.all([atmLeg("CE"), atmLeg("PE")]);
}

// a change of the legs, one at a time: the page can't be ahead of what is drawn
let busy = false;
async function change(fn) {
  if (busy) return;
  busy = true;
  stuck = "";
  box.inert = true;
  try { await fn(); } catch (e) { toast(`Strategy chart: ${e.message}`, "err"); } finally { busy = false; box.inert = false; }
  await drawLegs();
  if (C.legs.length) load(true);
}

function strikeBox(l, strikes) {
  const n = Array.from({ length: ATM_STEPS }, (_, k) => k + 1), opt = (value, text, selected) => el("option", { value, selected }, text);
  return el("select", { title: "Strike", onchange: (e) => {
    const v = e.target.value;
    change(() => place(l, v.startsWith("atm") ? { atm: Number(v.slice(3)) } : { atm: null, strike: Number(v) }));
  } },
    el("optgroup", { label: "Follows the ATM" }, ...[0, ...n, ...n.map((k) => -k)].map((k) => opt(`atm${k}`, `${atmText(k)}${k === l.atm ? ` · ${l.strike}` : ""}`, k === l.atm))),
    el("optgroup", { label: "Fixed strike" }, ...strikes.map((k) => opt(k, String(k), !follows(l) && k === l.strike))));
}

async function drawLegs() {
  const mine = ++drawSeq;
  save();
  const c = await contracts(C.name).catch(() => null);
  if (!c || mine !== drawSeq) return;
  const strikes = await Promise.all(C.legs.map((l) => (l.kind === "FUT" ? null : contracts(C.name, l.expiry).catch(() => null))));
  if (mine !== drawSeq) return;
  const sel = (title, list, value, onpick) => el("select", { title, onchange: (e) => change(() => onpick(e.target.value)) },
    ...list.map(([v, text]) => el("option", { value: v, selected: String(v) === String(value) }, text)));
  const tick = (on, color, title, onpick) => el("label", { class: "cb-show", title },
    el("input", { type: "checkbox", checked: on, onchange: (e) => { onpick(e.target.checked); save(); redraw(); } }), el("i", { style: `background:${color}` }));
  const rows = C.legs.map((l, i) => {
    const lots = el("input", { type: "number", min: "1", step: "1", value: l.lots, title: "Lots", onchange: () => {
      if (!isWhole(lots.value) || Number(lots.value) > 10000) { toast("Lots: a whole number, 1 or more", "err"); lots.value = String(l.lots); return; }
      change(() => { l.lots = Number(lots.value); });
    } });
    const kinds = [...(c.expiries.length ? ["CE", "PE"] : []), ...(c.futures.length ? ["FUT"] : [])];
    const exps = l.kind === "FUT" ? c.futures.map((f) => f.expiry) : c.expiries;
    const ks = l.kind === "FUT" ? null : (strikes[i]?.strikes || []).filter((r) => r[side(l.kind)]).map((r) => r[0]);
    return el("div", { class: "cb-leg", dataset: { i } },
      tick(l.show, colorOf(i), "Show this leg", (v) => { l.show = v; }),
      el("button", { class: `pill ${l.side}`, title: "Buy or sell", onclick: () => change(() => { l.side = l.side === "BUY" ? "SELL" : "BUY"; }) }, l.side === "BUY" ? "B" : "S"),
      lots,
      sel("CE, PE or future", kinds.map((k) => [k, k]), l.kind, (k) => place(l, { kind: k, expiry: l.expiry })),
      sel("Expiry", exps.map((d) => [d, expiryLabel(d)]), l.expiry, (d) => place(l, { expiry: d })),
      ks ? strikeBox(l, ks) : null,
      el("b", { class: "num", dataset: { ltp: l.token } }, "-"),
      C.legs.length > 1 ? el("button", { class: "act", title: "Remove", onclick: () => change(() => { C.legs.splice(i, 1); }) }, "×") : null);
  });
  legBox.replaceChildren(
    el("div", { class: "cb-leg cb-all" }, tick(C.all, css("--accent"), "Show the combined price", (v) => { C.all = v; }), el("span", {}, "Combined"), el("b", { class: "num", id: "cb-now" }, "-")),
    ...rows,
    C.legs.length < MAX_LEGS ? el("button", { class: "btn small", onclick: () => change(addLeg) }, "+ Add leg") : "");
  paintPrices();
}

// the first ATM contract not taken yet, one strike further out each time, in the last leg's expiry
async function addLeg() {
  const last = [...C.legs].reverse().find((l) => l.kind !== "FUT"), taken = new Set(C.legs.map((l) => l.token));
  for (let s = 0; s < MAX_LEGS; s++) for (const kind of ["CE", "PE"]) {
    const l = await atmLeg(kind, kind === "CE" ? s : -s, last?.expiry || "");
    if (!taken.has(l.token)) { C.legs.push(l); return; }
  }
}

function paintPrices() {
  let sum = 0;
  weights(C.legs).forEach((w, i) => {
    const v = Feed.get(C.legs[i].token)?.ltp;
    sum = v == null || sum == null ? null : sum + w * v;
    const n = legBox.querySelector(`.cb-leg[data-i="${i}"] [data-ltp]`);
    if (n) n.textContent = px(v);
  });
  const now = document.getElementById("cb-now");
  if (now) now.textContent = px(sum);
}

// ---------------------------------------------------------------- the page
export function initCombo(host, status) {
  box = host; page = host.parentElement; note = status;  // page: what scrolls, from the chart down to the table
  const seg = (list, key, done) => {
    const s = el("div", { class: "seg", id: `cb-${key}` });
    const paint = () => [...s.children].forEach((b) => b.classList.toggle("on", b.dataset.v === C[key]));
    s.append(...list.map(([v, label]) => el("button", { dataset: { v }, onclick: () => { C[key] = v; save(); paint(); done(); } }, label)));
    paint();
    return s;
  };
  nameSel = el("select", { class: "field", id: "cb-name", title: "Underlying", style: "width:auto", onchange: () => {
    const was = C.name, name = nameSel.value;
    change(async () => {
      C.name = name;
      try { C.legs = await Promise.all([atmLeg("CE"), atmLeg("PE")]); } catch (e) { C.name = nameSel.value = was; throw e; }
    });
  } });
  legBox = el("div", { class: "cb-legs" });
  plot = el("div", { class: "plot" });
  legend = el("div", { class: "chart-legend" });
  tableBox = el("div", { class: "cb-table" });
  page.addEventListener("scroll", moreIfNear);
  // the wheel scrolls the page, down to the table; with Ctrl (or sideways) it is the chart's
  plot.addEventListener("wheel", (e) => { if (!e.ctrlKey && Math.abs(e.deltaY) >= Math.abs(e.deltaX)) e.stopPropagation(); }, { capture: true, passive: true });
  box.append(el("div", { class: "cb-top" },
    el("div", { class: "an-head" }, nameSel, seg(INTERVALS.map((v) => [v, v]), "interval", () => load(true)), seg(STYLES, "style", redraw),
      el("span", { class: "muted", style: "font-size:12px" }, "Scroll down: table · Ctrl + scroll: zoom")),
    legBox, el("div", { class: "cb-chart" }, plot, legend)), tableBox);
  onTheme(() => { if (chart) { chart.applyOptions(themeOptions()); redraw(); drawLegs(); } });
  Feed.onTicks((batch) => {
    if (!active || !ready || !batch.some((t) => C.legs.some((l) => l.token === t.token))) return;
    paintPrices();
    onTicks();
  });
  setInterval(() => { if (active && ready && Date.now() - loadedAt > REFRESH) load(false); }, 5000);
  setInterval(() => { followAtm(); moreIfNear(); }, 1000);
}

export async function setComboActive(on) {
  if (on === active) return;
  active = on;
  if (!on) return;
  say("");
  page.scrollTop = 0;
  if (!chart) build();
  if (ready) { if (Date.now() - loadedAt > REFRESH) load(!D); return; }
  await change(async () => { await setUp(); ready = true; });
}

function build() {
  chart = LightweightCharts.createChart(plot, {
    autoSize: true,
    layout: { fontFamily: "Segoe UI, system-ui", attributionLogo: false },
    timeScale: { timeVisible: true, secondsVisible: false, rightOffset: 6 },
    crosshair: { mode: LightweightCharts.CrosshairMode.Normal },
  });
  chart.applyOptions(themeOptions());
  chart.subscribeCrosshairMove((m) => { hover = m.time != null && index.has(m.time) ? index.get(m.time) : null; paintLegend(); });
  // loaded while hidden (zero width): set the starting view once it is on screen
  new ResizeObserver(() => { if (pendingView && D && plot.clientWidth) startView(); }).observe(plot);
}

function startView() {
  pendingView = !plot.clientWidth;
  if (pendingView) return;
  const n = D.rows.length;
  chart.timeScale().setVisibleLogicalRange({ from: Math.max(n - START_BARS, 0) - 0.5, to: n + 5 });
}

// reset: true = another chart, from its latest candles; "follow" = the ATM moved: the same stretch of the new contracts
let resetting = false;
async function load(reset) {
  if (!active || !C.legs.length) return;
  if (resetting) reset = true;  // it takes the place of one still on its way
  resetting = reset === true;
  const mine = ++seq, legs = C.legs.map((l) => ({ ...l })), w = weights(legs), interval = C.interval;
  loadedAt = Date.now();
  if (reset === true) say("Loading…");
  try {
    const d = await api(`/api/analytics/combo?${query({ legs: legs.map((l, i) => `${l.token}:${w[i]}`).join(","), interval })}`);
    if (mine !== seq) return;
    resetting = false;
    if (!d.rows.length) throw new Error("no candles for these contracts");
    const had = D?.rows.length;
    D = { legs, weights: w, interval, rows: d.rows.map(([t, ...x]) => [t + IST, ...x]) };
    index = new Map(D.rows.map((r, i) => [r[0], i]));
    hover = null;
    say(D.rows.some((r) => r[1]) ? stuck : "The legs never traded on the same day");
    Feed.subscribe(legs.map((l) => l.token));
    draw(reset === true, reset && had ? D.rows.length - had : 0);
    paintPrices();
    onTicks();
  } catch (e) {
    if (mine !== seq) return;
    resetting = false;
    say(e.message);
    if (reset === "follow") loadedAt -= REFRESH - 10000;  // soon again
    if (reset === true) { D = null; index = new Map(); hover = null; clear(); paintLegend(); paintTable(true); }  // a failed refresh keeps what is drawn
  }
}

// ---------------------------------------------------------------- drawing
function clear() { for (const x of items) chart.removeSeries(x.series); items = []; }
const redraw = () => { if (D) draw(false); };

const point = (x, r) => {
  const c = r[x.col];
  if (!c) return { time: r[0] };  // a gap keeps its place
  return x.style === "candles" ? { time: r[0], open: c[0], high: c[1], low: c[2], close: c[3] } : { time: r[0], value: c[3] };
};

// The combined price is drawn as picked; so is a leg shown alone. Legs beside others are lines: candles would cover each other.
// more: how many candles more than were drawn (other contracts' may go back further)
function draw(reset, more = 0) {
  const at = reset ? null : chart.timeScale().getVisibleLogicalRange();
  const view = at && { from: at.from + more, to: at.to + more };
  clear();
  const want = D.legs.map((l, i) => ({ col: i + 2, name: legName(l), color: colorOf(i), show: C.legs[i]?.show })).filter((x) => x.show);
  if (C.all) want.push({ col: 1, name: formula(D.legs, D.weights), color: css("--accent"), show: true });  // last: on top
  items = want.map((x) => {
    const style = x.col === 1 || want.length === 1 ? C.style : "line";
    const series = style === "candles" ? chart.addCandlestickSeries({ borderVisible: false, ...candleColors() })
      : style === "area" ? chart.addAreaSeries({ lineWidth: 2, lineColor: x.color, topColor: alpha(x.color, 0.35), bottomColor: alpha(x.color, 0.02) })
        : chart.addLineSeries({ lineWidth: 2, color: x.color });
    series.priceScale().applyOptions({ scaleMargins: { top: 0.14, bottom: 0.06 } });
    const it = { ...x, style, series };
    series.setData(D.rows.map((r) => point(it, r)));
    return it;
  });
  if (view) chart.timeScale().setVisibleLogicalRange(view); else startView();
  paintLegend();
  paintTable(reset);
}

// the close before the day of candle i
function closeBefore(col, i) {
  const day = dayOf(D.rows[i][0]);
  for (let k = i - 1; k >= 0; k--) if (dayOf(D.rows[k][0]) < day && D.rows[k][col]) return D.rows[k][col][3];
  return null;
}

function paintLegend() {
  if (!D) { legend.replaceChildren(); return; }
  if (!items.length) { legend.replaceChildren(el("span", {}, "Nothing is ticked")); return; }
  const i = hover ?? D.rows.length - 1;
  legend.replaceChildren(...[...items].sort((a, b) => a.col - b.col).map((x) => {
    const c = D.rows[i][x.col], was = c ? closeBefore(x.col, i) : null, ch = c && was > 0 ? (c[3] / was - 1) * 100 : null;
    const val = (k, v) => el("span", {}, `${k} `, el("b", { class: "num" }, px(v)));
    return el("div", {}, el("i", { style: `background:${x.color}` }), el("span", { class: "name" }, x.name),
      ...(!c ? [el("span", {}, "-")] : x.style === "candles" ? [val("O", c[0]), val("H", c[1]), val("L", c[2]), val("C", c[3])] : [el("b", { class: "num" }, px(c[3]))]),
      ch == null ? null : el("span", { class: `num ${cls(ch)}`, title: "From the previous day's close" }, pct(ch)));
  }));
}

// ---------------------------------------------------------------- the table: a row per candle, the newest first
const ROWS = 100;  // drawn at a time: more as it is scrolled
let body = null, listed = 0;

const two = (n) => String(n).padStart(2, "0");
function timeText(t) {
  const d = new Date(t * 1000);  // shifted to IST: read as UTC
  const day = `${two(d.getUTCDate())} ${d.toLocaleDateString("en-IN", { month: "short", timeZone: "UTC" })}`;
  return D.interval === "1D" ? `${day} ${two(d.getUTCFullYear() % 100)}` : `${day} ${two(d.getUTCHours())}:${two(d.getUTCMinutes())}`;
}

function tableRow(i) {
  const [t, sum, ...legs] = D.rows[i], was = D.rows[i - 1]?.[1]?.[3], chg = sum && was != null ? sum[3] - was : null;
  const num = (v, c = "") => el("td", { class: `num ${c}` }, px(v));
  return el("tr", {}, el("td", { class: "l num" }, timeText(t)), num(sum?.[3], "cb-sum"),
    el("td", { class: `num ${cls(chg)}` }, signed(chg)), el("td", { class: `num ${cls(chg)}` }, chg != null && was > 0 ? pct((chg / was) * 100) : "-"),
    num(sum?.[0]), num(sum?.[1]), num(sum?.[2]), ...legs.map((c) => num(c?.[3])));
}

function moreRows(n = ROWS) {
  if (!D || !body) return;
  const from = D.rows.length - 1 - listed, to = Math.max(from - n, -1);
  for (let i = from; i > to; i--) body.append(tableRow(i));
  listed += from - to;
}

function moreIfNear() {
  if (active && body && listed < D.rows.length && page.scrollTop + page.clientHeight > page.scrollHeight - 400) moreRows();
}

function paintTable(reset) {
  const top = page.scrollTop, n = reset ? ROWS : Math.max(listed, ROWS);
  body = null; listed = 0;
  if (!D) { tableBox.replaceChildren(); return; }
  const th = (text, color, title = "") => el("th", { title }, color ? el("i", { style: `background:${color}` }) : null, text);
  body = el("tbody");
  moreRows(n);
  tableBox.replaceChildren(el("table", { class: "grid" }, el("thead", {}, el("tr", {}, el("th", { class: "l" }, "Time"),
    th("Combined", css("--accent"), formula(D.legs, D.weights)), th("Chg", "", "Combined, from the candle before"), th("Chg %", "", "Combined, from the candle before"),
    th("Open", "", "Combined"), th("High", "", "Combined"), th("Low", "", "Combined"), ...D.legs.map((l, i) => th(legName(l), colorOf(i))))), body));
  page.scrollTop = top;
  moreIfNear();  // still at the end: no scroll says so
}

// the last candle moved, or is a new one
function tickTable(fresh) {
  if (!body) return;
  const row = tableRow(D.rows.length - 1);
  if (fresh) { body.prepend(row); listed++; } else body.firstElementChild?.replaceWith(row);
}

// ---------------------------------------------------------------- live
function onTicks() {
  if (!D) return;
  const ticks = D.legs.map((l) => Feed.get(l.token));
  if (ticks.some((t) => !t?.ltp)) return;
  let i = D.rows.length - 1;
  const last = D.rows[i], now = Math.floor(Math.max(...ticks.map((t) => t.ts || Date.now() / 1000))) + IST;
  const at = barAt(now, last[0], D.interval, hours(D.legs[0], now)[0]);
  const prices = [ticks.reduce((s, t, k) => s + D.weights[k] * t.ltp, 0), ...ticks.map((t) => t.ltp)];
  const before = last.slice(1).map((c) => c?.[3]);
  const moved = prices.some((v, k) => before[k] != null && Math.abs(v - before[k]) > 1e-6);
  if (!moved) return;
  const fresh = at > last[0] && D.legs.some((l) => trading(l, now));  // one that expires today can stop before the rest
  if (fresh) {  // the next candle
    D.rows.push([at, ...prices.map((v) => new Array(4).fill(v))]);
    index.set(at, ++i);
  } else if (at === last[0]) {
    // what has no price that day yet waits for the next load
    D.rows[i] = [at, ...last.slice(1).map((c, k) => c && [c[0], Math.max(c[1], prices[k]), Math.min(c[2], prices[k]), prices[k]])];
  } else return;
  for (const x of items) x.series.update(point(x, D.rows[i]));
  paintLegend();
  tickTable(fresh);
}
