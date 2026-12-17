import asyncio
import struct
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from jarvis.audio import Frame, SPEECH_BLOCK, SPEECH_RATE
from jarvis.audio import AudioUnavailable, resolve_wasapi_device
from jarvis.config import load_config
from jarvis.interfaces import ChatMessage
from jarvis.metrics import TurnTiming
from jarvis.output import LocalSpeechOutput, WasapiPlayer
from jarvis.speech import Transcript, Wake, WakeDetector, Word
from jarvis.voice import VoiceTurns
from tools.latency_live import ExpectedProvider, Telemetry, ready_to_start

ROOT = Path(__file__).resolve().parents[1]
NAME = Word("джарвис", 150, 517)


def frames(blocks, *, start=0):
    for index, sample in enumerate(blocks):
        offset = start + index * SPEECH_BLOCK
        yield Frame(offset, offset / SPEECH_RATE,
                    struct.pack("<h", sample) * SPEECH_BLOCK)


class Events:
    def __init__(self):
        self.items = []

    def event(self, name, **fields):
        self.items.append((name, fields))

    def named(self, name):
        return [fields for key, fields in self.items if key == name]


class AcceptanceTelemetryTests(unittest.TestCase):
    def test_spoken_command_cues_follow_the_target_playback_start_once(self):
        for scenario, expected_start, command in (
            ("m4", "2.0", "Стоп, давай короче"),
            ("m5-playback", "1.0", "Джарвис, отбой"),
            ("m5-escape", None, None),
        ):
            with self.subTest(scenario=scenario), patch("builtins.print") as show:
                telemetry = Telemetry(scenario)
                telemetry.event("PLAYBACK_START", dac_monotonic="1.0")
                telemetry.event("PLAYBACK_DRAIN")
                telemetry.event("PLAYBACK_START", dac_monotonic="2.0")
                telemetry.event("PLAYBACK_START", dac_monotonic="3.0")
                self.assertEqual(telemetry.named("SPEAK_CUE"),
                                 [{"dac_monotonic": expected_start}] if command else [])
                cues = [args[0] for args, _ in show.call_args_list if "ГОВОРИТЕ" in args[0]]
                self.assertEqual(len(cues), int(command is not None))
                if command:
                    self.assertIn(command, cues[0])

    def test_later_voice_exit_does_not_qualify_the_barge_utterance(self):
        telemetry = Telemetry()
        telemetry.items.extend([
            ("ENDPOINT", {"kind": "greeting"}),
            ("BARGE_IN", {}),
            ("ENDPOINT", {"kind": "question"}),
            ("ENDPOINT", {"kind": "exit"}),
            ("IDLE", {"reason": "voice_exit"}),
        ])
        self.assertEqual(telemetry.first_endpoint_after("BARGE_IN"), "question")
        self.assertIsNone(telemetry.first_endpoint_after("PLAYBACK_DRAIN"))

    def test_stop_evidence_requires_an_undrained_audible_phrase(self):
        for reason, order in (("escape", ("LATENCY", "PLAYBACK_STOP")),
                              ("barge_in", ("PLAYBACK_STOP", "LATENCY"))):
            events = {
                "PLAYBACK_START": {"dac_monotonic": "2.0"},
                "PLAYBACK_STOP": {"stop_monotonic": "3.0"},
                "PLAYBACK_DRAIN": {},
                "LATENCY": {"interrupted": True, "reason": reason},
            }
            for prefix, expected in ((("PLAYBACK_START",), True),
                                     (("PLAYBACK_START", "PLAYBACK_DRAIN"), False),
                                     ((), False)):
                with self.subTest(reason=reason, prefix=prefix):
                    telemetry = Telemetry()
                    telemetry.items.extend((name, events[name]) for name in prefix + order)
                    self.assertIs(telemetry.stopped_audible_phrase(reason=reason), expected)

    def test_partial_playback_with_an_output_error_is_not_a_complete_reply(self):
        telemetry = Telemetry()
        telemetry.items.append(("LATENCY", {
            "kind": "question", "interrupted": False, "first_audible_to_drain_ms": 20,
        }))
        self.assertTrue(telemetry.question_drained())
        telemetry.items.append(("ERROR", {"code": "output"}))
        self.assertFalse(telemetry.question_drained())

    def test_start_gate_requires_enter(self):
        with patch("builtins.print"), patch("builtins.input") as read:
            read.return_value = "stop"
            self.assertFalse(ready_to_start("m5-escape"))
            read.side_effect = EOFError
            self.assertFalse(ready_to_start("m2"))
            read.side_effect = None
            read.return_value = ""
            self.assertTrue(ready_to_start("m5-escape"))


