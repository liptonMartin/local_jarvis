"""Offline fakes for the S2 terminal path."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator


class FakeSpeechInput:
    async def listen(self) -> str:
        return await asyncio.to_thread(input, "Вы (fake)> ")

    async def close(self) -> None:
        return None


class FakeSpeechOutput:
    async def speak(self, text: str) -> None:
        print(f"Джарвис (fake voice)> {text}")

    async def close(self) -> None:
        return None


class FakeTextStream:
    def stream(self, messages, cancel: asyncio.Event) -> AsyncIterator[str]:
        async def chunks() -> AsyncIterator[str]:
            response = "Я пока работаю в автономном режиме."
            for word in response.split(" "):
                if cancel.is_set():
                    return
                yield word + " "
                await asyncio.sleep(0)
        return chunks()

    async def close(self) -> None:
        return None
