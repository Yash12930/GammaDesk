"""Settings and accounts, each read by a fresh process from a folder of its own; and stopping the server with Ctrl+C."""
import json
import os
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request


import pytest
from conftest import ROOT, _sleep

real_time = time.monotonic
CLEAN = {k: v for k, v in os.environ.items() if k in ("SYSTEMROOT", "PATH", "TEMP", "TMP", "USERPROFILE", "HOME", "COMSPEC", "PATHEXT", "APPDATA", "LOCALAPPDATA")}


@pytest.fixture
def folder(tmp_path):
    """A copy of config.py in a project folder with nothing else in it."""
    (tmp_path / "backend").mkdir()
    (tmp_path / "backend" / "__init__.py").touch()
    shutil.copy(ROOT / "backend" / "config.py", tmp_path / "backend")
    return tmp_path


def conf(folder, *names, **env):
    """These settings as a server started here would have them; the reason, when it refuses to start."""
    r = subprocess.run([sys.executable, "-c", f"import json; from backend import config as c; print(json.dumps([getattr(c, n) if n[-1] != ')' else sorted(getattr(c, n[:-2])()) for n in {names!r}], default=str))"],
                       cwd=folder, env={**CLEAN, **env}, capture_output=True, text=True)
    return json.loads(r.stdout) if r.returncode == 0 else r.stderr.strip().splitlines()[-1]


def test_with_no_settings_nothing_is_live(folder):
    assert conf(folder, "BROKER", "ALLOW_LIVE_ORDERS", "HOST", "PORT", "PAPER_PORT", "DATA_PROVIDER", "KITE_IPV4_ONLY") == ["paper", False, "127.0.0.1", 8000, 8001, "kite", True]
    assert (folder / "data").is_dir()


def test_what_switches_live_orders_on(folder):
    v = lambda x: conf(folder, "ALLOW_LIVE_ORDERS", ALLOW_LIVE_ORDERS=x)[0]
    assert [v(x) for x in ("true", " YES ", "1", "", "0", "false", "enabled?")] == [True, True, True, False, False, False, False]


def test_freeze_quantities(folder):
    q = lambda x: conf(folder, "FREEZE_QTY", FREEZE_QTY=x)
    got = q(" nifty = 1800 , ,TCS=500,SENSEX=0,BANKEX=-5")[0]
    assert got["NIFTY"] == 1800 and got["TCS"] == 500 and got["BANKNIFTY"] == 600 and "SENSEX" not in got and "BANKEX" not in got
    assert "'NIFTY' is not NAME=units" in q("NIFTY") and "not NAME=units" in q("NIFTY=1.5")


def test_limits_on_waits(folder):
    w = lambda x: conf(folder, "HEDGE_WAIT", "NOTIFY_SECONDS", HEDGE_WAIT=x, NOTIFY_SECONDS=x)
    assert w("") == [60, 7] and w("0") == [1, 0] and w("-3") == [1, 0] and w("1e9") == [240, 86400] and w("nan") == [1, 0]
    assert conf(folder, "PAPER_PORT", PAPER_PORT="")[0] == 0


def test_an_account_has_its_own_file_and_folder(folder):
    (folder / ".env").write_text("PORT=8000\nKITE_API_KEY=mine\n")
    (folder / ".env.example").write_text("PORT=8010\nKITE_API_KEY=his\n")
    assert ".env.father not found" in conf(folder, "PORT", ACCOUNT="father")
    f = folder / ".env.father"
    f.write_text("PORT=8010\nKITE_API_KEY=his\n")
    assert conf(folder, "PORT", "DATA_DIR", "ACCOUNT_NAME", "KITE_API_KEY", ACCOUNT=" Father ") == [8010, str(folder / "data-father"), "father", "his"]
    f.write_text("PORT=8010\nKITE_API_KEY=his\nDATA_DIR=data\nACCOUNT_NAME=Dad\n")  # copied from the first account's
    assert conf(folder, "DATA_DIR", "ACCOUNT_NAME", ACCOUNT="father") == [str(folder / "data-father"), "Dad"]
    f.write_text("PORT=8010\nKITE_API_KEY=mine\n")
    assert "same KITE_API_KEY as .env" in conf(folder, "PORT", ACCOUNT="father")
    f.write_text("KITE_API_KEY=his\n")  # both on the default port
    assert "same PORT as .env" in conf(folder, "PORT", ACCOUNT="father")
    f.write_text("PORT=8010\n")
    assert conf(folder, "PORT", "account_ports()", ACCOUNT="father") == [8010, [8000, 8010]]


