"""The HTTP API, on a paper desk and on a live one whose Kite is faked."""
import time

import pytest
from kiteconnect import exceptions as kex

from backend import config


def send(c, inst, side="BUY", qty=None, code=200, **k):
    r = c.post("/api/orders", json={"token": inst.token, "side": side, "qty": inst.lot_size if qty is None else qty, **k})
    assert r.status_code == code, r.text
    return r.json() if code == 200 else r.json()["detail"]


# ------------------------------------------------------------------ orders
def test_an_order_and_its_cancel(w, client):
    o = w.opt(26000)
    w.quote(o)
    assert w.row(send(client, o)["order_id"])["status"] == "COMPLETE"
    i = send(client, o, order_type="limit", price=0.05)["order_id"]
    assert client.get("/api/orders").json()[0]["status"] == "OPEN" and client.delete(f"/api/orders/{i}").json() == {"ok": True}
    assert client.delete(f"/api/orders/{i}").status_code == 400 and client.delete("/api/orders/nope").status_code == 400


@pytest.mark.parametrize("change,why", [
    ({"side": "HOLD"}, "side"), ({"order_type": "ICEBERG"}, "order_type"), ({"qty": 0}, "lot size"), ({"qty": -65}, "lot size"), ({"qty": 64}, "lot size"),
    ({"order_type": "LIMIT"}, "price required"), ({"order_type": "LIMIT", "price": 100.03}, "multiple of"), ({"order_type": "SL", "price": 5}, "trigger price required"),
])
def test_an_order_that_cannot_go(w, client, change, why):
    o = w.opt(26000)
    assert why in send(client, o, code=400, **change) and not w.sent


def test_orders_on_nothing(w, client):
    assert "not tradable" in send(client, w.nifty(), code=400)
    assert client.post("/api/orders", json={"token": 10 ** 9, "side": "BUY", "qty": 1}).status_code == 404
    assert client.post("/api/orders", json={"side": "BUY"}).status_code == 422
    r = client.post("/api/orders", content='{"token": %d, "side": "BUY", "qty": 65, "order_type": "LIMIT", "price": NaN}' % w.opt(26000).token)
    assert r.status_code in (400, 422) and not w.sent
    w.feed.ready = False
    assert "mock" in send(client, w.opt(26000), code=503)


def test_a_quantity_off_the_lot_only_closes(w, client):
    o = w.opt(26000)
    w.hold(o, 100)
    assert "lot size" in send(client, o, "BUY", 35, code=400) and "lot size" in send(client, o, "SELL", 101, code=400) and "lot size" in send(client, o, "SELL", 35, product="MIS", code=400)
    send(client, o, "SELL", 35)
    assert w.held() == {o.symbol: 65}


def test_stocks_go_cnc_and_options_nrml(w, client):
    s, o = w.stock("TCS"), w.opt(26000)
    w.quote(s, o)
    send(client, s, qty=1), send(client, o, product="CNC"), send(client, s, qty=1, product="mis")
    assert [x[5] for x in w.sent] == ["CNC", "NRML", "MIS"]


def test_above_the_freeze_quantity(w, client):
    o = w.opt(26000)
    w.quote(o)
    assert len(send(client, o, qty=65 * 60)["order_ids"]) == 3 and [x[2] for x in w.sent] == [1755, 1755, 390] and w.held() == {o.symbol: 3900}
    w.sent.clear()
    w.on(o, "BUY", None, "refuse")
    why = send(client, o, qty=65 * 60, code=400)
    assert "only 1755 of 3900 sent" in why and len(w.sent) == 2


def test_an_unclear_order_is_looked_up_not_resent(w, client):
    o = w.opt(26000)
    w.quote(o)
    w.on(o, "BUY", "lost-placed")
    send(client, o)
    assert len(w.sent) == 1 and w.held() == {o.symbol: 65}
    w.on(o, "BUY", "lost")
    assert "status unknown" in send(client, o, code=502) and len(w.sent) == 2


# ------------------------------------------------------------------ orders together
def together(c, orders):
    return c.post("/api/orders/basket", json={"orders": orders})


