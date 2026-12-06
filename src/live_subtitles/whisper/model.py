"""Whisper speech-to-text on ONNX Runtime: greedy decoding with a key/value cache.

Runs the exports in Hugging Face's onnx-community/whisper-* repos (an encoder and a
"merged" decoder that handles both the first step and the cached steps). ONNX Runtime
is the only native library involved; it's signed by Microsoft, so Windows Smart App
Control lets it run, unlike CTranslate2 (faster-whisper).

Per utterance:
1. encoder on 30 s of log-mel features (the audio padded with silence);
2. decoder on <|startoftranscript|> alone: the chance of <|nospeech|> there is how
   sure Whisper is that this is not speech, and for multilingual models the
   language tokens say which language it hears;
3. decoder on the rest of the prompt (language, task, <|notimestamps|>), then one
   token at a time, always taking the likeliest, until <|endoftext|>.
"""

import json
import logging
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from live_subtitles.whisper.features import SAMPLE_RATE, log_mel

log = logging.getLogger(__name__)

MAX_TOKENS = 224  # half of Whisper's 448-token context, as OpenAI's decoder uses
TOKENS_PER_S = 8  # nobody says more than ~5 tokens/s; more means a repetition loop


@dataclass(frozen=True)
class Tuning:
    """ONNX Runtime session settings (memory against speed)."""

    level: str = "all"  # graph optimisation: "none", "basic", "extended" or "all"
    disabled: tuple[str, ...] = ()  # optimisers to leave out
    arena: bool = True  # keep freed working memory for the next run
    prepack: bool = True  # store weights a second time in a faster layout


# The encoder's working memory for 30 s of audio is large; give it back after each run.
ENCODER_TUNING = Tuning(arena=False)


def _session(path: Path, threads: int, providers: list[str], tuning: Tuning) -> Any:
    import onnxruntime as ort

    options = ort.SessionOptions()
    options.intra_op_num_threads = threads  # 0 = ONNX Runtime decides (all cores)
    options.inter_op_num_threads = 1
    options.log_severity_level = 3
    options.enable_cpu_mem_arena = tuning.arena
    options.graph_optimization_level = {
        "none": ort.GraphOptimizationLevel.ORT_DISABLE_ALL,
        "basic": ort.GraphOptimizationLevel.ORT_ENABLE_BASIC,
        "extended": ort.GraphOptimizationLevel.ORT_ENABLE_EXTENDED,
        "all": ort.GraphOptimizationLevel.ORT_ENABLE_ALL,
    }[tuning.level]
    if not tuning.prepack:
        options.add_session_config_entry("session.disable_prepacking", "1")
    return ort.InferenceSession(
        str(path), options, providers=providers, disabled_optimizers=list(tuning.disabled) or None
    )


@dataclass(frozen=True)
class Transcript:
    text: str
    language: str | None  # e.g. "en"; None for English-only models
    no_speech_prob: float
    avg_logprob: float
    seconds: float  # time spent


def _log_softmax(logits: np.ndarray) -> np.ndarray:
    shifted = logits - logits.max()
    return shifted - np.log(np.exp(shifted).sum())


def max_tokens_for(duration_s: float) -> int:
    return min(MAX_TOKENS, 10 + int(duration_s * TOKENS_PER_S))


def is_looping(tokens: list[int]) -> bool:
    """True if the end of `tokens` is the same 1-8 token phrase four times in a row
    (Whisper's typical failure on noise or music: "the the the the...")."""
    for size in range(1, 9):
        if len(tokens) < size * 4:
            break
        tail = tokens[-size:]
        if all(tokens[-size * (k + 1) : len(tokens) - size * k] == tail for k in range(1, 4)):
            return True
    return False


