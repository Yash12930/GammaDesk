"""Ringing the phone: this computer as its ntfy server, and through another one."""
import asyncio
import http.client
import json
import socket

import pytest
import requests
from conftest import real_wait
from fake_phone import FakePhone
from websockets.exceptions import InvalidStatus
from websockets.sync.client import connect

from backend import phone, phone_server


def settled():
    return real_wait(lambda: not phone._sending)


@pytest.fixture
def lan(w, monkeypatch):
    """The phone turned on, on a free port; lan(...): a phone that connects."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    monkeypatch.setattr(phone, "PHONE_PORT", port), monkeypatch.setattr(phone, "PHONE_HOST", "127.0.0.1")
    monkeypatch.setattr(phone, "GRACE", 4000)  # the tests' clock runs ahead
    phone.turn(True)
    phones = []

    def join(topics=None, since="none", wait=True):
        p = FakePhone("127.0.0.1", port, topics or phone.topic(), since)
        phones.append(p)
        assert not wait or real_wait(lambda: "open" in p.events)
        return p
    join.port = port
    yield join
    monkeypatch.setattr(phone, "GRACE", 0)
    for p in phones:
        p.leave()
    assert settled()
    phone.stop()


def ask(port, path, method="GET"):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    c.request(method, path)
    r = c.getresponse()
    out = r.status, r.read()
    c.close()
    return out


# ------------------------------------------------------------------ this computer's server
def test_an_alert_rings_at_the_top_priority(w, lan):
    p = lan()
    i = w.alert([w.rule("1=1", "alert")], name="Silver ₹", phone=True)
    w.step()
    assert settled() and w.state(i) == "done" and real_wait(lambda: p.got) and "not rung" not in w.log(i)
    [m] = p.got
    assert (m["topic"], m["title"], m["priority"]) == (phone.topic(), "Silver ₹", 5) and "1=1" in m["message"] and m["id"] and m["time"]


def test_it_rings_as_often_as_the_alert_notifies(w, lan):
    p, n = lan(), w.nifty()
    w.price(n, 100)
    w.alert([w.rule('LTP("NIFTY") > 150', "alert", times=2)], phone=True)
    for x in (100, 160, 170, 100, 160, 100, 160):
        w.price(n, x), w.step()
    assert settled() and real_wait(lambda: len(p.got) == 2)


def test_an_algo_rings_for_its_rules_and_errors_not_its_orders(w, lan):
    p, o = lan(), w.opt(26000)
    w.quote(o), w.on(o, "BUY", "refuse")
    i = w.algo([w.leg(o)], [w.NEVER], [w.rule("1=1", "enter")], phone=True)
    w.step(3)
    assert settled() and w.state(i) == "stopped"
    assert real_wait(lambda: any("TRUE" in m["message"] for m in p.got) and any("margin shortfall" in m["message"] for m in p.got))
    n = len(p.got)
    w.on(o, "BUY", None)
    w.algo([w.leg(o)], phone=True), w.step(3)
    assert settled()
    phone.test()
    assert real_wait(lambda: len(p.got) > n) and len(p.got) == n + 1  # the test only


def test_not_ticked_is_not_rung_and_other_edits_keep_the_tick(w, monkeypatch):
    rung = []
    monkeypatch.setattr(phone, "ring", lambda *a: rung.append(a))
    w.alert([w.rule("1=1", "alert")])
    i = w.alert([w.rule("1=2", "alert")], phone=True)
    w.step()
    w.engine.update(i, {"name": "x"})
    assert w.view(i)["phone"] and w.state(i) == "running"
    w.engine.update(i, {"phone": False})  # while it runs
    assert not w.view(i)["phone"] and w.state(i) == "running" and not rung
    del w.engine.get(i)["phone"]  # saved by an older version
    w.restart().update(i, {"name": "y"})
    assert w.view(i)["phone"] is False


def test_a_phone_that_is_away_gets_it_when_it_is_back(w, lan, monkeypatch):
    monkeypatch.setattr(phone, "GRACE", 1)
    i = w.alert([w.rule("1=1", "alert")], phone=True)
    w.step()
    assert settled() and w.log(i).count("Phone not rung: it isn't connected") == 1
    assert [e["notify"] for e in w.hub._events if e["type"] == "algo_log" and "Phone" in e["entry"]["msg"]] == ["phone"]
    p = lan()
    assert real_wait(lambda: len(p.got) == 1)
    p.leave()
    again = lan(since=p.got[0]["id"])
    phone._server.publish("t", "second", 5)
    assert real_wait(lambda: again.got) and [m["message"] for m in again.got] == ["second"]
    assert len(p.got) == 1


def test_a_phone_back_within_the_grace_is_no_failure(w, lan):
    i = w.alert([w.rule("1=1", "alert")], phone=True)
    w.step()
    p = lan()
    assert settled() and real_wait(lambda: p.got) and "not rung" not in w.log(i)


def test_what_is_kept(w, lan, clock):
    s = phone._server
    a, b = s.publish("t", "a", 5), s.publish("t", "b", 5)
    poll = lambda since: [json.loads(x)["message"] for x in ask(lan.port, f"/{phone.topic()}/json?poll=1&since={since}")[1].decode().splitlines()]
    assert poll("all") == poll("none") == poll("unknown") == ["a", "b"] and poll(a) == ["b"] and poll(b) == []
    clock.go(phone_server.KEEP + 1)
    assert poll("all") == []
    s.publish("t", "c", 5)
    assert poll(a) == ["c"] and len(s._kept) == 1


def test_only_the_topic_opens_it_and_nothing_else_is_there(w, lan):
    t, port = phone.topic(), lan.port
    assert ask(port, f"/{t}/auth") == (200, b'{"success":true}') and ask(port, "/wrong/auth")[0] == 403
    for path in ("/wrong/json", "/wrong/json?poll=1", f"/{t}x/json", f"/{t.upper()}/json", "/é/json".encode("utf-8").decode("latin-1").replace("Ã©", "%C3%A9")):
        assert ask(port, path)[0] == 403, path
    for path in ("/", "/api/status", "/api/phone", "/api/algos", "/api/orders", "/docs", "/openapi.json", "/index.html", "/ws", f"/{t}", f"/{t}/x"):
        assert ask(port, path)[0] == 404, path
    assert ask(port, f"/{t}/json", "POST")[0] == 405 and ask(port, f"/{t}", "POST")[0] == ask(port, "/", "PUT")[0] == 404
    p = lan(f"an-older-one,{t}")  # the app asks for all its topics here at once
    phone.test()
    assert real_wait(lambda: p.got)


def test_the_websocket(w, lan):
    url = f"ws://127.0.0.1:{lan.port}/"
    with pytest.raises(InvalidStatus):
        connect(url + "wrong/ws")
    with connect(f"{url}{phone.topic()}/ws?since=none") as ws:
        assert json.loads(ws.recv(5))["event"] == "open" and phone.settings()["connected"]
        phone.test()
        assert json.loads(ws.recv(5))["priority"] == 5
    assert real_wait(lambda: not phone.settings()["connected"])


def test_a_silent_connection_is_kept_alive(w, lan, monkeypatch):
    monkeypatch.setattr(phone_server, "KEEPALIVE", 0.02)

    async def two():
        s = phone_server.PhoneServer.__new__(phone_server.PhoneServer)
        s.topic, s._kept, s._taken, s._queues, s._lock, s._changed = "t", [], set(), set(), phone._lock, lambda *a: None
        out, g = [], s._messages("none", "")
        async for m in g:
            out.append(m["event"])
            if len(out) == 3:
                break
            if len(out) > 1:
                continue
        await g.aclose()
        return out, s._queues
    assert asyncio.new_event_loop().run_until_complete(two()) == (["open", "keepalive", "keepalive"], set())


def test_the_page_is_told_when_the_phone_comes_and_goes(client, lan, w):
    told = lambda: [e for e in w.hub._events if e["type"] == "phone"]
    w.hub._events.clear()
    p = lan()
    assert real_wait(lambda: told()) and told()[-1] == {"type": "phone", "on": True, "connected": True}
    assert client.get("/api/phone").json()["connected"] and phone.topic() not in str(told())
    p.leave()
    phone._server.publish("t", "x", 5)  # a closed connection shows at the next write
    assert real_wait(lambda: told()[-1]["connected"] is False)
    r = client.post("/api/phone/test")
    assert r.status_code == 400 and "isn't connected" in r.json()["detail"]


def test_on_new_code_off(client, lan):
    a = client.get("/api/phone").json()
    assert a["on"] and a["own"] and a["server"] == f"http://127.0.0.1:{lan.port}" and len(a["topic"]) == 19
    assert a["link"] == f"ntfy://127.0.0.1:{lan.port}/{a['topic']}?secure=false&display=Gamma+Desk"
    p = lan()
    b = client.put("/api/phone", json={"on": True, "new": True}).json()
    assert b["topic"] != a["topic"] and real_wait(lambda: p.over) and ask(lan.port, f"/{a['topic']}/auth")[0] == 403
    assert client.put("/api/phone", json={"on": True}).json()["topic"] == b["topic"]  # still on: the same
    off = client.put("/api/phone", json={"on": False}).json()
    assert not off["on"] and not off["link"] and not off["topic"] and not phone.FILE.exists()
    with pytest.raises(OSError):
        ask(lan.port, f"/{b['topic']}/auth")  # the port is closed


def test_a_restart_goes_on_with_the_same_topic(w, lan):
    t = phone.topic()
    phone.close()
    assert not phone._server
    phone.start()
    assert phone.topic() == t and lan() and phone.settings()["connected"]


def test_a_phone_that_is_back_while_it_stops_does_not_hold_it_up(w, lan):
    s = phone._server
    p = lan()
    s._over = True  # stopping: its connection has just ended
    assert ask(lan.port, f"/{phone.topic()}/json?since=none")[0] == ask(lan.port, f"/{phone.topic()}/auth")[0] == 503
    with pytest.raises(InvalidStatus):
        connect(f"ws://127.0.0.1:{lan.port}/{phone.topic()}/ws")
    phone.stop()
    assert p.over or real_wait(lambda: p.over)
    assert not s._thread.is_alive()


def test_a_phone_with_an_old_code_is_said(w, lan, clock):
    assert not phone.settings()["problem"] and not phone.settings()["seen"]
    ask(lan.port, "/an-old-one/json")
    assert "another code" in phone.settings()["problem"]
    lan()
    assert not phone.settings()["problem"] and real_wait(lambda: phone.settings()["seen"])


def test_a_busy_port_is_said(w, lan):
    phone.stop()
    with socket.socket() as s:
        s.bind(("127.0.0.1", lan.port)), s.listen()
        phone.start()
        assert not phone._server and "in use" in phone.settings()["problem"]
        i = w.alert([w.rule("1=1", "alert")], phone=True)
        w.step()
        assert settled() and "Phone not rung: port" in w.log(i)
    phone.start()
    assert not phone.settings()["problem"]


def test_another_address_is_said_once_the_phone_has_been_here(w, lan, monkeypatch):
    p = lan()
    assert real_wait(lambda: phone._saved().get("seen") == f"127.0.0.1:{lan.port}") and not phone.settings()["problem"]
    p.leave()
    phone._server.publish("t", "x", 5)
    assert real_wait(lambda: not phone.settings()["connected"])
    monkeypatch.setattr(phone, "PHONE_HOST", "192.168.1.77")
    assert "address has changed" in phone.settings()["problem"] and "192.168.1.77" in phone.settings()["link"]


@pytest.mark.parametrize("route,names,want", [("192.168.1.22", [], "192.168.1.22"), (None, ["127.0.0.1", "169.254.3.4", "10.0.0.5"], "10.0.0.5"),
                                              ("8.8.4.4", ["192.168.0.2"], "192.168.0.2"), (None, [], "")])
def test_this_computers_address(monkeypatch, route, names, want):
    class Sock:
        def __init__(self, *a): pass
        def __enter__(self): return self
        def __exit__(self, *a): pass
        def connect(self, a):
            if not route:
                raise OSError("no route")
        def getsockname(self): return (route, 1)
    monkeypatch.setattr(phone, "PHONE_HOST", ""), monkeypatch.setattr(phone.socket, "socket", Sock)
    monkeypatch.setattr(phone.socket, "getaddrinfo", lambda *a: [(0, 0, 0, "", (n, 0)) for n in names])
    assert phone.address() == want


def test_not_set_up(w):
    i = w.alert([w.rule("1=1", "alert")], phone=True)
    w.step()
    assert settled() and "Phone not rung: it isn't set up" in w.log(i) and phone._server is None
    a = w.engine.get(i)
    w.engine.algos.remove(a)  # deleted meanwhile
    n = len(a["log"])
    w.engine._not_rung(a, "x")
    assert len(a["log"]) == n


# ------------------------------------------------------------------ through another ntfy server
class Answer:
    def __init__(self, status=200, body=None):
        self.status_code, self.body = status, body

    def json(self):
        if self.body is None:
            raise ValueError("not JSON")
        return self.body


OK = Answer(200, {"id": "x"})


@pytest.fixture
def ntfy(w, monkeypatch):
    """What ntfy was sent; answers: what it says to each, the last one repeating."""
    class N:
        pass

    def post(url, json, timeout):  # noqa: A002
        N.sent.append({"url": url, **json})
        a = N.answers.pop(0) if len(N.answers) > 1 else N.answers[0]
        if isinstance(a, Exception):
            raise a
        return a
    N.sent, N.answers = [], [OK]
    monkeypatch.setattr(phone.requests, "post", post)
    phone.FILE.write_text(json.dumps({"topic": "local", "server": ""}))
    monkeypatch.setattr(phone, "NTFY_SERVER", "https://ntfy.sh")
    assert phone.topic() == ""  # one used here is not used there
    phone.turn(True)
    yield N
    assert settled()


def test_through_a_server(w, ntfy):
    s = phone.settings()
    assert s["link"] == f"ntfy://ntfy.sh/{s['topic']}?display=Gamma+Desk" and s["connected"] is None and not s["own"] and phone._server is None
    ntfy.answers = [requests.ConnectionError(), Answer(503), Answer(200, None), OK]
    i = w.alert([w.rule("1=1", "alert")], phone=True)
    w.step()
    assert settled() and len(ntfy.sent) == 4 and "not rung" not in w.log(i)
    assert (ntfy.sent[0]["url"], ntfy.sent[0]["topic"], ntfy.sent[0]["priority"]) == ("https://ntfy.sh", s["topic"], 5)


@pytest.mark.parametrize("answer,tries,why", [
    (requests.ConnectionError("https://ntfy.sh/mine"), 4, "can't be reached"), (Answer(429, {"error": "limit reached: daily message quota reached"}), 4, "daily message quota"),
    (Answer(403, {"error": "forbidden"}), 1, "forbidden"), (Answer(404), 1, "HTTP 404"), (Answer(200, []), 4, "isn't ntfy's")])
def test_giving_up_is_said_once_and_does_not_ring_again(w, ntfy, answer, tries, why):
    ntfy.answers = [answer]
    i = w.alert([w.rule("1=1", "alert")], phone=True)
    w.step()
    assert settled() and len(ntfy.sent) == tries and w.log(i).count("Phone not rung") == 1 and why in w.log(i)


def test_a_long_message_stays_a_message(w, ntfy):
    phone._post("t", "₹" * 3000)
    m = ntfy.sent[0]["message"]
    assert len(m.encode()) <= 4096 and m.endswith("₹…")


def test_stopping_the_app_lets_a_message_out(w, ntfy):
    phone.ring("t", "m")
    phone.close()
    assert len(ntfy.sent) == 1