class AcceptanceRequestTests(unittest.IsolatedAsyncioTestCase):
    async def test_m2_forwards_only_the_first_exact_question(self):
        calls = []

        async def reply(messages, cancel):
            calls.append(messages)
            yield "Ответ."

        guarded = ExpectedProvider(SimpleNamespace(stream=reply),
                                   SimpleNamespace(armed=True), "m2")
        exact = [ChatMessage("user", "Почему небо голубое?")]
        other = [ChatMessage("user", "Небо голубое?")]
        with patch("builtins.print"):
            for messages, expected in ((other, []), (exact, ["Ответ."]), (exact, [])):
                self.assertEqual([delta async for delta in guarded.stream(messages, None)],
                                 expected)
        self.assertEqual(calls, [exact])


class AltDecoder:
    def __init__(self):
        self.frames = []

    def feed(self, frame):
        self.frames.append(frame)
        if frame.end >= 2 * SPEECH_BLOCK:
            return Transcript(
                "тягость", (Word("тягость", 150, 517),), True,
                (Transcript("джарвис", (NAME,), True),),
            )
        return Transcript()

    def finish(self):
        return Transcript()


class FinishDecoder:
    def __init__(self):
        self.finishes = 0

    def feed(self, frame):
        return Transcript()

    def finish(self):
        self.finishes += 1
        return Transcript("джарвис", (NAME,), True)


class SilentDecoder:
    def feed(self, frame):
        return Transcript()

    def finish(self):
        return Transcript()


class PrefixWakeDecoder:
    def feed(self, frame):
        return Transcript()

    def finish(self):
        return Transcript("джарвис", (NAME,), True)


class PrefixFactory:
    def __init__(self):
        self.created = 0

    def __call__(self, origin):
        self.created += 1
        return PrefixWakeDecoder() if self.created == 2 else SilentDecoder()


class WakePolicyTests(unittest.TestCase):
    def test_final_alternative_can_confirm_wake(self):
        decoder = AltDecoder()
        detector = WakeDetector(lambda _: decoder, "джарвис")
        grants = [wake for frame in frames([1200, 1200])
                  if (wake := detector.feed(frame))]
        self.assertEqual(len(grants), 1)
        self.assertTrue(grants[0].alternative)
        self.assertEqual(grants[0].end, NAME.end)
        self.assertEqual(grants[0].next_word, None)

    def test_half_second_silence_finalizes_wake(self):
        decoder = FinishDecoder()
        detector = WakeDetector(lambda _: decoder, "джарвис")
        grants = []
        for frame in frames([1200, 1200] + [0] * 25):
            wake = detector.feed(frame)
            if wake is not None:
                grants.append(wake)
        self.assertEqual(len(grants), 1)
        self.assertFalse(grants[0].alternative)
        self.assertEqual(decoder.finishes, 1)

    def test_wake_callback_runs_once_for_voice_turns(self):
        config = load_config(ROOT / "config.example.yaml")
        events = Events()
        decoder = AltDecoder()
        turns = VoiceTurns(lambda _: decoder, config, events,
                           wake_decoder_factory=lambda _: decoder)
        called = []
        turns.on_wake = lambda: called.append(True)
        for frame in frames([1200, 1200]):
            turns.feed(frame)
        self.assertEqual(called, [True])
        self.assertEqual(events.named("WAKE")[0]["match"], "alternative")

    def test_prefix_decoder_recovers_wake_after_long_context(self):
        factory = PrefixFactory()
        detector = WakeDetector(factory, "джарвис")
        grants = []
        for frame in frames([1200] * 60):
            wake = detector.feed(frame)
            if wake is not None:
                grants.append(wake)
                break
        self.assertEqual(len(grants), 1)
        self.assertTrue(grants[0].prefix)
        self.assertFalse(grants[0].alternative)
        self.assertEqual(factory.created, 2)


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

    def abort(self):
        self.active = False

    def close(self):
        self.closed = True
        self.active = False


