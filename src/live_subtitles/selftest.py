"""`--self-test`: load the speech detector and Whisper and run both, without a mic.

Downloads the configured Whisper model if it isn't there yet. Checks that the speech
detector ignores silence and that Whisper returns no text for silence, then makes
Whisper decode the silence anyway to exercise the whole decoding loop.
"""

import logging
import time

import numpy as np

from live_subtitles.audio.vad import FRAME, SAMPLE_RATE, SileroVad
from live_subtitles.config import AppConfig
from live_subtitles.whisper.catalog import fetch, model_files

log = logging.getLogger(__name__)


def run_self_test(config: AppConfig) -> bool:
    from live_subtitles.whisper.model import WhisperOnnx

    ok = True
    vad = SileroVad()
    silence = max(vad(np.zeros(FRAME, np.float32)) for _ in range(20))
    print(f"speech detector: silence -> {silence:.2f}")
    if silence > 0.3:
        print("  FAIL: silence counted as speech")
        ok = False

    asr = config.asr
    files = model_files(asr.size, asr.language)
    started = time.perf_counter()
    folder = fetch(files)
    model = WhisperOnnx(
        folder, files.encoder, files.decoder, asr.threads, decoder_tuning=files.decoder_tuning
    )
    print(f"whisper: {files.repo} loaded in {time.perf_counter() - started:.1f} s")
    quiet = np.zeros(SAMPLE_RATE * 2, np.float32)
    result = model.transcribe(quiet, language=None if asr.language == "auto" else asr.language)
    print(
        f"whisper: silence -> {result.text!r} (no-speech {result.no_speech_prob:.2f}, "
        f"{result.seconds * 1000:.0f} ms)"
    )
    if result.text:
        print("  FAIL: text for silence")
        ok = False
    forced = model.transcribe(quiet, no_speech_threshold=1.1)  # decode anyway: exercises the loop
    print(f"whisper: full decode of silence in {forced.seconds * 1000:.0f} ms")
    print("self-test passed" if ok else "self-test FAILED")
    return ok