def test_a_basket(w, client):
    a, b = w.opt(26000), w.opt(26200)
    w.quote(a, b)
    r = together(client, [w.order(a, "SELL"), w.order(b, "BUY")]).json()
    assert r["outcome"] == "placed" and w.sides() == [("BUY", b.symbol), ("SELL", a.symbol)] and [x["status"] for x in r["results"]] == ["filled"] * 2


def test_a_basket_taken_back(w, client):
    a, b = w.opt(26000), w.opt(26200)
    w.quote(a, b), w.on(a, "SELL", "refuse")
    r = together(client, [w.order(a, "SELL"), w.order(b, "BUY")]).json()
    assert r["outcome"] == "undone" and w.held() == {} and "margin shortfall" in r["why"]


def test_one_bad_order_stops_the_whole_basket(w, client):
    a, b = w.opt(26000), w.opt(26200)
    r = together(client, [w.order(a, "BUY"), w.order(b, "BUY", 1), {**w.order(b, "BUY"), "token": 10 ** 9}])
    assert r.status_code == 400 and r.json()["detail"].startswith("Nothing sent.") and b.symbol in r.json()["detail"] and str(10 ** 9) in r.json()["detail"] and not w.sent
    assert together(client, []).status_code == 400


# ------------------------------------------------------------------ square off
def exit_(c, inst, product="NRML"):
    return c.post("/api/positions/exit", json={"token": inst.token, "product": product})


def test_square_off(w, client):
    o = w.opt(26000)
    w.hold(o, -130), w.hold(o, 65, "MIS")
    i = send(client, o, "BUY", 65, order_type="LIMIT", price=0.05)["order_id"]
    r = exit_(client, o).json()
    assert (r["side"], r["qty"], r["open_orders"]) == ("BUY", 130, [i]) and w.held() == {o.symbol: 65}
    r = exit_(client, o)
    assert r.status_code == 400 and r.json()["detail"] == "already flat"
    assert exit_(client, w.nifty()).status_code == 400


def test_a_second_click_does_not_reverse(w, client):
    o = w.opt(26000)
    w.hold(o, 65)
    w.on(o, "SELL", "rest")
    assert exit_(client, o).status_code == 200
    w.row(w.broker.orders()[0]["id"])["order_type"] = "MARKET"
    assert exit_(client, o).status_code == 409 and len(w.sent) == 1


def test_positions_and_reset(w, client):
    o = w.opt(26000)
    w.hold(o, 65, price=100), w.price(o, 110)
    p = client.get("/api/positions").json()[0]
    assert p["qty"] == 65 and p["pnl"] == pytest.approx(650)
    client.post("/api/paper/reset")
    assert client.get("/api/positions").json() == [] == client.get("/api/orders").json()


# ------------------------------------------------------------------ the live desk
def test_the_lock(w, live, client, paper_client, monkeypatch):
    o = w.opt(26000)
    w.quote(o)
    monkeypatch.setattr(config, "ALLOW_LIVE_ORDERS", False)
    assert "locked" in send(client, o, code=403) and client.delete("/api/orders/1").status_code == 403 and exit_(client, o).status_code == 403
    r = together(client, [w.order(o, "BUY")])
    assert r.status_code == 400 and "locked" in r.json()["detail"] and not live.kite.sent()
    assert client.get("/api/status").json()["order_mode"] == "live-locked"
    send(paper_client, o)  # the paper desk isn't locked, and never reaches Kite
    assert paper_client.get("/api/status").json()["order_mode"] == "paper" and not live.kite.sent() and w.held() == {o.symbol: 65}


def test_a_live_order(w, live, client):
    o = w.opt(26000)
    w.quote(o)
    assert client.get("/api/status").json()["order_mode"] == "live"
    assert send(client, o, order_type="LIMIT", price=100)["order_id"] == "K1" and not w.sent
    tags = {send(client, o, order_type="LIMIT", price=100)["order_id"] and live.kite.sent()[-1]["tag"] for _ in range(5)}
    assert len(tags) == 5 and all(t.isalnum() and len(t) <= 20 for t in tags)
    live.access_token = None
    assert "log in" in send(client, o, code=401)


