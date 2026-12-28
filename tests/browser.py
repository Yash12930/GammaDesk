"""A real page of the app: headless Chrome, driven over its DevTools connection, on tests/ui_server.py."""
from __future__ import annotations

import base64
import itertools
import json
import os
import queue
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import urllib.request
from pathlib import Path

from conftest import CLEAN_ENV, DATA, NOW, ROOT, _sleep
from websockets.exceptions import ConnectionClosed
from websockets.sync.client import connect

CHROME = [os.getenv("CHROME", ""), r"C:\Program Files\Google\Chrome\Application\chrome.exe", r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
          r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe", *(shutil.which(x) or "" for x in ("google-chrome", "chromium", "chrome", "msedge"))]
CHROME = next((c for c in CHROME if c and Path(c).exists()), None)

# In place of the chart library, which comes from the internet: takes every call, remembers the data (window.__series)
CHARTS = """(()=>{window.__series=[];const any=(own={})=>new Proxy(function(){},{get:(_,k)=>k in own?own[k]:k===Symbol.toPrimitive?()=>0:any(),apply:()=>any()});
const series=()=>{const s={data:[]};window.__series.push(s);return any({setData:(d)=>{s.data=d},update:(d)=>{s.data=[...s.data.filter(x=>x.time!==d.time),d]}})};
const time=any({getVisibleLogicalRange:()=>null});
window.LightweightCharts={createChart:()=>any({addCandlestickSeries:series,addHistogramSeries:series,addLineSeries:series,addAreaSeries:series,addBaselineSeries:series,timeScale:()=>time}),
CrosshairMode:{},LineStyle:{},ColorType:{},PriceScaleMode:{}}})()"""

# The page's clock is the server's; T: what the tests click and read with
SETUP = """(()=>{const R=Date,off=%d-R.now();window.Date=class extends R{constructor(...a){if(a.length)super(...a);else super(R.now()+off)}static now(){return R.now()+off}};
const seen=(n)=>n.getClientRects().length>0;
let busy=0,quiet=0;const real=window.fetch;window.fetch=(...a)=>{busy++;const r=real(...a);r.then(x=>x.clone().text()).catch(()=>{}).finally(()=>{busy--;quiet=R.now()});return r};
window.T={
 idle:()=>!busy&&R.now()-quiet>60,
 all:(s,r=document)=>[...(r||document).querySelectorAll(s)].filter(seen),
 btn(root,text,n=0){const b=T.all(root+" button").filter(b=>b.textContent.trim().startsWith(text));if(!b[n])throw new Error("no button "+text+" in "+root+": "+T.all(root+" button").map(b=>b.textContent));return b[n]},
 set(n,v,ev){if(typeof n==="string")n=document.querySelector(n);if(!n)throw new Error("nothing to set");if(n.disabled)throw new Error("disabled");
  if(n.tagName==="SELECT"){const o=[...n.options].find(o=>o.value===String(v))||[...n.options].find(o=>o.text.startsWith(v));if(!o)throw new Error("no option "+v+": "+[...n.options].map(o=>o.text));n.value=o.value}else n.value=v;
  for(const e of ev||["input","change"])n.dispatchEvent(new Event(e,{bubbles:true}));return n.value},
 json:(u,o)=>fetch(u,o).then(r=>r.json()),
}})()"""


def remove(path: Path) -> None:
    """A file or folder of a process just ended: its handles close a moment later."""
    for _ in range(50):
        try:
            shutil.rmtree(path) if path.is_dir() else path.unlink(missing_ok=True)
            return
        except OSError:
            _sleep(0.1)


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Server:
    """tests/ui_server.py in a process of its own."""

    def __init__(self) -> None:
        self.out = DATA.with_name(DATA.name + "-ui.log")
        self.state = DATA.with_name(DATA.name + "-ui")
        shutil.rmtree(self.state, ignore_errors=True)
        self.out.parent.mkdir(parents=True, exist_ok=True)
        self._log = open(self.out, "w")
        for _ in range(5):
            if self._start():
                return
        raise AssertionError(self.out.read_text(errors="replace"))

    def _start(self) -> bool:
        """False: another program took the port first."""
        self.port = free_port()
        env = {**CLEAN_ENV, "DATA_DIR": str(self.state), "PORT": str(self.port), "PYTHONIOENCODING": "utf-8"}
        self.proc = subprocess.Popen([sys.executable, str(ROOT / "tests" / "ui_server.py")], cwd=ROOT, env=env, stdout=self._log, stderr=subprocess.STDOUT)
        end = time.monotonic() + 40
        while self.proc.poll() is None:
            try:
                if self.get("/test/whose")["dir"] != str(self.state):
                    break
                if self.get("/api/status")["data"]["ready"]:
                    return True
            except (OSError, ValueError, KeyError):  # not up yet, or something else answers there
                pass
            assert time.monotonic() < end, self.out.read_text(errors="replace")
            _sleep(0.1)
        self.proc.kill()
        self.proc.wait()
        return False

    def call(self, method: str, path: str, body=None):
        r = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}", method=method, data=None if body is None else json.dumps(body).encode(),
                                   headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(r, timeout=15) as f:
            return json.load(f)

    def get(self, path: str, **q):
        return self.call("GET", path + ("?" + urllib.parse.urlencode(q) if q else ""))

    def post(self, path: str, body=None):
        return self.call("POST", path, body or {})

    def close(self) -> None:
        self.proc.kill()
        self.proc.wait()
        self._log.close()
        remove(self.state), remove(self.out)


