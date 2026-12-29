"""Ringing the phone through ntfy."""
import json

import pytest
import requests
from conftest import real_wait

from backend import phone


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
        sent, answers = [], [OK]

    def post(url, json, timeout):  # noqa: A002
        N.sent.append({"url": url, **json})
        a = N.answers.pop(0) if len(N.answers) > 1 else N.answers[0]
        if isinstance(a, Exception):
            raise a
        return a
    N.sent, N.answers = [], [OK]
    monkeypatch.setattr(phone.requests, "post", post)
    phone.set_topic("mine")
    yield N
    assert settled()


def settled():
    return real_wait(lambda: not phone._sending)


@pytest.mark.parametrize("typed,topic", [("mine", "mine"), (" a_B-9 ", "a_B-9"), ("https://ntfy.sh/mine", "mine"), ("ntfy.sh/mine/", "mine"), ("", ""), (None, ""), ("x" * 64, "x" * 64)])
def test_a_topic_or_its_address(w, typed, topic):
    assert phone.set_topic(typed)["topic"] == topic == phone.topic()


@pytest.mark.parametrize("bad", ["my phone", "a/b", "é", "x" * 65, "https://ntfy.sh/a b"])
def test_a_bad_topic_is_refused(client, bad):
    r = client.put("/api/phone", json={"topic": bad})
    assert r.status_code == 400 and "letters" in r.json()["detail"] and client.get("/api/phone").json()["topic"] == ""


def test_the_suggested_topic_is_random_and_valid(client):
    a, b = (client.get("/api/phone").json()["suggested"] for _ in range(2))
    assert a != b and phone.clean_topic(a) == a


def test_an_alert_rings_at_the_top_priority(w, ntfy):
    i = w.alert([w.rule("1=1", "alert")], name="Silver ₹", phone=True)
    w.step()
    assert settled() and w.state(i) == "done"
    [m] = ntfy.sent
    assert (m["url"], m["topic"], m["title"], m["priority"]) == ("https://ntfy.sh", "mine", "Silver ₹", 5) and "1=1" in m["message"]


def test_it_rings_as_often_as_the_alert_notifies(w, ntfy):
    n = w.nifty()
    w.price(n, 100)
    w.alert([w.rule('LTP("NIFTY") > 150', "alert", times=2)], phone=True)
    for p in (100, 160, 170, 100, 160, 100, 160):
        w.price(n, p), w.step()
    assert settled() and len(ntfy.sent) == 2


def test_an_algo_rings_for_its_rules_and_errors_not_its_orders(w, ntfy):
    o = w.opt(26000)
    w.quote(o), w.on(o, "BUY", "refuse")
    i = w.algo([w.leg(o)], [w.NEVER], [w.rule("1=1", "enter")], phone=True)
    w.step(3)
    assert settled() and w.state(i) == "stopped"
    texts = [m["message"] for m in ntfy.sent]
    assert any("TRUE" in t for t in texts) and any("margin shortfall" in t for t in texts)
    ntfy.sent.clear(), w.on(o, "BUY", None)
    w.algo([w.leg(o)], phone=True), w.step(3)
    assert settled() and not ntfy.sent


def test_not_ticked_is_not_rung_and_other_edits_keep_the_tick(w, ntfy):
    w.alert([w.rule("1=1", "alert")])
    i = w.alert([w.rule("1=2", "alert")], phone=True)
    w.step()
    assert settled() and not ntfy.sent
    w.engine.update(i, {"name": "x"})
    assert w.view(i)["phone"] and w.state(i) == "running"
    w.engine.update(i, {"phone": False})  # while it runs
    assert not w.view(i)["phone"] and w.state(i) == "running"


def test_one_saved_by_an_older_version_does_not_ring(w, ntfy):
    i = w.alert([w.rule("1=2", "alert")])
    del w.engine.get(i)["phone"]
    w.restart().update(i, {"name": "x"})
    assert w.view(i)["phone"] is False


def test_it_tries_again_while_ntfy_cannot_be_reached(w, ntfy):
    ntfy.answers = [requests.ConnectionError(), Answer(503), Answer(200, None), OK]
    i = w.alert([w.rule("1=1", "alert")], phone=True)
    w.step()
    assert settled() and len(ntfy.sent) == 4 and "not rung" not in w.log(i)


@pytest.mark.parametrize("answer,tries,why", [
    (requests.ConnectionError("https://ntfy.sh/mine"), 4, "can't be reached"), (Answer(429, {"error": "limit reached: daily message quota reached"}), 4, "daily message quota"),
    (Answer(403, {"error": "forbidden"}), 1, "forbidden"), (Answer(404), 1, "HTTP 404"), (Answer(200, []), 4, "isn't ntfy's")])
def test_giving_up_is_said_once_and_does_not_ring_again(w, ntfy, answer, tries, why):
    ntfy.answers = [answer]
    i = w.alert([w.rule("1=1", "alert")], phone=True)
    w.step()
    assert settled() and len(ntfy.sent) == tries and w.log(i).count("Phone not rung") == 1 and why in w.log(i)
    assert [e["notify"] for e in w.hub._events if e["type"] == "algo_log" and "Phone" in e["entry"]["msg"]] == ["phone"]


def test_without_a_topic_it_says_so(w, ntfy):
    phone.set_topic("")
    i = w.alert([w.rule("1=1", "alert")], phone=True)
    w.step()
    assert settled() and not ntfy.sent and "no ntfy topic is set" in w.log(i)


def test_an_alert_deleted_meanwhile_is_left_alone(w, ntfy):
    ntfy.answers = [Answer(403)]
    a = w.engine.get(w.alert([w.rule("1=2", "alert")]))
    w.engine.algos.remove(a)
    n = len(a["log"])
    w.engine._not_rung(a, "x")
    assert len(a["log"]) == n


def test_a_long_message_stays_a_message(w, ntfy):
    phone.send("mine", "t", "₹" * 3000)
    m = ntfy.sent[0]["message"]
    assert len(m.encode()) <= 4096 and m.endswith("₹…")


def test_send_test_uses_the_typed_topic_and_saves_nothing(client, ntfy):
    assert client.post("/api/phone/test", json={"topic": "ntfy.sh/other"}).json() == {"ok": True}
    assert ntfy.sent[0]["topic"] == "other" and phone.topic() == "mine"
    ntfy.answers = [Answer(403, {"error": "forbidden"})]
    r = client.post("/api/phone/test", json={"topic": "other"})
    assert r.status_code == 400 and "forbidden" in r.json()["detail"]
    assert "no ntfy topic" in client.post("/api/phone/test", json={}).json()["detail"]


def test_stopping_the_server_lets_a_message_out(w, ntfy):
    phone.ring("t", "m")
    phone.close()
    assert len(ntfy.sent) == 1 and json.loads(phone.FILE.read_text()) == {"topic": "mine"}
