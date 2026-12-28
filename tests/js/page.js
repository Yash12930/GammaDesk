// Just enough of a browser for the modules of frontend/js to load in node. Import it first.
class Node {
  constructor(tag = "") { this.tag = tag; this.children = []; this.style = {}; this.dataset = {}; this.attrs = {}; this.on = {}; this.text = ""; this.className = ""; this.nodeType = 1; }
  append(...c) { this.children.push(...c); for (const x of c) x.parent = this; }
  setAttribute(k, v) { this.attrs[k] = v; }
  addEventListener(k, fn) { (this.on[k] ||= []).push(fn); }
  removeEventListener(k, fn) { this.on[k] = (this.on[k] || []).filter((x) => x !== fn); }
  remove() { if (this.parent) this.parent.children = this.parent.children.filter((x) => x !== this); }
  get textContent() { return this.text + this.children.map((c) => c.textContent).join(""); }
  set textContent(v) { this.text = v; this.children = []; }
}

const byId = { toasts: new Node("div") };
globalThis.document = Object.assign(new Node("html"), {
  documentElement: new Node("html"), body: new Node("body"), hidden: false,
  createElement: (t) => new Node(t), createTextNode: (t) => Object.assign(new Node("#text"), { nodeType: 3, text: String(t) }),
  getElementById: (id) => byId[id] || null, querySelector: () => null, querySelectorAll: () => [],
});
globalThis.window = globalThis;
globalThis.addEventListener = globalThis.dispatchEvent = () => {};
globalThis.location = { protocol: "http:", host: "127.0.0.1:8765" };
const kept = new Map();
globalThis.localStorage = { getItem: (k) => (kept.has(k) ? kept.get(k) : null), setItem: (k, v) => kept.set(k, String(v)), removeItem: (k) => kept.delete(k) };
globalThis.getComputedStyle = () => ({ getPropertyValue: () => "" });

// the live feed's socket: tests open and close it, and read what was sent
export const sockets = [];
globalThis.WebSocket = class {
  static OPEN = 1;
  constructor(url) { this.url = url; this.readyState = 0; this.sent = []; sockets.push(this); }
  send(s) { this.sent.push(JSON.parse(s)); }
  open() { this.readyState = 1; this.onopen(); }
  close() { this.readyState = 3; this.onclose(); }
  push(m) { this.onmessage({ data: JSON.stringify(m) }); }
};

// what the server answers next: answers[path without the query] = body, or [status, body]
export const answers = {}, asked = [];
globalThis.fetch = async (path, init = {}) => {
  asked.push([init.method || "GET", path, init.body]);
  const a = answers[path.split("?")[0]];
  if (a instanceof Error) throw a;
  const [status, body] = Array.isArray(a) && typeof a[0] === "number" ? a : [200, a];
  return { ok: status < 400, status, statusText: `status ${status}`, json: async () => { if (body === undefined) throw new Error("no body"); return body; } };
};
