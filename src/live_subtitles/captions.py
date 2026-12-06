"""What the overlay shows: the last few sentences plus the one being spoken.

Pure: no I/O, the time is passed in. The overlay draws whatever `snapshot()` returns
and clips it to the newest `style.max_lines` lines itself (it knows the line widths).
"""

from collections import deque
from dataclasses import dataclass

from live_subtitles.config import CaptionsConfig


@dataclass
class Line:
    index: int  # sentence number from the segmenter
    text: str
    final: bool


class CaptionBoard:
    def __init__(self, config: CaptionsConfig) -> None:
        self._config = config  # shared: live edits apply on the next update
        self._lines: list[Line] = []
        self._changed_at = 0.0
        self._done: deque[int] = deque(maxlen=64)  # sentences that have their final text

    @property
    def lines(self) -> list[Line]:
        return list(self._lines)

    def update(self, index: int, text: str, final: bool, now: float) -> bool:
        """New text for sentence `index`. Returns True if what's shown changed."""
        text = " ".join(text.split())
        if not final and index in self._done:
            return False  # live words that arrived after the sentence was done
        line = next((ln for ln in self._lines if ln.index == index), None)
        if final and index not in self._done:
            self._done.append(index)
        if not text:
            if line is None:
                return False
            self._lines.remove(line)  # turned out not to be speech
        elif line is None:
            # In arrival order: Whisper handles sentences one at a time, oldest first.
            self._lines.append(Line(index, text, final))
        elif (line.text, line.final) == (text, final):
            return False
        else:
            line.text, line.final = text, final
        self._trim()
        self._changed_at = now
        return True

    def _trim(self) -> None:
        keep = self._config.keep_sentences + 1  # earlier ones + the newest final
        finals = [ln for ln in self._lines if ln.final]
        drop = {id(ln) for ln in finals[: max(0, len(finals) - keep)]}
        self._lines = [ln for ln in self._lines if id(ln) not in drop]

    def expire(self, now: float) -> bool:
        """Clear the captions after `hide_after_s` without changes. Live words of a
        sentence still being spoken are kept. Returns True if anything was removed."""
        hide = self._config.hide_after_s
        if not hide or not self._lines or now - self._changed_at < hide:
            return False
        live = [ln for ln in self._lines if not ln.final]
        if len(live) == len(self._lines):
            return False
        self._lines = live
        return True

    def clear(self) -> bool:
        had = bool(self._lines)
        self._lines = []
        return had

    def snapshot(self) -> list[dict[str, object]]:
        return [{"index": ln.index, "text": ln.text, "final": ln.final} for ln in self._lines]
