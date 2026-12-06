"""Closed captions on the stream, through OBS's WebSocket server (v5 protocol).

OBS puts text it gets with SendStreamCaption into the video as CEA-608 captions, the
kind Twitch and YouTube let viewers turn on and off. OBS shows each caption until the
next one (it queues them) and keeps only about 4 rows of 32 characters, so sentences
are sent in pieces of up to two rows, one after another with time to read each. If
the speaker gets ahead, older pieces still waiting are dropped: live captions should
be current rather than complete. Captions only reach viewers while OBS is streaming.

The client runs on its own thread and event loop, reconnects by itself and never
blocks the caller: `send()` only queues the text.

Protocol: https://github.com/obsproject/obs-websocket/blob/master/docs/generated/protocol.md
"""

import asyncio
import base64
import contextlib
import hashlib
import itertools
import json
import logging
import threading
from collections import deque
from collections.abc import Callable
from typing import Any

from live_subtitles.config import ObsConfig

log = logging.getLogger(__name__)

RETRY_S = 5.0
REQUEST_TIMEOUT_S = 5.0
RPC_VERSION = 1
ROW = 32  # characters per CEA-608 caption row
PIECE = 2 * ROW
MAX_WAITING = 2  # pieces allowed to wait before older ones are dropped
CHARS_PER_S = 17  # comfortable reading speed
MIN_SHOW_S, MAX_SHOW_S = 1.2, 4.0


class ObsError(Exception):
    pass


def auth_response(password: str, salt: str, challenge: str) -> str:
    """The `authentication` string obs-websocket expects in Identify."""
    secret = base64.b64encode(hashlib.sha256((password + salt).encode()).digest()).decode()
    return base64.b64encode(hashlib.sha256((secret + challenge).encode()).digest()).decode()


def split_caption(text: str, limit: int = PIECE) -> list[str]:
    """`text` in pieces of at most `limit` characters, split between words (a word
    longer than that is split too)."""
    pieces: list[str] = []
    current = ""
    for word in text.split():
        while len(word) > limit:
            if current:
                pieces.append(current)
                current = ""
            pieces.append(word[:limit])
            word = word[limit:]
        if not word:
            continue
        if current and len(current) + 1 + len(word) > limit:
            pieces.append(current)
            current = word
        else:
            current = f"{current} {word}" if current else word
    if current:
        pieces.append(current)
    return pieces


def show_time(piece: str) -> float:
    return min(max(len(piece) / CHARS_PER_S, MIN_SHOW_S), MAX_SHOW_S)