def test_a_live_order_that_times_out(w, live, client):
    o = w.opt(26000)
    w.quote(o)
    live.kite.fail["place_order"], live.kite.placed_anyway = kex.NetworkException("Gateway timed out"), True
    assert send(client, o)["order_id"] == "K1" and len(live.kite.sent()) == 1
    live.kite.placed_anyway = False
    assert "unknown" in send(client, o, code=502) and len(live.kite.sent()) == 2
    live.kite.fail["place_order"] = kex.OrderException("RMS: margin")
    assert "RMS: margin" in send(client, o, code=400)


def test_live_slices_keep_under_ten_a_second(w, live, client):
    o = w.opt(26000)
    w.quote(o)
    a = time.time()
    assert len(send(client, o, qty=65 * 27 * 12)["order_ids"]) == 12 and time.time() - a >= 1.1


def test_positions_that_cannot_be_read(w, live, client):
    live.kite.fail["positions"] = kex.NetworkException("down")
    o = w.opt(26000)
    assert exit_(client, o).status_code == 502 and send(client, o, "SELL", 5, code=502) and client.get("/api/positions").status_code == 502
    assert "Nothing sent" in together(client, [w.order(o, "BUY")]).json()["detail"] and not live.kite.sent()


# ------------------------------------------------------------------ margin
def test_margin(w, live, client, paper_client):
    o, asked = w.opt(26000), []
    body = {"orders": [w.order(o, "BUY")]}
    live.kite.basket_order_margins = lambda p, consider_positions: asked.append(consider_positions) or {"initial": {"total": 9}, "final": {"total": 5}, "orders": []}
    live.kite.margins = lambda: {"equity": {"net": 1000}, "commodity": {"net": 7}}
    r = client.post("/api/margin", json=body).json()
    assert (r["final"], r["available"], r["segment"], r["live"]) == (5, 1000, "equity", True)
    r = paper_client.post("/api/margin", json=body).json()
    assert r["available"] is None and not r["live"] and asked == ["true", "false"]
    both = {"orders": [w.order(o, "BUY"), w.order(w.fut("GOLD"), "BUY")]}
    assert client.post("/api/margin", json=both).json()["available"] is None  # two segments: no one number
    live.kite.margins = lambda: (_ for _ in ()).throw(RuntimeError("down"))
    assert client.post("/api/margin", json=body).json()["available"] is None
    assert client.post("/api/margin", json={"orders": []}).status_code == 400 and client.post("/api/margin", json={"orders": [w.order(w.nifty(), "BUY", 1)]}).status_code == 400
    live.kite.basket_order_margins = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("down"))
    assert client.post("/api/margin", json=body).status_code == 502
    live.access_token = None
    assert client.post("/api/margin", json=body).status_code == 401


def test_margin_without_kite(w, client):
    assert client.post("/api/margin", json={"orders": [w.order(w.opt(26000), "BUY")]}).status_code == 501


# ------------------------------------------------------------------ what the page reads
@pytest.mark.parametrize("url", ["/api/status", "/api/search?q=NIFTY", "/api/search?q=NIFTY&options=true&expiry=2026-12-29", "/api/spot", "/api/quotes?tokens=1,2,x,99999999", "/api/candles?token=1", "/api/candles?token=1&interval=1W",
                                 "/api/pair?a=TCS|EQ&b=INFY|EQ", "/api/pair?a=TCS|EQ&b=INFY|EQ&interval=1W", "/api/pair?a=TCS|EQ&b=TCS|EQ&interval=5m", "/api/underlyings", "/api/expiries", "/api/expiries?underlying=NOPE",
                                 "/api/contracts?name=nifty&expiry=2026-12-29", "/api/optionchain", "/api/optionchain?strikes=0", "/api/optionchain?underlying=CRUDEOIL", "/api/optionchain?expiry=2027-01-05&strikes=2",
                                 "/api/analytics/combo?legs=1:1,1:-2", "/api/analytics/oi", "/api/analytics/buildup", "/api/analytics/vol", "/api/fno", "/api/watchlists", "/api/baskets", "/api/strategies", "/api/strategies/pnl", "/api/orders", "/api/positions",
                                 "/api/holdings", "/api/scanner", "/api/scanner/universes", "/api/algos", "/api/expr/functions", "/api/atm?name=NIFTY&kind=CE&steps=-2", "/", "/js/app.js"])
