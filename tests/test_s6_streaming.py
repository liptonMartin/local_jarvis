import asyncio
import contextlib
import io
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from jarvis import cli
from jarvis.config import load_config
from jarvis.interfaces import ChatMessage, ReplyUnavailable
from jarvis.output import ERROR_PHRASES
from jarvis.streaming import (
    MAX_PENDING_PHRASES,
    PhraseSegmenter,
    stream_answer,
)
from jarvis.voice import Turn, run_voice

ROOT = Path(__file__).resolve().parents[1]
MESSAGES = [
    ChatMessage("system", "Ты Джарвис."),
    ChatMessage("user", "Привет"),
]


class Events:
    def __init__(self):
        self.items = []

    def event(self, name, **fields):
        self.items.append((name, fields))

    def named(self, name):
        return [fields for key, fields in self.items if key == name]


class ScriptedProvider:
    def __init__(self, script):
        self.script = list(script)
        self.requests = []
        self.consumed = 0

    async def stream(self, messages, cancel):
        self.requests.append(list(messages))
        for kind, value in self.script:
            if kind == "value":
                if cancel.is_set():
                    return
                self.consumed += 1
                yield value
            elif kind == "wait":
                await value.wait()
            elif kind == "raise":
                raise value
            else:
                raise AssertionError(f"Unknown script step: {kind}")

    async def close(self):
        return None


class SegmenterTests(unittest.TestCase):
    def test_sentence_boundaries_across_deltas(self):
        segmenter = PhraseSegmenter()
        self.assertEqual(segmenter.feed("При"), [])
        self.assertEqual(segmenter.feed("вет! Как"), ["Привет!"])
        self.assertEqual(segmenter.feed(" дела?"), [])
        self.assertEqual(segmenter.flush(), ["Как дела?"])
        self.assertEqual(segmenter.flush(), [])

    def test_numbers_abbreviations_quotes_and_ellipsis(self):
        segmenter = PhraseSegmenter()
        self.assertEqual(
            segmenter.feed("Число 2.5 больше 1,5. "),
            ["Число 2.5 больше 1,5."],
        )
        self.assertEqual(
            segmenter.feed("Это т. е. пример. "),
            ["Это т. е. пример."],
        )
        self.assertEqual(
            segmenter.feed("Он сказал: «Привет!» "),
            ["Он сказал: «Привет!»"],
        )
        self.assertEqual(segmenter.feed("Ну... "), ["Ну..."])
        self.assertEqual(segmenter.flush(), [])

    def test_long_split_and_final_fragment(self):
        text = "один два три четыре пять шесть семь восемь"
        segmenter = PhraseSegmenter(max_chars=20)
        chunks = segmenter.feed(text) + segmenter.flush()
        self.assertEqual(" ".join(chunks), text)
        self.assertTrue(all(len(chunk) <= 20 for chunk in chunks))
        plain = PhraseSegmenter()
        self.assertEqual(plain.feed("без точки"), [])
        self.assertEqual(plain.flush(), ["без точки"])

    def test_punctuation_only_is_not_spoken(self):
        segmenter = PhraseSegmenter()
        self.assertEqual(segmenter.feed("... "), [])
        self.assertEqual(segmenter.flush(), [])


