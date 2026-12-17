"""Local Vosk decoding and bounded wake lookback."""

from __future__ import annotations

import json
import math
import unicodedata
from collections import deque
from dataclasses import dataclass
from pathlib import Path

from .audio import Frame, SPEECH_RATE

MAX_SPEECH_SAMPLES = 12 * SPEECH_RATE


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFC", text).casefold().replace("ё", "е")
    return " ".join("".join(c if c.isalnum() else " " for c in text).split())


@dataclass(frozen=True)
class Word:
    text: str
    start: int
    end: int


@dataclass(frozen=True)
class Transcript:
    text: str = ""
    words: tuple[Word, ...] = ()
    final: bool = False
    alternatives: tuple["Transcript", ...] = ()


class VoskDecoder:
    def __init__(self, recognizer, origin: int):
        self._recognizer = recognizer
        self._origin = origin

    def _decode(self, result: str, final: bool) -> Transcript:
        payload = json.loads(result)
        if final and "alternatives" in payload:
            transcripts = []
            for item in payload["alternatives"]:
                words = tuple(
                    Word(word["word"], self._origin + round(word["start"] * SPEECH_RATE),
                         self._origin + round(word["end"] * SPEECH_RATE))
                    for word in item.get("result", ())
                )
                transcripts.append(Transcript(item.get("text", ""), words, True))
            if transcripts:
                top = transcripts[0]
                return Transcript(top.text, top.words, True, tuple(transcripts[1:]))
            return Transcript()
        key = "result" if final else "partial_result"
        words = tuple(
            Word(word["word"], self._origin + round(word["start"] * SPEECH_RATE),
                 self._origin + round(word["end"] * SPEECH_RATE))
            for word in payload.get(key, ())
        )
        return Transcript(payload.get("text" if final else "partial", ""), words, final)

    def feed(self, frame: Frame) -> Transcript:
        if self._recognizer.AcceptWaveform(frame.pcm):
            return self._decode(self._recognizer.Result(), True)
        return self._decode(self._recognizer.PartialResult(), False)

    def finish(self) -> Transcript:
        return self._decode(self._recognizer.FinalResult(), True)


class VoskModel:
    def __init__(self, path: Path, wake_word: str):
        from vosk import KaldiRecognizer, Model, SetLogLevel

        if not path.is_dir():
            raise FileNotFoundError("Vosk model is missing")
        SetLogLevel(-1)
        self._model = Model(str(path))
        if self._model.vosk_model_find_word(normalize(wake_word)) < 0:
            raise ValueError("Wake word is absent from the local Vosk vocabulary")
        self._recognizer = KaldiRecognizer

    def decoder(self, origin: int, *, alternatives: int = 1) -> VoskDecoder:
        recognizer = self._recognizer(self._model, SPEECH_RATE)
        recognizer.SetWords(True)
        recognizer.SetPartialWords(True)
        if alternatives > 1:
            recognizer.SetMaxAlternatives(alternatives)
        return VoskDecoder(recognizer, origin)

    def wake_decoder(self, origin: int) -> VoskDecoder:
        return self.decoder(origin, alternatives=10)


@dataclass(frozen=True)
class Wake:
    end: int
    suffix: tuple[Frame, ...]
    next_word: int | None
    alternative: bool = False
    prefix: bool = False


WAKE_FINALIZE_SILENCE_MS = 500
PREFIX_VERIFY_MS = 1100


