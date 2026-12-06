"""Mic -> speech detector -> Whisper -> captions, on worker threads.

Threads:
- PortAudio's callback only queues the audio;
- "listen" runs the speech detector, cuts sentences and, while someone is talking,
  asks for the words so far every `asr.live_every_s`;
- "whisper" transcribes. Finished sentences always go first and are never dropped;
  of the live-words requests only the newest is kept, so a slow CPU shows live words
  less often instead of falling behind;
- "model-loader" loads (and the first time downloads) Whisper, so changing the model
  or language never stops captions: the old model keeps working until the new one
  is ready.
"""

import contextlib
import logging
import queue
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import numpy as np

from live_subtitles.audio.capture import MicCapture
from live_subtitles.audio.vad import SAMPLE_RATE, Segmenter, SileroVad
from live_subtitles.config import AppConfig
from live_subtitles.whisper.catalog import fetch, model_files
from live_subtitles.whisper.languages import LANGUAGES

log = logging.getLogger(__name__)

MIN_LIVE_S = 0.6  # don't guess at less audio than this
# Quiet for this long: nothing new to show, and the finished sentence is probably
# coming. Not starting live words then keeps Whisper free for it.
LIVE_PAUSE_S = 0.2
# Settings that need Whisper loaded again.
RELOAD_ON = {"asr.size", "asr.language", "asr.threads"}

Events = Callable[[dict[str, Any]], None]  # status messages for the setup page
Result = Callable[[int, str, bool], None]  # (sentence index, text, final)


@dataclass(frozen=True)
class Job:
    index: int
    audio: np.ndarray
    final: bool


class JobQueue:
    """Finished sentences in order, plus at most one live-words request."""

    def __init__(self) -> None:
        self._cond = threading.Condition()
        self._finals: deque[Job] = deque()
        self._live: Job | None = None
        self._closed = False

    def put(self, job: Job) -> None:
        with self._cond:
            if job.final:
                self._finals.append(job)
                if self._live is not None and self._live.index <= job.index:
                    self._live = None  # the whole sentence is coming anyway
            else:
                self._live = job
            self._cond.notify()

    def get(self, timeout: float | None = None) -> Job | None:
        with self._cond:
            self._cond.wait_for(lambda: self._finals or self._live or self._closed, timeout)
            if self._finals:
                return self._finals.popleft()
            job, self._live = self._live, None
            return job

    @property
    def backlog(self) -> int:
        with self._cond:
            return len(self._finals)

    def close(self) -> None:
        with self._cond:
            self._closed = True
            self._cond.notify_all()


