"""Splits the 16 kHz mic stream into sentences with the Silero speech detector.

Silero runs on ONNX Runtime (the model file ships with the app, MIT licence in
assets/SILERO_VAD_LICENSE), one 32 ms frame at a time, well under a millisecond each.
"""

from collections import deque
from collections.abc import Callable
from dataclasses import dataclass

import numpy as np

from live_subtitles.config import SpeechConfig
from live_subtitles.paths import asset

SAMPLE_RATE = 16_000
FRAME = 512  # Silero takes exactly 512 samples per call at 16 kHz
CONTEXT = 64  # ...plus the last 64 samples of the previous frame
# Once speech has started, keep counting frames as speech until the probability
# drops this far below the threshold (the same hysteresis as Silero's own iterator).
RELEASE_MARGIN = 0.15
# After `split_after_s`, a pause this long is enough to end the sentence.
SHORT_PAUSE_MS = 160

SpeechProb = Callable[[np.ndarray], float]


class SileroVad:
    """Speech probability of each 512-sample frame, keeping Silero's state between calls."""

    def __init__(self) -> None:
        import onnxruntime as ort

        options = ort.SessionOptions()
        options.intra_op_num_threads = 1
        options.inter_op_num_threads = 1
        options.log_severity_level = 3
        self._session = ort.InferenceSession(
            str(asset("silero_vad.onnx")), options, providers=["CPUExecutionProvider"]
        )
        self._sr = np.array(SAMPLE_RATE, dtype=np.int64)
        self.reset()

    def reset(self) -> None:
        self._state = np.zeros((2, 1, 128), dtype=np.float32)
        self._context = np.zeros(CONTEXT, dtype=np.float32)

    def __call__(self, frame: np.ndarray) -> float:
        x = np.concatenate([self._context, frame.astype(np.float32, copy=False)])[None]
        out, self._state = self._session.run(
            None, {"input": x, "state": self._state, "sr": self._sr}
        )
        self._context = x[0, -CONTEXT:]
        return float(out[0, 0])


@dataclass(frozen=True)
class Sentence:
    index: int  # counts up from 1 for each sentence started
    audio: np.ndarray
    forced: bool  # cut at the maximum length while still talking

    @property
    def duration_s(self) -> float:
        return len(self.audio) / SAMPLE_RATE


def _samples(ms: float) -> int:
    return int(ms * SAMPLE_RATE / 1000)


class Segmenter:
    def __init__(self, speech_prob: SpeechProb, config: SpeechConfig) -> None:
        self._speech_prob = speech_prob
        self._config = config  # shared: live edits apply from the next frame
        self.index = 0
        self.reset()

    @property
    def speaking(self) -> bool:
        return self._in_speech

    @property
    def buffered_s(self) -> float:
        return len(self._frames) * FRAME / SAMPLE_RATE if self._in_speech else 0.0

    @property
    def quiet_s(self) -> float:
        """How long the speaker has been quiet within the current sentence."""
        return self._silence / SAMPLE_RATE

    def partial(self) -> np.ndarray:
        """The sentence so far, to show words before it ends."""
        return np.concatenate(self._frames) if self._frames else np.zeros(0, np.float32)

    def reset(self) -> None:
        pad_frames = -(-_samples(self._config.pad_ms) // FRAME)  # rounded up
        self._pending = np.zeros(0, dtype=np.float32)
        self._preroll: deque[np.ndarray] = deque(maxlen=max(pad_frames, 1))
        self._frames: list[np.ndarray] = []
        self._in_speech = False
        self._silence = 0  # trailing quiet samples in the current sentence
        self._speech = 0  # speech samples in the current sentence

    def feed(self, samples: np.ndarray) -> list[Sentence]:
        """Take any number of samples; return the sentences they completed."""
        self._pending = np.concatenate([self._pending, samples.astype(np.float32, copy=False)])
        done = []
        n_frames = len(self._pending) // FRAME
        for i in range(n_frames):
            sentence = self._frame(self._pending[i * FRAME : (i + 1) * FRAME])
            if sentence is not None:
                done.append(sentence)
        self._pending = self._pending[n_frames * FRAME :]
        return done

    def _frame(self, frame: np.ndarray) -> Sentence | None:
        cfg = self._config
        prob = self._speech_prob(frame)
        if not self._in_speech:
            if prob >= cfg.threshold:
                self._in_speech = True
                self.index += 1
                self._frames = [*self._preroll, frame]
                self._preroll.clear()
                self._speech, self._silence = FRAME, 0
            else:
                self._preroll.append(frame)
            return None

        self._frames.append(frame)
        if prob >= cfg.threshold - RELEASE_MARGIN:
            self._speech += FRAME
            self._silence = 0
        else:
            self._silence += FRAME

        length = len(self._frames) * FRAME
        end_pause = cfg.end_pause_ms
        if length >= cfg.split_after_s * SAMPLE_RATE:
            end_pause = min(end_pause, SHORT_PAUSE_MS)
        if self._silence >= _samples(end_pause):
            return self._finish(forced=False)
        if length >= cfg.max_sentence_s * SAMPLE_RATE:
            return self._finish(forced=True)
        return None

    def _finish(self, forced: bool) -> Sentence | None:
        audio = np.concatenate(self._frames)
        extra = self._silence - _samples(self._config.pad_ms)
        if extra > 0:  # keep a little of the trailing quiet, drop the rest
            audio = audio[:-extra]
        speech = self._speech
        self._frames, self._speech, self._silence = [], 0, 0
        # A forced cut leaves the speaker mid-flow: the next frame that's speech
        # starts a new sentence straight away (no preroll to reuse).
        self._in_speech = False
        if speech < _samples(self._config.min_speech_ms):
            return None
        return Sentence(index=self.index, audio=audio, forced=forced)
