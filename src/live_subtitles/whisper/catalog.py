"""Which Whisper files to use, and getting them from Hugging Face once.

Models are the ONNX exports in onnx-community/whisper-*, pinned to a commit so a later
change upstream can't change (or break) what the app runs. Downloads go to the
standard Hugging Face cache (~/.cache/huggingface); later starts make no network calls.
"""

import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from live_subtitles.whisper.model import Tuning

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class ModelFiles:
    repo: str
    revision: str
    encoder: str
    decoder: str
    size_mb: int  # download size, for the progress bar
    decoder_tuning: Tuning

    @property
    def patterns(self) -> list[str]:
        return ["config.json", "generation_config.json", "tokenizer.json",
                f"onnx/{self.encoder}", f"onnx/{self.decoder}"]  # fmt: skip


# Measured on a 16-thread desktop CPU with 4 threads (README, "Accuracy and speed"):
# - tiny and base in full precision: their int8 versions were slower here and made more
#   mistakes. ONNX Runtime's constant folding copies the merged decoder's weights for
#   each of its two branches, and pre-packing stores them once more: switching both
#   off cuts base from 1018 to 343 MB of RAM for about 10% more time per sentence.
# - small in int8: 410 MB and 1.6 s per sentence, against 1006 MB and 1.8 s in full
#   precision, for 9.5% instead of 8.8% word errors. int8 needs those optimisations
#   to be fast and isn't copied by them, so they stay on.
LEAN = Tuning(disabled=("ConstantFolding",), arena=False, prepack=False)
REVISIONS = {
    "whisper-tiny": "ff4177021cc41f7db950912b73ea4fdf7d01d8e7",
    "whisper-tiny.en": "794207fec2761281fe63a23a94b7e9f53a4efbc1",
    "whisper-base": "27a07b4b52b3a4c5886134bb4320e93e1a4bbc7c",
    "whisper-base.en": "51eefc0af78b103839eda9e7e4f4186acc6517fe",
    "whisper-small": "36050c46d777d46dc4b5f43f6d90574fc38f8732",
    "whisper-small.en": "482fb8ba081b6e906f92efe103622316b2a0cc69",
}
SIZES_MB = {"tiny": 155, "base": 295, "small": 255}


def model_files(size: str, language: str) -> ModelFiles:
    name = f"whisper-{size}{'.en' if language == 'en' else ''}"
    suffix, tuning = ("_int8", Tuning(arena=False)) if size == "small" else ("", LEAN)
    return ModelFiles(
        repo=f"onnx-community/{name}",
        revision=REVISIONS[name],
        encoder=f"encoder_model{suffix}.onnx",
        decoder=f"decoder_model_merged{suffix}.onnx",
        size_mb=SIZES_MB[size],
        decoder_tuning=tuning,
    )


def _cache_bytes(repo: str) -> int:
    from huggingface_hub.constants import HF_HUB_CACHE

    blobs = Path(HF_HUB_CACHE) / f"models--{repo.replace('/', '--')}" / "blobs"
    try:
        return sum(f.stat().st_size for f in blobs.iterdir() if f.is_file())
    except OSError:
        return 0


def fetch(files: ModelFiles, progress: Callable[[float], None] | None = None) -> Path:
    """Local folder with the model's files, downloading them the first time.
    `progress` gets 0..1 while downloading (estimated from bytes on disk)."""
    from huggingface_hub import snapshot_download

    kwargs = {"revision": files.revision, "allow_patterns": files.patterns}
    try:
        return Path(snapshot_download(files.repo, local_files_only=True, **kwargs))
    except Exception:  # not (completely) downloaded yet
        log.info("Downloading %s (about %d MB, once)...", files.repo, files.size_mb)

    done = threading.Event()
    if progress is not None:
        start = _cache_bytes(files.repo)

        def watch() -> None:
            while not done.wait(0.5):
                got = (_cache_bytes(files.repo) - start) / (files.size_mb * 1e6)
                progress(min(max(got, 0.0), 0.99))

        threading.Thread(target=watch, name="download-progress", daemon=True).start()
    try:
        started = time.monotonic()
        folder = Path(snapshot_download(files.repo, **kwargs))
        log.info("Downloaded %s in %.0f s", files.repo, time.monotonic() - started)
        return folder
    finally:
        done.set()