class StreamingPipelineTests(unittest.IsolatedAsyncioTestCase):
    async def test_phrases_are_spoken_before_completion_with_dialogue_and_timings(self):
        gate = asyncio.Event()
        first_spoken = asyncio.Event()
        spoken = []

        async def speak(text):
            spoken.append(text)
            if len(spoken) == 1:
                first_spoken.set()

        provider = ScriptedProvider([
            ("value", "Первая фраза. "),
            ("wait", gate),
            ("value", "Вторая фраза."),
        ])
        telemetry = Events()
        cancel = asyncio.Event()
        with contextlib.redirect_stdout(io.StringIO()) as output:
            task = asyncio.create_task(stream_answer(
                provider, MESSAGES, cancel, speak, telemetry,
                max_pending_phrases=MAX_PENDING_PHRASES,
            ))
            await asyncio.wait_for(first_spoken.wait(), 1)
            self.assertEqual(spoken, ["Первая фраза."])
            self.assertFalse(task.done())
            gate.set()
            answer = await asyncio.wait_for(task, 1)
        self.assertEqual(answer, "Первая фраза. Вторая фраза.")
        self.assertEqual(spoken, ["Первая фраза.", "Вторая фраза."])
        self.assertIn("Джарвис: ", output.getvalue())
        self.assertIn("Первая фраза.", output.getvalue())
        self.assertIn("Вторая фраза.", output.getvalue())
        self.assertEqual(provider.requests, [MESSAGES])
        self.assertEqual(len(telemetry.named("FIRST_DELTA")), 1)
        self.assertEqual(len(telemetry.named("FIRST_PHRASE")), 1)
        self.assertGreaterEqual(float(telemetry.named("FIRST_DELTA")[0]["elapsed_s"]), 0)
        self.assertGreaterEqual(float(telemetry.named("FIRST_PHRASE")[0]["elapsed_s"]), 0)

    async def test_bounded_phrase_queue_applies_backpressure(self):
        first_spoken = asyncio.Event()
        release = asyncio.Event()
        spoken = []

        async def speak(text):
            spoken.append(text)
            if len(spoken) == 1:
                first_spoken.set()
                await release.wait()

        provider = ScriptedProvider([
            ("value", "Раз. "),
            ("value", "Два. "),
            ("value", "Три. "),
            ("value", "Четыре. "),
        ])
        task = asyncio.create_task(stream_answer(
            provider, MESSAGES, asyncio.Event(), speak, Events(),
            show_dialogue=False, max_pending_phrases=1,
        ))
        await asyncio.wait_for(first_spoken.wait(), 1)
        for _ in range(100):
            if provider.consumed >= 3:
                break
            await asyncio.sleep(0.01)
        await asyncio.sleep(0.05)
        self.assertEqual(provider.consumed, 3)
        self.assertFalse(task.done())
        release.set()
        await asyncio.wait_for(task, 1)
        self.assertEqual(spoken, ["Раз.", "Два.", "Три.", "Четыре."])

    async def test_final_fragment_is_flushed(self):
        spoken = []

        async def speak(text):
            spoken.append(text)

        telemetry = Events()
        answer = await stream_answer(
            ScriptedProvider([("value", "Без точки")]),
            MESSAGES, asyncio.Event(), speak, telemetry,
            show_dialogue=False,
        )
        self.assertEqual(answer, "Без точки")
        self.assertEqual(spoken, ["Без точки"])
        self.assertEqual(len(telemetry.named("FIRST_PHRASE")), 1)

    async def test_partial_stream_error_is_not_success(self):
        spoken_event = asyncio.Event()
        spoken = []

        async def speak(text):
            spoken.append(text)
            spoken_event.set()

        provider = ScriptedProvider([
            ("value", "Первая фраза. "),
            ("wait", spoken_event),
            ("raise", ReplyUnavailable("offline")),
        ])
        cancel = asyncio.Event()
        with self.assertRaises(ReplyUnavailable) as raised:
            await stream_answer(
                provider, MESSAGES, cancel, speak, Events(),
                show_dialogue=False,
            )
        self.assertEqual(raised.exception.code, "offline")
        self.assertEqual(spoken, ["Первая фраза."])
        self.assertTrue(cancel.is_set())

    async def test_voice_loop_recovers_after_partial_authorization_error(self):
        first_spoken = asyncio.Event()
        spoken = []
        requests = []

        class Output:
            async def speak(self, text):
                spoken.append(text)
                first_spoken.set()

            async def close(self):
                return None

        class Provider:
            calls = 0

            async def stream(self, messages, cancel):
                self.calls += 1
                requests.append(list(messages))
                if self.calls == 1:
                    yield "Первая фраза. "
                    await asyncio.wait_for(first_spoken.wait(), 1)
                    raise ReplyUnavailable("authorization")
                yield "Готово."

            async def close(self):
                return None

        turns = iter([Turn("greeting"), Turn("question", "ещё вопрос")])

        class Source:
            async def read(self):
                try:
                    return next(turns)
                except StopIteration:
                    raise EOFError from None

            def discard_pending(self):
                return None

            def close(self):
                return None

        events = Events()
        with contextlib.redirect_stdout(io.StringIO()):
            status = await run_voice(
                Source(), Output(), Provider(),
                SimpleNamespace(feed=lambda frame: frame, reset=lambda: None),
                load_config(ROOT / "config.example.yaml"), "Persona", events,
            )
        self.assertEqual(status, 0)
        self.assertEqual(spoken, [
            "Первая фраза.",
            ERROR_PHRASES["authorization"],
            "Готово.",
        ])
        self.assertEqual([event["code"] for event in events.named("ERROR")],
                         ["authorization"])
        self.assertEqual(requests[0], [
            ChatMessage("system", "Persona"),
            ChatMessage("user", "Коротко поприветствуй собеседника."),
        ])
        self.assertEqual(requests[1], [
            ChatMessage("system", "Persona"),
            ChatMessage("user", "ещё вопрос"),
        ])

    async def test_live_greeting_path_is_speaker_only_and_closes_output(self):
        spoken = []
        closed = []

        class Output:
            def __init__(self, *args):
                self.args = args

            async def speak(self, text):
                spoken.append(text)

            async def close(self):
                closed.append(True)

        provider = ScriptedProvider([("value", "Привет!")])
        config = SimpleNamespace(
            provider="chatgpt",
            voice="ru_RU-denis-medium",
            show_dialogue=True,
        )
        telemetry = Events()
        with patch.dict(sys.modules, {"sounddevice": SimpleNamespace()}), \
                patch("jarvis.output.PiperSynthesizer", return_value=SimpleNamespace()), \
                patch("jarvis.output.WasapiPlayer", return_value=SimpleNamespace()), \
                patch("jarvis.output.LocalSpeechOutput", Output), \
                contextlib.redirect_stdout(io.StringIO()) as displayed:
            status = await cli.run_live_greeting(
                config, "Persona", Path(".jarvis-local/speech"), provider, telemetry
            )
        self.assertEqual(status, 0)
        self.assertEqual(spoken, ["Привет!"])
        self.assertEqual(closed, [True])
        self.assertIn("динамики", displayed.getvalue())
        self.assertIn("Джарвис: Привет!", displayed.getvalue())
        self.assertEqual(provider.requests, [[
            ChatMessage("system", "Persona"),
            ChatMessage("user", "Коротко поприветствуй собеседника."),
        ]])
        self.assertEqual(telemetry.named("SHUTDOWN")[0]["mode"], "live_greeting")


if __name__ == "__main__":
    unittest.main()
