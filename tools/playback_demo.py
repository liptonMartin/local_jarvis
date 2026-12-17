"""Play, stop and replay synthetic Piper speech without opening a microphone."""

import asyncio
import sys
from pathlib import Path

import sounddevice as sd

from jarvis.audio import AudioUnavailable
from jarvis.interfaces import ConsoleTelemetry
from jarvis.output import LocalSpeechOutput, PiperSynthesizer, WasapiPlayer


class PlaybackEvents(ConsoleTelemetry):
    def __init__(self):
        self.started = asyncio.Event()

    def event(self, name, **fields):
        super().event(name, **fields)
        if name == "PLAYBACK_START":
            self.started.set()


async def demo() -> None:
    events = PlaybackEvents()
    synth = PiperSynthesizer(Path(".jarvis-local/speech/ru_RU-denis-medium.onnx"))
    output = LocalSpeechOutput(synth, WasapiPlayer(sd, events))
    try:
        async with asyncio.TaskGroup() as group:
            playing = group.create_task(output.speak(
                "Это длинная проверочная фраза. Она должна прерваться до конца, "
                "а следующая фраза должна начаться без остатка первой."
            ))
            started = group.create_task(events.started.wait())
            done, _ = await asyncio.wait({playing, started}, return_when=asyncio.FIRST_COMPLETED)
            if started in done:
                await asyncio.sleep(0.45)
                await output.stop()
            else:
                started.cancel()
        await output.speak("Вторая фраза. Проверка завершена.")
    finally:
        await output.close()


if __name__ == "__main__":
    try:
        asyncio.run(demo())
    except* AudioUnavailable:
        print("Динамики WASAPI недоступны.", file=sys.stderr)
        sys.exit(1)
