import asyncio
import contextlib
import io
import struct
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

from jarvis.audio import Frame, SPEECH_BLOCK, SPEECH_RATE
from jarvis.config import load_config
from jarvis.interfaces import ChatMessage
from jarvis.metrics import TurnTiming
from jarvis.output import LocalSpeechOutput, WasapiPlayer
from jarvis.speech import Transcript, WakeDetector, Word
from jarvis.streaming import stream_answer
from jarvis.voice import Turn, VoiceTurns, run_voice

ROOT = Path(__file__).resolve().parents[1]
NAME = Word("джарвис", 150, 517)


class Events:
    def __init__(self):
        self.items = []

    def event(self, name, **fields):
        self.items.append((name, fields))

    def named(self, name):
        return [fields for key, fields in self.items if key == name]


class NamedEvents(Events):
    pass


class Decoder:
    def __init__(self, feed=None, final=""):
        self.frames = []
        self.script = feed or (lambda _: Transcript())
        self.final = final

    def feed(self, frame):
        self.frames.append(frame)
        return self.script(frame)

    def finish(self):
        return Transcript(self.final, final=True)


def frames(blocks, *, start=0):
    for index, sample in enumerate(blocks):
        offset = start + index * SPEECH_BLOCK
        yield Frame(offset, offset / SPEECH_RATE, struct.pack("<h", sample) * SPEECH_BLOCK)


class TimingSummaryTests(unittest.TestCase):
    def test_summary_contains_only_numeric_stage_deltas(self):
        timeline = TurnTiming(
            kind="greeting",
            name_end=1.0,
            wake=1.1,
            endpoint_audio=1.4,
            endpoint=1.45,
            request=1.5,
            first_delta=1.8,
            first_phrase=1.9,
            first_pcm=2.1,
            playback_submit=2.12,
            playback_callback=2.14,
            audible_start=2.18,
            device_latency=0.04,
            first_drain=2.5,
            drain=2.9,
        )
        summary = timeline.summary()
        self.assertEqual(summary["kind"], "greeting")
        self.assertFalse(summary["interrupted"])
        self.assertAlmostEqual(summary["name_end_to_wake_ms"], 100.0)
        self.assertAlmostEqual(summary["endpoint_decision_ms"], 50.0)
        self.assertAlmostEqual(summary["request_to_first_delta_ms"], 300.0)
        self.assertAlmostEqual(summary["first_phrase_to_audible_ms"], 280.0)
        self.assertAlmostEqual(summary["submit_to_callback_ms"], 20.0)
        self.assertAlmostEqual(summary["callback_to_audible_ms"], 40.0)
        self.assertAlmostEqual(summary["device_latency_ms"], 40.0)
        self.assertAlmostEqual(summary["name_end_to_drain_ms"], 1900.0)
        self.assertTrue(all(isinstance(value, (str, bool, float, int))
                            for value in summary.values()))

    def test_emit_is_idempotent_and_has_no_dialogue(self):
        telemetry = NamedEvents()
        timeline = TurnTiming(kind="question", request=1.0, first_delta=1.2)
        timeline.emit(telemetry, reason="test")
        timeline.emit(telemetry, reason="later")
        events = telemetry.named("LATENCY")
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["kind"], "question")
        self.assertEqual(events[0]["reason"], "test")
        self.assertNotIn("text", events[0])


class VoiceEndpointTimingTests(unittest.TestCase):
    def make_turns(self, *, question=""):
        self.config = load_config(ROOT / "config.example.yaml")
        self.events = NamedEvents()
        self.wake = Decoder(
            lambda frame: Transcript("wake", (NAME,), final=True)
            if frame.end == 8 * SPEECH_BLOCK else Transcript()
        )
        self.recognition = Decoder(final=question)
        self.turns = VoiceTurns(
            lambda origin: self.recognition if origin == NAME.end else self.wake,
            self.config, self.events,
        )

    def test_greeting_turn_carries_wake_and_endpoint_timing(self):
        self.make_turns()
        result = [turn for frame in frames([1200, 1200] + [0] * 30)
                  if (turn := self.turns.feed(frame))]
        self.assertEqual(result, [Turn("greeting")])
        timing = result[0].timing
        self.assertIsNotNone(timing)
        self.assertIsNotNone(timing.name_end)
        self.assertLess(timing.name_end, timing.wake)
        self.assertLess(timing.wake, timing.endpoint)
        self.assertIsNotNone(timing.endpoint_audio)
        wake = self.events.named("WAKE")[0]
        self.assertIn("wake_monotonic", wake)
        self.assertIn("confirm_delay_ms", wake)
        endpoint = self.events.named("ENDPOINT")[0]
        self.assertEqual(endpoint["kind"], "greeting")
        self.assertIn("endpoint_monotonic", endpoint)
        self.assertIn("audio_monotonic", endpoint)
        self.assertIn("decision_ms", endpoint)

    def test_question_turn_carries_endpoint_timing(self):
        self.make_turns(question="Почему небо голубое?")
        result = [turn for frame in frames([1500] * 12 + [0] * 50)
                  if (turn := self.turns.feed(frame))]
        self.assertEqual(result, [Turn("question", "почему небо голубое")])
        timing = result[0].timing
        self.assertIsNotNone(timing)
        self.assertIsNotNone(timing.endpoint)
        self.assertIsNotNone(timing.endpoint_audio)
        self.assertEqual(self.events.named("ENDPOINT")[-1]["kind"], "question")