class Chrome:
    def __init__(self) -> None:
        self.dir = tempfile.mkdtemp(prefix="gd-chrome-")
        self.proc = subprocess.Popen([CHROME, "--headless=new", "--remote-debugging-port=0", f"--user-data-dir={self.dir}", "--window-size=1500,900", "--no-first-run",
                                      "--no-default-browser-check", "--disable-extensions", "--disable-background-networking", "--disable-component-update", "--mute-audio",
                                      "--host-resolver-rules=MAP * ~NOTFOUND , EXCLUDE 127.0.0.1", "about:blank"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        f, end = Path(self.dir) / "DevToolsActivePort", time.monotonic() + 30
        while not (port := self._port(f)):
            if self.proc.poll() is not None or time.monotonic() > end:
                self.close()
                raise AssertionError("Chrome did not start")
            _sleep(0.05)
        self.port = port

    @staticmethod
    def _port(f: Path) -> int:
        try:
            return int(f.read_text().split("\n")[0] or 0)
        except OSError:  # not there yet, or being written
            return 0

    def new_tab(self) -> dict:
        r = urllib.request.Request(f"http://127.0.0.1:{self.port}/json/new?about:blank", method="PUT")
        with urllib.request.urlopen(r, timeout=15) as f:
            return json.load(f)

    def close(self) -> None:
        self.proc.kill()
        self.proc.wait()
        remove(Path(self.dir))


class Page:
    """One tab. dialogs: the text of every confirm / alert / prompt; answer: what they get (False: Cancel, text: typed)."""

    def __init__(self, chrome: Chrome, server: Server) -> None:
        self.server, self.dialogs, self.answer, self.errors = server, [], True, []
        self._tab, self._n, self._replies = chrome.new_tab(), itertools.count(1), {}
        self._conn = connect(self._tab["webSocketDebuggerUrl"], max_size=None, compression=None)
        self._ws = self._conn.__enter__()
        threading.Thread(target=self._read, daemon=True).start()
        for m in ("Runtime.enable", "Page.enable", "Log.enable"):
            self.cmd(m)
        self.cmd("Fetch.enable", patterns=[{"urlPattern": "https://*"}])
        self.cmd("Page.addScriptToEvaluateOnNewDocument", source=SETUP % int(NOW.timestamp() * 1000))
        self.cmd("Browser.grantPermissions", permissions=["notifications"])
        self.cmd("Emulation.setFocusEmulationEnabled", enabled=True)  # boxes get their focus events though no window is
        self.size(1500, 900)
        if os.getenv("UI_COVERAGE"):
            self.cmd("Profiler.enable"), self.cmd("Profiler.startPreciseCoverage", callCount=True, detailed=True)

    # ------------------------------------------------------------ the connection
    def _read(self) -> None:
        try:
            for raw in self._ws:
                m = json.loads(raw)
                if "id" in m:
                    q = self._replies.pop(m["id"], None)
                    if q:
                        q.put(m)
                else:
                    self._event(m["method"], m["params"])
        except ConnectionClosed:
            pass

    def _event(self, name: str, p: dict) -> None:
        if name == "Fetch.requestPaused":
            if "lightweight-charts" in p["request"]["url"]:
                self._send("Fetch.fulfillRequest", requestId=p["requestId"], responseCode=200, responseHeaders=[{"name": "Content-Type", "value": "text/javascript"}],
                           body=base64.b64encode(CHARTS.encode()).decode())
            else:
                self.errors.append(f"the page asked for {p['request']['url']}")
                self._send("Fetch.failRequest", requestId=p["requestId"], errorReason="BlockedByClient")
        elif name == "Page.javascriptDialogOpening":
            self.dialogs.append(p["message"])
            text = self.answer if isinstance(self.answer, str) else p.get("defaultPrompt", "")
            self._send("Page.handleJavaScriptDialog", accept=self.answer is not False, promptText=text)
        elif name == "Runtime.exceptionThrown":
            d = p["exceptionDetails"]
            self.errors.append(d.get("exception", {}).get("description") or d.get("text"))
        elif name == "Runtime.consoleAPICalled" and p["type"] in ("error", "assert"):
            self.errors.append("console: " + " ".join(str(a.get("value", a.get("description"))) for a in p["args"]))

    def _send(self, method: str, **params) -> queue.Queue:
        n, q = next(self._n), queue.Queue()
        self._replies[n] = q
        self._ws.send(json.dumps({"id": n, "method": method, "params": params}))
        return q

    def cmd(self, method: str, **params) -> dict:
        try:
            r = self._send(method, **params).get(timeout=30)
        except queue.Empty:
            raise AssertionError(f"no answer to {method} {str(params)[:300]}") from None
        assert "error" not in r, (method, r["error"])
        return r["result"]

    # ------------------------------------------------------------ reading
    def js(self, expr: str, *args):
        """The value of a JS expression; %s are filled in with args as JSON."""
        if args:
            expr = expr % tuple(json.dumps(a) for a in args)
        r = self.cmd("Runtime.evaluate", expression=expr, awaitPromise=True, returnByValue=True)
        if "exceptionDetails" in r:
            raise AssertionError(f"{expr[:300]}\n{r['exceptionDetails'].get('exception', {}).get('description')}")
        return r["result"].get("value")

    def until(self, what, want=True, seconds: float = 30.0):
        """Waits until this (a JS expression, or a function) is true, or is what want says (a value, or a check of it)."""
        read = (lambda: self.js(what)) if isinstance(what, str) else what
        ok = want if callable(want) else (lambda v: bool(v)) if want is True else (lambda v: v == want)
        end, v = time.monotonic() + seconds, None
        while time.monotonic() < end:
            v = read()
            if ok(v):
                return v
            _sleep(0.05)
        raise AssertionError(f"waited {seconds:g} s for {what if isinstance(what, str) else getattr(what, '__name__', what)} to be {want if not callable(want) else 'as expected'}: "
                             f"it is {v!r}. Toasts: {self.toasts()}. Errors: {self.errors}")

    def idle(self) -> None:
        """Waits until every answer asked of the server has come and been drawn."""
        self.until("T.idle()")

    def text(self, sel: str) -> str:
        return self.js("document.querySelector(%s)?.innerText ?? ''", sel)

    def toasts(self) -> list[str]:
        return self.js("[...document.querySelectorAll('.toast')].map(t=>t.innerText)")

    def toast(self, part: str) -> str:
        """Waits for a message with this in it, and closes it."""
        self.until(lambda: any(part in t for t in self.toasts()))
        return self.js("(()=>{const t=[...document.querySelectorAll('.toast')].find(t=>t.innerText.includes(%s)),x=t.innerText;t.click();return x})()", part)

    # ------------------------------------------------------------ doing
    def click(self, root: str, text: str | None = None, n: int = 0) -> None:
        """A click on the nth button in root whose text starts so; with no text, on root itself."""
        if text is None:
            self.js("T.all(%s)[%s].click()", root, n)
        else:
            self.js("T.btn(%s,%s,%s).click()", root, text, n)

    def set(self, sel: str, value, n: int = 0) -> None:
        """A value put in a box or list as typing / picking does (a list: an option's value, or how its text starts)."""
        self.js("T.set(T.all(%s)[%s],%s)", sel, n, value)

    def focus(self, sel: str, n: int = 0) -> None:
        self.js("T.all(%s)[%s].focus()", sel, n)

    KEYS = {"Enter": 13, "Tab": 9, "Escape": 27, "ArrowDown": 40, "ArrowUp": 38, "ArrowLeft": 37, "ArrowRight": 39, "Backspace": 8}

    def key(self, *names: str) -> None:
        for k in names:
            more = {"text": "\r"} if k == "Enter" else {}
            self.cmd("Input.dispatchKeyEvent", type="keyDown" if more else "rawKeyDown", key=k, code=k, windowsVirtualKeyCode=self.KEYS[k], **more)
            self.cmd("Input.dispatchKeyEvent", type="keyUp", key=k, code=k, windowsVirtualKeyCode=self.KEYS[k])

    def type(self, text: str) -> None:
        for ch in text:
            self.cmd("Input.dispatchKeyEvent", type="keyDown", key=ch, text=ch, unmodifiedText=ch)
            self.cmd("Input.dispatchKeyEvent", type="keyUp", key=ch)

    def size(self, w: int, h: int) -> None:
        self.cmd("Emulation.setDeviceMetricsOverride", width=w, height=h, deviceScaleFactor=1, mobile=False)

    def shot(self, path) -> None:
        Path(path).write_bytes(base64.b64decode(self.cmd("Page.captureScreenshot", format="png")["data"]))

    def open(self, fresh: bool = True) -> None:
        """Loads the app and waits until every tab has started. fresh: with nothing remembered from before."""
        url = f"http://127.0.0.1:{self.server.port}/"
        if fresh:
            self.cmd("Storage.clearDataForOrigin", origin=url[:-1], storageTypes="all")
        self.js("window.__old=1")
        self.cmd("Page.navigate", url=url)
        # the last module to start fills the baskets list
        self.until("!window.__old && !!window.T && document.getElementById('bk-list')?.childElementCount>0", seconds=30)

    def tab(self, name: str) -> None:
        self.click(f'.tab[data-view="{name}"]')
        self.until("document.getElementById(%s).classList.contains('active')" % json.dumps(f"view-{name}"))

    def coverage(self) -> list:
        return self.cmd("Profiler.takePreciseCoverage")["result"]

    def close(self) -> None:
        if os.getenv("UI_COVERAGE"):  # a folder: what of the page's code ran
            Path(os.environ["UI_COVERAGE"], self._tab["id"] + ".json").write_text(json.dumps(self.coverage()))
        self.cmd("Page.close")
        self._conn.__exit__(None, None, None)
