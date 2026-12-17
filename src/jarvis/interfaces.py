"""Small replaceable boundaries for future speech and provider integrations."""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Literal, Protocol, Sequence


ErrorCode = Literal[
    "offline",
    "timeout",
    "quota",
    "authorization",
    "credentials",
    "balance",
    "rate_limit",
    "plan_setup",
    "plan_authorization",
    "plan_limit",
    "server",
    "protocol",
    "request",
    "input",
]


@dataclass(frozen=True)
class ChatMessage:
    role: Literal["system", "user", "assistant"]
    content: str


class SpeechInput(Protocol):
    async def listen(self) -> str: ...
    async def close(self) -> None: ...


class SpeechOutput(Protocol):
    async def speak(self, text: str) -> None: ...
    async def close(self) -> None: ...


class TextStream(Protocol):
    def stream(self, messages: Sequence[ChatMessage] | str,
               cancel: asyncio.Event) -> AsyncIterator[str]: ...
    async def close(self) -> None: ...


class ReplyUnavailable(RuntimeError):
    def __init__(self, code: ErrorCode, status: int | None = None):
        super().__init__(code)
        self.code = code
        self.status = status


class Clock(Protocol):
    def monotonic(self) -> float: ...


class Telemetry(Protocol):
    def event(self, name: str, **fields: object) -> None: ...


@dataclass
class Cancellation:
    event: asyncio.Event

    @classmethod
    def create(cls) -> "Cancellation":
        return cls(asyncio.Event())

    def cancel(self) -> None:
        self.event.set()


class SystemClock:
    def monotonic(self) -> float:
        return time.monotonic()


class ConsoleTelemetry:
    """Emit event metadata only; never accept dialogue or audio payloads."""

    def event(self, name: str, **fields: object) -> None:
        details = " ".join(f"{key}={value}" for key, value in fields.items())
        print(f"[{name}]" + (f" {details}" if details else ""))
