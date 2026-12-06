"""The local web server: setup page, OBS overlay, settings API and live updates."""

import asyncio
import logging
import threading
import time
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Protocol

from fastapi import Body, FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.types import Scope

from live_subtitles import __version__
from live_subtitles.captions import CaptionBoard
from live_subtitles.config import AppConfig, apply_patch, save_config
from live_subtitles.paths import web_dir
from live_subtitles.server.hub import Hub
from live_subtitles.server.security import install_security
from live_subtitles.whisper.catalog import SIZES_MB
from live_subtitles.whisper.languages import LANGUAGES

log = logging.getLogger(__name__)

EXPIRE_TICK_S = 0.25
NO_CACHE = {"Cache-Control": "no-cache"}  # revalidate, so an update never mixes old and new files


class Engine(Protocol):
    def start(self) -> None: ...
    def stop(self) -> None: ...
    def status(self) -> dict[str, Any]: ...
    def set_listening(self, on: bool) -> None: ...
    def settings_changed(self, changed: set[str]) -> None: ...


class Obs(Protocol):
    def start(self) -> None: ...
    def stop(self) -> None: ...
    def send(self, text: str) -> None: ...
    def reconnect(self) -> None: ...
    def status(self) -> dict[str, Any]: ...


EngineFactory = Callable[[AppConfig, Callable[[dict[str, Any]], None], Callable], Engine]
ObsFactory = Callable[[Any, Callable[[dict[str, Any]], None]], Obs]


class NoCacheStatic(StaticFiles):
    async def get_response(self, path: str, scope: Scope) -> Any:
        response = await super().get_response(path, scope)
        response.headers.update(NO_CACHE)
        return response


class Captions:
    """The caption board behind a lock: written by the Whisper thread, expired by the
    server's event loop."""

    def __init__(self, config: AppConfig, hub: Hub, obs: Obs | None) -> None:
        self._board = CaptionBoard(config.captions)
        self._lock = threading.Lock()
        self._hub = hub
        self._obs = obs
        self.publish()

    def text(self, index: int, text: str, final: bool) -> None:
        with self._lock:
            changed = self._board.update(index, text, final, time.monotonic())
        if changed:
            self.publish()
        if final and text.strip() and self._obs is not None:
            self._obs.send(text)

    def expire(self) -> None:
        with self._lock:
            changed = self._board.expire(time.monotonic())
        if changed:
            self.publish()

    def clear(self) -> None:
        with self._lock:
            changed = self._board.clear()
        if changed:
            self.publish()

    def publish(self) -> None:
        with self._lock:
            lines = self._board.snapshot()
        self._hub.publish({"type": "captions", "lines": lines})


def public_settings(config: AppConfig) -> dict[str, Any]:
    data = config.model_dump(mode="json", exclude={"server"})
    data["obs"]["has_password"] = bool(data["obs"].pop("password"))  # never sent back
    return data