class PrewarmTests(unittest.IsolatedAsyncioTestCase):
    async def test_prepared_stream_is_reused_for_playback(self):
        driver, events = Driver(), Events()
        player = WasapiPlayer(driver, events)
        player.prepare()
        self.assertEqual(len(driver.opens), 1)
        self.assertTrue(driver.opens[0].active)
        self.assertEqual(len(events.named("PLAYBACK_PREWARM")), 1)
        timeline = TurnTiming(kind="greeting")
        play = asyncio.create_task(player.play(b"\x01\x01" * 4, timeline=timeline))
        await asyncio.sleep(0)
        self.assertEqual(len(driver.opens), 1)
        driver.opens[0].write_callback()
        await asyncio.sleep(0.02)
        await play
        self.assertEqual(len(driver.opens), 1)
        self.assertTrue(driver.opens[0].closed)
        self.assertEqual(len(events.named("PLAYBACK_START")), 1)
        self.assertEqual(len(events.named("PLAYBACK_DRAIN")), 1)
        self.assertIsNotNone(timeline.audible_start)
        self.assertIsNotNone(timeline.first_drain)

    async def test_unused_prepared_stream_closes_on_stop(self):
        driver, events = Driver(), Events()
        player = WasapiPlayer(driver, events)
        player.prepare()
        await player.stop()
        self.assertTrue(driver.opens[0].closed)
        self.assertEqual(events.named("PLAYBACK_START"), [])

    async def test_local_output_prepares_before_play(self):
        order = []

        class Player:
            supports_timing = True

            def prepare(self):
                order.append("prepare")

            async def play(self, pcm, *, timeline=None):
                order.append("play")
                now = __import__("time").monotonic()
                timeline.playback_submit = now
                timeline.playback_callback = now
                timeline.audible_start = now
                timeline.device_latency = 0.0
                timeline.first_drain = now
                timeline.drain = now
                return True

            async def stop(self):
                return None

        synth = SimpleNamespace(render=lambda text: b"\0\0" * 160)
        output = LocalSpeechOutput(synth, Player())
        await output.prepare()
        await output.speak("Фраза", timeline=TurnTiming(kind="greeting"))
        self.assertEqual(order, ["prepare", "play"])
        await output.close()


class DeviceResolutionTests(unittest.TestCase):
    class Driver:
        def query_hostapis(self):
            return [
                {"name": "MME", "devices": [0], "default_input_device": 0,
                 "default_output_device": -1},
                {"name": "Windows WASAPI", "devices": [1, 2, 3],
                 "default_input_device": 2, "default_output_device": 3},
            ]

        def query_devices(self):
            return [
                {"name": "Microphone (MME)", "hostapi": 0,
                 "max_input_channels": 2, "max_output_channels": 0},
                {"name": "Headphones (WH-CH520)", "hostapi": 1,
                 "max_input_channels": 1, "max_output_channels": 2},
                {"name": "Микрофон (Intel Smart Sound)", "hostapi": 1,
                 "max_input_channels": 4, "max_output_channels": 0},
                {"name": "Динамики (Realtek Audio)", "hostapi": 1,
                 "max_input_channels": 0, "max_output_channels": 2},
            ]

    def test_builtin_selection_skips_headphones(self):
        driver = self.Driver()
        self.assertEqual(
            resolve_wasapi_device(driver, "input", prefer_builtin=True), 2
        )
        self.assertEqual(
            resolve_wasapi_device(driver, "output", prefer_builtin=True), 3
        )

    def test_name_and_default_selection(self):
        driver = self.Driver()
        self.assertEqual(
            resolve_wasapi_device(driver, "input", name="intel"), 2
        )
        self.assertEqual(
            resolve_wasapi_device(driver, "output", name="REALTEK"), 3
        )
        self.assertEqual(resolve_wasapi_device(driver, "input"), 2)
        with self.assertRaises(AudioUnavailable):
            resolve_wasapi_device(driver, "output", name="missing")


if __name__ == "__main__":
    unittest.main()
