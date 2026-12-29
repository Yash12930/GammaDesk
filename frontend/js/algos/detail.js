// The editor on the right: header, description, order settings, then the legs and rules.
import { Feed } from "../api.js";
import { el } from "../fmt.js";
import { phoneTopic, setUpPhone } from "./phone.js";
import { resumable, ACTIVE, canSquare, forceOptions, typeLocked, deliveryProducts } from "./text.js";

/** @param {Ui} ui @returns {DetailPart} */
export function detailPart(ui) {
  const { A, $, P, isAlerts } = ui;

  function renderDetail() {
    const f = A.form, a = ui.current();
    const box = $("detail");
    const state = a ? a.state : "draft";
    const busy = ["entering", "exiting"].includes(state);

    const name = el("input", { class: "nm", value: f.name, oninput: (e) => { f.name = e.target.value; ui.touch(); } });
    const btns = [];
    btns.push(el("button", { class: "btn small", id: `${P}-save`, disabled: !A.dirty || busy, onclick: () => ui.guarded(() => ui.save()) }, "Save"));
    if (!a || ["draft", "done", "stopped"].includes(state))
      btns.push(el("button", { class: "btn small primary", onclick: () => ui.guarded(ui.startAlgo), title: resumable(a) ? "Monitor the open legs again; no entry orders" : "" },
        resumable(a) ? "Resume" : "Start"));
    if (ACTIVE.includes(state)) btns.push(el("button", { class: "btn small", title: busy ? "Cancel its unfilled orders and stop; legs are left as they are" : "",
      onclick: () => ui.guarded(() => ui.action("stop")) }, state === "running" && !isAlerts ? "Stop monitoring" : "Stop"));
    if (canSquare(a)) btns.push(el("button", { class: "btn small sell", onclick: () => ui.guarded(() => ui.squareOff(a)),
      title: forceOptions(a).length ? "Set its entry or exit rules TRUE" : "Cancel its unfilled orders and exit its open legs at market" }, "Square off"));
    if (a && !ACTIVE.includes(state)) btns.push(el("button", { class: "btn small", onclick: () => ui.guarded(() => ui.action("delete")) }, "Delete"));

    const parts = [
      el("div", { class: "ad-head" }, name, el("span", { class: `st ${state}`, "data-live": "state" }, a ? ui.stateText(a) : "unsaved"), el("div", { class: "spacer" }), ...btns),
    ];
    if (a && state !== "draft") parts.push(el("div", { class: "live", id: `${P}-live` }));
    parts.push(secDesc(f), secPhone(f));
    if (isAlerts) parts.push(ui.secLegs(f, a), ui.secRules(f, "rules"));
    else parts.push(secMode(f, a), ui.secLegs(f, a), ui.secRules(f, "entry_rules"), ui.secRules(f, "rules"));
    if (a) parts.push(el("div", { class: "ad-sec" }, el("h3", {}, "Activity"), el("div", { class: "alog", id: `${P}-log` })));
    box.replaceChildren(...parts);
    // rule orders' prices are shown beside their LTP at Start / Square off
    const ruleToks = [...f.entry_rules, ...f.rules].flatMap((r) => (r.then === "orders" ? r.actions.map((x) => Number(x.token)).filter(Boolean) : []));
    if (ruleToks.length) Feed.subscribe(ruleToks);
    if (f.legs.length) {
      Feed.subscribe(f.legs.map((l) => Number(l.token)));
      if (f.legs.some((l) => l.held)) ui.loadPositionAverages();
    }
    ui.paintDraftLegs();
    ui.patchLive();
  }

  // an optional note; shut, it shows as one line
  /** @param {Form} f */
  function secDesc(f) {
    const line = el("span", {}, f.description);
    return el("details", { class: "ad-desc", open: !!A.descOpen, ontoggle: (e) => { if (e.target.isConnected) A.descOpen = e.target.open; } },
      el("summary", {}, "Description", line),
      el("textarea", { maxlength: "2000", placeholder: "Optional", oninput: (e) => { f.description = e.target.value; line.textContent = f.description; ui.touch(); } }, f.description));
  }

  // ticked with no phone set up yet: that comes first
  /** @param {Form} f */
  function secPhone(f) {
    return el("label", { class: "ad-phone", title: "When a rule is met or something fails" },
      el("input", { type: "checkbox", checked: f.phone, onchange: async (e) => {
        const box = e.target;
        if (box.checked && !phoneTopic() && !(await setUpPhone())) { box.checked = false; return; }
        if (f.phone !== box.checked) { f.phone = box.checked; ui.touch(); }
      } }), "Ring my phone");
  }

  /** @param {Form} f @param {Algo} a */
  function secMode(f, a) {
    const locked = typeLocked(a), keep = deliveryProducts(f);
    return el("div", { class: "ad-sec" },
      el("h3", {}, "Orders"),
      el("label", { class: "muted", style: "font-size:12px" }, "Product ",
        el("select", { disabled: locked, title: locked ? "Fixed while it runs or holds legs" : "", onchange: (e) => { f.product = e.target.value; ui.touch(); } },
          el("option", { value: keep[0], selected: f.product !== "MIS" }, keep.join(" / ")), el("option", { selected: f.product === "MIS" }, "MIS"))),
      el("div", { class: "help", style: "margin:8px 0 0" },
        "Sends the legs' orders at entry, then exits by the exit rules. Every leg's order is sent exactly as typed; an ATM or LTP leg's strike is worked out at entry. Held legs (+ From my positions) also count what you hold."));
  }

  return { renderDetail };
}
