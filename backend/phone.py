"""Rings the phone through ntfy (https://ntfy.sh): a message to a topic, which the ntfy app on the phone is subscribed to.
Whoever knows the topic can read its messages, so the one suggested is random. Kept in phone.json."""
from __future__ import annotations

import logging
import re
import secrets
import threading
import time
from typing import Callable, Optional

import requests

from .config import DATA_DIR, NTFY_SERVER
from .files import read_json, write_json

log = logging.getLogger("phone")

FILE = DATA_DIR / "phone.json"
WAITS = (3, 10, 30)     # seconds before each further try
MAX_BYTES = 4000        # ntfy turns a longer message into an attachment
URGENT = 5              # the priority the ntfy app can keep ringing for

_lock = threading.Lock()
_sending: set[threading.Thread] = set()


class PhoneError(Exception):
    def __init__(self, msg: str, again: bool = False) -> None:
        super().__init__(msg)
        self.again = again  # worth another try


def clean_topic(text) -> str:
    """The topic of what was typed: a name, or its address (ntfy.sh/name). "" for none."""
    t = str(text or "").strip().rstrip("/")
    if re.match(r"https?://", t) or t.startswith("ntfy.sh/"):
        t = t.rsplit("/", 1)[-1]
    if t and not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", t):
        raise PhoneError("a topic is up to 64 letters, digits, - and _")
    return t


def topic() -> str:
    with _lock:
        return str((read_json(FILE, dict) or {}).get("topic") or "")


def settings() -> dict:
    return {"topic": topic(), "suggested": f"desk-{secrets.token_hex(6)}", "server": NTFY_SERVER}


def set_topic(text) -> dict:
    t = clean_topic(text)
    with _lock:
        write_json(FILE, {"topic": t})
    return settings()


def _cut(msg: str) -> str:
    raw = msg.encode("utf-8")
    return msg if len(raw) <= MAX_BYTES else raw[:MAX_BYTES].decode("utf-8", "ignore") + "…"


def send(to: str, title: str, msg: str) -> None:
    """One try. PhoneError if ntfy didn't take it."""
    if not to:
        raise PhoneError("no ntfy topic is set (Phone button)")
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


def ring(title: str, msg: str, failed: Optional[Callable[[str], None]] = None) -> None:
    """Sends in the background, trying again while ntfy can't be reached. failed(why): it never got there."""
    def work() -> None:
        try:
            for wait in (*WAITS, None):
                try:
                    return send(topic(), title, msg)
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
    """The server is stopping: let what is being sent go out."""
    until = time.monotonic() + seconds
    for t in list(_sending):
        t.join(max(0.0, until - time.monotonic()))
