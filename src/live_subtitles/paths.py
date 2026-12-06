"""Where bundled files live."""

from pathlib import Path

PACKAGE = Path(__file__).resolve().parent


def asset(name: str) -> Path:
    return PACKAGE / "assets" / name


def web_dir() -> Path:
    return PACKAGE.parents[1] / "web"
