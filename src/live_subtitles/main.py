"""Live Subtitles: your speech as captions in OBS. `python -m live_subtitles`."""

import argparse
import ipaddress
import logging
import os
import socket
import sys
import threading
import time
import webbrowser
from pathlib import Path

log = logging.getLogger("live_subtitles")


def _is_loopback(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _port_open(host: str, port: int) -> bool:
    try:
        with socket.create_connection((host, port), timeout=0.5):
            return True
    except OSError:
        return False


def _open_when_ready(url: str, host: str, port: int, timeout_s: float = 30.0) -> None:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if _port_open(host, port):
            webbrowser.open(url)
            return
        time.sleep(0.25)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="live-subtitles", description=__doc__)
    parser.add_argument("--config", type=Path, default=Path("config.yaml"))
    parser.add_argument(
        "--no-audio", action="store_true", help="web pages only: no microphone, no Whisper"
    )
    parser.add_argument(
        "--open-browser",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="open the setup page on start (default: on)",
    )
    parser.add_argument(
        "--self-test", action="store_true", help="load the models, run them once, then exit"
    )
    parser.add_argument("--log-level", default="INFO", choices=["DEBUG", "INFO", "WARNING"])
    args = parser.parse_args(argv)

    os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
    os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")  # Windows without dev mode
    logging.basicConfig(
        level=args.log_level, format="%(asctime)s %(levelname)-7s %(name)s: %(message)s"
    )
    if args.log_level != "DEBUG":
        for noisy in ("httpx", "huggingface_hub"):
            logging.getLogger(noisy).setLevel(logging.WARNING)

    from live_subtitles.config import load_config

    config_path = args.config.resolve()
    config = load_config(config_path)

    if args.self_test:
        from live_subtitles.selftest import run_self_test

        return 0 if run_self_test(config) else 1

    import uvicorn

    from live_subtitles.obs import ObsCaptions
    from live_subtitles.pipeline import Pipeline
    from live_subtitles.server.app import create_app

    host, port = config.server.host, config.server.port
    if not _is_loopback(host):
        log.warning("The server is bound to %s, which other computers can reach.", host)
    browse_host = "127.0.0.1" if host in ("0.0.0.0", "::") else host  # noqa: S104 - comparison
    setup_url = f"http://{browse_host}:{port}/setup"
    if _port_open(browse_host, port):
        print(f"\n  Live Subtitles already seems to be running: {setup_url}\n")
        if args.open_browser:
            webbrowser.open(setup_url)
        return 0

    app = create_app(
        config,
        config_path=config_path,
        engine_factory=None if args.no_audio else Pipeline,
        obs_factory=ObsCaptions,
    )
    print(f"\n  Setup page:  {setup_url}")
    print(f"  OBS overlay: http://{browse_host}:{port}/overlay  (add it as a Browser Source)")
    print("  Close this window to quit.\n")
    if args.open_browser:
        threading.Thread(
            target=_open_when_ready, args=(setup_url, browse_host, port), daemon=True
        ).start()
    uvicorn.run(app, host=host, port=port, log_level="warning")
    return 0


if __name__ == "__main__":
    sys.exit(main())