class ObsCaptions:
    def __init__(self, config: ObsConfig, publish: Callable[[dict[str, Any]], None]) -> None:
        self._config = config  # shared reference: edits apply on reconnect
        self._publish = publish
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._wake: asyncio.Event | None = None
        self._ws: Any = None
        self._pending: dict[str, asyncio.Future[dict[str, Any]]] = {}
        self._ids = itertools.count()
        self._waiting: deque[str] = deque()  # pieces not sent yet (OBS thread only)
        self._generation = 0  # bumped by reconnect(): drops the current connection
        self.state = "off"  # off | connecting | connected | error
        self.message = "Not connected"
        self.sent = 0

    # --- control (any thread) --------------------------------------------------

    def start(self) -> None:
        ready = threading.Event()

        def run() -> None:
            self._loop = asyncio.new_event_loop()
            self._wake = asyncio.Event()
            ready.set()
            with contextlib.suppress(asyncio.CancelledError):  # stop()
                self._loop.run_until_complete(self._main())

        self._thread = threading.Thread(target=run, name="obs", daemon=True)
        self._thread.start()
        ready.wait(5)

    def stop(self) -> None:
        loop = self._loop
        if loop is None:
            return
        loop.call_soon_threadsafe(self._shutdown)
        if self._thread:
            self._thread.join(timeout=3)

    def send(self, text: str) -> None:
        """Caption a finished sentence (ignored unless connected with stream captions on)."""
        loop = self._loop
        if loop is None or not text.strip():
            return
        if self.state != "connected" or not self._config.stream_captions:
            return
        loop.call_soon_threadsafe(self._queue, text)

    def reconnect(self) -> None:
        """Connection settings changed: drop the connection and start over."""
        self._generation += 1
        self._poke()

    def status(self) -> dict[str, Any]:
        return {"type": "obs", "state": self.state, "message": self.message, "sent": self.sent}

    # --- OBS thread --------------------------------------------------------------

    def _queue(self, text: str) -> None:
        self._waiting.extend(split_caption(text))
        while len(self._waiting) > MAX_WAITING:
            self._waiting.popleft()
        self._poke_now()

    def _poke(self) -> None:
        loop, wake = self._loop, self._wake
        if loop is not None and wake is not None:
            loop.call_soon_threadsafe(wake.set)

    def _poke_now(self) -> None:
        if self._wake is not None:
            self._wake.set()

    def _shutdown(self) -> None:
        for task in asyncio.all_tasks(self._loop):
            task.cancel()

    def _set_state(self, state: str, message: str) -> None:
        if (state, message) != (self.state, self.message):
            self.state, self.message = state, message
            log.info("OBS: %s", message)
            self._publish(self.status())

    async def _main(self) -> None:
        while True:
            cfg = self._config
            if not cfg.enabled:
                self._set_state("off", "Not connected")
                self._waiting.clear()
                await self._wait_for_wake(None)
                continue
            generation = self._generation
            try:
                await self._session(generation)
            except asyncio.CancelledError:
                raise
            except ObsError as exc:
                self._set_state("error", f"Couldn't connect to OBS: {exc}")
            except Exception as exc:  # refused, reset, not OBS, ...
                self._set_state(
                    "error", f"Couldn't connect to OBS at {cfg.host}:{cfg.port} ({exc})"
                )
            if self._generation == generation:  # not a deliberate reconnect: wait first
                await self._wait_for_wake(RETRY_S)

    async def _wait_for_wake(self, timeout: float | None) -> None:
        assert self._wake is not None  # noqa: S101 - set before the loop starts
        self._wake.clear()
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(self._wake.wait(), timeout)

    async def _session(self, generation: int) -> None:
        from websockets.asyncio.client import connect

        cfg = self._config
        where = f"{cfg.host}:{cfg.port}"
        self._set_state("connecting", f"Connecting to OBS at {where}...")
        async with connect(f"ws://{where}", open_timeout=REQUEST_TIMEOUT_S, max_size=2**22) as ws:
            await self._identify(ws, cfg.password)
            self._ws = ws
            reader = asyncio.ensure_future(self._read(ws))
            self._set_state("connected", f"Connected to OBS at {where}")
            self._waiting.clear()
            try:
                while self._generation == generation and self._config.enabled:
                    if reader.done():
                        reader.result()  # raises why the connection ended
                        raise ObsError("OBS closed the connection")
                    if self._waiting:
                        piece = self._waiting.popleft()
                        await self._caption(piece, where)
                        await asyncio.sleep(show_time(piece))
                    else:
                        await self._wait_for_wake(1.0)
            finally:
                self._ws = None
                reader.cancel()
                for future in self._pending.values():
                    future.cancel()
                self._pending.clear()

    async def _caption(self, piece: str, where: str) -> None:
        try:
            await self._request("SendStreamCaption", {"captionText": piece})
            self.sent += 1
            self._set_state("connected", f"Connected to OBS at {where}, sending captions")
        except ObsError as exc:
            # Most often: OBS isn't streaming right now (captions only go to the stream).
            self._waiting.clear()
            self._set_state("connected", f"Connected to OBS at {where}, but OBS said: {exc}")

    async def _identify(self, ws: Any, password: str) -> None:
        hello = json.loads(await asyncio.wait_for(ws.recv(), REQUEST_TIMEOUT_S))
        if hello.get("op") != 0:
            raise ObsError("that isn't an OBS WebSocket server")
        identify: dict[str, Any] = {"rpcVersion": RPC_VERSION, "eventSubscriptions": 0}
        auth = hello.get("d", {}).get("authentication")
        if auth:
            if not password:
                raise ObsError("OBS asks for a password; enter it here")
            identify["authentication"] = auth_response(password, auth["salt"], auth["challenge"])
        await ws.send(json.dumps({"op": 1, "d": identify}))
        try:
            reply = json.loads(await asyncio.wait_for(ws.recv(), REQUEST_TIMEOUT_S))
        except Exception as exc:  # OBS closes the socket on a wrong password
            raise ObsError("OBS refused the connection; check the password") from exc
        if reply.get("op") != 2:
            raise ObsError("OBS refused the connection; check the password")

    async def _read(self, ws: Any) -> None:
        async for raw in ws:
            message = json.loads(raw)
            if message.get("op") != 7:  # only request responses matter here
                continue
            data = message.get("d", {})
            future = self._pending.pop(str(data.get("requestId")), None)
            if future is not None and not future.done():
                future.set_result(data)

    async def _request(self, request_type: str, data: dict[str, Any] | None) -> dict[str, Any]:
        ws = self._ws
        if ws is None:
            raise ObsError("not connected to OBS")
        request_id = str(next(self._ids))
        future: asyncio.Future[dict[str, Any]] = asyncio.get_running_loop().create_future()
        self._pending[request_id] = future
        payload: dict[str, Any] = {"requestType": request_type, "requestId": request_id}
        if data:
            payload["requestData"] = data
        await ws.send(json.dumps({"op": 6, "d": payload}))
        try:
            reply = await asyncio.wait_for(future, REQUEST_TIMEOUT_S)
        except TimeoutError as exc:
            raise ObsError(f"OBS didn't answer {request_type}") from exc
        finally:
            self._pending.pop(request_id, None)
        status = reply.get("requestStatus", {})
        if not status.get("result"):
            raise ObsError(status.get("comment") or f"{request_type} failed ({status.get('code')})")
        return reply.get("responseData") or {}