def test_reads(w, client, url):
    r = client.get(url)
    assert r.status_code == 200, r.text
    assert ("no-cache" in r.headers.get("cache-control", "")) == (not url.startswith("/api/"))


@pytest.mark.parametrize("url,code", [("/api/search?q=NIFTY&expiry=x", 400), ("/api/search?q=NIFTY 2026-13-45", 200), ("/api/instrument/99999999", 404), ("/api/spot?underlying=NOPE", 404), ("/api/candles?token=1&interval=7m", 400),
                                      ("/api/candles?token=99999999", 404), ("/api/pair?a=NOPE|EQ&b=TCS|EQ", 404), ("/api/pair?a=TCS|EQ&b=INFY|EQ&interval=x", 400), ("/api/contracts?name=NOPE", 404), ("/api/contracts?name=NIFTY&expiry=x", 400),
                                      ("/api/optionchain?expiry=x", 400), ("/api/optionchain?expiry=2026-12-30", 404), ("/api/optionchain?underlying=NOPE", 404), ("/api/analytics/oi?expiry=x", 400), ("/api/analytics/buildup?segment=x", 400),
                                      ("/api/analytics/vol?smile=x", 400), ("/api/analytics/combo?legs=1:1&interval=1W", 400), ("/api/analytics/combo?legs=1", 400), ("/api/analytics/combo?legs=1:0", 400),
                                      ("/api/analytics/combo?legs=1:1,1:1,1:1,1:1,1:1,1:1,1:1", 400), ("/api/analytics/combo?legs=99999999:1", 404), ("/api/atm?name=NIFTY&kind=XX", 400), ("/api/atm?name=NOPE&kind=CE", 400), ("/api/scanner?universe=x", 400), ("/api/quotes?tokens=²", 200), ("/api/auth/kite/login", 404),
                                      ("/api/auth/kite/callback", 400), ("/api/auth/kite/callback?port=1", 400), ("/api/nope", 404)])
def test_reads_that_cannot_be(w, client, url, code):
    assert client.get(url, follow_redirects=False).status_code == code


@pytest.mark.parametrize("url", ["/api/search?q=x", "/api/spot", "/api/optionchain", "/api/scanner", "/api/fno", "/api/holdings", "/api/strategies/pnl"])
def test_before_the_feed_is_ready(w, client, url):
    w.feed.ready = False
    assert client.get(url).status_code == 503
    for ok in ("/api/status", "/api/watchlists", "/api/baskets", "/api/strategies", "/api/algos", "/api/orders"):
        assert client.get(ok).status_code == 200


def test_the_option_chain_adds_up(w, client):
    w.quote(w.nifty()), w.price(w.nifty(), 26010)
    d = client.get("/api/optionchain?strikes=5").json()
    assert d["atm"] == 26000 and len(d["rows"]) == 11 and d["lot_size"] == 65 and d["dte"] == pytest.approx(1.19, abs=0.01) and d["expiry_close"] == "15:30"
    r = next(x for x in d["rows"] if x["strike"] == 26000)
    assert 0.4 < r["ce"]["delta"] < 0.65 and -0.6 < r["pe"]["delta"] < -0.35 and r["ce"]["iv"] == pytest.approx(r["pe"]["iv"], abs=0.5) and d["pcr"] > 0
    m = client.get("/api/optionchain?underlying=CRUDEOIL").json()
    assert m["underlying_is_future"] and m["multiplier"] == 100 and m["carry"] == 0


def test_candles_from_a_broker_that_is_down(w, client, monkeypatch):
    monkeypatch.setattr(w.feed, "candles", lambda *a: (_ for _ in ()).throw(RuntimeError("Too many requests")))
    assert client.get("/api/candles?token=1").status_code == 502


def test_kite_logins_go_to_their_own_server(live, client, monkeypatch):
    monkeypatch.setattr(config, "account_ports", lambda: {8765, 8010})
    r = client.get("/api/auth/kite/callback?port=8010&request_token=abc", follow_redirects=False)
    assert r.status_code in (302, 307) and r.headers["location"] == "http://127.0.0.1:8010/api/auth/kite/callback?port=8010&request_token=abc"
    assert client.get("/api/auth/kite/callback?port=9999&request_token=abc", follow_redirects=False).status_code == 400
    assert client.get("/api/auth/kite/login", follow_redirects=False).headers["location"].startswith("https://kite.example")