class ScriptedProvider:
    def __init__(self, deltas):
        self.deltas = list(deltas)
        self.requests = []

    async def stream(self, messages, cancel):
        self.requests.append(list(messages))
        for delta in self.deltas:
            yield delta

    async def close(self):
        return None


class StreamingTimingTests(unittest.IsolatedAsyncioTestCase):
    async def test_request_delta_and_phrase_times_are_recorded(self):
        timeline = TurnTiming(kind="greeting")
        telemetry = NamedEvents()
        spoken = []

        async def speak(text):
            spoken.append(text)

        answer = await stream_answer(
            ScriptedProvider(["Привет. ", "Как дела?"]),
            [ChatMessage("system", "P"), ChatMessage("user", "Q")],
            asyncio.Event(), speak, telemetry, show_dialogue=False,
            timeline=timeline,
        )
        self.assertEqual(answer, "Привет. Как дела?")
        self.assertIsNotNone(timeline.request)
        self.assertIsNotNone(timeline.first_delta)
        self.assertIsNotNone(timeline.first_phrase)
        self.assertLessEqual(timeline.request, timeline.first_delta)
        self.assertLessEqual(timeline.first_delta, timeline.first_phrase)
        self.assertEqual(telemetry.named("REQUEST")[0]["kind"], "greeting")
        self.assertIn("at_monotonic", telemetry.named("FIRST_DELTA")[0])
        self.assertIn("at_monotonic", telemetry.named("FIRST_PHRASE")[0])

    async def test_phrase_max_chars_changes_boundaries(self):
        spoken = []

        async def speak(text):
            spoken.append(text)

        timeline = TurnTiming(kind="question")
        await stream_answer(
            ScriptedProvider(["один два три четыре пять шесть семь"]),
            [ChatMessage("system", "P"), ChatMessage("user", "Q")],
            asyncio.Event(), speak, NamedEvents(), show_dialogue=False,
            timeline=timeline, phrase_max_chars=10,
        )
        self.assertGreater(len(spoken), 1)
        self.assertTrue(all(len(phrase) <= 10 for phrase in spoken))


class Driver:
    class PortAudioError(Exception):
        pass

    class CallbackStop(Exception):
        pass

    def __init__(self):
        self.opens = []

    def query_hostapis(self):
        return [{"name": "Windows WASAPI", "default_input_device": 0,
                 "default_output_device": 1}]

    def WasapiSettings(self, *, exclusive):
        return exclusive

    def RawOutputStream(self, **kwargs):
        stream = Stream(self, **kwargs)
        self.opens.append(stream)
        return stream


class Stream:
    def __init__(self, driver, callback, finished_callback=None, **settings):
        self.driver = driver
        self.callback = callback
        self.finished_callback = finished_callback
        self.buffer = bytearray(8)
        self.active = False
        self.closed = False

    def start(self):
        self.active = True

    def write_callback(self):
        timing = SimpleNamespace(currentTime=4.0, inputBufferAdcTime=3.98,
                                 outputBufferDacTime=4.02)
        status = SimpleNamespace(input_overflow=False, output_underflow=False,
                                 output_overflow=False)
        try:
            self.callback(self.buffer, 4, timing, status)
        except self.driver.CallbackStop:
            self.active = False
            self.finished_callback()

    def abort(self):
        self.active = False

    def close(self):
        self.closed = True
        self.active = False


class OutputTimingTests(unittest.IsolatedAsyncioTestCase):
    async def test_wasapi_player_records_scheduling_device_and_drain(self):
        driver, telemetry = Driver(), NamedEvents()
        player = WasapiPlayer(driver, telemetry)
        timeline = TurnTiming(kind="greeting")
        play = asyncio.create_task(player.play(b"\x01\x01" * 4, timeline=timeline))
        await asyncio.sleep(0)
        driver.opens[0].write_callback()
        await asyncio.sleep(0.02)
        await play
        self.assertEqual(len(telemetry.named("PLAYBACK_START")), 1)
        started = telemetry.named("PLAYBACK_START")[0]
        self.assertIn("setup_ms", started)
        self.assertIn("device_ms", started)
        self.assertAlmostEqual(float(started["device_ms"]), 20.0, places=1)
        self.assertIsNotNone(timeline.playback_submit)
        self.assertIsNotNone(timeline.playback_callback)
        self.assertIsNotNone(timeline.audible_start)
        self.assertAlmostEqual(timeline.device_latency, 0.02, places=3)
        self.assertIsNotNone(timeline.first_drain)
        self.assertEqual(timeline.first_drain, timeline.drain)

    async def test_local_output_records_first_pcm_before_playback(self):
        class Player:
            supports_timing = True

            async def play(self, pcm, *, timeline=None):
                now = time.monotonic()
                timeline.playback_submit = now
                timeline.playback_callback = now
                timeline.audible_start = now + 0.02
                timeline.device_latency = 0.02
                timeline.first_drain = now + 0.05
                timeline.drain = now + 0.05
                return True

            async def stop(self):
                return None

        synth = SimpleNamespace(render=lambda text: b"\0\0" * 160)
        output = LocalSpeechOutput(synth, Player())
        timeline = TurnTiming(kind="greeting")
        self.assertTrue(await output.speak("Фраза", timeline=timeline))
        self.assertIsNotNone(timeline.first_pcm)
        self.assertLessEqual(timeline.first_pcm, timeline.playback_submit)
        self.assertIsNotNone(timeline.first_drain)
        await output.close()


