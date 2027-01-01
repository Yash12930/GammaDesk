// The box a formula is typed in: suggestions, a box for each input of a function, the functions by group, Test.
import { api } from "../api.js";
import { el, instLabel } from "../fmt.js";
import { callAt, argTexts, callIn, calls } from "../formula.js";
import { underlyings, functions } from "./data.js";
import { UNITS, intervalText, instRef, legText, INPUTS, TEXT_KINDS, OPERATORS } from "./text.js";

const VALUE_FNS = ["Market data", "Options", "Indicators", "Positions"];
const FORMULA = /[(]|^\s*-/;  // in an input for anything: a formula, not a name
const isFormula = (p) => p.kind === "formula" || p.kind === "any";

/** @param {Ui} ui @returns {FormulaBoxPart} */
export function formulaBoxPart(ui) {
  const { A } = ui;

  function numIn(obj, key, attrs = {}) {
    return el("input", { type: "number", value: obj[key] ?? "", ...attrs, oninput: (e) => { obj[key] = e.target.value === "" ? null : Number(e.target.value); ui.touch(); } });
  }

  function textIn(obj, key, attrs = {}) {
    return el("input", { type: "text", value: obj[key] ?? "", ...attrs, oninput: (e) => { obj[key] = e.target.value; ui.touch(); } });
  }

  // what can go in for a name, an interval or a choice, as typed so far: [{ ref, label, note, fn }]
  async function inputHits(p, typed, legs) {
    const w = typed.trim().toUpperCase();
    if (p.kind === "choice") return p.choices.filter((x) => x.toUpperCase().startsWith(w)).map((x) => ({ ref: x, label: x }));
    if (p.kind === "interval") {
      const m = /^(\d+)\s*([a-z]*)$/i.exec(typed.trim());
      const list = !w ? ["1m", "5m", "15m", "30m", "1h", "1D", "1W", "1mo"] : m ? UNITS.filter(([u]) => u.toLowerCase().startsWith(m[2].toLowerCase())).map(([u]) => m[1] + u) : [];
      return list.map((x) => ({ ref: x, label: x, note: intervalText(...x.match(/^(\d+)(.*)$/).slice(1)) }));
    }
    if (p.kind === "underlying") return (await underlyings()).filter((x) => x.toUpperCase().startsWith(w)).slice(0, 30).map((x) => ({ ref: x, label: x }));
    // an ATM leg goes in as LEG(n), whatever its contract is by then
    const mine = legs.map((l, n) => ({ ref: l.atm ? `LEG(${n + 1})` : instRef(l), label: `Leg ${n + 1}`, note: legText(l) }))
      .filter((h) => !w || h.label.toUpperCase().replace(" ", "").startsWith(w.replace(" ", "")) || h.note.includes(w));
    // an input for anything also takes the functions that give a number
    const any = p.kind === "any", hit = (f) => ({ fn: f, label: f.sig, note: f.desc });
    if (!w) return any ? [...mine, ...(A.fns || []).filter((f) => ["PNL", "LTP"].includes(f.name)).map(hit)] : mine;
    const fns = (A.fns || []).filter((f) => (["LEG", "OPT", "FUT"].includes(f.name) || (any && (f.name === "PNL" || VALUE_FNS.includes(f.cat)))) && f.name.startsWith(w)).map(hit);
    const exact = any ? fns.filter((h) => h.fn.name === w) : [], more = fns.filter((h) => !exact.includes(h));
    const found = await api(`/api/search?q=${encodeURIComponent(typed.trim())}&limit=20&options=true`);
    return [...exact, ...found.map((i) => ({ ref: instRef(i), label: instLabel(i), note: `${i.exchange} · ${i.symbol}` })), ...mine, ...more];
  }

  function exprBox(obj, key, legs = []) {
    const out = el("span", { class: "test-out muted" });
    const input = textIn(obj, key, { class: "expr", placeholder: "Formula" });
    const edited = () => { out.textContent = ""; ui.touch(); };  // a tested value is of the formula as it was
    // like clicking a cell in Excel: pick an instrument and it is written into the formula at the cursor
    let caret = null;
    const remember = () => { caret = [input.selectionStart, input.selectionEnd]; };
    ["keyup", "click", "select", "input", "blur"].forEach((ev) => input.addEventListener(ev, remember));
    const insert = (text) => {
      const v = input.value;
      const [s, e] = caret || [v.length, v.length];
      const before = v.slice(0, s), after = v.slice(e);
      const pad = before && !/[\s(,]$/.test(before) && !/^[),]/.test(text) ? " " : "";
      input.value = before + pad + text + after;
      obj[key] = input.value;
      edited();
      const pos = (before + pad + text).length;
      input.focus();
      input.setSelectionRange(pos, pos);
      caret = [pos, pos];
    };
    const go = (pos) => { input.focus(); input.setSelectionRange(pos, pos); caret = [pos, pos]; hint(); };
    const fnOf = (c) => c && A.fns?.find((x) => x.name === c.name);
    // a function, in place of the n letters typed before the cursor; click: its first box is next
    const insertFn = (fn, typed = 0, click = false) => {
      const [s, e] = caret || [input.value.length, input.value.length];
      caret = [s - typed, e];
      const open = input.value[e] === "(";
      insert(fn.name + (open ? "" : "()"));
      go(caret[0] + (open ? 1 : fn.params.length ? -1 : 0));
      if (click) boxes.querySelector(".fb input, .fb select")?.focus(); else suggest();
    };

    // the inputs of the function the cursor is on, each in a box of its own
    const boxes = el("div", { class: "fn-boxes", hidden: true });
    let drawn = "";
    const hint = () => {
      if (document.activeElement !== input) return;
      const c = callAt(input.value, input.selectionStart), fn = fnOf(c), key2 = `${c?.at} ${input.value}`;
      if (key2 === drawn) return;
      drawn = key2;
      if (fn?.params.length) drawBoxes(c, fn); else { boxes.hidden = true; boxes.replaceChildren(); }
    };
    function drawBoxes(c, fn) {
      const at0 = c.at, args = argTexts(input.value, c);
      let end = c.shut ? c.close + 1 : c.close;
      const after = (n) => { let p = at0 + c.name.length + 1; for (let k = 0; k < n; k++) p += args[k].length + 2; return p + args[n].length; };
      // write the boxes back into the formula; the cursor goes after the function, or (inner) after that input
      const write = (inner = -1) => {
        const t = `${c.name}(${args.join(", ")})`, v = input.value.slice(0, at0) + t + input.value.slice(end);
        end = at0 + t.length;
        if (v !== input.value) { input.value = v; obj[key] = v; edited(); }
        const pos = inner >= 0 ? after(inner) : end;
        caret = [pos, pos];
        drawn = "";
      };
      const param = (n) => fn.params[n] || fn.params[fn.params.length - 1];
      const fill = (n) => { while (args.length <= n) args.push(args.length < n ? param(args.length).default : ""); };
      const set = (n, v) => {
        fill(n);
        args[n] = v.trim();
        while (args.length && !args[args.length - 1]) args.pop();
        write(isFormula(param(n)) && args[n] ? n : -1);
        if (fn.params[0].repeats && n === rows.length - 1 && v.trim()) addRow(n + 1);
      };
      const rows = [];
      const next = (n) => { const f = rows[n + 1]?.querySelector("input, select"); if (f) f.focus(); else go(end); };
      const addRow = (n) => { const b = box(n, param(n)); rows.push(b); boxes.insertBefore(b, desc); };
      const onKey = (n) => (e) => { if (e.key === "Enter" && !e.defaultPrevented) { e.preventDefault(); next(n); } };
      function box(n, p) {
        const val = args[n] || "", [label, empty] = INPUTS[p.name] || [p.name];
        let ctl;
        const m = /^(\d*)\s*(m|h|D|W|mo)?$/.exec(val);
        if (p.kind === "interval" && m) {
          const num = el("input", { type: "number", min: "1", step: "1", value: m[1] || (val ? 1 : ""), style: "width:60px" });
          const unit = el("select", {}, ...UNITS.map(([u, t]) => el("option", { value: u, selected: u === (m[2] || "m") }, t)));
          const put = () => set(n, num.value ? `${num.value}${unit.value}` : "");
          num.addEventListener("input", put); unit.addEventListener("change", put);
          num.addEventListener("keydown", onKey(n)); unit.addEventListener("keydown", onKey(n));
          ctl = [num, unit];
        } else if (p.kind === "choice") {
          ctl = [el("select", { onchange: (e) => set(n, e.target.value), onkeydown: onKey(n) },
            ...["", ...p.choices].map((x) => el("option", { value: x, selected: x.toUpperCase() === val.replace(/"/g, "").toUpperCase() }, x || "-")))];
        } else if (["inst", "underlying", "any"].includes(p.kind)) {
          const f = el("input", { type: "text", value: val.replace(/^"(.*)"$/, "$1"), spellcheck: "false", class: "inst", placeholder: { inst: "NIFTY, RELIANCE, NIFTY FUT, NIFTY 26000 CE", any: "NIFTY, PNL(), LTP(A) + LTP(B)" }[p.kind] || "NIFTY" });
          const list = hitList(f, p, () => f.value, (h) => {
            if (h.fn) { set(n, ""); fill(n); write(n); insertFn(h.fn, 0, true); return; }
            f.value = h.ref; set(n, h.ref); next(n);
          }, () => next(n));
          f.addEventListener("input", () => { set(n, f.value); list.show(); });
          f.addEventListener("focus", () => { if (isFormula(p)) { fill(n); write(n); } if (!f.value) list.show(); });
          f.addEventListener("keydown", onKey(n));
          ctl = [f, list.node];
        } else {
          const f = el("input", { type: "text", value: val, spellcheck: "false", placeholder: empty || p.default || "", class: p.kind === "formula" ? "wide" : "", oninput: (e) => set(n, e.target.value) });
          f.addEventListener("keydown", onKey(n));
          // what is picked below goes into this input
          if (p.kind === "formula") f.addEventListener("focus", () => { fill(n); write(n); });
          ctl = [f];
        }
        return el("label", { class: "fb" }, el("span", {}, label + (p.optional ? " (optional)" : "")), el("span", { class: "fb-in" }, ...ctl));
      }
      const desc = el("div", { class: "fb-desc muted" }, fn.desc);
      boxes.replaceChildren(el("code", {}, fn.name), desc);
      boxes.hidden = false;
      const count = fn.params[0].repeats ? Math.max(2, args.length + 1) : fn.params.length;
      for (let n = 0; n < count; n++) addRow(n);
    }

    // a list under an input box: what matches as it is typed; Enter, Tab or a click takes one. none(): Enter, but nothing matches
    function hitList(box, p, typed, take, none = () => {}) {
      const node = el("div", { class: "xp-results fn-menu hidden" });
      let hits = [], on = -1, seq = 0, timer = null, late = false, enter = false;  // late: the list is of an earlier text; enter: pressed meanwhile
      const shut = () => { seq++; clearTimeout(timer); late = enter = false; hits = []; node.classList.add("hidden"); };
      const mark = () => [...node.children].forEach((x, k) => { x.classList.toggle("on", k === on); if (k === on) x.scrollIntoView({ block: "nearest" }); });
      const show = () => {
        const w = typed();
        if (p.kind === "any" && FORMULA.test(w)) { shut(); return; }
        const mine = ++seq;
        late = true; enter = false;
        clearTimeout(timer);
        timer = setTimeout(async () => {
          let found = [];
          try { found = await inputHits(p, w, legs); } catch { /* it can still be typed */ }
          if (mine !== seq || document.activeElement !== box) return;
          late = false; hits = found; on = w.trim() ? 0 : -1;
          node.classList.toggle("hidden", !hits.length);
          node.replaceChildren(...hits.map((h) => el("div", { class: "xp-hit", onmousedown: (e) => { e.preventDefault(); shut(); take(h); } },
            el("code", {}, h.label), el("span", { class: "muted" }, h.note || ""))));
          mark();
          if (enter) { const h = hits[on]; shut(); if (h) take(h); else none(); }
        }, w.trim() && ["inst", "any"].includes(p.kind) ? 150 : 0);
      };
      box.addEventListener("blur", shut);
      box.addEventListener("keydown", (e) => {
        if (late && (e.key === "Enter" || e.key === "Tab") && typed().trim()) { e.preventDefault(); enter = true; return; }
        if (!hits.length) return;
        if (e.key === "ArrowDown" || e.key === "ArrowUp") { e.preventDefault(); on = e.key === "ArrowDown" ? (on + 1) % hits.length : (Math.max(on, 0) + hits.length - 1) % hits.length; mark(); }
        else if ((e.key === "Enter" || e.key === "Tab") && on >= 0) { e.preventDefault(); const h = hits[on]; shut(); take(h); }
        else if (e.key === "Escape") { e.preventDefault(); shut(); }
        else if (e.key === "ArrowLeft" || e.key === "ArrowRight") shut();
      });
      return { node, show, shut };
    }

    // typing: the functions that match the word at the cursor or, in a name, interval or choice, what can go there
    const menu = el("div", { class: "xp-results fn-menu hidden" });
    let found = [], at = 0, word = "";
    const shut = () => { found = []; menu.classList.add("hidden"); };
    const mark = () => [...menu.children].forEach((n, k) => { n.classList.toggle("on", k === at); if (k === at) n.scrollIntoView({ block: "nearest" }); });
    // the input the cursor is in, when it takes a name, an interval or a choice
    const inText = (pos = input.selectionStart) => {
      const c = callIn(input.value, pos), fn = fnOf(c);
      const n = c ? c.args.findIndex((x) => x.s <= pos && pos <= x.e) : -1, p = fn?.params[n];
      if (p?.kind === "any" && FORMULA.test(input.value.slice(c.args[n].s, pos))) return null;
      return p && TEXT_KINDS.includes(p.kind) ? { c, fn, n, p, s: c.args[n].s, e: c.args[n].e } : null;
    };
    const lists = new Map();
    const listFor = (p) => {
      if (!lists.has(p.kind + p.name)) {
        const l = hitList(input, p, () => { const t = inText(); return t ? input.value.slice(t.s, input.selectionStart) : ""; }, (h) => takeText(h));
        lists.set(p.kind + p.name, l); menuBox.append(l.node);
      }
      return lists.get(p.kind + p.name);
    };
    const takeText = (h) => {
      const t = inText();
      if (!t) return;
      const lead = /^\s*/.exec(input.value.slice(t.s, t.e))[0].length;
      caret = [t.s + lead, t.e];
      if (h.fn) { insertFn(h.fn); return; }
      const nextP = t.fn.params[t.n + 1], more = nextP && !nextP.optional && t.c.args.length === t.n + 1;
      insert(h.ref + (more ? ", " : t.c.shut || t.c.args.length > t.n + 1 ? "" : ")"));
      if (more) suggest();
      else if (t.c.shut && t.c.args.length === t.n + 1) go(caret[0] + 1);
      hint();
    };
    const suggest = () => {
      for (const l of lists.values()) l.shut();
      const pos = input.selectionStart, before = input.value.slice(0, pos), t = inText();
      if (t) {
        shut();
        const typed = input.value.slice(t.s, pos).trim();
        if (!/^["(]/.test(typed)) listFor(t.p).show();
        return;
      }
      word = (before.split('"').length % 2 ? /[A-Za-z][A-Za-z0-9]*$/.exec(before)?.[0] : "") || "";
      const w = word.toUpperCase(), rank = (f) => (f.name === w ? 0 : f.name.startsWith(w) ? 1 : f.name.includes(w) ? 2 : f.desc.toUpperCase().includes(w) && w.length > 2 ? 3 : 9);
      found = w && A.fns ? A.fns.filter((f) => rank(f) < 9).sort((x, y) => rank(x) - rank(y) || x.name.length - y.name.length).slice(0, 12) : [];
      if (!found.length) { shut(); return; }
      at = 0;
      menu.replaceChildren(...found.map((f) => el("div", { class: "xp-hit", onmousedown: (e) => { e.preventDefault(); accept(f); } },
        el("code", {}, f.sig), el("span", { class: "muted" }, f.desc))));
      menu.classList.remove("hidden"); mark();
    };
    /** @param {Fn} f */
    const accept = (f) => { const n = word.length; remember(); shut(); insertFn(f, n); };
    input.addEventListener("input", () => { out.textContent = ""; suggest(); hint(); });
    ["keyup", "click", "focus"].forEach((ev) => input.addEventListener(ev, () => hint()));
    input.addEventListener("blur", shut);
    input.addEventListener("keydown", (e) => {
      const pos = input.selectionStart;
      if (e.key === ")" && input.value[pos] === ")" && pos === input.selectionEnd && calls(input.value).every((c) => c.shut)) { e.preventDefault(); go(pos + 1); return; }  // already closed
      if (!found.length) return;
      if (e.key === "ArrowDown" || e.key === "ArrowUp") { e.preventDefault(); at = (at + (e.key === "ArrowDown" ? 1 : found.length - 1)) % found.length; mark(); }
      else if (e.key === "Enter" || e.key === "Tab") { e.preventDefault(); accept(found[at]); }
      else if (e.key === "Escape") { e.preventDefault(); shut(); }
      else if (e.key === "ArrowLeft" || e.key === "ArrowRight") shut();
    });
    const menuBox = el("div", { class: "xp-search" }, input, menu);

    // every function by group, inserted by a click
    const groups = el("div", { class: "xp-row fn-groups" }), chips = el("div", { class: "xp-row fn-chips" });
    const drawFns = () => {
      const cats = [...new Set(A.fns.map((f) => f.cat))];
      if (!cats.includes(A.fnCat)) A.fnCat = cats[0];
      groups.replaceChildren(el("span", { class: "muted" }, "Functions"), ...cats.map((c) => el("button", { class: `fn-cat ${c === A.fnCat ? "on" : ""}`, onclick: () => { A.fnCat = c; drawFns(); } }, c)));
      chips.replaceChildren(...A.fns.filter((f) => f.cat === A.fnCat).map((f) => el("button", { class: "chip", title: `${f.sig}\n${f.desc}`, onclick: () => insertFn(f, 0, true) }, f.name)));
    };
    functions().then((list) => { A.fns = list; drawFns(); }).catch((e) => groups.replaceChildren(el("span", { class: "down" }, e.message)));

    const ops = el("div", { class: "xp-ops" }, ...OPERATORS.map((o) => el("button", { class: "chip op", onclick: () => insert(o) }, o)),
      el("button", { class: "chip op", title: "Clear the formula", onclick: () => { input.value = ""; obj[key] = ""; edited(); caret = null; input.focus(); hint(); } }, "clear"));
    const tools = el("div", { class: "xp-tools" },
      groups, chips, ops);
    const test = async () => {
      const src = obj[key];
      try {
        const r = await api("/api/expr/test", { method: "POST", body: ui.testBody(src || "") });
        if (obj[key] !== src) return;
        out.className = `test-out ${r.ok ? (r.value === true ? "up" : "muted") : "down"}`;
        out.textContent = r.ok ? `now: ${typeof r.value === "number" ? r.value.toFixed(2) : String(r.value).toUpperCase()}` : `${r.error} ${r.message}`;
      } catch (e) { if (obj[key] === src) out.textContent = e.message; }
    };
    return el("div", { style: "display:grid; gap:6px; width:100%" },
      el("div", { style: "display:flex; gap:8px; align-items:center" }, menuBox, el("button", { class: "btn small", onclick: test }, "Test"), out), boxes, tools);
  }

  return { numIn, textIn, exprBox };
}