# ------------------------------------------------------------------ lists, baskets, strategies
def test_watchlists(w, client):
    i = client.post("/api/watchlists", json={"name": "a"}).json()["id"]
    u = f"/api/watchlists/{i}"
    r = client.post(f"{u}/items", json={"token": w.opt(26000).token}).json()
    assert r["items"][0]["instrument"]["symbol"] == w.opt(26000).symbol
    assert client.delete(f"{u}/items", params={"key": r["items"][0]["key"]}).json()["items"] == [] and client.patch(u, json={"name": "b"}).json()["name"] == "b"
    assert client.delete(u).status_code == 200
    assert [client.delete(u).status_code, client.patch(u, json={"name": "b"}).status_code, client.post(f"{u}/items", json={"token": 1}).status_code, client.delete(f"{u}/items", params={"key": "x"}).status_code] == [404] * 4


def test_saved_baskets(w, client):
    a, b = w.opt(26000), w.opt(26200)
    w.quote(a, b)
    r = client.post("/api/baskets", json={"name": "s", "items": [w.order(a, "SELL"), w.order(b, "BUY")]}).json()
    u = f"/api/baskets/{r['id']}"
    assert client.post(f"{u}/execute").json()["outcome"] == "placed" and len(w.held()) == 2
    assert client.post(f"{u}/items", json={"items": [w.order(a, "SELL", 1)]}).status_code == 400
    assert client.put(u, json={"items": []}).json()["items"] == [] and client.post(f"{u}/execute").status_code == 400
    assert client.delete(u).status_code == 200 and [client.delete(u).status_code, client.put(u, json={}).status_code, client.post(f"{u}/execute").status_code, client.post(f"{u}/items", json={}).status_code] == [404] * 4


def test_a_basket_with_an_expired_contract(w, client):
    from backend import baskets
    b = baskets.create("old", [{**baskets.clean_item(w.order(w.opt(26000), "BUY"), w.opt(26000)), "key": "NIFTY|CE|2026-01-01|1"}])
    assert client.get("/api/baskets").json()[0]["items"][0]["instrument"] is None
    r = client.post(f"/api/baskets/{b['id']}/execute")
    assert r.status_code == 400 and "not listed any more" in r.json()["detail"] and not w.sent


def test_saved_strategies_and_their_pnl(w, client):
    o = w.opt(26000)
    w.quote(o), w.price(o, 110)
    leg = {"side": "SELL", "kind": "CE", "expiry": "2026-12-29", "strike": 26000, "lots": 2, "entry": 100}
    s = client.post("/api/strategies", json={"name": "s", "underlying": "NIFTY", "legs": [leg, {**leg, "exit": 90}, {**leg, "expiry": "2026-01-01"}, {**leg, "on": False}]}).json()
    assert s["legs"][0]["mark"] == 110 and s["legs"][0]["symbol"] == o.symbol and s["legs"][2]["token"] is None
    at = s["legs"][0]["marked"]
    assert abs(at - s["saved"]) <= 1 and "marked" not in s["legs"][1]
    w.price(o, 120)
    p = client.get("/api/strategies/pnl").json()[s["id"]]
    assert p["booked"] == 1300 and p["pnl"] == 1300 - 2600 and p["open"] == 1 and p["missing"] == 1
    u = f"/api/strategies/{s['id']}"
    assert client.put(u, json={"underlying": "NIFTY", "legs": s["legs"]}).json()["legs"][0]["mark"] == 110  # saved again: the first mark stays
    legs = [{**s["legs"][0], "marked": at - 5000}, {**s["legs"][0], "marked": None}]  # and its time; one new gets the time now
    assert [x["marked"] - at for x in client.put(u, json={"underlying": "NIFTY", "legs": legs}).json()["legs"]] == [-5000, pytest.approx(0, abs=5)]
    assert client.put(u, json={"underlying": "NIFTY", "legs": []}).status_code == 400 and client.delete(u).status_code == 200 and client.delete(u).status_code == 404


