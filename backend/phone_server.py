"""This computer as the phone's ntfy server, so that nothing goes through the internet: the ntfy app keeps a connection to
it over the Wi-Fi and gets each message on it.

It is an app of its own on PHONE_PORT, the only port open to the network, and all it does is hand messages to whoever knows
the topic: nothing of the trading app is reachable there, and nothing can be sent to it. Plain HTTP, as far as the Wi-Fi.

What the ntfy app asks for (https://docs.ntfy.sh/subscribe/api): GET /<topics>/json, one JSON object a line, for as long as
it is connected; the same as a websocket on /ws; ?poll=1 for only what is kept; since=<the last id it got>."""
from __future__ import annotations

import asyncio
import json
import logging
import os
import secrets
import socket
import threading
import time
from typing import AsyncIterator, Callable, Optional

import uvicorn
from starlette.applications import Starlette
from starlette.requests import HTTPConnection, Request
from starlette.responses import JSONResponse, Response, StreamingResponse
from starlette.routing import Route, WebSocketRoute
from starlette.websockets import WebSocket, WebSocketDisconnect

log = logging.getLogger("phone")

KEEPALIVE = 45          # seconds; the app takes a connection silent for 77 for dead
KEEP = 12 * 3600        # seconds a message waits for a phone that is away


def _id() -> str:
    return secrets.token_hex(6)


class PhoneServer:
    def __init__(self, host: str, port: int, topic: str, changed: Callable[[bool, str], None]) -> None:
        """changed(connected, address): the first phone connected (to this address), or the last one left."""
        self.topic, self._changed = topic, changed
        self._lock = threading.Lock()
        self._kept: list[dict] = []        # oldest first
        self._taken: set[str] = set()      # ids written to a phone's connection
        self._queues: set[asyncio.Queue] = set()
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._over = False
        self.refused = 0.0                 # when a phone last asked with another topic
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            if os.name != "nt":  # there it would let two programs share the port
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind((host, port))
        except OSError:
            sock.close()
            raise
        app = Starlette(routes=[Route("/{topics}/json", self._json), Route("/{topics}/auth", self._auth), WebSocketRoute("/{topics}/ws", self._ws)])
        # no access log: it would have the topic in it
        self._server = uvicorn.Server(uvicorn.Config(app, log_level="warning", access_log=False, lifespan="off", server_header=False,
                                                     timeout_graceful_shutdown=1))
        self._thread = threading.Thread(target=self._run, args=(sock,), daemon=True, name="phone-server")
        self._thread.start()

    def _run(self, sock: socket.socket) -> None:
        async def serve() -> None:
            self._loop = asyncio.get_running_loop()
            await self._server.serve(sockets=[sock])
        try:
            asyncio.run(serve())
        except Exception:
            log.exception("the phone's server stopped")
        finally:
            sock.close()

    def stop(self) -> None:
        self._server.should_exit = True
        with self._lock:
            self._over = True
            for q in self._queues:
                self._put(q, None)
        self._thread.join(5)

    # -- called from any thread -----------------------------------------
    @property
    def connected(self) -> bool:
        return bool(self._queues)

    def publish(self, title: str, message: str, priority: int) -> str:
        m = {"id": _id(), "time": int(time.time()), "event": "message", "topic": self.topic, "title": title, "message": message,
             "priority": priority, "tags": ["bell"]}
        with self._lock:
            self._kept = [x for x in self._kept if x["time"] > m["time"] - KEEP] + [m]
            for q in self._queues:
                self._put(q, m)
        return m["id"]

    def taken(self, message_id: str) -> bool:
        return message_id in self._taken

    def _put(self, q: asyncio.Queue, m: Optional[dict]) -> None:
        try:
            self._loop.call_soon_threadsafe(q.put_nowait, m)
        except RuntimeError:  # its loop is over
            pass

    # -- the server ------------------------------------------------------
    def _refusal(self, c: HTTPConnection) -> Optional[int]:
        """The app asks for all its topics on a server at once: a,b,c."""
        names = c.path_params["topics"].split(",")[:20]
        if not any([secrets.compare_digest(n.encode(), self.topic.encode()) for n in names]):
            self.refused = time.time()
            return 403
        return 503 if self._over else None  # stopping: a phone just let go is back at once

    def _missed(self, since: str) -> list[dict]:
        """Kept messages after that one. Every one if it isn't kept: it is older, or the phone never got any."""
        ids = [m["id"] for m in self._kept]
        old = time.time() - KEEP
        return [m for m in self._kept[ids.index(since) + 1 if since in ids else 0:] if m["time"] > old]

    async def _messages(self, since: str, address: str) -> AsyncIterator[dict]:
        """What one connection is sent, until it ends."""
        q: asyncio.Queue = asyncio.Queue()
        with self._lock:
            missed, first = self._missed(since), not self._queues
            self._queues.add(q)
        if first:
            self._changed(True, address)
        try:
            yield self._event("open")
            for m in missed:
                yield m
                self._taken.add(m["id"])
            while True:
                try:
                    m = await asyncio.wait_for(q.get(), KEEPALIVE)
                except asyncio.TimeoutError:
                    yield self._event("keepalive")
                    continue
                if m is None:
                    return
                yield m
                self._taken.add(m["id"])
        finally:
            with self._lock:
                self._queues.discard(q)
                last = not self._queues
            if last:
                self._changed(False, address)

    def _event(self, kind: str) -> dict:
        return {"id": _id(), "time": int(time.time()), "event": kind, "topic": self.topic}

    async def _json(self, r: Request) -> Response:
        if no := self._refusal(r):
            return JSONResponse({"http": no, "error": "forbidden" if no == 403 else "stopping"}, no)
        since = r.query_params.get("since", "")
        if r.query_params.get("poll"):
            with self._lock:
                missed = self._missed(since)
            self._taken.update(m["id"] for m in missed)
            return Response("".join(json.dumps(m) + "\n" for m in missed), media_type="application/x-ndjson")

        async def lines() -> AsyncIterator[str]:
            stream = self._messages(since, r.headers.get("host", ""))
            try:
                async for m in stream:
                    yield json.dumps(m) + "\n"
            finally:
                await stream.aclose()
        return StreamingResponse(lines(), media_type="application/x-ndjson")

    async def _auth(self, r: Request) -> Response:
        no = self._refusal(r)
        return JSONResponse({"http": no, "error": "forbidden"}, no) if no else JSONResponse({"success": True})

    async def _ws(self, ws: WebSocket) -> None:
        if self._refusal(ws):
            await ws.close()  # before it is accepted: 403
            return
        await ws.accept()
        stream = self._messages(ws.query_params.get("since", ""), ws.headers.get("host", ""))

        async def send() -> None:
            async for m in stream:
                await ws.send_text(json.dumps(m))
            await ws.close()

        async def gone() -> None:
            while True:
                await ws.receive_text()
        tasks = [asyncio.create_task(send()), asyncio.create_task(gone())]
        try:
            await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for t in tasks:
                t.cancel()
            for r in await asyncio.gather(*tasks, return_exceptions=True):
                if isinstance(r, Exception) and not isinstance(r, (WebSocketDisconnect, RuntimeError)):
                    log.warning("phone: %r", r)
            await stream.aclose()