@pytest.mark.parametrize("name", ["example", "main", "../x", "a b", "a.b"])
def test_names_no_account_can_have(folder, name):
    assert "Account name" in conf(folder, "PORT", ACCOUNT=name)


# ------------------------------------------------------------------ the server itself
def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def server(tmp_path):
    """The real server on the mock feed, started in a console of its own so Ctrl+C can be pressed in it."""
    if sys.platform != "win32":
        pytest.skip("Windows consoles")
    import ctypes
    ctypes.windll.kernel32.SetConsoleCtrlHandler(None, 0)  # a background shell passes "ignore Ctrl+C" on
    port, out = free_port(), tmp_path / "out.txt"
    env = {**CLEAN, "ACCOUNT": "", "DATA_DIR": str(tmp_path / "state"), "PORT": str(port), "PAPER_PORT": "0", "DATA_PROVIDER": "mock", "BROKER": "paper",
           "ALLOW_LIVE_ORDERS": "false", "HEDGE_WAIT": "2", "PYTHONIOENCODING": "utf-8", "KITE_API_KEY": "", "KITE_ACCESS_TOKEN": ""}
    procs = []

    class Server:
        state = tmp_path / "state"

        def start(self):
            si = subprocess.STARTUPINFO()
            si.dwFlags, si.wShowWindow = subprocess.STARTF_USESHOWWINDOW, 0
            with open(out, "a") as f:
                procs.append(subprocess.Popen([sys.executable, "-m", "backend"], cwd=ROOT, env=env, stdout=f, stderr=subprocess.STDOUT,
                                              creationflags=subprocess.CREATE_NEW_CONSOLE, startupinfo=si))
            end = real_time() + 30
            while True:
                try:
                    return self.call("GET", "/api/algos")
                except (urllib.error.URLError, ConnectionError):
                    assert real_time() < end and procs[-1].poll() is None, self.out()
                    _sleep(0.1)

        def call(self, method, path, body=None):
            r = urllib.request.Request(f"http://127.0.0.1:{port}{path}", method=method, data=None if body is None else json.dumps(body).encode(),
                                       headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(r, timeout=15) as f:
                return json.load(f)

        def ctrl_c(self):
            subprocess.run([sys.executable, "-c", f"import ctypes,time;k=ctypes.windll.kernel32;k.FreeConsole();assert k.AttachConsole({procs[-1].pid});"
                            "k.SetConsoleCtrlHandler(None,1);k.GenerateConsoleCtrlEvent(0,0);time.sleep(.2)"], check=True)

        def code(self, seconds=20):
            return procs[-1].wait(seconds)

        def out(self):
            return out.read_text(encoding="utf-8", errors="replace")

        def algos(self):
            return json.loads((self.state / "algos.json").read_text(encoding="utf-8"))

    yield Server()
    for p in procs:
        if p.poll() is None:
            p.kill()
        p.wait()


def test_ctrl_c_and_a_restart(server):
    server.start()
    o = server.call("GET", "/api/search?q=NIFTY%2026000%20CE")[0]
    leg = {"token": o["token"], "side": "BUY", "lots": 1, "order_type": "MARKET"}
    i = server.call("POST", "/api/algos", {"name": "x", "mode": "enter", "legs": [leg], "rules": [{"when": "1=2", "then": "exit"}], "entry_rules": []})["id"]
    server.call("POST", f"/api/algos/{i}/start")
    end = real_time() + 15
    while server.call("GET", "/api/algos")[0]["state"] != "running":
        assert real_time() < end
        _sleep(0.1)
    server.ctrl_c()
    assert server.code() == 0 and "Stopped." in server.out() and "Traceback" not in server.out() and "still active with 1 open leg" in server.out()
    assert [(a["id"], a["state"]) for a in server.algos()] == [(i, "running")]
    server.start()
    a, = server.call("GET", "/api/algos")
    assert a["state"] == "running" and a["legs"][0]["status"] == "open" and server.call("GET", "/api/positions")
    server.ctrl_c()
    assert server.code() == 0


def test_a_port_that_is_taken(folder):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        s.listen()
        env = {**CLEAN, "DATA_DIR": str(folder / "state"), "PORT": str(s.getsockname()[1]), "PAPER_PORT": "0", "DATA_PROVIDER": "mock", "BROKER": "paper", "ALLOW_LIVE_ORDERS": "false"}
        r = subprocess.run([sys.executable, "-m", "backend"], cwd=ROOT, env=env, capture_output=True, text=True, timeout=60)
    assert r.returncode == 1 and "is busy" in r.stderr and "Traceback" not in r.stderr