class WakeDetector:
    """Only an exact, timed first word can expose audio to the question decoder."""

    def __init__(self, decoder_factory, wake_word: str):
        self._new_decoder = decoder_factory
        self._wake_word = normalize(wake_word)
        self.reset()

    def reset(self) -> None:
        self._frames: deque[Frame] = deque()
        self._decoder = None
        self._partial: Word | None = None
        self._partial_at = 0
        self._discard_until_endpoint = False
        self._discard_silence = 0
        self._quiet = 0
        self._expected = None
        self._prefix_done = False

    def feed(self, frame: Frame) -> Wake | None:
        if frame.discontinuity or (self._expected is not None and frame.start != self._expected):
            self.reset()
            self._discard_until_endpoint = True
        self._expected = frame.end
        has_voice = voiced(frame.pcm)
        if self._discard_until_endpoint:
            self._discard_silence = (
                self._discard_silence + frame.end - frame.start if not has_voice else 0
            )
            if self._discard_silence >= SPEECH_RATE:
                self.reset()
            return None
        self._frames.append(frame)
        if self._decoder is None:
            if not has_voice:
                while self._frames[0].end <= frame.end - SPEECH_RATE // 5:
                    self._frames.popleft()
                return None
            self._origin = self._frames[0].start
            self._decoder = self._new_decoder(self._origin)
            for previous in list(self._frames)[:-1]:
                self._decoder.feed(previous)
        oldest = frame.end - MAX_SPEECH_SAMPLES
        while self._frames and self._frames[0].end <= oldest:
            self._frames.popleft()
        result = self._decoder.feed(frame)
        self._quiet = 0 if has_voice else self._quiet + frame.end - frame.start
        if not result.final and self._quiet >= SPEECH_RATE * WAKE_FINALIZE_SILENCE_MS // 1000:
            result = self._decoder.finish()
        wake = self._confirm(result, frame.end)
        if (wake is None and not result.final and not self._prefix_done
                and frame.end - self._origin >= SPEECH_RATE * PREFIX_VERIFY_MS // 1000):
            wake = self._check_prefix(frame.end)
        if wake or result.final:
            self.reset()
        elif self._frames[0].start > self._origin:
            self.reset()
            self._discard_until_endpoint = True
        return wake

    def _confirm(self, result: Transcript, now: int) -> Wake | None:
        if result.final:
            wake = self._final_wake(result, now, prefix=False)
            if wake is not None:
                return wake
            self._partial = None
            return None
        if not result.words or normalize(result.words[0].text) != self._wake_word:
            self._partial = None
            return None
        wake = self._candidate(result, now, partial=True)
        return wake

    def _final_wake(self, result: Transcript, now: int, *, prefix: bool) -> Wake | None:
        for index, transcript in enumerate((result, *result.alternatives)):
            wake = self._candidate(transcript, now, partial=False)
            if wake is not None:
                return Wake(wake.end, wake.suffix, wake.next_word,
                            alternative=index > 0, prefix=prefix)
        return None

    def _check_prefix(self, now: int) -> Wake | None:
        """Decode the first 1.1 s alone to recover a wake lost in later context."""
        self._prefix_done = True
        target = self._origin + SPEECH_RATE * PREFIX_VERIFY_MS // 1000
        prefix = self._new_decoder(self._origin)
        for frame in list(self._frames):
            if frame.start >= target:
                break
            end = min(frame.end, target)
            if end > frame.start:
                prefix.feed(frame.slice(frame.start, end))
        return self._final_wake(prefix.finish(), now, prefix=True)

    def _candidate(self, result: Transcript, now: int, *, partial: bool) -> Wake | None:
        words = result.words
        if not words or normalize(words[0].text) != self._wake_word:
            return None
        name = words[0]
        if not self._frames[0].start <= name.start < name.end <= now:
            return None
        if partial:
            if self._partial != name:
                self._partial, self._partial_at = name, now
                return None
            if now - self._partial_at < SPEECH_RATE * 80 // 1000:
                return None
        suffix = tuple(frame.slice(max(name.end, frame.start), frame.end)
                       for frame in self._frames if frame.end > name.end)
        return Wake(name.end, suffix, words[1].start if len(words) > 1 else None)


VOICE_THRESHOLD = 300.0
MIN_VOICE_THRESHOLD = 70.0
_vad_history: deque[float] = deque(maxlen=250)
_vad_threshold = VOICE_THRESHOLD


def frame_rms(pcm: bytes) -> float:
    samples = memoryview(pcm).cast("h")
    if not samples:
        return 0.0
    return math.sqrt(sum(sample * sample for sample in samples) / len(samples))


def observe_frame(pcm: bytes) -> float:
    """Update the provisional noise-adaptive activity threshold."""
    global _vad_threshold
    _vad_history.append(frame_rms(pcm))
    floor = min(_vad_history)
    _vad_threshold = max(MIN_VOICE_THRESHOLD, floor * 1.5 + 20.0)
    return _vad_threshold


def current_threshold() -> float:
    return _vad_threshold


def reset_activity() -> None:
    global _vad_threshold
    _vad_history.clear()
    _vad_threshold = VOICE_THRESHOLD


def voiced(pcm: bytes, threshold: float | None = None) -> bool:
    samples = memoryview(pcm).cast("h")
    if not samples:
        return False
    limit = _vad_threshold if threshold is None else threshold
    return sum(sample * sample for sample in samples) >= len(samples) * limit * limit



class Continuation:
    """Decide on the sample timeline, including frames held during wake decoding."""

    def __init__(self, wake: Wake, gap_ms: int):
        self.deadline = wake.end + gap_ms * SPEECH_RATE // 1000
        self._probe_from = wake.end + SPEECH_RATE * 40 // 1000
        self._minimum_voice = SPEECH_RATE * 60 // 1000
        self._voice = 0
        self._lexical_onset = wake.next_word

    def feed(self, frame: Frame) -> bool | None:
        if self._lexical_onset is not None and self._lexical_onset <= self.deadline:
            return True
        start = max(frame.start, self._probe_from)
        if not self._voice:
            early_end = min(frame.end, self.deadline)
            if early_end > start and voiced(frame.slice(start, early_end).pcm):
                self._voice = early_end - start
                start = early_end
        if self._voice and frame.end > start:
            if voiced(frame.slice(start, frame.end).pcm):
                self._voice += frame.end - start
            else:
                self._voice = 0
        if self._voice >= self._minimum_voice:
            return True
        return False if frame.end >= self.deadline and not self._voice else None