def test_a_strategy_of_numbers_that_are_not(w, client):
    body = '{"underlying": "NIFTY", "legs": [{"side": "BUY", "kind": "CE", "expiry": "2026-12-29", "strike": %s, "lots": 1, "entry": %s}]}'
    for strike, entry in (("NaN", "1"), ("Infinity", "1"), ("26000", "NaN"), ("true", "1"), ("26000", "true")):
        client.post("/api/strategies", content=body % (strike, entry), headers={"content-type": "application/json"})
        assert client.get("/api/strategies").status_code == 200, (strike, entry)


# ------------------------------------------------------------------ algos over HTTP
def test_algos(w, client):
    o = w.opt(26000)
    w.quote(o)
    a = client.post("/api/algos", json={"name": "x", "mode": "enter", "legs": [w.leg(o)], "rules": [w.NEVER], "entry_rules": []}).json()
    u = f"/api/algos/{a['id']}"
    assert client.post(f"{u}/start").status_code == 200
    w.settle(), w.step(2)
    assert w.held() == {o.symbol: 65} and client.get("/api/algos").json()[0]["state"] == "running"
    assert client.delete(u).status_code == 400 and client.post(f"{u}/exit").status_code == 200
    w.settle(), w.step(3)
    assert w.held() == {} and client.delete(u).status_code == 200
    assert [client.request(m, x, json={}).status_code for m, x in (("PUT", u), ("DELETE", u), ("POST", f"{u}/start"), ("POST", f"{u}/stop"), ("POST", f"{u}/exit"))] == [404] * 5


@pytest.mark.parametrize("body", [{}, {"mode": "x"}, {"mode": "enter", "legs": "x"}, {"mode": "enter", "legs": [1]}, {"mode": "enter", "legs": [{}], "rules": [{}]}, {"mode": "enter", "legs": [], "rules": 5}, {"mode": "enter", "rules": [{"when": "1=1", "then": "orders", "actions": 5}]}, {"mode": "enter", "rules": [{"when": "1=1", "then": "orders", "actions": [5]}]}, {"mode": "watch", "rules": [None]},
                                  {"mode": "enter", "legs": [{"token": "x", "side": "BUY", "lots": 1}], "rules": []}, {"mode": "watch", "legs": [{"token": None}], "rules": [{"when": 5, "then": "exit"}]}, {"mode": "enter", "name": 5, "legs": [{"atm": 5}]},
                                  {"mode": "enter", "legs": [{"atm": {}}], "rules": [{"when": "1=1", "then": "exit"}]}, {"mode": ["enter"]}])
def test_a_malformed_algo_is_refused_not_a_crash(w, client, body):
    r = client.post("/api/algos", json=body)
    assert r.status_code != 500 and (r.status_code == 400 or client.post(f"/api/algos/{r.json()['id']}/start").status_code == 400), (body, r.status_code, r.text[:300])
    assert client.get("/api/algos").status_code == 200


def test_trying_a_formula(w, client):
    w.quote(w.nifty())
    t = lambda e, **k: client.post("/api/expr/test", json={"expr": e, **k}).json()
    assert t("LTP(NIFTY)>1")["ok"] and t("LTP(NIFTY)>1")["value"] is True
    for bad in ("", "1+", "(" * 3000, "EXP(700)*EXP(700)", "LTP(", '"', "x" * 100_000):
        r = client.post("/api/expr/test", json={"expr": bad})
        assert r.status_code == 200, (bad[:20], r.text[:200])


# ------------------------------------------------------------------ the page's live feed
def test_the_websocket(w, client):
    n = w.nifty().token
    with client.websocket_connect("/ws") as ws:
        ws.send_json({"op": "subscribe", "tokens": [n, "x", 99999999]})
        m = ws.receive_json()
        assert m["type"] == "ticks" and [t["token"] for t in m["data"]] == [n] and n in next(iter(w.hub.clients)).tokens
        ws.send_json({"op": "unsubscribe", "tokens": [n]}), ws.send_json({"op": "subscribe", "tokens": [2]})
        ws.receive_json()
        assert next(iter(w.hub.clients)).tokens == {2, 99999999}
    from conftest import real_wait
    assert real_wait(lambda: not w.hub.clients)
