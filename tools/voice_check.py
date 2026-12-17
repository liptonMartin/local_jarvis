"""Intentional local microphone check with fixed prompts and match flags only."""

import asyncio
from pathlib import Path

import sounddevice as sd

from jarvis.audio import WasapiInput
from jarvis.config import load_config
from jarvis.fakes import FakeTextStream
from jarvis.interfaces import ConsoleTelemetry
from jarvis.output import LocalSpeechOutput, PiperSynthesizer, WasapiPlayer
from jarvis.speech import VoskModel, observe_frame, reset_activity
from jarvis.voice import Turn, VoiceTurns


async def trial() -> None:
    config = load_config()
    cache = Path(".jarvis-local/speech")
    events = ConsoleTelemetry()
    model = VoskModel(cache / "vosk-model-small-ru-0.22", config.wake_word)
    output = LocalSpeechOutput(PiperSynthesizer(cache / f"{config.voice}.onnx"),
                               WasapiPlayer(sd, events))
    source = WasapiInput(sd)
    provider = FakeTextStream()
    turns = VoiceTurns(model.decoder, config, events,
                       wake_decoder_factory=model.wake_decoder)
    reset_activity()
    cases = (
        ("isolated", "Скажи только имя: Джарвис.", Turn("greeting")),
        ("bye", "Скажи: пока.", Turn("exit")),
        ("continuous", "Скажи слитно: Джарвис, почему небо голубое?",
         Turn("question", "почему небо голубое")),
        ("thanks", "Скажи: всё, спасибо.", Turn("exit")),
    )
    try:
        source.open()
        for name, instruction, expected in cases:
            if expected.kind != "exit":
                turns.reset()
            await output.speak(instruction)
            source.discard_pending()
            try:
                async with asyncio.timeout(9):
                    while True:
                        frame = await source.read()
                        observe_frame(frame.pcm)
                        observed = turns.feed(frame)
                        if observed is not None:
                            break
            except TimeoutError:
                events.event("VOICE_CHECK", case=name, matched=False, observed="timeout")
                continue
            events.event("VOICE_CHECK", case=name, matched=(observed == expected), observed=observed.kind)
            if observed.kind in {"greeting", "question"}:
                prompt = ("Коротко поприветствуй собеседника." if observed.kind == "greeting"
                          else observed.text)
                cancel = asyncio.Event()
                fake = "".join([part async for part in provider.stream(prompt, cancel)])
                await output.speak(fake.strip())
                source.discard_pending()
    finally:
        source.close()
        await output.close()
        await provider.close()
        events.event("SHUTDOWN", mode="voice_check", provider="fake")


if __name__ == "__main__":
    asyncio.run(trial())