def create_app(
    config: AppConfig,
    config_path: Path | None = None,
    engine_factory: EngineFactory | None = None,
    obs_factory: ObsFactory | None = None,
) -> FastAPI:
    hub = Hub()
    obs = obs_factory(config.obs, hub.publish) if obs_factory else None
    captions = Captions(config, hub, obs)
    engine = engine_factory(config, hub.publish, captions.text) if engine_factory else None
    save_lock = threading.Lock()

    def publish_style() -> None:
        hub.publish(
            {
                "type": "style",
                "style": config.style.model_dump(mode="json"),
                "new_line_per_sentence": config.captions.new_line_per_sentence,
            }
        )

    async def expire_loop() -> None:
        while True:
            await asyncio.sleep(EXPIRE_TICK_S)
            captions.expire()

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        hub.bind_loop(asyncio.get_running_loop())
        publish_style()
        if obs is not None:
            obs.start()
            hub.publish(obs.status())
        if engine is not None:
            engine.start()
        else:
            hub.publish({"type": "status", "listening": False, "model_state": "off",
                         "model_message": "Started with --no-audio"})  # fmt: skip
        ticker = asyncio.create_task(expire_loop())
        try:
            yield
        finally:
            ticker.cancel()
            if engine is not None:
                await asyncio.to_thread(engine.stop)
            if obs is not None:
                await asyncio.to_thread(obs.stop)

    app = FastAPI(title="Live Subtitles", lifespan=lifespan, docs_url=None, redoc_url=None)
    install_security(app, config.server)
    web = web_dir()
    app.mount("/static", NoCacheStatic(directory=web), name="static")

    @app.get("/", include_in_schema=False)
    def root() -> RedirectResponse:
        return RedirectResponse("/setup")

    @app.get("/setup", include_in_schema=False)
    def setup_page() -> FileResponse:
        return FileResponse(web / "setup" / "index.html", headers=NO_CACHE)

    @app.get("/overlay", include_in_schema=False)
    def overlay_page() -> FileResponse:
        return FileResponse(web / "overlay" / "index.html", headers=NO_CACHE)

    @app.get("/api/about")
    def about() -> dict[str, Any]:
        """Lets other apps on this PC (Emotion Overlay) check that it's us and running."""
        return {"app": "live-subtitles", "version": __version__, "overlay": "/overlay"}

    @app.get("/api/settings")
    def get_settings() -> dict[str, Any]:
        return {
            "settings": public_settings(config),
            "languages": LANGUAGES,
            "sizes_mb": SIZES_MB,
            "overlay_url": f"http://127.0.0.1:{config.server.port}/overlay",
        }

    @app.put("/api/settings")
    def put_settings(patch: dict[str, Any] = Body(...)) -> dict[str, Any]:  # noqa: B008
        with save_lock:
            try:
                changed = apply_patch(config, patch)
            except ValueError as exc:
                raise HTTPException(
                    400, str(exc).splitlines()[-1] if str(exc) else "invalid"
                ) from exc
            if changed and config_path is not None:
                save_config(config, config_path)
        if changed:
            log.info("Settings changed: %s", ", ".join(sorted(changed)))
        if any(c.startswith(("style.", "captions.new_line")) for c in changed):
            publish_style()
        if any(c.startswith("captions.") for c in changed):
            captions.publish()
        if obs is not None and any(c.startswith("obs.") for c in changed - {"obs.stream_captions"}):
            obs.reconnect()
        if engine is not None and changed:
            engine.settings_changed(changed)
        return {"settings": public_settings(config), "changed": sorted(changed)}

    @app.get("/api/devices")
    def devices() -> dict[str, Any]:
        from live_subtitles.audio.capture import list_input_devices

        try:
            found = list_input_devices()
        except Exception as exc:  # PortAudio missing or broken
            raise HTTPException(503, f"Couldn't list microphones: {exc}") from exc
        return {"devices": [d.__dict__ for d in found]}

    @app.post("/api/listening")
    def listening(on: bool = Body(..., embed=True)) -> dict[str, Any]:
        if engine is None:
            raise HTTPException(409, "Started with --no-audio")
        engine.set_listening(on)
        if not on:
            captions.clear()
        return engine.status()

    @app.post("/api/captions/clear")
    def clear_captions() -> dict[str, bool]:
        captions.clear()
        return {"ok": True}

    test_index = iter(range(10**9, 2 * 10**9))  # far above real sentence numbers

    @app.post("/api/captions/test")
    def test_caption(text: str = Body(..., embed=True, max_length=300)) -> dict[str, bool]:
        """Show a caption without speaking: to try the style, or OBS stream captions."""
        captions.text(next(test_index), text, True)
        return {"ok": True}

    @app.websocket("/ws")
    async def websocket(ws: WebSocket) -> None:
        await ws.accept()
        setup = ws.query_params.get("setup") == "1"
        queue, snapshot = hub.subscribe(include_debug=setup)
        receiver: asyncio.Future[str] | None = None
        try:
            for message in snapshot:
                await ws.send_json(message)
            receiver = asyncio.ensure_future(ws.receive_text())  # notices a closed socket
            while True:
                getter = asyncio.ensure_future(queue.get())
                done, _ = await asyncio.wait(
                    {getter, receiver}, return_when=asyncio.FIRST_COMPLETED
                )
                if receiver in done:
                    getter.cancel()
                    receiver.result()  # raises WebSocketDisconnect
                    receiver = asyncio.ensure_future(ws.receive_text())
                    continue
                await ws.send_json(getter.result())
        except (WebSocketDisconnect, RuntimeError):
            pass
        finally:
            hub.unsubscribe(queue)
            if receiver is not None:
                receiver.cancel()

    return app
