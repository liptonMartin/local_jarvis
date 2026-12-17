"""Phrase segmentation and bounded streaming playback for generated text."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable, Sequence

from .interfaces import ChatMessage, ReplyUnavailable
from .output import MAX_PHRASE_CHARS

MAX_PENDING_PHRASES = 2
SENTENCE_END = ".!?…"
CLOSERS = "\"»”’)]}"
ABBREVIATIONS = frozenset({
    "т", "е", "д", "п", "г", "гг", "см", "др", "пр", "им",
    "ул", "стр", "рис", "табл", "руб", "коп", "долл", "млн", "млрд",
})


class PhraseSegmenter:
    """Yield complete speakable segments and protect numbers and punctuation."""

    def __init__(self, max_chars: int = MAX_PHRASE_CHARS):
        if max_chars < 1:
            raise ValueError("Phrase limit must be positive")
        self._max_chars = max_chars
        self._buffer = ""

    @staticmethod
    def _speakable(text: str) -> bool:
        return any(character.isalnum() for character in text)

    def _boundary_cut(self, index: int) -> int | None:
        character = self._buffer[index]
        if character not in SENTENCE_END:
            return None
        if (character == "." and index > 0
                and self._buffer[index - 1].isdigit()
                and index + 1 < len(self._buffer)
                and self._buffer[index + 1].isdigit()):
            return None
        cut = index + 1
        while cut < len(self._buffer) and self._buffer[cut] in CLOSERS:
            cut += 1
        if cut >= len(self._buffer) or not self._buffer[cut].isspace():
            return None
        if character == ".":
            start = index - 1
            while start >= 0 and not self._buffer[start].isspace():
                start -= 1
            word = self._buffer[start + 1:index].strip("«»\"'(").casefold()
            if word in ABBREVIATIONS:
                return None
        return cut

    def _next_boundary(self) -> int | None:
        for index in range(len(self._buffer)):
            cut = self._boundary_cut(index)
            if cut is not None:
                return cut
        return None

    def _split_limit(self, limit: int) -> int:
        upper = min(limit, len(self._buffer))
        for index in range(upper, 0, -1):
            if self._buffer[index - 1].isspace():
                return index - 1
        return upper

    def _drain(self, phrases: list[str], cut: int) -> None:
        phrase = self._buffer[:cut].strip()
        self._buffer = self._buffer[cut:].lstrip()
        if phrase and self._speakable(phrase):
            phrases.append(phrase)

    def feed(self, text: str) -> list[str]:
        if not text:
            return []
        self._buffer += text
        phrases: list[str] = []
        while True:
            cut = self._next_boundary()
            if cut is None:
                if len(self._buffer) > self._max_chars:
                    self._drain(phrases, self._split_limit(self._max_chars))
                    continue
                return phrases
            self._drain(phrases, cut)

    def flush(self) -> list[str]:
        phrases: list[str] = []
        while len(self._buffer) > self._max_chars:
            self._drain(phrases, self._split_limit(self._max_chars))
        if self._buffer.strip():
            self._drain(phrases, len(self._buffer))
        self._buffer = ""
        return phrases


async def stream_answer(
    provider,
    messages: Sequence[ChatMessage],
    cancel: asyncio.Event,
    speak: Callable[[str], Awaitable[bool | None]],
    telemetry,
    *,
    show_dialogue: bool = True,
    max_pending_phrases: int = MAX_PENDING_PHRASES,
    clock: Callable[[], float] = time.monotonic,
    on_first_phrase: Callable[[], None] | None = None,
    on_spoken: Callable[[str], None] | None = None,
    phrase_max_chars: int = MAX_PHRASE_CHARS,
    timeline=None,
) -> str:
    """Consume text deltas, speak complete segments early and keep a bounded queue."""
    if max_pending_phrases < 1:
        raise ValueError("Pending phrase limit must be positive")
    phrases: asyncio.Queue[str | None] = asyncio.Queue(maxsize=max_pending_phrases)
    segmenter = PhraseSegmenter(phrase_max_chars)
    parts: list[str] = []
    started = clock()
    if timeline is not None:
        timeline.request = started
        telemetry.event(
            "REQUEST",
            kind=timeline.kind,
            request_monotonic=f"{started:.6f}",
        )
    first_delta = False
    first_phrase = False
    printed = False

    async def consume() -> None:
        while True:
            phrase = await phrases.get()
            if phrase is None:
                return
            result = await speak(phrase)
            if result is False:
                continue
            if on_spoken is not None:
                on_spoken(phrase)

    consumer = asyncio.create_task(consume())

    def announce_phrase(phrase: str) -> None:
        nonlocal first_phrase
        if first_phrase:
            return
        first_phrase = True
        now = clock()
        if timeline is not None:
            timeline.first_phrase = now
        telemetry.event(
            "FIRST_PHRASE",
            elapsed_s=f"{now - started:.3f}",
            chars=len(phrase),
            at_monotonic=f"{now:.6f}",
        )
        if on_first_phrase is not None:
            on_first_phrase()

    try:
        async for delta in provider.stream(messages, cancel):
            if not isinstance(delta, str):
                raise ReplyUnavailable("protocol")
            if not delta:
                continue
            parts.append(delta)
            if not first_delta:
                first_delta = True
                now = clock()
                if timeline is not None:
                    timeline.first_delta = now
                telemetry.event(
                    "FIRST_DELTA",
                    elapsed_s=f"{now - started:.3f}",
                    at_monotonic=f"{now:.6f}",
                )
            if show_dialogue:
                if not printed:
                    print("Джарвис: ", end="", flush=True)
                    printed = True
                print(delta, end="", flush=True)
            for phrase in segmenter.feed(delta):
                announce_phrase(phrase)
                await phrases.put(phrase)
        for phrase in segmenter.flush():
            announce_phrase(phrase)
            await phrases.put(phrase)
        await phrases.put(None)
        await consumer
    except ReplyUnavailable:
        cancel.set()
        consumer.cancel()
        await asyncio.gather(consumer, return_exceptions=True)
        raise
    except asyncio.CancelledError:
        cancel.set()
        consumer.cancel()
        await asyncio.gather(consumer, return_exceptions=True)
        raise
    finally:
        if printed:
            print()
        if not consumer.done():
            consumer.cancel()
            await asyncio.gather(consumer, return_exceptions=True)
    return "".join(parts).strip()