class RunVoiceTimingTests(unittest.IsolatedAsyncioTestCase):
    async def test_latency_event_is_emitted_for_completed_turn(self):
        events = NamedEvents()
        config = load_config(ROOT / "config.example.yaml")
        now = time.monotonic()
        timing = TurnTiming(
            kind="greeting", name_end=now - 1.0, wake=now - 0.9,
            endpoint_audio=now - 0.5, endpoint=now - 0.45,
        )

        class Source:
            def __init__(self):
                self.sent = False

            async def read(self):
                if not self.sent:
                    self.sent = True
                    return Turn("greeting", timing=timing)
                raise EOFError

            def discard_pending(self):
                return None

            def close(self):
                return None

        class Output:
            supports_timing = True

            async def speak(self, text, *, timeline=None):
                timeline.first_pcm = time.monotonic()
                timeline.playback_submit = time.monotonic()
                timeline.playback_callback = time.monotonic()
                timeline.audible_start = time.monotonic()
                timeline.device_latency = 0.0
                timeline.first_drain = time.monotonic()
                timeline.drain = time.monotonic()
                return True

            async def close(self):
                return None

        class Provider:
            async def stream(self, messages, cancel):
                yield "Привет."

            async def close(self):
                return None

        turns = SimpleNamespace(feed=lambda frame: frame, reset=lambda: None)
        with contextlib.redirect_stdout(io.StringIO()):
            status = await run_voice(
                Source(), Output(), Provider(), turns, config, "Persona", events,
                escape=lambda: False,
            )
        self.assertEqual(status, 0)
        latency = events.named("LATENCY")
        self.assertEqual(len(latency), 1)
        fields = latency[0]
        self.assertEqual(fields["kind"], "greeting")
        for key in (
            "name_end_to_wake_ms", "wake_to_endpoint_ms", "endpoint_to_request_ms",
            "request_to_first_delta_ms", "first_delta_to_first_phrase_ms",
            "first_phrase_to_first_pcm_ms", "first_pcm_to_submit_ms",
            "submit_to_callback_ms", "callback_to_audible_ms", "device_latency_ms",
            "first_pcm_to_audible_ms", "name_end_to_audible_ms",
            "first_audible_to_first_drain_ms", "name_end_to_drain_ms",
        ):
            self.assertIn(key, fields)
        self.assertNotIn("text", fields)
        self.assertNotIn("Привет", str(fields))

    async def test_escape_marks_interrupted_timeline(self):
        events = NamedEvents()
        config = load_config(ROOT / "config.example.yaml")

        class Source:
            def __init__(self):
                self.left = 10

            async def read(self):
                if not self.left:
                    raise EOFError
                self.left -= 1
                await asyncio.sleep(0.005)
                return Frame(0, time.monotonic(), bytes(SPEECH_BLOCK * 2))

            def discard_pending(self):
                return None

            def close(self):
                return None

        class Output:
            supports_timing = True

            async def speak(self, text, *, timeline=None):
                await asyncio.Event().wait()

            async def close(self):
                return None

        class Provider:
            async def stream(self, messages, cancel):
                await asyncio.Event().wait()
                yield ""

            async def close(self):
                return None

        class Turns:
            def __init__(self):
                self.sent = False

            def feed(self, frame):
                if not self.sent:
                    self.sent = True
                    return Turn("question", "вопрос")
                return None

            def reset(self):
                return None

        calls = 0

        def escape():
            nonlocal calls
            calls += 1
            return calls == 4

        with contextlib.redirect_stdout(io.StringIO()):
            await asyncio.wait_for(run_voice(
                Source(), Output(), Provider(), Turns(), config, "Persona", events,
                escape=escape,
            ), 2)
        latency = events.named("LATENCY")
        self.assertEqual(len(latency), 1)
        self.assertTrue(latency[0]["interrupted"])
        self.assertEqual(latency[0]["reason"], "escape")


if __name__ == "__main__":
    unittest.main()