class Pipeline:
    def __init__(self, config: AppConfig, events: Events, on_text: Result) -> None:
        self.config = config
        self._events = events
        self._on_text = on_text
        self._audio: queue.Queue[np.ndarray] = queue.Queue(maxsize=400)  # ~13 s
        self._jobs = JobQueue()
        self._mic = MicCapture(self._on_audio)
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []
        self._model: Any = None
        self._model_lock = threading.Lock()
        self._reload_wanted = threading.Event()
        self.listening = False
        self.model_state = "loading"  # loading | downloading | ready | error
        self.model_message = "Loading speech-to-text..."
        self.model_name = ""
        self.mic_error: str | None = None
        self.last_seconds: float | None = None  # time Whisper took on the last sentence

    # --- lifecycle -------------------------------------------------------------

    def start(self) -> None:
        for name, target in (
            ("listen", self._listen_loop),
            ("whisper", self._whisper_loop),
            ("model-loader", self._loader_loop),
        ):
            thread = threading.Thread(target=target, name=name, daemon=True)
            thread.start()
            self._threads.append(thread)
        self._reload_wanted.set()
        self.set_listening(True)

    def stop(self) -> None:
        self._stop.set()
        self._reload_wanted.set()
        self._jobs.close()
        self._mic.stop()
        for thread in self._threads:
            thread.join(timeout=3)

    def set_listening(self, on: bool) -> None:
        if on:
            self.open_mic()
        else:
            self._mic.stop()
            self.listening = False
            self._publish_status()

    def open_mic(self) -> None:
        """(Re)open the mic chosen in the settings."""
        audio = self.config.audio
        try:
            self._mic.start(audio.device, audio.device_name, audio.device_hostapi)
            self.listening = True
            self.mic_error = None
        except Exception as exc:
            log.warning("Couldn't open the microphone: %s", exc)
            self.listening = False
            self.mic_error = f"Couldn't open the microphone: {exc}"
        self._publish_status()

    def settings_changed(self, changed: set[str]) -> None:
        if changed & RELOAD_ON:
            self._reload_wanted.set()
        if any(c.startswith("audio.") for c in changed) and self.listening:
            self.open_mic()

    def status(self) -> dict[str, Any]:
        missing = self._mic.missing_device
        return {
            "type": "status",
            "listening": self.listening,
            "mic": self._mic.device_name if self.listening else None,
            "mic_missing": missing,
            "mic_error": self.mic_error,
            "model_state": self.model_state,
            "model_message": self.model_message,
            "model": self.model_name,
            "last_ms": round(self.last_seconds * 1000) if self.last_seconds else None,
            "backlog": self._jobs.backlog,
        }

    def _publish_status(self) -> None:
        self._events(self.status())

    # --- audio -----------------------------------------------------------------

    def _on_audio(self, block: np.ndarray) -> None:  # PortAudio's thread: keep it short
        with contextlib.suppress(queue.Full):  # stalled for 13 s: drop, don't block audio
            self._audio.put_nowait(block)

    def _listen_loop(self) -> None:
        segmenter = Segmenter(SileroVad(), self.config.speech)
        speaking = False
        last_live = 0.0
        while not self._stop.is_set():
            try:
                block = self._audio.get(timeout=0.2)
            except queue.Empty:
                continue
            for sentence in segmenter.feed(block):
                self._jobs.put(Job(sentence.index, sentence.audio, final=True))
            if segmenter.speaking != speaking:
                speaking = segmenter.speaking
                self._events({"type": "speaking", "on": speaking})
            asr = self.config.asr
            now = time.monotonic()
            if (
                speaking
                and asr.live_words
                and segmenter.buffered_s >= MIN_LIVE_S
                and segmenter.quiet_s < LIVE_PAUSE_S
                and now - last_live >= asr.live_every_s
            ):
                last_live = now
                self._jobs.put(Job(segmenter.index, segmenter.partial(), final=False))

    # --- speech-to-text --------------------------------------------------------

    def _whisper_loop(self) -> None:
        while not self._stop.is_set():
            job = self._jobs.get(timeout=0.5)
            if job is None:
                continue
            with self._model_lock:
                model = self._model
            if model is None:
                if job.final:
                    log.debug("Sentence %d skipped: no model yet", job.index)
                continue
            asr = self.config.asr
            language = None if asr.language == "auto" else asr.language
            try:
                result = model.transcribe(
                    job.audio, language=language, no_speech_threshold=asr.no_speech_threshold
                )
            except Exception:
                log.exception("Speech-to-text failed")
                continue
            if job.final:
                self.last_seconds = result.seconds
                log.debug(
                    "Sentence %d (%.1f s audio, %.0f ms, %s): %s",
                    job.index,
                    len(job.audio) / SAMPLE_RATE,
                    result.seconds * 1000,
                    result.language,
                    result.text,
                )
                self._publish_status()
            self._on_text(job.index, result.text, job.final)

    def _loader_loop(self) -> None:
        while not self._stop.is_set():
            self._reload_wanted.wait()
            self._reload_wanted.clear()
            if self._stop.is_set():
                return
            self._load()

    def _load(self) -> None:
        from live_subtitles.whisper.model import WhisperOnnx

        asr = self.config.asr
        files = model_files(asr.size, asr.language)
        label = f"{asr.size} ({'English' if asr.language == 'en' else 'multilingual'})"
        self.model_state, self.model_message = "loading", f"Loading Whisper {label}..."
        self._publish_status()

        def downloading(fraction: float) -> None:
            self.model_state = "downloading"
            self.model_message = (
                f"Downloading Whisper {label}, about {files.size_mb} MB (once): "
                f"{fraction * 100:.0f}%"
            )
            self._publish_status()

        try:
            folder = fetch(files, downloading)
            started = time.perf_counter()
            model = WhisperOnnx(
                folder,
                files.encoder,
                files.decoder,
                asr.threads,
                decoder_tuning=files.decoder_tuning,
            )
            model.transcribe(np.zeros(SAMPLE_RATE // 2, np.float32), no_speech_threshold=1.1)
            log.info("Whisper %s ready in %.1f s", label, time.perf_counter() - started)
        except Exception as exc:
            log.exception("Couldn't load Whisper %s", label)
            self.model_state = "error"
            self.model_message = f"Couldn't load Whisper {label}: {exc}"
            self._publish_status()
            return
        with self._model_lock:
            self._model = model
        self.model_name = label
        language = LANGUAGES.get(asr.language, "detected per sentence")
        self.model_state, self.model_message = "ready", f"Whisper {label}, language: {language}"
        self._publish_status()