class WhisperOnnx:
    def __init__(
        self,
        folder: Path,
        encoder_file: str,
        decoder_file: str,
        threads: int = 0,
        providers: list[str] | None = None,
        decoder_tuning: Tuning = Tuning(),  # noqa: B008 - frozen dataclass
    ) -> None:
        from tokenizers import Tokenizer

        providers = providers or ["CPUExecutionProvider"]
        self.encoder = _session(folder / "onnx" / encoder_file, threads, providers, ENCODER_TUNING)
        self.decoder = _session(folder / "onnx" / decoder_file, threads, providers, decoder_tuning)
        self.tokenizer = Tokenizer.from_file(str(folder / "tokenizer.json"))
        config = json.loads((folder / "config.json").read_text(encoding="utf-8"))
        gen = json.loads((folder / "generation_config.json").read_text(encoding="utf-8"))

        self.n_mels = int(config.get("num_mel_bins", 80))
        self.multilingual = bool(gen.get("is_multilingual", False))
        self.eot = int(gen["eos_token_id"])
        self.sot = int(gen["decoder_start_token_id"])
        self.no_timestamps = int(gen["no_timestamps_token_id"])
        # {"<|en|>": 50259, ...} -> {"en": 50259}
        self.languages = {k.strip("<|>"): int(v) for k, v in gen.get("lang_to_id", {}).items()}
        self.transcribe_id = gen.get("task_to_id", {}).get("transcribe")
        self.no_speech_id = next(
            (
                i
                for t in ("<|nospeech|>", "<|nocaptions|>")
                if (i := self.tokenizer.token_to_id(t)) is not None
            ),
            None,
        )
        vocab = int(config.get("vocab_size", 51865))
        # Never generate special tokens (all ids after <|endoftext|>) or the symbols
        # Whisper's own decoder suppresses; at the very start, no space or end either.
        suppress = np.zeros(vocab, dtype=bool)
        suppress[self.eot + 1 :] = True
        suppress[[t for t in gen.get("suppress_tokens", []) if t < vocab]] = True
        self._suppress = suppress
        self._begin_suppress = [t for t in gen.get("begin_suppress_tokens", []) if t < vocab]

        self._past_names = [i.name for i in self.decoder.get_inputs() if i.name.startswith("past")]
        shapes = {i.name: i.shape for i in self.decoder.get_inputs()}
        first = shapes[self._past_names[0]]
        self._heads, self._head_dim = int(first[1]), int(first[3])
        self._has_branch_flag = "use_cache_branch" in shapes
        self._encoder_dtype = (
            np.float16 if "float16" in self.encoder.get_inputs()[0].type else np.float32
        )
        self._decoder_dtype = (
            np.float16 if "float16" in self.decoder.get_inputs()[1].type else np.float32
        )

    # --- decoding ------------------------------------------------------------

    def _step(
        self, tokens: list[int], encoded: np.ndarray, past: dict[str, np.ndarray] | None
    ) -> tuple[np.ndarray, dict[str, np.ndarray]]:
        """Logits after the last of `tokens`, and the cache to continue from."""
        feeds: dict[str, Any] = {
            "input_ids": np.array([tokens], dtype=np.int64),
            "encoder_hidden_states": encoded,
        }
        if past is None:
            empty = np.zeros((1, self._heads, 0, self._head_dim), dtype=self._decoder_dtype)
            feeds.update(dict.fromkeys(self._past_names, empty))
        else:
            feeds.update(past)
        if self._has_branch_flag:
            feeds["use_cache_branch"] = np.array([past is not None])
        names = [o.name for o in self.decoder.get_outputs()]
        outputs = self.decoder.run(None, feeds)
        new_past = {}
        for name, value in zip(names[1:], outputs[1:], strict=True):
            past_name = name.replace("present", "past_key_values")
            # In the cached branch the encoder part comes back empty (shape (0, heads, 1,
            # dim) in these exports): keep the one from the first step.
            if past is not None and ".encoder." in name and value.size == 0:
                value = past[past_name]
            new_past[past_name] = value
        return outputs[0][0, -1].astype(np.float32), new_past

    def transcribe(
        self,
        audio: np.ndarray,
        language: str | None = None,
        no_speech_threshold: float = 0.6,
    ) -> Transcript:
        """Text of up to 30 s of 16 kHz mono audio. `language` is a code like "de", or
        None to detect it (multilingual models; English-only ones ignore it). Returns
        empty text when Whisper thinks it isn't speech."""
        started = time.perf_counter()
        duration = len(audio) / SAMPLE_RATE
        features = log_mel(audio, self.n_mels).astype(self._encoder_dtype)
        encoded = self.encoder.run(None, {"input_features": features})[0]
        encoded = encoded.astype(self._decoder_dtype, copy=False)

        logits, past = self._step([self.sot], encoded, None)
        logprobs = _log_softmax(logits)
        no_speech = float(np.exp(logprobs[self.no_speech_id])) if self.no_speech_id else 0.0
        if no_speech >= no_speech_threshold:
            return Transcript("", None, no_speech, 0.0, time.perf_counter() - started)

        prompt: list[int] = []
        detected: str | None = None
        if self.multilingual:
            if language and language in self.languages:
                detected = language
            else:
                ids = np.array(list(self.languages.values()))
                detected = list(self.languages)[int(np.argmax(logits[ids]))]
            prompt += [self.languages[detected], int(self.transcribe_id)]
        prompt.append(self.no_timestamps)
        logits, past = self._step(prompt, encoded, past)

        tokens: list[int] = []
        total = 0.0
        limit = max_tokens_for(duration)
        while len(tokens) < limit:
            masked = np.where(self._suppress, -np.inf, logits)
            if not tokens:
                masked[self._begin_suppress] = -np.inf
            token = int(np.argmax(masked))
            if token == self.eot:
                break
            total += float(_log_softmax(logits)[token])
            tokens.append(token)
            if is_looping(tokens):
                log.debug("Whisper repeated itself; stopping")
                break
            logits, past = self._step([token], encoded, past)

        text = self.tokenizer.decode(tokens, skip_special_tokens=True).strip()
        avg = total / len(tokens) if tokens else 0.0
        return Transcript(text, detected, no_speech, avg, time.perf_counter() - started)
