"""Rings the phone, through the ntfy app on it. The app gets the messages of a topic from this computer over the Wi-Fi
(phone_server.py), or, if NTFY_SERVER is set, from that ntfy server. Whoever knows the topic can read its messages, so it is
random. Kept in phone.json."""
from __future__ import annotations

import ipaddress
import logging
import secrets
import socket
import threading
import time
from typing import Callable, Optional
from urllib.parse import urlsplit

import requests

from .config import DATA_DIR, NTFY_SERVER, PHONE_HOST, PHONE_PORT
from .files import read_json, write_json
from .phone_server import PhoneServer

log = logging.getLogger("phone")

FILE = DATA_DIR / "phone.json"
WAITS = (3, 10, 30)     # NTFY_SERVER: seconds before each further try
GRACE = 15              # seconds the phone may take to connect again before it counts as away
MAX_BYTES = 4000        # ntfy turns a longer message into an attachment
URGENT = 5              # the priority the ntfy app can keep ringing for
LETTERS = "abcdefghjkmnpqrstuvwxyz23456789"  # none that look alike: it may have to be typed

_lock = threading.RLock()
_sending: set[threading.Thread] = set()
_server: Optional[PhoneServer] = None
on_change: Callable[[dict], None] = lambda state: None  # the phone connected or left, or it was turned on or off


class PhoneError(Exception):
    def __init__(self, msg: str, again: bool = False) -> None:
        super().__init__(msg)
        self.again = again  # worth another try


# -- the topic ------------------------------------------------------------
def _saved() -> dict:
    """phone.json, unless it was for another server: a topic used on a public one isn't used here."""
    d = read_json(FILE, dict) or {}
    return d if d.get("topic") and d.get("server") == NTFY_SERVER else {}


def topic() -> str:
    with _lock:
        return str(_saved().get("topic") or "")


def address() -> str:
    """This computer's on the network."""
    if PHONE_HOST:
        return PHONE_HOST
    found = []
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("192.0.2.1", 9))  # sends nothing: which address a packet would leave from
            found.append(s.getsockname()[0])
    except OSError:
        pass
    try:
        found += [x[4][0] for x in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)]
    except OSError:
        pass
    ok = [a for a in found if (ip := ipaddress.ip_address(a)).is_private and not ip.is_loopback and not ip.is_link_local]
    return ok[0] if ok else ""


def _state() -> dict:
    """connected: None if NTFY_SERVER rings it, which doesn't say."""
    return {"on": bool(topic()), "connected": None if NTFY_SERVER else bool(_server and _server.connected)}


def settings() -> dict:
    with _lock:
        saved, state = _saved(), _state()
        host = address()
        base = NTFY_SERVER or (f"http://{host}:{PHONE_PORT}" if host else "")
        out = {**state, "own": not NTFY_SERVER, "server": base, "topic": topic(), "link": "", "problem": "", "seen": bool(saved.get("seen"))}
        if not out["on"]:
            return out
        if base:
            u = urlsplit(base)
            out["link"] = f"ntfy://{u.netloc}/{out['topic']}?{'secure=false&' if u.scheme == 'http' else ''}display=Gamma+Desk"
        if not NTFY_SERVER:
            last = str(saved.get("seen") or "")
            if not _server:
                out["problem"] = f"Port {PHONE_PORT} is in use by another program. Set PHONE_PORT in .env."
            elif not host:
                out["problem"] = "This computer isn't on a network."
            elif not state["connected"] and last and last != f"{host}:{PHONE_PORT}":
                out["problem"] = "This computer's address has changed. Scan the code again."
            elif not state["connected"] and time.time() - _server.refused < 300:
                out["problem"] = "A phone tried to connect with another code. Scan this one."
        return out


def turn(on: bool, new: bool = False) -> dict:
    """On (new: with another topic, so that the phones that had the last one get nothing more), or off."""
    with _lock:
        if not on:
            stop()
            FILE.unlink(missing_ok=True)
        elif new or not topic():
            stop()
            name = "-".join("".join(secrets.choice(LETTERS) for _ in range(4)) for _ in range(4))
            write_json(FILE, {"topic": name, "server": NTFY_SERVER})
        start()
    on_change(_state())
    return settings()


