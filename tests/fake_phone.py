"""The ntfy app as this server sees it: the requests its Android source makes, and what it reads."""
import http.client
import json
import threading


class FakePhone:
    def __init__(self, host: str, port: int, topics: str, since: str = "none") -> None:
        self.got: list[dict] = []      # messages
        self.events: list[str] = []    # every line's event
        self.over = False
        self._c = http.client.HTTPConnection(host, port, timeout=77)
        self._c.request("GET", f"/{topics}/json?since={since}", headers={"User-Agent": "ntfy/1.27.0 (play; Android 16; SDK 36)"})
        self._r = self._c.getresponse()
        self.status = self._r.status
        self._sock = self._c.sock
        self._t = threading.Thread(target=self._read, daemon=True)
        self._t.start()

    def _read(self) -> None:
        try:
            while line := self._r.readline():
                m = json.loads(line)
                self.events.append(m.get("event"))
                if m.get("event") == "message":
                    self.got.append(m)
        except (OSError, ValueError, AttributeError, http.client.HTTPException):
            pass
        self.over = True

    def leave(self) -> None:
        import socket
        try:
            self._sock.shutdown(socket.SHUT_RDWR)
        except (OSError, AttributeError):
            pass
        self._t.join(5)
        self._c.close()