# -- this computer's server -------------------------------------------------
def start() -> None:
    """If the phone is turned on. Never raises: the page says what is wrong."""
    global _server
    with _lock:
        if NTFY_SERVER or _server or not topic():
            return
        try:
            _server = PhoneServer(PHONE_HOST or "0.0.0.0", PHONE_PORT, topic(), _changed)
        except OSError as e:
            log.warning("the phone can't connect: port %s is busy (%s). Set PHONE_PORT in .env", PHONE_PORT, e.strerror)


def stop() -> None:
    global _server
    with _lock:
        s, _server = _server, None
    if s:
        s.stop()


def _changed(connected: bool, at: str) -> None:
    """On the server's own thread, which must not wait for the lock (stop() waits for that thread)."""
    def work() -> None:
        with _lock:
            d = _saved()
            if connected and d and d.get("seen") != at:
                write_json(FILE, {**d, "seen": at})
            state = _state()
        on_change(state)
    log.info("phone %s", "connected" if connected else "disconnected")
    threading.Thread(target=work, daemon=True, name="phone-state").start()


# -- ringing ----------------------------------------------------------------
def _cut(msg: str) -> str:
    raw = msg.encode("utf-8")
    return msg if len(raw) <= MAX_BYTES else raw[:MAX_BYTES].decode("utf-8", "ignore") + "…"


def _send(title: str, msg: str) -> None:
    """To this computer's own server: PhoneError if no phone has taken it in GRACE seconds (it stays there for one)."""
    s = _server
    if not s:
        raise PhoneError(f"port {PHONE_PORT} is in use by another program" if topic() else "it isn't set up (Phone button)")
    m = s.publish(title, _cut(msg), URGENT)
    until = time.time() + GRACE
    while not s.taken(m):
        if time.time() >= until:
            raise PhoneError("it isn't connected. It rings if it connects within 12 hours")
        time.sleep(0.1)


def _post(title: str, msg: str) -> None:
    """To NTFY_SERVER, one try."""
    to = topic()
    if not to:
        raise PhoneError("it isn't set up (Phone button)")
    try:
        r = requests.post(NTFY_SERVER, json={"topic": to, "title": title, "message": _cut(msg), "priority": URGENT, "tags": ["bell"]}, timeout=10)
    except requests.RequestException as e:
        log.warning("ntfy: %s", type(e).__name__)
        raise PhoneError(f"{NTFY_SERVER} can't be reached", again=True)
    try:
        body = r.json()
    except ValueError:
        body = None
    body = body if isinstance(body, dict) else {}
    if r.status_code != 200:
        raise PhoneError(f"ntfy refused it: {body.get('error') or f'HTTP {r.status_code}'}", again=r.status_code == 429 or r.status_code >= 500)
    if not body.get("id"):  # a Wi-Fi login page also answers 200
        raise PhoneError(f"{NTFY_SERVER} gave an answer that isn't ntfy's", again=True)


def test() -> None:
    if not NTFY_SERVER and _server and not _server.connected:
        raise PhoneError("your phone isn't connected")
    (_post if NTFY_SERVER else _send)("Gamma Desk", "Test: your phone is set up")


def ring(title: str, msg: str, failed: Optional[Callable[[str], None]] = None) -> None:
    """Sends in the background. failed(why): the phone hasn't got it."""
    def work() -> None:
        try:
            for wait in (*(WAITS if NTFY_SERVER else ()), None):
                try:
                    return (_post if NTFY_SERVER else _send)(title, msg)
                except PhoneError as e:
                    if e.again and wait is not None:
                        time.sleep(wait)
                        continue
                    why = str(e)
                except Exception as e:
                    log.exception("phone")
                    why = str(e)
                log.warning("phone not rung: %s", why)
                if failed:
                    failed(why)
                return
        finally:
            _sending.discard(threading.current_thread())
    t = threading.Thread(target=work, daemon=True, name="phone")
    _sending.add(t)
    t.start()


def close(seconds: float = 10.0) -> None:
    """The app is stopping: let what is being sent go out."""
    until = time.monotonic() + seconds
    for t in list(_sending):
        t.join(max(0.0, until - time.monotonic()))
    stop()
